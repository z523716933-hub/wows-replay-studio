#!/usr/bin/env python3
"""Local web server for the WoWS personal replay analyst studio."""
import argparse
import json
import mimetypes
import os
import re
import shutil
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
BATTLES_DIR = os.path.join(DATA_DIR, "battles")
MAPS_DIR = os.path.join(DATA_DIR, "maps")
MAPS_INDEX = os.path.join(MAPS_DIR, "maps.json")
MAP_META_PATH = os.path.join(MAPS_DIR, "map_meta.json")
BUILTIN_MAPS_DIR = os.path.join(MAPS_DIR, "wowsp")
WEB_DIR = os.path.join(BASE_DIR, "web")
INDEX_PATH = os.path.join(DATA_DIR, "index.json")
PROFILE_PATH = os.path.join(DATA_DIR, "profile.json")
sys.path.insert(0, BASE_DIR)

import replay_parser as rp          # noqa: E402
import ai_service as ai             # noqa: E402
import mo_localization as mo        # noqa: E402

LOCK = threading.RLock()


# ------------------------------------------------------------------ storage
def ensure_dirs():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(BATTLES_DIR, exist_ok=True)
    os.makedirs(MAPS_DIR, exist_ok=True)


# ------------------------------------------------------------------ map images
def normalize_map_key(key):
    s = str(key or "").strip().replace("\\", "/").strip("/")
    if "/" in s:
        s = s.split("/")[-1]
    return s


def map_safe_name(key):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", normalize_map_key(key)) or "map"


