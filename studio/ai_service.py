"""AI service + deterministic local fallback summaries for the replay studio."""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
TRY_TIMEOUT = 90
DEFAULT_MAP_SOURCE = "https://wows.shinoaki.com/static/space_map/{map_key}/minimap.png"

try:
    import tactical_stats as tstats
except Exception:
    tstats = None


class NoAIConfigError(RuntimeError):
    pass


def _preset_providers():
    return [
        {"id": "deepseek", "name": "DeepSeek", "api_type": "openai",
         "api_base": "https://api.deepseek.com/v1", "api_key": "", "model": "deepseek-chat",
         "models": ["deepseek-chat", "deepseek-reasoner"]},
        {"id": "openai", "name": "OpenAI", "api_type": "openai",
         "api_base": "https://api.openai.com/v1", "api_key": "", "model": "gpt-4o-mini",
         "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"]},
        {"id": "anthropic", "name": "Anthropic Claude", "api_type": "anthropic",
         "api_base": "https://api.anthropic.com", "api_key": "", "model": "claude-3-5-haiku-latest",
         "models": ["claude-3-5-haiku-latest", "claude-3-5-sonnet-latest", "claude-sonnet-4-20250514"]},
        {"id": "gemini", "name": "Google Gemini", "api_type": "gemini",
         "api_base": "https://generativelanguage.googleapis.com", "api_key": "", "model": "gemini-2.0-flash",
         "models": ["gemini-2.0-flash", "gemini-1.5-flash", "gemini-1.5-pro"]},
        {"id": "ollama", "name": "Ollama 本地", "api_type": "openai",
         "api_base": "http://127.0.0.1:11434/v1", "api_key": "", "model": "qwen2.5:14b",
         "models": ["qwen2.5:14b", "qwen2.5:7b", "llama3.1:8b"]},
    ]


def _normalize_provider(p, used_ids):
    if not isinstance(p, dict):
        return None
    pid = str(p.get("id") or "").strip() or ("p" + os.urandom(3).hex())
    base_id = pid
    n = 1
    while pid in used_ids:
        n += 1
        pid = base_id + str(n)
    used_ids.add(pid)
    api_type = str(p.get("api_type") or "openai").strip().lower()
    if api_type not in ("openai", "anthropic", "gemini"):
        api_type = "openai"
    models = p.get("models")
    if not isinstance(models, list):
        models = []
    models = [str(x).strip() for x in models if str(x).strip()]
    model = str(p.get("model") or (models[0] if models else "")).strip()
    if model and model not in models:
        models.append(model)
    return {
        "id": pid,
        "name": str(p.get("name") or pid).strip() or pid,
        "api_type": api_type,
        "api_base": str(p.get("api_base") or "").strip(),
        "api_key": str(p.get("api_key") or "").strip(),
        "model": model,
        "models": models,
    }


def load_settings():
    try:
        cfg = json.load(open(SETTINGS_PATH, encoding="utf-8"))
        if not isinstance(cfg, dict):
            cfg = {}
    except Exception:
        cfg = {}
    used = set()
    providers = []
    if isinstance(cfg.get("providers"), list) and cfg["providers"]:
        for p in cfg["providers"]:
            np = _normalize_provider(p, used)
            if np:
                providers.append(np)
    if not providers:
        # migrate old flat format or initialize presets
        old_base = cfg.get("api_base") or os.environ.get("OPENAI_BASE_URL") or ""
        old_key = cfg.get("api_key") or os.environ.get("OPENAI_API_KEY") or ""
        old_model = cfg.get("model") or os.environ.get("OPENAI_MODEL") or ""
        providers = [dict(p) for p in _preset_providers()]
        for p in providers:
            p["models"] = list(p.get("models") or [])
        if old_base or old_key or old_model:
            custom = _normalize_provider({
                "id": "custom", "name": "自定义 / 当前配置", "api_type": "openai",
                "api_base": old_base or "https://api.openai.com/v1",
                "api_key": old_key, "model": old_model or "gpt-4o-mini",
            }, used)
            providers.insert(0, custom)
        else:
            # mark ids as used
            for p in providers:
                used.add(p["id"])
    active = cfg.get("active_provider") or (providers[0]["id"] if providers else "")
    if not any(p["id"] == active for p in providers):
        active = providers[0]["id"] if providers else ""
    active_p = next((p for p in providers if p["id"] == active), providers[0] if providers else {})
    out = {
        "version": 2,
        "active_provider": active,
        "providers": providers,
        "replay_dirs": cfg.get("replay_dirs") or [os.path.dirname(BASE_DIR)],
        "map_source": cfg.get("map_source") or DEFAULT_MAP_SOURCE,
        "mo_path": cfg.get("mo_path") or "",
        # compatibility fields for active provider
        "api_type": active_p.get("api_type", "openai"),
        "api_base": active_p.get("api_base", "https://api.openai.com/v1"),
        "api_key": active_p.get("api_key", ""),
        "model": active_p.get("model", "gpt-4o-mini"),
        "provider_name": active_p.get("name", ""),
        "provider_id": active_p.get("id", ""),
    }
    return out


def save_settings(cfg):
    os.makedirs(DATA_DIR, exist_ok=True)
    used = set()
    providers = []
    raw_providers = cfg.get("providers")
    if isinstance(raw_providers, list) and raw_providers:
        for p in raw_providers:
            np = _normalize_provider(p, used)
            if np:
                providers.append(np)
    if not providers:
        providers = _preset_providers()
        for p in providers:
            used.add(p["id"])
        if cfg.get("api_base") or cfg.get("api_key") or cfg.get("model"):
            custom = _normalize_provider({
                "id": "custom", "name": "自定义", "api_type": cfg.get("api_type") or "openai",
                "api_base": cfg.get("api_base") or "https://api.openai.com/v1",
                "api_key": cfg.get("api_key") or "",
                "model": cfg.get("model") or "gpt-4o-mini",
            }, used)
            providers.insert(0, custom)
    active = str(cfg.get("active_provider") or "").strip()
    if not any(p["id"] == active for p in providers):
        active = providers[0]["id"] if providers else ""
    keep = {
        "version": 2,
        "active_provider": active,
        "providers": providers,
        "replay_dirs": cfg.get("replay_dirs") or [os.path.dirname(BASE_DIR)],
        "map_source": str(cfg.get("map_source") or DEFAULT_MAP_SOURCE).strip() or DEFAULT_MAP_SOURCE,
        "mo_path": str(cfg.get("mo_path") or "").strip(),
    }
    json.dump(keep, open(SETTINGS_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return load_settings()


def _provider_local(api_type, base):
    b = (base or "").strip().lower()
    return api_type == "openai" and (b.startswith("http://127.0.0.1") or b.startswith("http://localhost"))


def ai_available(cfg=None):
    cfg = cfg or load_settings()
    api_type = (cfg.get("api_type") or "openai").lower()
    key = (cfg.get("api_key") or "").strip()
    base = (cfg.get("api_base") or "").strip()
    if key:
        return True
    return _provider_local(api_type, base)


def _http_json(url, payload, headers, timeout=TRY_TIMEOUT):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:600]
        raise RuntimeError("AI 接口 HTTP %s: %s" % (e.code, detail))
    except Exception as e:
        raise RuntimeError("AI 接口请求失败: %s" % e)
    try:
        return json.loads(raw)
    except Exception:
        raise RuntimeError("AI 接口返回不是 JSON: " + raw[:300])


def call_llm(messages, cfg=None, max_tokens=1800, temperature=0.55):
    cfg = cfg or load_settings()
    if not ai_available(cfg):
        raise NoAIConfigError("未配置 AI 接口：请在设置中选择或新建一个 API 配置并填写 api_key / model")
    api_type = (cfg.get("api_type") or "openai").lower()
    base = (cfg.get("api_base") or "").strip().rstrip("/")
    key = (cfg.get("api_key") or "").strip()
    model = cfg.get("model") or "gpt-4o-mini"
    if api_type == "anthropic":
        url = base + ("/messages" if base.endswith("/v1") else "/v1/messages")
        system_parts = [m.get("content", "") for m in messages if m.get("role") == "system"]
        chat = [{"role": ("assistant" if m.get("role") == "assistant" else "user"), "content": m.get("content", "")}
                for m in messages if m.get("role") in ("user", "assistant")]
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": "\n\n".join(system_parts),
            "messages": chat,
        }
        data = _http_json(url, body, {
            "Content-Type": "application/json",
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
        })
        try:
            parts = data.get("content") or []
            texts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text"]
            return "\n".join(texts).strip()
        except Exception:
            raise RuntimeError("Anthropic 返回格式异常: " + json.dumps(data, ensure_ascii=False)[:300])
    if api_type == "gemini":
        url = base + "/v1beta/models/%s:generateContent?key=%s" % (urllib.parse.quote(model), urllib.parse.quote(key))
        sys_parts = [m.get("content", "") for m in messages if m.get("role") == "system"]
        contents = []
        for m in messages:
            if m.get("role") in ("user", "assistant"):
                role = "model" if m.get("role") == "assistant" else "user"
                contents.append({"role": role, "parts": [{"text": m.get("content", "")}]})
        body = {
            "contents": contents,
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }
        if sys_parts:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(sys_parts)}]}
        data = _http_json(url, body, {"Content-Type": "application/json"})
        try:
            parts = data["candidates"][0]["content"]["parts"]
            return "\n".join(p.get("text", "") for p in parts).strip()
        except Exception:
            raise RuntimeError("Gemini 返回格式异常: " + json.dumps(data, ensure_ascii=False)[:300])
    # OpenAI-compatible
    url = base + "/chat/completions"
    body = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + (key or "local")}
    data = _http_json(url, body, headers)
    try:
        content = data["choices"][0]["message"]["content"]
    except Exception:
        raise RuntimeError("AI 接口返回格式异常: " + json.dumps(data, ensure_ascii=False)[:300])
    return content.strip()