def load_maps_index():
    try:
        d = json.load(open(MAPS_INDEX, encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("maps"), dict):
            return d
    except Exception:
        pass
    return {"maps": {}}


def save_maps_index(idx):
    ensure_dirs()
    json.dump(idx, open(MAPS_INDEX, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


_MAP_META_CACHE = {"mtime": None, "meta": {}}


def load_map_meta():
    """Per-map world bounds + fallback names (from WoWSP minimaps.json + global.mo)."""
    try:
        st = os.stat(MAP_META_PATH)
        mt = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    if _MAP_META_CACHE["mtime"] != mt:
        try:
            d = json.load(open(MAP_META_PATH, encoding="utf-8"))
            _MAP_META_CACHE["meta"] = d if isinstance(d, dict) else {}
            _MAP_META_CACHE["mtime"] = mt
        except Exception:
            return {}
    return _MAP_META_CACHE["meta"]


def map_meta_for(key):
    key = normalize_map_key(key)
    d = load_map_meta()
    if key in d:
        return dict(d[key], key=key)
    low = key.lower()
    for k, v in d.items():
        if k.lower() == low:
            return dict(v, key=k)
    return {}


def map_bounds_for(key):
    m = map_meta_for(key)
    try:
        return {
            "minX": float(m["minX"]), "maxX": float(m["maxX"]),
            "minZ": float(m["minZ"]), "maxZ": float(m["maxZ"]),
        }
    except Exception:
        return None


def map_display_name(key, fallback=None):
    """Localized in-game map name: global.mo IDS_SPACES/<KEY> (same source as WoWSP)."""
    key = normalize_map_key(key)
    if not key:
        return fallback or "未知"
    try:
        v = mo.lookup_ids("IDS_SPACES/" + key.upper())
        if v:
            return v.splitlines()[0]
    except Exception:
        pass
    m = map_meta_for(key)
    if m.get("name"):
        return m["name"]
    if m.get("name_en"):
        return m["name_en"]
    return fallback or re.sub(r"^\d+_", "", key)


def builtin_map_rel(key):
    """Relative path of the bundled WoWSP minimap for this map key, if present."""
    name = map_safe_name(key) + ".png"
    if os.path.isfile(os.path.join(BUILTIN_MAPS_DIR, name)):
        return "wowsp/" + name
    low = name.lower()
    try:
        for f in os.listdir(BUILTIN_MAPS_DIR):
            if f.lower() == low:
                return "wowsp/" + f
    except OSError:
        pass
    return None


def map_entry(key):
    key = normalize_map_key(key)
    idx = load_maps_index()
    ent = idx.get("maps", {}).get(key)
    if not ent or not os.path.isfile(os.path.join(MAPS_DIR, ent.get("file") or "")):
        rel = builtin_map_rel(key)
        if rel:
            ent = {
                "key": key, "file": rel, "source": "wowsp",
                "source_url": "builtin://models/maps/minimaps/" + os.path.basename(rel),
                "fetched_ts": int(os.path.getmtime(os.path.join(MAPS_DIR, rel))),
                "size": os.path.getsize(os.path.join(MAPS_DIR, rel)),
            }
    if ent:
        fp = os.path.join(MAPS_DIR, ent.get("file") or "")
        if os.path.isfile(fp):
            ent = dict(ent)
            ent["cached"] = True
            ent["image_url"] = "/api/maps/%s/image?v=%s" % (urllib.parse.quote(key), int(ent.get("fetched_ts") or 0))
            ent["display_name"] = map_display_name(key)
            bd = map_bounds_for(key)
            if bd:
                ent["bounds"] = bd
            return ent
    out = {"key": key, "cached": False, "display_name": map_display_name(key)}
    bd = map_bounds_for(key)
    if bd:
        out["bounds"] = bd
    return out


def fetch_map_image(map_key, url=None, force=False):
    key = normalize_map_key(map_key)
    if not key:
        raise ValueError("地图标识为空")
    # Bundled WoWSP minimap (accurate terrain + world bounds) always wins unless a custom URL is given.
    if not url and builtin_map_rel(key):
        return map_entry(key)
    ent = map_entry(key)
    if ent.get("cached") and not force:
        return ent
    cfg = ai.load_settings()
    template = (url or cfg.get("map_source") or ai.DEFAULT_MAP_SOURCE).strip()
    if "{map_key}" in template:
        target_url = template.replace("{map_key}", urllib.parse.quote(key))
    else:
        target_url = template
    req = urllib.request.Request(target_url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) WoWS-Replay-Studio/1.0",
        "Accept": "image/png,image/jpeg,image/webp,image/*,*/*",
    })
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = resp.read()
            ctype = (resp.headers.get("Content-Type") or "").lower()
    except Exception as e:
        raise RuntimeError("地图图片下载失败: " + str(e))
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        ext = ".png"
    elif data[:2] == b"\xff\xd8":
        ext = ".jpg"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        ext = ".webp"
    else:
        raise RuntimeError("下载内容不是图片（%s，%d 字节）" % (ctype or "unknown", len(data)))
    ensure_dirs()
    fname = map_safe_name(key) + ext
    fp = os.path.join(MAPS_DIR, fname)
    with open(fp, "wb") as f:
        f.write(data)
    idx = load_maps_index()
    idx["maps"][key] = {
        "key": key,
        "file": fname,
        "source_url": target_url,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "fetched_ts": int(time.time()),
        "size": len(data),
    }
    save_maps_index(idx)
    return map_entry(key)


def serve_map_image(handler, key):
    ent = map_entry(key)
    if not ent.get("cached"):
        handler._send_json(404, {"error": "地图底图未收录"})
        return
    fp = os.path.join(MAPS_DIR, ent.get("file") or "")
    try:
        data = open(fp, "rb").read()
    except OSError:
        handler._send_json(404, {"error": "地图底图文件丢失"})
        return
    ext = os.path.splitext(fp)[1].lower()
    ctype = "image/png" if ext == ".png" else ("image/jpeg" if ext in (".jpg", ".jpeg") else "image/webp")
    handler.send_response(200)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "public, max-age=3600")
    handler.end_headers()
    handler.wfile.write(data)


def load_index():
    try:
        d = json.load(open(INDEX_PATH, encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("battles"), dict):
            return d
    except Exception:
        pass
    return {"battles": {}}


def save_index(idx):
    ensure_dirs()
    json.dump(idx, open(INDEX_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def battle_path(bid):
    return os.path.join(BATTLES_DIR, bid + ".json")


def load_battle(bid):
    p = battle_path(bid)
    if not os.path.exists(p):
        return None
    b = json.load(open(p, encoding="utf-8"))
    return enrich_battle_map(b)


def enrich_battle_map(b):
    """Attach authoritative map key/name/bounds to a battle's meta (in memory)."""
    meta = b.setdefault("meta", {})
    key = normalize_map_key(meta.get("map_raw") or meta.get("map_key") or meta.get("map") or "")
    if key:
        meta["map_raw"] = key
        meta["map_key"] = key
        meta["map"] = map_display_name(key, meta.get("map"))
        bd = map_bounds_for(key)
        if bd:
            meta["map_bounds"] = bd
        else:
            meta.pop("map_bounds", None)
    return b


def save_battle(b):
    ensure_dirs()
    enrich_battle_map(b)
    json.dump(b, open(battle_path(b["id"]), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    update_index(b)


def brief_index_item(b):
    meta = b.get("meta") or {}
    res = b.get("result") or {}
    self_p = next((p for p in b.get("players", []) if p.get("is_self")), None)
    st = {}
    try:
        st = os.stat(b.get("path") or "")
    except OSError:
        pass
    map_key = normalize_map_key(meta.get("map_raw") or meta.get("map_key") or "")
    return {
        "id": b["id"],
        "file": b.get("file"),
        "path": b.get("path"),
        "size": b.get("size") or (st.st_size if st else 0),
        "mtime_ns": st.st_mtime_ns if st else 0,
        "version": b.get("version"),
        "map": map_display_name(map_key, meta.get("map")) if map_key else meta.get("map"),
        "map_raw": meta.get("map_raw"),
        "map_key": map_key,
        "game_type": meta.get("game_type"),
        "scenario": meta.get("scenario"),
        "date_time": meta.get("date_time"),
        "recorder": meta.get("recorder"),
        "duration": b.get("duration"),
        "winner_team": res.get("winner_team"),
        "recorder_team": res.get("recorder_team"),
        "recorder_won": res.get("recorder_won"),
        "self_ship": self_p.get("ship") if self_p else None,
        "self_ship_code": self_p.get("ship_code") if self_p else None,
        "self_damage": self_p.get("damage") if self_p else 0,
        "self_kills": self_p.get("kills") if self_p else 0,
        "self_xp": self_p.get("xp") if self_p else 0,
        "self_survived": self_p.get("survived") if self_p else None,
        "summary_full": bool(((b.get("summary") or {}).get("full") or {}).get("content")),
        "summary_source": ((b.get("summary") or {}).get("full") or {}).get("source"),
        "notes_count": len(b.get("notes") or []),
        "parsed_at": b.get("parsed_at"),
    }


def update_index(b):
    idx = load_index()
    idx["battles"][b["id"]] = brief_index_item(b)
    save_index(idx)


def scan_replays():
    cfg = ai.load_settings()
    roots = cfg.get("replay_dirs") or [os.path.dirname(BASE_DIR)]
    idx = load_index()
    by_path = {}
    for bid, item in idx.get("battles", {}).items():
        p = os.path.normcase(os.path.abspath(item.get("path") or ""))
        if p:
            by_path[p] = item
    items = []
    seen = set()
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dp, dn, fn in os.walk(root):
            low = dp.replace("/", "\\").lower()
            if any(seg in low for seg in ("\\studio", "\\out", "\\bin", "\\$recycle")):
                dn[:] = []
                continue
            for f in fn:
                if not f.lower().endswith(".wowsreplay"):
                    continue
                fp = os.path.abspath(os.path.join(dp, f))
                key = os.path.normcase(fp)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    st = os.stat(fp)
                except OSError:
                    continue
                parsed = by_path.get(key)
                if parsed and (parsed.get("size") != st.st_size or parsed.get("mtime_ns") != st.st_mtime_ns):
                    # file changed at same path -> no longer valid parsed cache
                    parsed = None
                item = {
                    "path": fp, "file": f,
                    "relpath": os.path.relpath(fp, root),
                    "size": st.st_size, "mtime_ns": st.st_mtime_ns,
                    "mtime": int(st.st_mtime),
                    "parsed": bool(parsed),
                    "battle_id": parsed.get("id") if parsed else None,
                }
                if parsed:
                    for k in ("version", "map", "map_raw", "map_key", "game_type", "scenario", "date_time", "recorder", "duration",
                              "winner_team", "recorder_won", "self_ship", "self_ship_code", "self_damage",
                              "self_kills", "self_xp", "self_survived", "summary_full", "summary_source",
                              "notes_count", "parsed_at"):
                        item[k] = parsed.get(k)
                    mk = normalize_map_key(item.get("map_raw") or item.get("map_key") or "")
                    if mk:
                        item["map"] = map_display_name(mk, item.get("map"))
                items.append(item)
    items.sort(key=lambda x: (-(x.get("mtime") or 0), x.get("file") or ""))
    return items


def aggregate_from_index(items=None):
    idx = load_index()
    if items is None:
        items = [v for v in idx.get("battles", {}).values()]
    total = len(items)
    wins = sum(1 for b in items if b.get("recorder_won"))
    known = [b for b in items if b.get("recorder_won") is not None]
    total_damage = sum(b.get("self_damage") or 0 for b in items)
    total_kills = sum(b.get("self_kills") or 0 for b in items)
    lived = sum(1 for b in items if b.get("self_survived"))
    by_ship = {}
    by_map = {}
    for b in items:
        ship = b.get("self_ship") or "未知"
        won = b.get("recorder_won")
        d = by_ship.setdefault(ship, {"ship": ship, "type": b.get("self_ship_code"), "battles": 0, "wins": 0, "damage": 0, "kills": 0, "alive": 0})
        d["battles"] += 1
        d["wins"] += 1 if won else 0
        d["damage"] += b.get("self_damage") or 0
        d["kills"] += b.get("self_kills") or 0
        d["alive"] += 1 if b.get("self_survived") else 0
        mk = normalize_map_key(b.get("map_raw") or b.get("map_key") or "")
        mp = map_display_name(mk, b.get("map") or "未知") if mk else (b.get("map") or "未知")
        m = by_map.setdefault(mp, {"map": mp, "battles": 0, "wins": 0, "damage": 0})
        m["battles"] += 1
        m["wins"] += 1 if won else 0
        m["damage"] += b.get("self_damage") or 0
    return {
        "battles": total,
        "wins": wins,
        "losses": len(known) - wins,
        "win_rate": round(100.0 * wins / len(known), 1) if known else None,
        "avg_damage": round(total_damage / total) if total else 0,
        "avg_kills": round(total_kills / total, 2) if total else 0,
        "survival_rate": round(100.0 * lived / total, 1) if total else None,
        "by_ship": sorted([dict(v, avg_damage=round(v["damage"] / v["battles"]), win_rate=round(100.0 * v["wins"] / v["battles"], 1)) for v in by_ship.values()], key=lambda x: -x["battles"]),
        "by_map": sorted([dict(v, avg_damage=round(v["damage"] / v["battles"]), win_rate=round(100.0 * v["wins"] / v["battles"], 1)) for v in by_map.values()], key=lambda x: -x["battles"]),
    }


# ------------------------------------------------------------------ handlers
def handle_api(method, path, body):
    parts = [urllib.parse.unquote(p) for p in path.strip("/").split("/")]
    # /api/...
    if method == "GET" and path == "/api/settings":
        cfg = ai.load_settings()
        return 200, {"settings": cfg, "ai_available": ai.ai_available(cfg), "base_dir": BASE_DIR}
    if method == "POST" and path == "/api/settings":
        cfg = ai.save_settings(body or {})
        return 200, {"settings": cfg, "ai_available": ai.ai_available(cfg)}
    if method == "POST" and path == "/api/settings/test":
        body = body or {}
        cfg = ai.load_settings()
        p = body.get("provider")
        if isinstance(p, dict):
            cfg = dict(cfg)
            cfg["api_type"] = p.get("api_type") or "openai"
            cfg["api_base"] = p.get("api_base") or ""
            cfg["api_key"] = p.get("api_key") or ""
            cfg["model"] = p.get("model") or ""
        try:
            if not ai.ai_available(cfg):
                return 200, {"ok": False, "error": "当前配置缺少 API Key（本地接口可留空）"}
            reply = ai.call_llm([{"role": "user", "content": "请只回复：OK"}], cfg, max_tokens=16, temperature=0)
            return 200, {"ok": True, "reply": (reply or "")[:200]}
        except Exception as e:
            return 200, {"ok": False, "error": str(e)}
    if method == "GET" and path == "/api/maps":
        idx = load_maps_index()
        keys = set(idx.get("maps", {}).keys())
        for item in load_index().get("battles", {}).values():
            if item.get("map_raw"):
                keys.add(normalize_map_key(item.get("map_raw")))
        return 200, {"maps": [map_entry(k) for k in sorted(keys)]}
    if method == "GET" and len(parts) == 3 and parts[1] == "maps":
        return 200, {"map": map_entry(parts[2])}
    if method == "POST" and path == "/api/maps/fetch":
        body = body or {}
        mk = body.get("map_key") or body.get("map")
        try:
            ent = fetch_map_image(mk, url=body.get("url"), force=bool(body.get("force")))
            return 200, {"map": ent}
        except Exception as e:
            return 400, {"error": str(e)}
    if method == "POST" and path == "/api/maps/fetch_all":
        body = body or {}
        keys = body.get("map_keys")
        if not keys:
            keys = []
            seen = set()
            for item in load_index().get("battles", {}).values():
                mk = normalize_map_key(item.get("map_raw"))
                if mk and mk not in seen:
                    seen.add(mk)
                    keys.append(mk)
        results = []
        for mk in keys:
            try:
                ent = fetch_map_image(mk, force=bool(body.get("force")))
                results.append({"key": mk, "cached": True, "size": ent.get("size")})
            except Exception as e:
                results.append({"key": mk, "cached": False, "error": str(e)})
        return 200, {"results": results}
    if method == "GET" and path == "/api/library":
        items = scan_replays()
        idx = load_index()
        return 200, {"items": items, "parsed_count": len(idx.get("battles", {})), "stats": aggregate_from_index()}
    if method == "POST" and path == "/api/parse":
        fp = (body or {}).get("path")
        force = bool((body or {}).get("force"))
        if not fp or not os.path.isfile(fp):
            return 400, {"error": "回放文件不存在"}
        with LOCK:
            idx = load_index()
            try:
                st = os.stat(fp)
            except OSError:
                return 400, {"error": "无法读取文件"}
            cached = None
            for item in idx.get("battles", {}).values():
                if os.path.normcase(os.path.abspath(item.get("path") or "")) == os.path.normcase(os.path.abspath(fp)):
                    if item.get("size") == st.st_size and item.get("mtime_ns") == st.st_mtime_ns:
                        cached = item
                    break
            if cached and not force:
                return 200, {"item": cached, "cached": True}
            try:
                b = rp.parse_replay(fp)
                save_battle(b)
                idx = load_index()
                return 200, {"item": idx["battles"][b["id"]], "cached": False}
            except Exception as e:
                traceback.print_exc()
                return 500, {"error": "解析失败: " + str(e)}
    if method == "GET" and len(parts) >= 3 and parts[1] == "battles" and len(parts) == 3:
        b = load_battle(parts[2])
        if not b:
            return 404, {"error": "未找到对局"}
        return 200, {"battle": b}
    if method == "POST" and len(parts) == 4 and parts[1] == "battles" and parts[3] == "summary":
        bid = parts[2]
        b = load_battle(bid)
        if not b:
            return 404, {"error": "未找到对局"}
        force = bool((body or {}).get("force"))
        full = ((b.get("summary") or {}).get("full"))
        if full and not force:
            return 200, {"summary": full, "cached": True, "battle_id": bid}
        with LOCK:
            b = load_battle(bid)
            full = ai.generate_full_summary(b)
            b.setdefault("summary", {})["full"] = full
            # 旧的分段解读基于旧总结，保留；但记录生成时间即可
            save_battle(b)
        return 200, {"summary": full, "cached": False, "battle_id": bid}
    if method == "POST" and len(parts) == 4 and parts[1] == "battles" and parts[3] == "notes":
        bid = parts[2]
        b = load_battle(bid)
        if not b:
            return 404, {"error": "未找到对局"}
        body = body or {}
        try:
            start = float(body.get("start"))
            end = float(body.get("end"))
        except Exception:
            return 400, {"error": "时间参数无效"}
        if start < 0 or end <= start:
            return 400, {"error": "时间范围无效"}
        note_id = body.get("note_id")
        with LOCK:
            b = load_battle(bid)
            full = ((b.get("summary") or {}).get("full") or {}).get("content")
            created_full = None
            if not full:
                full_obj = ai.generate_full_summary(b)
                b.setdefault("summary", {})["full"] = full_obj
                full = full_obj.get("content")
                created_full = full_obj
            existing = None
            if note_id:
                for n in b.get("notes", []):
                    if n.get("id") == note_id:
                        existing = n
                        break
            note = ai.generate_segment_note(b, start, end, full, existing=existing)
            if existing is None:
                b.setdefault("notes", []).append(note)
            b["notes"] = sorted(b.get("notes", []), key=lambda n: (n.get("start", 0), n.get("created_at", "")))
            save_battle(b)
        return 200, {"note": note, "notes": b["notes"], "created_full_summary": created_full, "battle_id": bid}
    if method == "DELETE" and len(parts) == 5 and parts[1] == "battles" and parts[3] == "notes":
        bid, nid = parts[2], parts[4]
        with LOCK:
            b = load_battle(bid)
            if not b:
                return 404, {"error": "未找到对局"}
            b["notes"] = [n for n in b.get("notes", []) if n.get("id") != nid]
            save_battle(b)
        return 200, {"notes": b["notes"]}
    if method == "GET" and path == "/api/profile":
        prof = None
        try:
            prof = json.load(open(PROFILE_PATH, encoding="utf-8"))
        except Exception:
            pass
        idx = load_index()
        items = list(idx.get("battles", {}).values())
        stats = aggregate_from_index(items)
        return 200, {"profile": prof, "stats": stats}
    if method == "POST" and path == "/api/profile/generate":
        body = body or {}
        ids = body.get("battle_ids") or []
        idx = load_index()
        if not ids:
            ids = list(idx.get("battles", {}).keys())
        battles = []
        for bid in ids:
            b = load_battle(bid)
            if b:
                battles.append(b)
        if not battles:
            return 400, {"error": "没有可用的已解析对局，请先收录并解析回放"}
        with LOCK:
            # 如果选中的对局还没有单局总结，先生成（复用同一套逻辑）
            for b in battles:
                if not ((b.get("summary") or {}).get("full") or {}).get("content"):
                    full = ai.generate_full_summary(b)
                    b.setdefault("summary", {})["full"] = full
                    save_battle(b)
            prof = ai.generate_profile(battles)
            prof["battle_ids"] = [b.get("id") for b in battles]
            json.dump(prof, open(PROFILE_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return 200, {"profile": prof}
    if method == "POST" and path == "/api/chat":
        body = body or {}
        msg = (body.get("message") or "").strip()
        if not msg:
            return 400, {"error": "消息不能为空"}
        ctx = body.get("context") or {}
        bid = ctx.get("battle_id")
        start = ctx.get("start")
        end = ctx.get("end")
        battle = load_battle(bid) if bid else None
        prof = None
        try:
            prof = json.load(open(PROFILE_PATH, encoding="utf-8"))
        except Exception:
            pass
        try:
            reply, source, model = ai.chat_reply(battle, start, end, msg, body.get("history") or [], profile=prof)
        except Exception as e:
            traceback.print_exc()
            return 500, {"error": "对话失败: " + str(e)}
        return 200, {"reply": reply, "source": source, "model": model}
    return 404, {"error": "未知 API: " + path}


class Handler(BaseHTTPRequestHandler):
    server_version = "ReplayStudio/1.0"

    def log_message(self, fmt, *args):
        # keep console quieter
        pass

    def _send_json(self, status, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, fp):
        if not os.path.isfile(fp):
            self.send_response(404)
            self.end_headers()
            return
        ctype = mimetypes.guess_type(fp)[0] or "application/octet-stream"
        if fp.endswith(".js"):
            ctype = "application/javascript; charset=utf-8"
        if fp.endswith(".css"):
            ctype = "text/css; charset=utf-8"
        if fp.endswith(".html"):
            ctype = "text/html; charset=utf-8"
        if ctype.startswith("text/") or ctype.startswith("application/javascript"):
            ctype += "" if "charset" in ctype else "; charset=utf-8"
        data = open(fp, "rb").read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return {}
            raw = self.rfile.read(n)
            return json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            return {}

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        p = parsed.path
        if p.startswith("/api/maps/") and p.endswith("/image"):
            key = urllib.parse.unquote(p[len("/api/maps/"):-len("/image")])
            try:
                serve_map_image(self, key)
            except Exception as e:
                traceback.print_exc()
                self._send_json(500, {"error": str(e)})
            return
        if p.startswith("/api/"):
            try:
                status, obj = handle_api("GET", p, None)
            except Exception as e:
                traceback.print_exc()
                status, obj = 500, {"error": str(e)}
            self._send_json(status, obj)
            return
        if p == "/" or p == "/index.html":
            self._send_file(os.path.join(WEB_DIR, "index.html"))
            return
        if p == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        rel = p.lstrip("/")
        fp = os.path.abspath(os.path.join(WEB_DIR, rel))
        if not fp.startswith(WEB_DIR):
            self.send_response(403)
            self.end_headers()
            return
        self._send_file(fp)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        p = parsed.path
        if not p.startswith("/api/"):
            self.send_response(404)
            self.end_headers()
            return
        body = self._body()
        try:
            status, obj = handle_api("POST", p, body)
        except Exception as e:
            traceback.print_exc()
            status, obj = 500, {"error": str(e)}
        self._send_json(status, obj)

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        p = parsed.path
        if not p.startswith("/api/"):
            self.send_response(404)
            self.end_headers()
            return
        try:
            status, obj = handle_api("DELETE", p, None)
        except Exception as e:
            traceback.print_exc()
            status, obj = 500, {"error": str(e)}
        self._send_json(status, obj)


def main():
    ap = argparse.ArgumentParser(description="WoWS Replay Studio local server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    ensure_dirs()
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    url = "http://%s:%d/" % (args.host, args.port)
    print("WoWS Replay Studio 已启动：%s" % url)
    print("按 Ctrl+C 停止服务")
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n停止服务")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