def fmt_time(sec):
    try:
        sec = max(0.0, float(sec))
    except Exception:
        return "00:00"
    m = int(sec // 60)
    s = int(sec % 60)
    return "%02d:%02d" % (m, s)


def _pval(p, key, default=0):
    v = p.get(key)
    return default if v is None else v


def _team_label(battle, team):
    rec = None
    for p in battle.get("players", []):
        if p.get("is_self"):
            rec = p
            break
    rt = (rec or {}).get("team")
    return "我方" if team == rt else "敌方"


def _battle_bounds(battle):
    try:
        b = (battle.get("meta") or {}).get("map_bounds")
        if b and all(k in b for k in ("minX", "maxX", "minZ", "maxZ")):
            return b
    except Exception:
        pass
    return None


def _grid_of(x, z, bounds=None):
    try:
        b = bounds or {"minX": -700, "maxX": 700, "minZ": -700, "maxZ": 700}
        u = (float(x) - float(b["minX"])) / (float(b["maxX"]) - float(b["minX"]))
        v = 1.0 - (float(z) - float(b["minZ"])) / (float(b["maxZ"]) - float(b["minZ"]))
        col = max(0, min(9, int(u * 10)))
        row = max(0, min(9, int(v * 10)))
        return "ABCDEFGHIJ"[row] + str(col + 1)
    except Exception:
        return "?"


def _player_at_track(p, t):
    tr = p.get("track") or []
    if not tr:
        return None
    lo, hi = 0, len(tr) - 1
    best = None
    while lo <= hi:
        mid = (lo + hi) // 2
        if tr[mid][0] <= t:
            best = tr[mid]
            lo = mid + 1
        else:
            hi = mid - 1
    return best or tr[0]


def _player_hp_at(p, t):
    if p.get("death_time") is not None and t >= p.get("death_time"):
        return 0.0
    hp = p.get("hp") or []
    lo, hi = 0, len(hp) - 1
    best = None
    while lo <= hi:
        mid = (lo + hi) // 2
        if hp[mid][0] <= t:
            best = hp[mid]
            lo = mid + 1
        else:
            hi = mid - 1
    if best is None:
        return float(p.get("hp_max") or 0)
    return float(best[1])


def _nearest_enemy(battle, self_p, t):
    pos = _player_at_track(self_p, t) if self_p else None
    if not pos:
        return None, None
    best, best_p = None, None
    for p in battle.get("players", []):
        if p is self_p or p.get("is_ally"):
            continue
        if p.get("death_time") is not None and t > p.get("death_time"):
            continue
        pp = _player_at_track(p, t)
        if not pp:
            continue
        d = _dist(pos, pp)
        if d is not None and (best is None or d < best):
            best, best_p = d, p
    return best, best_p


def _tactical_at(battle, t, horizon=60, p=None):
    if tstats is None or not tstats.available():
        return None
    meta = battle.get("meta") or {}
    key = meta.get("map_raw") or meta.get("map_key") or ""
    if not key:
        return None
    p = p or next((x for x in battle.get("players", []) if x.get("is_self")), None)
    if not p:
        return None
    pos = _player_at_track(p, t)
    if not pos:
        return None
    return tstats.query(key, t, pos[1], pos[2], cls=p.get("ship_code"),
                        yaw=pos[3] if len(pos) > 3 else None,
                        horizon=horizon, time_tol=60, km=3.0, yaw_tol=45)


def _tactical_line(res, label="历史相似局面统计"):
    if tstats is None or not res:
        return ""
    return tstats.format_context(res, label=label)


def _tactical_flex(battle, t, horizon=60, p=None):
    """Exact query first; relax heading/class/distance when the reference pool is sparse.
    Returns (result, scope_label)."""
    if tstats is None or not tstats.available():
        return None, ""
    p = p or next((x for x in battle.get("players", []) if x.get("is_self")), None)
    if not p:
        return None, ""
    meta = battle.get("meta") or {}
    key = meta.get("map_raw") or meta.get("map_key") or ""
    pos = _player_at_track(p, t)
    if not key or not pos:
        return None, ""
    res = tstats.query(key, t, pos[1], pos[2], cls=p.get("ship_code"),
                       yaw=pos[3] if len(pos) > 3 else None,
                       horizon=horizon, time_tol=60, km=3.0, yaw_tol=45)
    if res and res.get("ok") and res.get("n", 0) >= 5:
        return res, "同舰种·同朝向·3km"
    r2 = tstats.query(key, t, pos[1], pos[2], cls=p.get("ship_code"), yaw=None,
                      horizon=horizon, time_tol=90, km=5.0, yaw_tol=0)
    if r2 and r2.get("ok") and r2.get("n", 0) >= 5:
        return r2, "同舰种·不限朝向·5km"
    r3 = tstats.query(key, t, pos[1], pos[2], cls=None, yaw=None,
                      horizon=horizon, time_tol=120, km=5.0, yaw_tol=0)
    if r3 and r3.get("ok"):
        return r3, "不限舰种·5km"
    if res and res.get("ok"):
        return res, "同舰种·同朝向·3km"
    return (r2 if r2 and r2.get("ok") else res), "放宽范围"


def _tactical_lines(battle, self_p, max_lines=5):
    """Historical tendency lines sampled across the battle (highest-risk moments first)."""
    if not self_p or tstats is None or not tstats.available():
        return []
    duration = float(battle.get("duration") or 0)
    death_t = self_p.get("death_time")
    end_t = min(duration, float(death_t)) if death_t is not None else duration
    times = []
    t = 0.0
    while t <= end_t:
        times.append(t)
        t += 60.0
    if death_t is not None:
        for dt in (30.0, 60.0):
            if death_t - dt > 0:
                times.append(death_t - dt)
    seen = []
    for tt in sorted(set(round(x, 1) for x in times)):
        if seen and tt - seen[-1] < 5:
            continue
        seen.append(tt)
    bounds = _battle_bounds(battle)
    lines = []
    for tt in seen:
        if death_t is not None and tt >= death_t:
            continue
        res, scope = _tactical_flex(battle, tt, horizon=60, p=self_p)
        if not res or not res.get("ok"):
            continue
        pos = _player_at_track(self_p, tt)
        if not pos:
            continue
        cell = _grid_of(pos[1], pos[2], bounds)
        hp = _player_hp_at(self_p, tt)
        maxhp = float(self_p.get("hp_max") or 1) or 1
        risk = (res["died"][0] * 1.5 + res["damaged"][0] * 0.6
                + res["be_spotted"][0] * 0.3 + min(1.0, res.get("avg_damage_pct", 0) / 50.0))
        ln = "%s %s（HP %.0f%%，朝向 %s°）→ 未来60秒：被点亮 %d%%、发现新敌 %d%%、受伤 %d%%、阵亡 %d%%、平均掉血 %.0f%%（样本 %d 条/%d 局；口径：%s%s）" % (
            fmt_time(tt), cell, 100.0 * hp / maxhp,
            ("%d" % round(pos[3])) if len(pos) > 3 else "?",
            round(res["be_spotted"][0] * 100), round(res["spot_enemy"][0] * 100),
            round(res["damaged"][0] * 100), round(res["died"][0] * 100),
            res.get("avg_damage_pct", 0), res["n"], res["n_battles"], scope,
            "，样本偏少" if res.get("n", 0) < 8 else "")
        lines.append((risk, tt, ln))
    if len(lines) > max_lines:
        lines = sorted(sorted(lines, key=lambda x: -x[0])[:max_lines], key=lambda x: x[1])
    return [x[2] for x in lines]


def _battle_tactical_facts(battle, self_p):
    if not self_p:
        return []
    bounds = _battle_bounds(battle)
    facts = []
    tr = self_p.get("track") or []
    cells = []
    for s in (tr[::max(1, len(tr) // 12)] if tr else []):
        g = _grid_of(s[1], s[2], bounds)
        if not cells or cells[-1] != g:
            cells.append(g)
    if cells:
        facts.append("主视角位置格变化（抽样）：" + "→".join(cells[:12]))
    duration = float(battle.get("duration") or 0)
    death_t = self_p.get("death_time")
    probes = [0.0, duration * 0.25, duration * 0.5, duration * 0.75]
    if death_t is not None:
        probes.append(float(death_t))
    nearest = []
    for tt in probes:
        d, ep = _nearest_enemy(battle, self_p, tt)
        if d is not None:
            nearest.append("%s 最近敌舰%s约 %.0f 米" % (fmt_time(tt), ("（" + (ep.get("ship") or "?") + "）") if ep else "", d))
    if nearest:
        facts.append("活动范围内最近敌舰距离：" + "；".join(nearest))
    hp = self_p.get("hp") or []
    drops = []
    for i in range(1, len(hp)):
        drop = hp[i - 1][1] - hp[i][1]
        if drop > 0:
            drops.append((drop, hp[i][0], hp[i][1]))
    if drops:
        topd = sorted(drops, key=lambda x: -x[0])[:3]
        facts.append("主视角最大血量降幅：" + "；".join("%s 掉 %.0f 至 %.0f" % (fmt_time(t), d, h) for d, t, h in topd))
    hp0 = float(self_p.get("hp_max") or 0)
    if hp and hp0:
        taken = max(0.0, hp0 - min(h[1] for h in hp))
        facts.append("全程承伤约 %.0f（占最大血量 %.0f 的 %.0f%%）" % (taken, hp0, 100.0 * taken / hp0))
    if death_t is not None:
        pos = _player_at_track(self_p, death_t)
        d, _ep = _nearest_enemy(battle, self_p, max(0.0, float(death_t) - 15))
        facts.append("阵亡于 %s%s，被 %s 用 %s 击沉%s" % (
            fmt_time(death_t),
            ("，位置 " + _grid_of(pos[1], pos[2], bounds)) if pos else "",
            self_p.get("killed_by") or "?",
            self_p.get("death_cause") or "?",
            ("；阵亡前 15 秒最近敌舰约 %.0f 米" % d) if d is not None else ""))
    return facts


def battle_brief(battle):
    meta = battle.get("meta") or {}
    res = battle.get("result") or {}
    self_p = next((p for p in battle.get("players", []) if p.get("is_self")), None)
    return {
        "file": battle.get("file"),
        "version": battle.get("version"),
        "map": meta.get("map"),
        "game_type": meta.get("game_type"),
        "scenario": meta.get("scenario"),
        "date_time": meta.get("date_time"),
        "recorder": meta.get("recorder"),
        "recorder_ship": self_p.get("ship") if self_p else None,
        "recorder_ship_type": self_p.get("ship_code") if self_p else None,
        "recorder_team": res.get("recorder_team"),
        "winner_team": res.get("winner_team"),
        "recorder_won": res.get("recorder_won"),
        "duration": battle.get("duration"),
        "played_duration": res.get("played_duration"),
        "score": {
            "ally_kills": sum(1 for k in battle.get("kills", []) if any(p.get("name") == k.get("killer_name") and p.get("is_ally") for p in battle.get("players", []))),
            "enemy_kills": sum(1 for k in battle.get("kills", []) if any(p.get("name") == k.get("killer_name") and not p.get("is_ally") for p in battle.get("players", []))),
        },
    }


def build_full_summary_prompt(battle):
    players = battle.get("players", [])
    self_p = next((p for p in players if p.get("is_self")), None)
    lines = []
    meta = battle.get("meta") or {}
    res = battle.get("result") or {}
    lines.append("【对局信息】")
    lines.append("文件: %s | 版本: %s | 地图: %s | 模式: %s / %s | 日期: %s" % (
        battle.get("file"), battle.get("version"), meta.get("map"), meta.get("game_type"),
        meta.get("scenario"), meta.get("date_time")))
    lines.append("胜方 team=%s；录像玩家 team=%s；录像玩家结果: %s；回放总时钟: %.1f 秒；战斗时长: %s 秒" % (
        res.get("winner_team"), res.get("recorder_team"),
        "胜利" if res.get("recorder_won") else ("失败" if res.get("recorder_won") is False else "未知"),
        battle.get("duration") or 0, res.get("played_duration")))
    if self_p:
        lines.append("\n【主视角玩家】")
        lines.append("%s，%s（%s，%s，T%s），HP %s；伤害 %s（AP %s / HE %s / 起火 %s）；击杀 %s；经验 %s（裸 %s）；点亮 %s；潜在 %s；生存: %s；存活时间 %s 秒；航程 %s km；死亡: %s" % (
            self_p.get("name"), self_p.get("ship"), self_p.get("ship_code"), self_p.get("ship_class_cn"),
            self_p.get("tier"), self_p.get("hp_max"), self_p.get("damage"), self_p.get("damage_ap"),
            self_p.get("damage_he"), self_p.get("damage_fire"), self_p.get("kills"), self_p.get("xp"),
            self_p.get("raw_xp"), self_p.get("spotting"), self_p.get("potential"),
            "存活" if self_p.get("survived") else "阵亡",
            self_p.get("time_lived"), self_p.get("distance_km"),
            ("%s 被 %s 用 %s 击沉" % (fmt_time(self_p.get("death_time") or 0), self_p.get("killed_by"), self_p.get("death_cause"))) if self_p.get("death_time") is not None else "无"))
    # Teams tables
    lines.append("\n【双方结算（按伤害降序）】")
    for ally in (True, False):
        grp = [p for p in players if bool(p.get("is_ally")) == ally]
        if not grp:
            continue
        lines.append("--- %s ---" % ("我方" if ally else "敌方"))
        for p in sorted(grp, key=lambda x: -(x.get("damage") or 0)):
            lines.append("%s | %s(%s) | 伤害%s | 击杀%s | 经验%s | 存活%s | 飞行/点亮%s | 潜在%s | 生存时间%ss%s" % (
                p.get("name"), p.get("ship"), p.get("ship_code"), p.get("damage"), p.get("kills"),
                p.get("xp"), "是" if p.get("survived") else "否", p.get("spotting"), p.get("potential"),
                p.get("time_lived"),
                (" | 阵亡于%s(%s by %s)" % (fmt_time(p.get("death_time")), p.get("death_cause"), p.get("killed_by"))) if p.get("death_time") is not None else ""))
    lines.append("\n【击杀时间线】")
    if battle.get("kills"):
        for k in battle.get("kills", []):
            lines.append("%s  %s 击沉 %s（%s）" % (fmt_time(k.get("t")), k.get("killer_name"), k.get("victim_name"), k.get("cause")))
    else:
        lines.append("（无击杀记录）")
    facts = _battle_tactical_facts(battle, self_p)
    if facts:
        lines.append("\n【走位与战术事实（按回放坐标与血量曲线计算）】")
        for f in facts:
            lines.append("- " + f)
    tlines = _tactical_lines(battle, self_p)
    if tlines:
        lines.append("\n【历史相似局面统计（参考库 wows-stats-box 2.1：342 局/3047 条玩家经历；同图、同时刻±60秒、3km 内、同舰种、同朝向±45°，未来 60 秒，含南北镜像）】")
        for l in tlines:
            lines.append("- " + l)
    return [
        {"role": "system", "content": "你是《战舰世界》资深复盘教练。请只根据用户提供的结构化战斗数据做中文复盘，不要编造数据中不存在的信息。输出要具体、可执行，尽量引用时间点和数据。如果提供了走位与战术事实、历史相似局面统计，要用它们判断走位风险、推进/撤退时机和关键决策是否合理（历史统计是相似局面的概率参考，不是绝对结论，也不要在正文中机械罗列样本量）。结构包含：1. 对局概览；2. 主视角表现；3. 关键节点与原因（结合走位/承伤/敌我距离）；4. 做得好的地方；5. 可以改进的地方；6. 下一次的可执行目标。用 Markdown 输出，控制在 900-1400 字。"},
        {"role": "user", "content": "\n".join(lines)},
    ]


def build_segment_prompt(battle, start, end, full_summary_text):
    players = battle.get("players", [])
    self_p = next((p for p in players if p.get("is_self")), None)
    events = []
    for k in battle.get("kills", []):
        if start <= k.get("t", -1) <= end:
            events.append("%s %s 击沉 %s（%s）" % (fmt_time(k.get("t")), k.get("killer_name"), k.get("victim_name"), k.get("cause")))
    lines = []
    lines.append("【整局总结（分析的基础，必须先参考）】")
    lines.append((full_summary_text or "")[:5000])
    lines.append("\n【本时段观察数据（仅作事实依据，不要在回答中罗列这些数据）】")
    lines.append("时段：%s - %s；回放文件：%s；地图：%s" % (
        fmt_time(start), fmt_time(end), battle.get("file"), (battle.get("meta") or {}).get("map")))
    bounds = _battle_bounds(battle)
    hist_lines = []
    if self_p:
        hs = _player_hp_at(self_p, start)
        he = _player_hp_at(self_p, end)
        ps = _player_at_track(self_p, start)
        pe = _player_at_track(self_p, end)
        # 统计时段内移动轨迹节点
        tr = [s for s in (self_p.get("track") or []) if start <= s[0] <= end]
        cells = []
        for s in tr[::max(1, len(tr) // 8)] if tr else []:
            g = _grid_of(s[1], s[2], bounds)
            if not cells or cells[-1] != g:
                cells.append(g)
        killed_in_range = [k for k in battle.get("kills", []) if start <= k.get("t", -1) <= end and k.get("killer_name") == self_p.get("name")]
        died_here = self_p.get("death_time") is not None and start <= self_p.get("death_time") <= end
        d_s, ep_s = _nearest_enemy(battle, self_p, start)
        d_e, ep_e = _nearest_enemy(battle, self_p, end)
        # 时段内血量下降事件
        hp_series = [h for h in (self_p.get("hp") or []) if start <= h[0] <= end]
        drops = []
        for i in range(1, len(hp_series)):
            drop = hp_series[i - 1][1] - hp_series[i][1]
            if drop > 200:
                drops.append((drop, hp_series[i][0]))
        drop_txt = ""
        if drops:
            biggest = max(drops, key=lambda x: x[0])
            drop_txt = "，时段内最大单次掉血 %.0f 于 %s" % (biggest[0], fmt_time(biggest[1]))
        lines.append("主视角：%s（%s），HP %.0f -> %.0f，%s；位置轨迹约 %s -> %s%s；本时段本人击杀：%s；%s" % (
            self_p.get("name"), self_p.get("ship"), hs, he,
            "存活" if not died_here else "在本时段内阵亡",
            _grid_of(ps[1], ps[2], bounds) if ps else "?", _grid_of(pe[1], pe[2], bounds) if pe else "?",
            ("，途经 " + "→".join(cells)) if cells else "",
            ("、".join(k.get("victim_name") + "（" + k.get("cause") + "）" for k in killed_in_range) if killed_in_range else "无"),
            ("阵亡原因：被 %s 用 %s 击沉" % (self_p.get("killed_by"), self_p.get("death_cause"))) if died_here else ""))
        if d_s is not None or d_e is not None:
            lines.append("与最近敌舰距离：时段开始 %s，时段结束 %s%s" % (
                ("%.0f 米（%s）" % (d_s, (ep_s or {}).get("ship", "?"))) if d_s is not None else "未知",
                ("%.0f 米（%s）" % (d_e, (ep_e or {}).get("ship", "?"))) if d_e is not None else "未知",
                drop_txt))
        # 历史相似局面统计（时段起点/中点/终点）
        mid = (start + end) / 2.0
        for tq, tag in ((start, "时段开始"), (mid, "时段中点"), (end, "时段结束")):
            if self_p.get("death_time") is not None and tq >= self_p.get("death_time"):
                continue
            res, scope = _tactical_flex(battle, tq, horizon=60, p=self_p)
            if res and res.get("ok"):
                pos = _player_at_track(self_p, tq)
                cell = _grid_of(pos[1], pos[2], bounds) if pos else "?"
                hist_lines.append("%s %s %s：被点亮 %d%%、发现新敌 %d%%、受伤 %d%%、阵亡 %d%%、平均掉血 %.0f%%（样本 %d 条/%d 局；口径：%s%s）" % (
                    tag, fmt_time(tq), cell,
                    round(res["be_spotted"][0] * 100), round(res["spot_enemy"][0] * 100),
                    round(res["damaged"][0] * 100), round(res["died"][0] * 100),
                    res.get("avg_damage_pct", 0), res["n"], res["n_battles"], scope,
                    "，样本偏少" if res.get("n", 0) < 8 else ""))
    lines.append("本时段击沉事件：" + ("；".join(events) if events else "无"))
    changed = []
    for p in players:
        hs = _player_hp_at(p, start)
        he = _player_hp_at(p, end)
        if abs(he - hs) >= 1500 or (p.get("death_time") is not None and start <= p.get("death_time") <= end):
            ps = _player_at_track(p, start)
            pe = _player_at_track(p, end)
            changed.append("%s（%s%s）HP %.0f→%.0f %s→%s%s" % (
                p.get("name"), p.get("ship"), "·我方" if p.get("is_ally") else "·敌方",
                hs, he, _grid_of(ps[1], ps[2], bounds) if ps else "?", _grid_of(pe[1], pe[2], bounds) if pe else "?",
                "（阵亡）" if (p.get("death_time") is not None and start <= p.get("death_time") <= end) else ""))
    lines.append("时段内主要战损变化：" + ("；".join(changed[:16]) if changed else "不明显"))
    if hist_lines:
        lines.append("\n【历史相似局面统计（参考库 wows-stats-box 2.1：342 局/3047 条玩家经历；同图、±60 秒、3km 内、同舰种、同朝向±45°，未来 60 秒，含南北镜像）】")
        for l in hist_lines:
            lines.append("- " + l)
    return [
        {"role": "system", "content": "你是《战舰世界》资深复盘教练。请以整局总结为主要依据，从主视角玩家的角度复盘这个时段，不要复述或罗列数据表。必须回答：1）结合整局走势，这个时段处于什么局面；2）主视角玩家在这段时间实际做了什么（走位、目标选择、输出时机、存活/阵亡）；3）做得好的地方；4）做得不好或可以改进的地方；5）还有哪些其他可选或更好的行动（具体到走位方向、目标优先级、弹种/消耗品/时机）。如果提供了历史相似局面统计，把它作为判断该走位风险高低的参考（概率高不代表必然发生），可以用来支持你对“当时是否该继续前压/该提前后撤”的判断，但不要在正文中机械罗列百分比与样本量。不要编造数据或整局总结中没有的信息，用 Markdown 输出 350-650 字。"},
        {"role": "user", "content": "\n".join(lines)},
    ]


def local_full_summary(battle):
    self_p = next((p for p in battle.get("players", []) if p.get("is_self")), None)
    meta = battle.get("meta") or {}
    res = battle.get("result") or {}
    players = battle.get("players", [])
    lines = []
    lines.append("### 对局概览")
    lines.append("- 地图：**%s**；模式：%s / %s；日期：%s；回放版本：%s" % (
        meta.get("map"), meta.get("game_type"), meta.get("scenario"), meta.get("date_time"), battle.get("version")))
    lines.append("- 结果：**%s**（胜方 team %s，录像玩家 team %s）；回放总时钟 %.0f 秒，战斗时长约 %s 秒。" % (
        "胜利" if res.get("recorder_won") else ("失败" if res.get("recorder_won") is False else "未知"),
        res.get("winner_team"), res.get("recorder_team"), battle.get("duration") or 0, res.get("played_duration")))
    if self_p:
        lines.append("\n### 主视角表现（%s / %s）" % (self_p.get("name"), self_p.get("ship")))
        lines.append("- 伤害 **%s**（AP %s / HE %s / 起火 %s），击杀 **%s**，经验 %s（裸 %s），点亮 %s，潜在伤害 %s。" % (
            self_p.get("damage"), self_p.get("damage_ap"), self_p.get("damage_he"), self_p.get("damage_fire"),
            self_p.get("kills"), self_p.get("xp"), self_p.get("raw_xp"), self_p.get("spotting"), self_p.get("potential")))
        lines.append("- %s，存活时间 %s 秒，航程 %.1f km。%s" % (
            "存活" if self_p.get("survived") else "阵亡", self_p.get("time_lived"), self_p.get("distance_km") or 0,
            ("阵亡于 %s，被 %s 用 %s 击沉。" % (fmt_time(self_p.get("death_time") or 0), self_p.get("killed_by"), self_p.get("death_cause"))) if self_p.get("death_time") is not None else ""))
    # top damage
    top = sorted(players, key=lambda p: -(p.get("damage") or 0))[:5]
    lines.append("\n### 关键节点与数据")
    lines.append("- 全场伤害前五：" + "；".join("%s %s(%s)" % (p.get("name"), p.get("ship"), p.get("damage")) for p in top))
    lines.append("- 击杀时间线：")
    for k in battle.get("kills", []):
        lines.append("  - %s %s 击沉 %s（%s）" % (fmt_time(k.get("t")), k.get("killer_name"), k.get("victim_name"), k.get("cause")))
    facts = _battle_tactical_facts(battle, self_p)
    if facts:
        lines.append("\n### 走位与战术事实（按坐标与血量曲线）")
        for f in facts:
            lines.append("- " + f)
    tlines = _tactical_lines(battle, self_p)
    if tlines:
        lines.append("\n### 历史相似局面参考（wows-stats-box 参考库，未来 60 秒）")
        for l in tlines:
            lines.append("- " + l)
    if self_p:
        lines.append("\n### 亮点与改进建议（本地规则）")
        team_dmg = sum(p.get("damage") or 0 for p in players if bool(p.get("is_ally")) == bool(self_p.get("is_ally"))) or 1
        share = 100.0 * (self_p.get("damage") or 0) / team_dmg
        lines.append("- 你贡献了本方 **%.1f%%** 的伤害%s。" % (share, "，是队伍主要输出点" if share >= 25 else ""))
        if self_p.get("kills"):
            lines.append("- 拿到 **%s** 个击杀，残局收割/机会把握不错。" % self_p.get("kills"))
        if not self_p.get("survived"):
            lines.append("- 你在 %s 阵亡（%s by %s）：建议复盘这一段站位与血量管理，避免在关键阶段先掉点。" % (
                fmt_time(self_p.get("death_time") or 0), self_p.get("death_cause"), self_p.get("killed_by")))
        else:
            lines.append("- 全程存活，生存意识较好；可以继续关注如何在存活的同时提高前中期输出转化。")
        if (self_p.get("damage_ap") or 0) > (self_p.get("damage") or 0) * 0.6:
            lines.append("- 伤害以 AP 为主，说明主炮 AP 使用比重很高；可留意切弹时机与目标选择。")
        if self_p.get("spotting") and self_p.get("spotting") < 10000:
            lines.append("- 点亮伤害偏低（%s）；如果舰种允许，可适当承担视野/前压任务。" % self_p.get("spotting"))
    lines.append("\n> 当前为本地规则生成摘要；在右上角“设置”中配置 AI 接口后可获得更深入的 AI 复盘。")
    return "\n".join(lines)


def _dist(a, b):
    if not a or not b:
        return None
    return ((a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5


def local_segment_summary(battle, start, end, full_summary_text=None):
    players = battle.get("players", [])
    self_p = next((p for p in players if p.get("is_self")), None)
    bounds = _battle_bounds(battle)
    events = [k for k in battle.get("kills", []) if start <= k.get("t", -1) <= end]
    lines = ["### 时段复盘 %s - %s（本地规则）" % (fmt_time(start), fmt_time(end))]
    if not self_p:
        lines.append("本局没有找到主视角玩家数据，无法从主视角展开复盘。")
        return "\n".join(lines)
    hs = _player_hp_at(self_p, start)
    he = _player_hp_at(self_p, end)
    maxhp = float(self_p.get("hp_max") or 1) or 1
    died_here = self_p.get("death_time") is not None and start <= self_p.get("death_time") <= end
    alive_after = self_p.get("death_time") is None or end < self_p.get("death_time")
    ps = _player_at_track(self_p, start)
    pe = _player_at_track(self_p, end)
    tr = [s for s in (self_p.get("track") or []) if start <= s[0] <= end]
    cells = []
    moved = 0.0
    prev = None
    for s in tr:
        g = _grid_of(s[1], s[2], bounds)
        if not cells or cells[-1] != g:
            cells.append(g)
        if prev is not None:
            moved += _dist((0, prev[1], prev[2]), (0, s[1], s[2])) or 0
        prev = s
    my_kills = [k for k in events if k.get("killer_name") == self_p.get("name")]
    ally_kills = [k for k in events if any(p.get("name") == k.get("killer_name") and p.get("is_ally") for p in players)]
    enemy_kills = [k for k in events if any(p.get("name") == k.get("killer_name") and not p.get("is_ally") for p in players)]
    # nearest enemy distance at start/end
    def nearest_enemy(pos):
        if not pos:
            return None
        best = None
        for p in players:
            if p.get("is_ally") or p is self_p:
                continue
            if p.get("death_time") is not None and start >= p.get("death_time"):
                continue
            pp = _player_at_track(p, start)
            d = _dist(pos, pp)
            if d is not None and (best is None or d < best):
                best = d
        return best
    nd_start = nearest_enemy(ps)
    nd_end = nearest_enemy(pe)
    drop = hs - he

    # 1) 局面与行动
    lines.append("**局面与我的行动**")
    moves = []
    if cells:
        moves.append("在 %s 一带活动" % "→".join(cells[:5]))
    else:
        moves.append("位置记录较少")
    act = "这一时段你驾驶 **%s** %s，血量 %.0f → %.0f（%s）" % (
        self_p.get("ship"), moves[0], hs, he, "存活" if alive_after and not died_here else ("时段内阵亡" if died_here else "之后阵亡"))
    if moved > 20:
        act += "，期间移动约 %.0f 米" % moved
    act += "。"
    if my_kills:
        act += "你亲自击沉了 **%s**，这是该时段最直接的战果。" % "、".join(k.get("victim_name") + "（" + k.get("cause") + "）" for k in my_kills)
    elif events:
        act += "该时段队伍与敌方有击沉交换（%s）。" % "；".join(
            "%s 击沉 %s" % (k.get("killer_name"), k.get("victim_name")) for k in events[:4])
    else:
        act += "该时段没有发生击沉，主要是走位、试探和火力交换。"
    if died_here:
        act += "你在 %s 被 **%s** 用 %s 击沉。" % (fmt_time(self_p.get("death_time")), self_p.get("killed_by"), self_p.get("death_cause"))
    elif nd_start is not None:
        act += "与你最近的敌方目标约在 %.0f 米外。" % nd_start
    lines.append(act)

    # 2) 做得好的地方
    good = []
    if my_kills:
        good.append("目标选择和火力收口果断，能够把机会转化为击杀")
    if alive_after and he > maxhp * 0.45 and not died_here:
        good.append("在交火时段保持了较好的血线和生存状态")
    if hs - he <= maxhp * 0.05 and not died_here:
        good.append("站位/规避伤害做得比较稳，没有在该时段被明显消耗")
    if ally_kills and not enemy_kills and not my_kills:
        good.append("队伍在该时段取得击沉而己方没有损失，说明整体推动节奏不错")
    if not good:
        good.append("该时段没有出现明显失误或额外损失，可以视为平稳过渡")
    lines.append("**做得好的地方**")
    for g in good[:3]:
        lines.append("- " + g)

    # 3) 可以改进
    bad = []
    if died_here:
        bad.append("时段内阵亡是最大的问题：结合全局总结，本局主视角的生存/站位是关键，这次被 %s 用 %s 击沉说明在残血或暴露位置停留过久" % (self_p.get("killed_by"), self_p.get("death_cause")))
    elif drop > maxhp * 0.25:
        bad.append("血量下降了约 %.0f%%，说明该时段承伤偏高，可能存在被集火、侧翼暴露或接战角度不理想的问题" % (100.0 * drop / maxhp))
    elif drop > maxhp * 0.10:
        bad.append("血量有一定消耗（约 %.0f%%），可以留意对方主炮/鱼雷的预瞄与自己的转向时机" % (100.0 * drop / maxhp))
    if not my_kills and not enemy_kills:
        bad.append("该时段双方没有击沉，如果你处于可输出位置但未能形成战果，可以检查目标优先级与开火时机")
    if enemy_kills and not ally_kills and not died_here:
        bad.append("敌方在该时段取得击沉而己方没有交换，需要留意是否支援/视野/集火不到位")
    if not bad:
        bad.append("该时段表现较平稳，没有明显可指摘的决策；可以继续保持对敌方主力位置的关注")
    lines.append("**做得不够好的地方**")
    for b in bad[:3]:
        lines.append("- " + b)

    # 4) 其他可选/更好的行动
    lines.append("**其他可选或更好的行动**")
    opts = []
    if died_here:
        opts.append("在血量进入危险区间前更早后撤到岛屿/烟幕/队友身后，保留维修或消耗品，避免在无掩体位置被收掉；如果必须前压，也应先确认敌方主火力方位与队友支援距离")
    elif drop > maxhp * 0.25:
        opts.append("提前利用地形挡住一侧火力或摆出更安全的接战角度，减少同时暴露给多个敌人的时间；血线下降后优先脱离视线再寻找下一次输出窗口")
    if my_kills:
        opts.append("击杀后不要盲目追击残血目标，应结合整局总结回顾敌方剩余主力的位置，优先回到能保护自己且能持续输出的侧翼阵位")
    elif nd_start is not None and nd_start < 150:
        opts.append("此时与最近敌舰距离较近，可以考虑先利用地形或拉远距离观察对方队友位置，再决定是否继续接战")
    else:
        opts.append("如果此时距离主战场较远，可以提前向有掩体的侧翼转移，避免在开阔水域被点亮后成为集火目标；同时优先与队友形成交叉火力")
    opts.append("结合整局总结中的个人弱点（如生存/走位/目标选择），下一次可以提前设定本时段的具体目标，例如先保血线再输出或优先配合队友击杀关键目标")
    for o in opts[:3]:
        lines.append("- " + o)
    hist = []
    for tq, tag in ((start, "时段开始"), ((start + end) / 2.0, "时段中点"), (end, "时段结束")):
        if self_p.get("death_time") is not None and tq >= self_p.get("death_time"):
            continue
        res, scope = _tactical_flex(battle, tq, horizon=60, p=self_p)
        if res and res.get("ok"):
            hist.append(_tactical_line(res, label="%s %s（%s）" % (tag, fmt_time(tq), scope)))
    if hist:
        lines.append("**历史相似局面参考（wows-stats-box 参考库，未来 60 秒）**")
        for h in hist:
            lines.append("- " + h)
    lines.append("\n> 当前为本地规则生成的时段复盘；配置 AI 接口后可得到结合整局总结的完整决策分析。")
    return "\n".join(lines)


def aggregate_battles(battles):
    total = len(battles)
    wins = sum(1 for b in battles if (b.get("result") or {}).get("recorder_won"))
    known = [b for b in battles if (b.get("result") or {}).get("recorder_won") is not None]
    selfs = []
    for b in battles:
        p = next((x for x in b.get("players", []) if x.get("is_self")), None)
        if p:
            selfs.append((b, p))
    total_damage = sum(p.get("damage") or 0 for _, p in selfs)
    total_kills = sum(p.get("kills") or 0 for _, p in selfs)
    lived = sum(1 for _, p in selfs if p.get("survived"))
    by_ship = {}
    by_map = {}
    for b, p in selfs:
        ship = p.get("ship") or "未知"
        won = (b.get("result") or {}).get("recorder_won")
        d = by_ship.setdefault(ship, {"ship": ship, "type": p.get("ship_code"), "battles": 0, "wins": 0, "damage": 0, "kills": 0, "alive": 0})
        d["battles"] += 1
        d["wins"] += 1 if won else 0
        d["damage"] += p.get("damage") or 0
        d["kills"] += p.get("kills") or 0
        d["alive"] += 1 if p.get("survived") else 0
        mp = (b.get("meta") or {}).get("map") or "未知"
        m = by_map.setdefault(mp, {"map": mp, "battles": 0, "wins": 0, "damage": 0})
        m["battles"] += 1
        m["wins"] += 1 if won else 0
        m["damage"] += p.get("damage") or 0
    return {
        "battles": total,
        "wins": wins,
        "losses": len(known) - wins,
        "win_rate": round(100.0 * wins / len(known), 1) if known else None,
        "avg_damage": round(total_damage / len(selfs)) if selfs else 0,
        "avg_kills": round(total_kills / len(selfs), 2) if selfs else 0,
        "survival_rate": round(100.0 * lived / len(selfs), 1) if selfs else None,
        "by_ship": sorted([dict(v, avg_damage=round(v["damage"] / v["battles"]), win_rate=round(100.0 * v["wins"] / v["battles"], 1)) for v in by_ship.values()], key=lambda x: -x["battles"]),
        "by_map": sorted([dict(v, avg_damage=round(v["damage"] / v["battles"]), win_rate=round(100.0 * v["wins"] / v["battles"], 1)) for v in by_map.values()], key=lambda x: -x["battles"]),
    }


def build_profile_prompt(battles):
    agg = aggregate_battles(battles)
    lines = ["【个人多局统计】"]
    lines.append("总场次 %s，胜 %s，负 %s，胜率 %s%%；场均伤害 %s；场均击杀 %s；存活率 %s%%。" % (
        agg["battles"], agg["wins"], agg["losses"], agg["win_rate"], agg["avg_damage"], agg["avg_kills"], agg["survival_rate"]))
    lines.append("\n【按舰船】")
    for s in agg["by_ship"][:15]:
        lines.append("%s(%s): %s 场，胜率 %s%%，场均伤害 %s，场均击杀 %s，存活率 %s%%" % (
            s["ship"], s.get("type"), s["battles"], s["win_rate"], s["avg_damage"],
            round(s["kills"] / s["battles"], 2), round(100.0 * s["alive"] / s["battles"], 1)))
    lines.append("\n【按地图】")
    for m in agg["by_map"][:15]:
        lines.append("%s: %s 场，胜率 %s%%，场均伤害 %s" % (m["map"], m["battles"], m["win_rate"], m["avg_damage"]))
    lines.append("\n【各局摘要】")
    for b in battles[:30]:
        p = next((x for x in b.get("players", []) if x.get("is_self")), None)
        if not p:
            continue
        r = b.get("result") or {}
        lines.append("- %s | %s | %s(%s) | %s | 伤害 %s 击杀 %s | 存活 %s | 阵亡 %s" % (
            b.get("file"), (b.get("meta") or {}).get("map"), p.get("ship"), p.get("ship_code"),
            "胜" if r.get("recorder_won") else "负", p.get("damage"), p.get("kills"),
            "是" if p.get("survived") else "否",
            fmt_time(p.get("death_time")) if p.get("death_time") is not None else "-"))
    lines.append("\n【部分已生成单局总结节选】")
    count = 0
    for b in battles:
        content = ((b.get("summary") or {}).get("full") or {}).get("content")
        if content:
            lines.append("--- %s ---\n%s" % (b.get("file"), content[:1200]))
            count += 1
            if count >= 8:
                break
    return [
        {"role": "system", "content": "你是《战舰世界》个人教练。请基于给出的多局统计与单局摘要，用中文总结这位玩家的个人风格、优点、弱项和可执行的提升计划。不要编造数据中没有的信息。用 Markdown 输出，分节：个人风格、优势、待改进、舰船/地图特点、下一阶段训练目标。600-1000 字。"},
        {"role": "user", "content": "\n".join(lines)},
    ]


def local_profile_summary(battles):
    agg = aggregate_battles(battles)
    lines = ["### 多局统计总览", "- 已收录 **%s** 局：胜 %s，负 %s，胜率 **%s%%**；场均伤害 **%s**；场均击杀 **%s**；存活率 **%s%%**。" % (
        agg["battles"], agg["wins"], agg["losses"], agg["win_rate"], agg["avg_damage"], agg["avg_kills"], agg["survival_rate"])]
    lines.append("\n### 舰船特点")
    for s in agg["by_ship"][:10]:
        lines.append("- %s（%s）：%s 场，胜率 %s%%，场均伤害 %s，场均击杀 %s，存活率 %s%%。" % (
            s["ship"], s.get("type"), s["battles"], s["win_rate"], s["avg_damage"],
            round(s["kills"] / max(1, s["battles"]), 2), round(100.0 * s["alive"] / max(1, s["battles"]), 1)))
    lines.append("\n### 地图表现")
    for m in agg["by_map"][:10]:
        lines.append("- %s：%s 场，胜率 %s%%，场均伤害 %s。" % (m["map"], m["battles"], m["win_rate"], m["avg_damage"]))
    lines.append("\n### 风格与提升建议（本地规则）")
    if agg["survival_rate"] is not None:
        if agg["survival_rate"] >= 65:
            lines.append("- 存活率较高（%s%%），生存意识是优势；可继续把存活转化为更高伤害与占点贡献。" % agg["survival_rate"])
        else:
            lines.append("- 存活率 %s%%，有较多局在战斗中阵亡；建议优先复盘阵亡时间点与站位，减少无收益先掉点。" % agg["survival_rate"])
    lines.append("- 当前为本地规则生成；配置 AI 接口后可基于每局复盘生成更完整的个人风格分析。")
    return "\n".join(lines)


def generate_full_summary(battle):
    cfg = load_settings()
    if ai_available(cfg):
        try:
            content = call_llm(build_full_summary_prompt(battle), cfg, max_tokens=2000)
            return {"content": content, "source": "ai", "model": cfg.get("model"), "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        except Exception as e:
            content = local_full_summary(battle) + "\n\n> AI 调用失败，已回退本地规则摘要：%s" % e
            return {"content": content, "source": "local", "model": None, "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    return {"content": local_full_summary(battle), "source": "local", "model": None, "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}


def generate_segment_note(battle, start, end, full_summary_text, existing=None):
    cfg = load_settings()
    if ai_available(cfg):
        try:
            content = call_llm(build_segment_prompt(battle, start, end, full_summary_text), cfg, max_tokens=1200)
            source, model = "ai", cfg.get("model")
        except Exception as e:
            content = local_segment_summary(battle, start, end, full_summary_text) + "\n\n> AI 调用失败，已回退本地规则解读：%s" % e
            source, model = "local", None
    else:
        content = local_segment_summary(battle, start, end, full_summary_text)
        source, model = "local", None
    if existing:
        note = dict(existing)
        note.update({"start": float(start), "end": float(end), "content": content, "source": source,
                     "model": model, "created_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    else:
        note = {
            "id": os.urandom(6).hex(),
            "start": float(start), "end": float(end),
            "title": "时段 %s - %s" % (fmt_time(start), fmt_time(end)),
            "content": content, "source": source, "model": model,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
    return note


def generate_profile(battles):
    cfg = load_settings()
    agg = aggregate_battles(battles)
    if ai_available(cfg):
        try:
            content = call_llm(build_profile_prompt(battles), cfg, max_tokens=1800)
            source, model = "ai", cfg.get("model")
        except Exception as e:
            content = local_profile_summary(battles) + "\n\n> AI 调用失败，已回退本地规则总结：%s" % e
            source, model = "local", None
    else:
        content = local_profile_summary(battles)
        source, model = "local", None
    return {
        "content": content, "source": source, "model": model,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "battle_ids": [b.get("id") for b in battles],
        "stats": agg,
    }


def chat_reply(battle, start, end, message, history, profile=None, battles=None):
    cfg = load_settings()
    context_lines = []
    if battle:
        meta = battle.get("meta") or {}
        res = battle.get("result") or {}
        context_lines.append("当前引用对局: %s | 地图 %s | 模式 %s | 结果 %s | 胜方 %s | 录像玩家 %s" % (
            battle.get("file"), meta.get("map"), meta.get("scenario"),
            "胜" if res.get("recorder_won") else "负", res.get("winner_team"), meta.get("recorder")))
        full = ((battle.get("summary") or {}).get("full") or {}).get("content")
        if full:
            context_lines.append("整局总结:\n" + full[:3500])
        self_p = next((p for p in battle.get("players", []) if p.get("is_self")), None)
        if self_p:
            context_lines.append("主视角数据: %s(%s) 伤害 %s 击杀 %s 存活 %s 阵亡 %s" % (
                self_p.get("name"), self_p.get("ship"), self_p.get("damage"), self_p.get("kills"),
                self_p.get("survived"), fmt_time(self_p.get("death_time") or 0) if self_p.get("death_time") is not None else "-"))
        if start is not None and end is not None:
            context_lines.append("当前引用时段: %s - %s" % (fmt_time(start), fmt_time(end)))
            events = [k for k in battle.get("kills", []) if start <= k.get("t", -1) <= end]
            if events:
                context_lines.append("该时段击杀: " + "；".join("%s %s 击沉 %s (%s)" % (fmt_time(k.get("t")), k.get("killer_name"), k.get("victim_name"), k.get("cause")) for k in events))
            bounds = _battle_bounds(battle)
            if self_p:
                ps = _player_at_track(self_p, start); pe = _player_at_track(self_p, end)
                context_lines.append("主视角该时段: HP %.0f->%.0f，位置 %s->%s" % (
                    _player_hp_at(self_p, start), _player_hp_at(self_p, end),
                    _grid_of(ps[1], ps[2], bounds) if ps else "?", _grid_of(pe[1], pe[2], bounds) if pe else "?"))
                res, scope = _tactical_flex(battle, start, horizon=60, p=self_p)
                if res and res.get("ok"):
                    context_lines.append(_tactical_line(res, label="历史相似局面参考（%s）" % scope))
            for n in battle.get("notes", []):
                if abs(n.get("start", 0) - start) < 1 and abs(n.get("end", 0) - end) < 1:
                    context_lines.append("该时段已保存解读:\n" + (n.get("content") or "")[:1500])
                    break
        else:
            for n in (battle.get("notes") or [])[-4:]:
                context_lines.append("已保存时段解读 %s: %s" % (n.get("title"), (n.get("content") or "")[:500]))
        if battles:
            context_lines.append("全库统计: " + json.dumps(aggregate_battles(battles), ensure_ascii=False)[:800])
    elif profile:
        context_lines.append("当前没有指定单局，参考个人整体总结:\n" + (profile.get("content") or "")[:3500])
        if battles:
            context_lines.append("全库统计: " + json.dumps(aggregate_battles(battles), ensure_ascii=False)[:1000])
    else:
        if battles:
            context_lines.append("用户尚未选择引用对象。当前全库统计: " + json.dumps(aggregate_battles(battles), ensure_ascii=False)[:800])
    system = "你是《战舰世界》个人复盘助手。请基于提供的对局总结、时段数据和个人统计，用中文回答用户问题；不知道或数据中没有的内容不要编造。回答简洁、具体、可执行。"
    messages = [{"role": "system", "content": system}]
    if context_lines:
        messages.append({"role": "system", "content": "【可用上下文】\n" + "\n".join(context_lines)})
    for h in (history or [])[-8:]:
        role = h.get("role")
        if role in ("user", "assistant") and h.get("content"):
            messages.append({"role": role, "content": h.get("content")})
    messages.append({"role": "user", "content": message})
    if ai_available(cfg):
        try:
            return call_llm(messages, cfg, max_tokens=1200), "ai", cfg.get("model")
        except Exception as e:
            reply = "AI 调用失败，已回退本地回答：%s\n\n" % e
    else:
        reply = ""
    # local fallback
    s = reply + "（未配置 AI 接口，以下是本地数据摘要）\n"
    if battle:
        s += "- 当前对局：%s，地图 %s，%s\n" % (battle.get("file"), (battle.get("meta") or {}).get("map"),
                                          "胜利" if (battle.get("result") or {}).get("recorder_won") else "失败")
        self_p = next((p for p in battle.get("players", []) if p.get("is_self")), None)
        if self_p:
            s += "- 你使用 %s：伤害 %s，击杀 %s，%s\n" % (self_p.get("ship"), self_p.get("damage"), self_p.get("kills"),
                                                   "存活" if self_p.get("survived") else "阵亡于 " + fmt_time(self_p.get("death_time") or 0))
        if start is not None and end is not None:
            s += "- 引用时段 %s-%s：\n" % (fmt_time(start), fmt_time(end))
            s += local_segment_summary(battle, start, end, ((battle.get("summary") or {}).get("full") or {}).get("content"))
        elif ((battle.get("summary") or {}).get("full") or {}).get("content"):
            s += "\n" + battle["summary"]["full"]["content"][:1500]
    elif profile:
        s += profile.get("content", "")[:1500]
    else:
        s += "请先在左侧选择一局回放或一个时段，再向我提问。配置 AI 接口后可获得完整的对话能力。"
    return s, "local", None
