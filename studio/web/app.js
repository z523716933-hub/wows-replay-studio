/* WoWS Replay Studio frontend */
(function () {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  const S = {
    settings: null,
    settingsDraft: null,
    draftProviderIndex: 0,
    aiAvailable: false,
    library: [],
    stats: null,
    profile: null,
    currentBattle: null,
    currentItem: null,
    time: 0,
    playing: false,
    rafId: null,
    lastTs: 0,
    lastRenderTs: 0,
    speed: 1,
    activeNoteId: null,
    selectedPaths: new Set(),
    singleFolder: "__all__",
    libFolder: "__all__",
    chatCtx: null,
    chatHistory: [],
    mapBounds: null,
    geoBounds: null,
    mapKey: null,
    mapImage: null,
    mapMeta: null,
    shipIcons: {},
    iconTintCache: {},
    segmentBusy: false,
    summaryBusy: false,
  };

  // ------------------------------------------------------------- helpers
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function fmtTime(sec) {
    sec = Math.max(0, Number(sec) || 0);
    const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
    return String(m).padStart(2, "0") + ":" + String(s).padStart(2, "0");
  }
  function escHtml(s) { return esc(s); }
  function mdToHtml(md) {
    if (!md) return "";
    const lines = String(md).replace(/\r/g, "").split("\n");
    const inline = (s) => esc(s)
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, "<code>$1</code>");
    let html = "";
    let inList = false;
    const closeList = () => { if (inList) { html += "</ul>"; inList = false; } };
    for (const raw of lines) {
      const line = raw.trim();
      if (!line) { closeList(); continue; }
      if (/^#{1,6}\s+/.test(line)) {
        closeList();
        const txt = line.replace(/^#{1,6}\s+/, "");
        html += '<div class="md-h">' + inline(txt) + "</div>";
      } else if (/^[-*•]\s+/.test(line) || /^\d+[.、)]\s*/.test(line)) {
        if (!inList) { html += "<ul>"; inList = true; }
        const txt = line.replace(/^[-*•]\s+/, "").replace(/^\d+[.、)]\s*/, "");
        html += "<li>" + inline(txt) + "</li>";
      } else if (/^>\s?/.test(line)) {
        closeList();
        html += "<blockquote>" + inline(line.replace(/^>\s?/, "")) + "</blockquote>";
      } else if (/^---+$/.test(line)) {
        closeList();
        html += "<hr>";
      } else {
        closeList();
        html += "<p>" + inline(line) + "</p>";
      }
    }
    closeList();
    return html;
  }
  function toast(msg, ms) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("show"), ms || 2600);
  }
  function loading(text) {
    if (text === false) { $("#loadingMask").classList.add("hidden"); return; }
    $("#loadingText").textContent = text || "加载中…";
    $("#loadingMask").classList.remove("hidden");
  }
  async function api(method, url, body) {
    const opt = { method, headers: { "Content-Type": "application/json" } };
    if (body !== undefined && method !== "GET") opt.body = JSON.stringify(body || {});
    const resp = await fetch(url, opt);
    let data = {};
    try { data = await resp.json(); } catch (e) { data = { error: "返回不是 JSON" }; }
    if (!resp.ok) throw new Error(data.error || ("HTTP " + resp.status));
    return data;
  }
  function teamName(battle, isAlly) { return isAlly ? "我方" : "敌方"; }
  function selfPlayer(battle) { return (battle.players || []).find(p => p.is_self) || (battle.players || [])[0]; }
  function positionAt(p, t) {
    const tr = p.track || [];
    if (!tr.length) return null;
    let lo = 0, hi = tr.length - 1, best = null;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (tr[mid][0] <= t) { best = tr[mid]; lo = mid + 1; } else hi = mid - 1;
    }
    return best || tr[0];
  }
  function hpAt(p, t) {
    if (p.death_time != null && t >= p.death_time) return 0;
    const hp = p.hp || [];
    let lo = 0, hi = hp.length - 1, best = null;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (hp[mid][0] <= t) { best = hp[mid]; lo = mid + 1; } else hi = mid - 1;
    }
    if (!best) return Number(p.hp_max) || 0;
    return Number(best[1]) || 0;
  }
  function geoBounds() {
    return S.geoBounds || { minX: -700, maxX: 700, minZ: -700, maxZ: 700 };
  }
  function gridOf(x, z) {
    try {
      const b = geoBounds();
      const u = (x - b.minX) / (b.maxX - b.minX);
      const v = 1 - (z - b.minZ) / (b.maxZ - b.minZ);
      const col = Math.max(0, Math.min(9, Math.floor(u * 10)));
      const row = Math.max(0, Math.min(9, Math.floor(v * 10)));
      return "ABCDEFGHIJ"[row] + (col + 1);
    } catch (e) { return "?"; }
  }
  function isAliveAt(p, t) { return !(p.death_time != null && t >= p.death_time); }
  function visStateAt(p, t) {
    // visibilityFlags timeline: non-zero = spotted/visible to the opposing team.
    const vis = p.vis || [];
    if (!vis.length) return { visible: false, lastVisT: null };
    let lo = 0, hi = vis.length - 1, idx = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (vis[mid][0] <= t) { idx = mid; lo = mid + 1; } else hi = mid - 1;
    }
    if (idx >= 0 && vis[idx][1]) return { visible: true, lastVisT: t };
    let lastVisT = null;
    for (let i = idx; i >= 0; i--) {
      if (vis[i][1]) { lastVisT = vis[i][0]; break; }
    }
    return { visible: false, lastVisT };
  }
  function zoneStateAt(z, t) {
    const st = { team: -1, progress: 0, invader: -1, both: 0, hasInvaders: 0 };
    const evs = (S.currentBattle && S.currentBattle.zone_events) || [];
    for (const ev of evs) {
      if (ev[0] > t) break;
      if (ev[1] !== z.id) continue;
      const k = ev[2], v = ev[3];
      if (k === "team") st.team = v;
      else if (k === "progress") st.progress = v;
      else if (k === "invader") st.invader = v;
      else if (k === "both") st.both = v;
      else if (k === "hasInvaders") st.hasInvaders = v;
    }
    return st;
  }
  function scoreStateAt(battle, t) {
    const start = battle.score_start || [0, 0];
    const scores = [Number(start[0]) || 0, Number(start[1]) || 0];
    for (const ev of (battle.score_events || [])) {
      if (ev[0] > t) break;
      if (ev[1] === 0 || ev[1] === 1) scores[ev[1]] = ev[2];
    }
    return scores;
  }
  function renderBattleHud(t) {
    const hud = $("#battleHud");
    if (!hud) return;
    const b = S.currentBattle;
    if (!b) { hud.style.display = "none"; return; }
    const hasZones = (b.zones || []).length > 0;
    const hasScore = (b.score_events || []).length > 0 || !!b.score_start;
    if (!hasZones && !(b.score_events || []).length) { hud.style.display = "none"; return; }
    hud.style.display = "";
    const self = selfPlayer(b);
    const recTeam = self && self.team != null ? self.team : 0;
    const enemyTeam = 1 - recTeam;
    const scores = scoreStateAt(b, t);
    const aEl = $("#hudAllyScore"), eEl = $("#hudEnemyScore");
    if (aEl) aEl.textContent = scores[recTeam];
    if (eEl) eEl.textContent = scores[enemyTeam];
    const zWrap = $("#hudZones");
    if (zWrap) {
      zWrap.innerHTML = (b.zones || []).map(z => {
        const st = zoneStateAt(z, t);
        const owner = st.team === recTeam ? "ally" : (st.team === enemyTeam ? "enemy" : "neutral");
        const inv = st.invader === recTeam ? "ally" : (st.invader === enemyTeam ? "enemy" : "none");
        const pct = Math.round(Math.max(0, Math.min(1, st.progress)) * 100);
        const ownTxt = owner === "ally" ? "我方占领" : owner === "enemy" ? "敌方占领" : "未占领";
        const invTxt = inv === "ally" ? "我方" : inv === "enemy" ? "敌方" : "无人";
        const title = `${z.letter} · ${ownTxt}` + (st.both ? " · 争夺中" : (st.progress > 0 ? ` · ${invTxt}占领中 ${pct}%` : ""));
        return `<div class="hud-zone ${owner} ${inv} ${st.both ? "contested" : ""}" title="${esc(title)}">
          <div class="hz-diamond">${esc(z.letter)}</div>
          <div class="hz-bar"><i class="${inv}" style="width:${pct}%"></i></div>
        </div>`;
      }).join("");
    }
    const players = b.players || [];
    const ally = players.filter(p => p.is_ally).sort((x, y) => ((y.is_self ? 1 : 0) - (x.is_self ? 1 : 0)) || ((y.tier || 0) - (x.tier || 0)) || ((x.ship_code || "") < (y.ship_code || "") ? -1 : 1));
    const enemy = players.filter(p => !p.is_ally).sort((x, y) => ((x.is_self ? 1 : 0) - (y.is_self ? 1 : 0)) || ((y.tier || 0) - (x.tier || 0)) || ((x.ship_code || "") < (y.ship_code || "") ? -1 : 1));
    function iconRow(list, side) {
      return list.map(p => {
        const alive = isAliveAt(p, t);
        const cls = shipClassForIcon(p) || "destroyer";
        const icon = (alive ? side : "sunk") + "_" + cls + ".png";
        const hp = Math.round(hpAt(p, t));
        const title = `${p.name} · ${p.ship || "?"} (${p.ship_code || "?"}) HP ${hp}/${Math.round(p.hp_max || 0)} · ${alive ? "存活" : "已阵亡"}`;
        return `<img class="hud-ship ${alive ? "" : "dead"}" src="/icons/${icon}" alt="${esc(p.ship_code || "")}" title="${esc(title)}">`;
      }).join("");
    }
    const ai = $("#hudAllyIcons"), ei = $("#hudEnemyIcons");
    if (ai) ai.innerHTML = iconRow(ally, "ally");
    if (ei) ei.innerHTML = iconRow(enemy, "enemy");
    const aa = ally.filter(p => isAliveAt(p, t)).length, ea = enemy.filter(p => isAliveAt(p, t)).length;
    const at = $("#hudAllyAlive"), et = $("#hudEnemyAlive");
    if (at) at.textContent = `存活 ${aa}/${ally.length}`;
    if (et) et.textContent = `存活 ${ea}/${enemy.length}`;
  }
  const SHIP_ICON_FILES = { DD: "destroyer", CA: "cruiser", CL: "cruiser", BB: "battleship", CV: "aircarrier", SS: "submarine" };
  function shipClassForIcon(p) {
    const code = String((p && p.ship_code) || "").toUpperCase();
    if (SHIP_ICON_FILES[code]) return SHIP_ICON_FILES[code];
    const t = String((p && p.ship_type) || "").toLowerCase();
    if (t.includes("battleship")) return "battleship";
    if (t.includes("cruiser")) return "cruiser";
    if (t.includes("destroyer")) return "destroyer";
    if (t.includes("carrier")) return "aircarrier";
    if (t.includes("submarine")) return "submarine";
    return null;
  }
  function loadShipIcons() {
    Object.values(SHIP_ICON_FILES).filter((v, i, a) => a.indexOf(v) === i).forEach(name => {
      if (S.shipIcons[name] && S.shipIcons[name].complete) return;
      const img = new Image();
      img.onload = () => {
        S.shipIcons[name] = img;
        S.iconTintCache = {};
        if (S.currentBattle) drawMap();
      };
      img.src = "/icons/" + name + ".png";
    });
  }
  function tintShipIcon(name, color) {
    const key = name + "|" + color;
    if (S.iconTintCache[key]) return S.iconTintCache[key];
    const img = S.shipIcons[name];
    if (!img || !img.complete || !img.naturalWidth) return null;
    const w = img.naturalWidth, h = img.naturalHeight;
    const cv = document.createElement("canvas");
    cv.width = w; cv.height = h;
    const g = cv.getContext("2d");
    g.drawImage(img, 0, 0);
    let id;
    try { id = g.getImageData(0, 0, w, h); } catch (e) { return cv; }
    const d = id.data;
    const cr = parseInt(color.slice(1, 3), 16), cg = parseInt(color.slice(3, 5), 16), cb = parseInt(color.slice(5, 7), 16);
    for (let i = 0; i < d.length; i += 4) {
      const a = d[i + 3];
      if (a < 10) continue;
      const lum = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
      if (lum < 110) {
        // keep the dark outline of the game icon
        d[i] = Math.min(d[i], 20); d[i + 1] = Math.min(d[i + 1], 26); d[i + 2] = Math.min(d[i + 2], 36);
      } else {
        const k = Math.max(0.55, Math.min(1, lum / 255));
        d[i] = Math.round(cr * k); d[i + 1] = Math.round(cg * k); d[i + 2] = Math.round(cb * k);
      }
    }
    g.putImageData(id, 0, 0);
    S.iconTintCache[key] = cv;
    return cv;
  }

  // ------------------------------------------------------------- settings
  async function loadSettings() {
    try {
      const d = await api("GET", "/api/settings");
      S.settings = d.settings; S.aiAvailable = d.ai_available;
      renderAIBadge();
    } catch (e) { toast("读取设置失败: " + e.message); }
  }
  function renderAIBadge() {
    const el = $("#aiBadge");
    if (S.aiAvailable) {
      const pname = S.settings.provider_name || "AI";
      el.textContent = S.aiAvailable ? `AI: ${pname} · ${S.settings.model || ""}` : "AI 未配置";
      el.classList.add("ok");
    } else {
      el.textContent = "AI 未配置（本地规则）";
      el.classList.remove("ok");
    }
  }
  const PROVIDER_PRESETS = {
    deepseek: { name: "DeepSeek", api_type: "openai", api_base: "https://api.deepseek.com/v1", model: "deepseek-chat", models: ["deepseek-chat", "deepseek-reasoner"] },
    openai: { name: "OpenAI", api_type: "openai", api_base: "https://api.openai.com/v1", model: "gpt-4o-mini", models: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"] },
    anthropic: { name: "Anthropic Claude", api_type: "anthropic", api_base: "https://api.anthropic.com", model: "claude-3-5-haiku-latest", models: ["claude-3-5-haiku-latest", "claude-3-5-sonnet-latest", "claude-sonnet-4-20250514"] },
    gemini: { name: "Google Gemini", api_type: "gemini", api_base: "https://generativelanguage.googleapis.com", model: "gemini-2.0-flash", models: ["gemini-2.0-flash", "gemini-1.5-flash", "gemini-1.5-pro"] },
    ollama: { name: "Ollama 本地", api_type: "openai", api_base: "http://127.0.0.1:11434/v1", model: "qwen2.5:14b", models: ["qwen2.5:14b", "qwen2.5:7b", "llama3.1:8b"] },
  };
  function ensureProviderShape(p) {
    p = p || {};
    return {
      id: p.id || ("p" + Math.random().toString(36).slice(2, 9)),
      name: p.name || "新配置",
      api_type: p.api_type || "openai",
      api_base: p.api_base || "https://api.openai.com/v1",
      api_key: p.api_key || "",
      model: p.model || "gpt-4o-mini",
      models: Array.isArray(p.models) ? p.models.slice() : [],
    };
  }
  function openSettings() {
    const s = S.settings || {};
    let providers = (s.providers && s.providers.length) ? JSON.parse(JSON.stringify(s.providers)) : [];
    providers = providers.map(ensureProviderShape);
    if (!providers.length) {
      providers = [ensureProviderShape({
        id: "custom", name: "自定义", api_type: s.api_type || "openai",
        api_base: s.api_base || "https://api.openai.com/v1",
        api_key: s.api_key || "", model: s.model || "gpt-4o-mini",
      })];
    }
    S.settingsDraft = {
      version: 2,
      active_provider: s.active_provider || providers[0].id,
      providers,
      replay_dirs: (s.replay_dirs || []).slice(),
      map_source: s.map_source || "https://wows.shinoaki.com/static/space_map/{map_key}/minimap.png",
      mo_path: s.mo_path || "",
    };
    if (!S.settingsDraft.providers.some(p => p.id === S.settingsDraft.active_provider)) {
      S.settingsDraft.active_provider = S.settingsDraft.providers[0].id;
    }
    S.draftProviderIndex = Math.max(0, S.settingsDraft.providers.findIndex(p => p.id === S.settingsDraft.active_provider));
    $("#setDirs").value = S.settingsDraft.replay_dirs.join("\n");
    $("#setMapSource").value = S.settingsDraft.map_source || "";
    $("#setMoPath").value = S.settingsDraft.mo_path || "";
    $("#testResult").textContent = "";
    renderProviderList();
    loadProviderToForm();
    $("#settingsModal").classList.remove("hidden");
  }
  function currentDraftProvider() {
    if (!S.settingsDraft || !S.settingsDraft.providers.length) return null;
    if (S.draftProviderIndex < 0) S.draftProviderIndex = 0;
    if (S.draftProviderIndex >= S.settingsDraft.providers.length) S.draftProviderIndex = S.settingsDraft.providers.length - 1;
    return S.settingsDraft.providers[S.draftProviderIndex];
  }
  function formToProvider() {
    const p = currentDraftProvider();
    if (!p) return;
    p.name = $("#editProviderName").value.trim() || "未命名配置";
    p.api_type = $("#editProviderType").value;
    p.api_base = $("#editProviderBase").value.trim();
    p.api_key = $("#editProviderKey").value.trim();
    p.model = $("#editProviderModel").value.trim();
    if (p.model && !p.models.includes(p.model)) p.models.push(p.model);
  }
  function updateModelSuggestions(p) {
    const dl = $("#modelSuggestions");
    if (!dl) return;
    const preset = PROVIDER_PRESETS[(p.name || "").toLowerCase()] || null;
    const models = new Set(p.models || []);
    if (preset) (preset.models || []).forEach(m => models.add(m));
    const defaults = {
      openai: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"],
      anthropic: ["claude-3-5-haiku-latest", "claude-3-5-sonnet-latest", "claude-sonnet-4-20250514"],
      gemini: ["gemini-2.0-flash", "gemini-1.5-flash", "gemini-1.5-pro"],
    };
    (defaults[p.api_type] || []).forEach(m => models.add(m));
    dl.innerHTML = Array.from(models).map(m => `<option value="${esc(m)}"></option>`).join("");
  }
  function loadProviderToForm() {
    const p = currentDraftProvider();
    if (!p) return;
    $("#editProviderName").value = p.name || "";
    $("#editProviderType").value = p.api_type || "openai";
    $("#editProviderBase").value = p.api_base || "";
    $("#editProviderKey").value = p.api_key || "";
    $("#editProviderModel").value = p.model || "";
    updateModelSuggestions(p);
    const isActive = p.id === S.settingsDraft.active_provider;
    $("#btnSetActive").textContent = isActive ? "✓ 当前使用中" : "设为当前使用";
    $("#btnSetActive").disabled = isActive;
    renderProviderList();
  }
  function renderProviderList() {
    if (!S.settingsDraft) return;
    const wrap = $("#providerList");
    wrap.innerHTML = S.settingsDraft.providers.map((p, i) => {
      const active = p.id === S.settingsDraft.active_provider;
      const sel = i === S.draftProviderIndex;
      const typeLabel = p.api_type === "anthropic" ? "Anthropic" : (p.api_type === "gemini" ? "Gemini" : "OpenAI 兼容");
      return `<div class="provider-item ${sel ? "selected" : ""}" data-idx="${i}">
        <div style="min-width:0;flex:1">
          <div class="pi-name">${esc(p.name || "未命名")}</div>
          <div class="pi-type">${esc(typeLabel)} · ${esc(p.model || "未设模型")}</div>
        </div>
        ${active ? '<span class="pi-tag">当前</span>' : ""}
      </div>`;
    }).join("");
    $$(".provider-item", wrap).forEach(el => {
      el.addEventListener("click", () => {
        formToProvider();
        S.draftProviderIndex = Number(el.dataset.idx) || 0;
        loadProviderToForm();
      });
    });
  }
  function applyPreset(name) {
    const preset = PROVIDER_PRESETS[name];
    if (!preset) return;
    const p = currentDraftProvider();
    if (!p) return;
    p.name = preset.name;
    p.api_type = preset.api_type;
    p.api_base = preset.api_base;
    p.model = preset.model;
    p.models = (preset.models || []).slice();
    // keep existing api_key when switching preset on same provider
    loadProviderToForm();
    toast("已填入预设：" + preset.name + "，请填写 API Key 后保存");
  }
  function addProvider() {
    formToProvider();
    const p = ensureProviderShape({
      id: "p" + Date.now().toString(36),
      name: "新 API 配置",
      api_type: "openai",
      api_base: "https://api.openai.com/v1",
      api_key: "",
      model: "gpt-4o-mini",
      models: ["gpt-4o-mini"],
    });
    S.settingsDraft.providers.push(p);
    S.draftProviderIndex = S.settingsDraft.providers.length - 1;
    loadProviderToForm();
  }
  function deleteProvider() {
    if (!S.settingsDraft || S.settingsDraft.providers.length <= 1) {
      toast("至少保留一个 API 配置");
      return;
    }
    const p = currentDraftProvider();
    if (!confirm(`删除配置「${p.name}」？`)) return;
    const idx = S.draftProviderIndex;
    S.settingsDraft.providers.splice(idx, 1);
    if (S.settingsDraft.active_provider === p.id) {
      S.settingsDraft.active_provider = S.settingsDraft.providers[0].id;
    }
    S.draftProviderIndex = Math.max(0, idx - 1);
    loadProviderToForm();
  }
  function setActiveProvider() {
    formToProvider();
    const p = currentDraftProvider();
    if (!p) return;
    S.settingsDraft.active_provider = p.id;
    loadProviderToForm();
    toast(`已设为当前使用：${p.name}（记得点击“保存设置”）`);
  }
  async function testProvider() {
    formToProvider();
    const p = currentDraftProvider();
    if (!p) return;
    const el = $("#testResult");
    el.style.color = "var(--muted)";
    el.textContent = "正在测试连接…";
    try {
      const d = await api("POST", "/api/settings/test", { provider: p });
      if (d.ok) { el.style.color = "var(--green)"; el.textContent = "连接成功：" + (d.reply || "OK"); }
      else { el.style.color = "var(--red)"; el.textContent = "连接失败：" + (d.error || "未知错误"); }
    } catch (e) { el.style.color = "var(--red)"; el.textContent = "测试失败：" + e.message; }
  }
  async function saveSettings() {
    formToProvider();
    const dirs = $("#setDirs").value.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
    const payload = {
      version: 2,
      active_provider: S.settingsDraft.active_provider,
      providers: S.settingsDraft.providers,
      replay_dirs: dirs,
      map_source: $("#setMapSource").value.trim(),
      mo_path: $("#setMoPath").value.trim(),
    };
    try {
      const d = await api("POST", "/api/settings", payload);
      S.settings = d.settings; S.aiAvailable = d.ai_available;
      renderAIBadge();
      $("#settingsModal").classList.add("hidden");
      toast("设置已保存");
      await loadLibrary();
    } catch (e) { toast("保存失败: " + e.message, 4000); }
  }

  // ------------------------------------------------------------- library
  async function loadLibrary() {
    try {
      const d = await api("GET", "/api/library");
      S.library = d.items || [];
      S.stats = d.stats || null;
      updateFolderSelectors();
      renderSingleList();
      renderLibraryTable();
      renderProfileStats();
    } catch (e) { toast("读取回放列表失败: " + e.message); }
  }
  async function loadProfile() {
    try {
      const d = await api("GET", "/api/profile");
      S.profile = d.profile || null;
      S.stats = d.stats || S.stats;
      renderProfile();
    } catch (e) { /* ignore */ }
  }
  function folderOf(it) {
    const rp = String(it.relpath || it.file || "").replace(/\\/g, "/");
    const i = rp.lastIndexOf("/");
    return i >= 0 ? rp.slice(0, i) : "";
  }
  function foldersAvailable() {
    const counts = new Map();
    for (const it of S.library) {
      const f = folderOf(it);
      counts.set(f, (counts.get(f) || 0) + 1);
    }
    const list = [];
    const rootCount = counts.get("") || 0;
    if (rootCount) list.push({ key: "__root__", label: "根目录（replays 下的回放）", count: rootCount });
    for (const [f, c] of Array.from(counts.entries()).filter(([f]) => f !== "").sort((a, b) => a[0].localeCompare(b[0], "zh"))) {
      list.push({ key: f, label: f, count: c });
    }
    return list;
  }
  function folderMatches(it, filter) {
    if (!filter || filter === "__all__") return true;
    const f = folderOf(it);
    if (filter === "__root__") return f === "";
    return f === filter;
  }
  function updateFolderSelectors() {
    const folders = foldersAvailable();
    const total = S.library.length;
    const valid = new Set(["__all__", "__root__"]);
    for (const f of folders) valid.add(f.key);
    if (!valid.has(S.singleFolder)) S.singleFolder = "__all__";
    if (!valid.has(S.libFolder)) S.libFolder = "__all__";
    const optionsHtml = (sel) => {
      let h = `<option value="__all__" ${sel === "__all__" ? "selected" : ""}>全部位置（${total}）</option>`;
      if (folders.some(f => f.key === "__root__")) {
        h += `<option value="__root__" ${sel === "__root__" ? "selected" : ""}>根目录（${folders.find(f => f.key === "__root__").count}）</option>`;
      }
      for (const f of folders) {
        if (f.key === "__root__") continue;
        h += `<option value="${esc(f.key)}" ${sel === f.key ? "selected" : ""}>${esc(f.label)}（${f.count}）</option>`;
      }
      return h;
    };
    const singleSel = $("#singleFolderSelect");
    if (singleSel) { singleSel.innerHTML = optionsHtml(S.singleFolder); singleSel.value = S.singleFolder; }
    const libSel = $("#libFolderSelect");
    if (libSel) { libSel.innerHTML = optionsHtml(S.libFolder); libSel.value = S.libFolder; }
  }
  function filteredLibrary() {
    const q = ($("#singleSearch").value || "").trim().toLowerCase();
    return S.library.filter(it => {
      if (!folderMatches(it, S.singleFolder)) return false;
      if (!q) return true;
      const s = [it.file, it.relpath, it.map, it.self_ship, it.date_time, it.version].join(" ").toLowerCase();
      return s.includes(q);
    });
  }
  function visibleLibrary() {
    return S.library.filter(it => folderMatches(it, S.libFolder));
  }
  function renderSingleList() {
    const wrap = $("#singleReplayList");
    const items = filteredLibrary();
    if (!items.length) {
      wrap.innerHTML = '<div class="empty">没有找到回放文件<br>可在“多局总结”里刷新或检查设置目录</div>';
      return;
    }
    const curId = S.currentBattle && S.currentBattle.id;
    const curPath = S.currentItem && S.currentItem.path;
    wrap.innerHTML = items.map(it => {
      const active = (it.parsed && it.battle_id === curId) || (!curId && curPath && it.path === curPath);
      const res = it.recorder_won === true ? '<span class="pill win">胜</span>' :
                  it.recorder_won === false ? '<span class="pill lose">负</span>' : '';
      const st = !it.parsed ? '<span class="pill">未解析</span>' :
        (it.summary_full ? '<span class="pill sum">已总结</span>' : '<span class="pill parsed">已解析</span>');
      const meta = it.parsed ? [it.map, it.self_ship, it.self_damage != null ? Math.round(it.self_damage) : null, res, st].filter(Boolean).join(" · ") : [it.map || "", it.version || "", st].filter(Boolean).join(" · ");
      return `<div class="rl-item ${active ? "active" : ""}" data-path="${esc(it.path)}" data-bid="${esc(it.battle_id || "")}" data-parsed="${it.parsed ? "1" : "0"}">
        <div class="rl-file" title="${esc(it.file)}">${esc(it.file)}</div>
        <div class="rl-meta">${meta}</div>
      </div>`;
    }).join("");
    $$(".rl-item", wrap).forEach(el => {
      el.addEventListener("click", () => selectReplayItem(el.dataset.path, el.dataset.bid, el.dataset.parsed === "1"));
    });
  }
  async function selectReplayItem(path, bid, parsed) {
    if (parsed && bid) return openBattle(bid);
    // parse on demand
    try {
      loading("正在解析回放…");
      const d = await api("POST", "/api/parse", { path });
      loading(false);
      await loadLibrary();
      if (d.item && d.item.id) {
        await openBattle(d.item.id);
        toast("解析完成");
      }
    } catch (e) { loading(false); toast("解析失败: " + e.message, 4000); }
  }

  // library table
  function renderLibraryTable() {
    const body = $("#libBody");
    const items = visibleLibrary();
    const all = S.library;
    $("#libCount").textContent = `共 ${all.length} 个回放文件，当前显示 ${items.length} 个，已解析 ${all.filter(x => x.parsed).length}，已生成总结 ${all.filter(x => x.summary_full).length}，已勾选 ${S.selectedPaths.size}`;
    const fh = $("#libFolderHint");
    if (fh) fh.textContent = S.libFolder === "__all__" ? "显示全部文件夹" : (S.libFolder === "__root__" ? "显示根目录回放" : "文件夹: " + S.libFolder);
    if (!items.length) {
      body.innerHTML = '<tr><td colspan="10"><div class="empty">当前文件夹没有 .wowsreplay 文件</div></td></tr>';
      updateCheckAll();
      return;
    }
    body.innerHTML = items.map(it => {
      const checked = S.selectedPaths.has(it.path);
      const res = it.recorder_won === true ? '<span class="pill win">胜</span>' :
                  it.recorder_won === false ? '<span class="pill lose">负</span>' : '<span class="hint">-</span>';
      const sum = it.summary_full ? `<span class="pill sum">${it.summary_source === "ai" ? "AI 总结" : "总结"}</span>${it.notes_count ? `<span class="hint">${it.notes_count} 段解读</span>` : ""}` : '<span class="hint">未生成</span>';
      const state = it.parsed ? `<span class="status-dot parsed"></span>已解析` : `<span class="status-dot"></span>未解析`;
      const ver = (it.version || "").replace(/,/g, ".");
      const meta = it.parsed ? `${esc(it.map || "")}<div class="lib-sub">${esc(it.date_time || "")}</div>` : `<div class="lib-sub">${esc(it.relpath || "")}</div>`;
      return `<tr data-path="${esc(it.path)}">
        <td><input type="checkbox" class="lib-check" data-path="${esc(it.path)}" ${checked ? "checked" : ""}></td>
        <td><button class="lib-file-btn" data-open="${esc(it.path)}" title="${esc(it.path)}">${esc(it.file)}</button><div class="lib-sub">${esc((it.relpath || "").split(/[\\/]/).slice(0, -1).join("/"))}</div></td>
        <td>${esc(ver)}</td>
        <td>${meta}</td>
        <td>${res}</td>
        <td>${it.parsed ? esc(it.self_ship || "-") + (it.self_ship_code ? ` <span class="hint">${esc(it.self_ship_code)}</span>` : "") : "-"}</td>
        <td>${it.parsed ? Math.round(it.self_damage || 0).toLocaleString() : "-"}</td>
        <td>${it.parsed ? (it.self_kills || 0) : "-"}</td>
        <td>${sum}</td>
        <td>${state} <button class="mini" data-open="${esc(it.path)}">${it.parsed ? "查看" : "解析"}</button></td>
      </tr>`;
    }).join("");
    $$(".lib-check", body).forEach(cb => {
      cb.addEventListener("change", () => {
        if (cb.checked) S.selectedPaths.add(cb.dataset.path); else S.selectedPaths.delete(cb.dataset.path);
        updateCheckAll();
      });
    });
    $$("[data-open]", body).forEach(btn => {
      btn.addEventListener("click", () => openLibraryReplay(btn.dataset.open));
    });
    updateCheckAll();
  }
  function updateCheckAll() {
    const all = $("#libCheckAll");
    if (!all) return;
    const paths = visibleLibrary().map(x => x.path);
    const selected = paths.filter(p => S.selectedPaths.has(p));
    all.checked = paths.length > 0 && selected.length === paths.length;
    all.indeterminate = selected.length > 0 && selected.length < paths.length;
  }
  function getLibraryItem(path) { return S.library.find(x => x.path === path); }
  async function openLibraryReplay(path) {
    const it = getLibraryItem(path);
    if (!it) return;
    if (it.parsed && it.battle_id) {
      switchView("single");
      await openBattle(it.battle_id);
    } else {
      try {
        loading("正在解析回放…");
        const d = await api("POST", "/api/parse", { path });
        loading(false);
        await loadLibrary();
        if (d.item) { switchView("single"); await openBattle(d.item.id); toast("解析完成"); }
      } catch (e) { loading(false); toast("解析失败: " + e.message, 4000); }
    }
  }
  function setProgress(text) { $("#libProgress").textContent = text || ""; }

  async function parseSelected() {
    const items = S.library.filter(x => S.selectedPaths.has(x.path));
    if (!items.length) { toast("请先勾选回放"); return; }
    const btns = ["#btnParseSelected", "#btnSummarySelected", "#btnProfile", "#btnSelectAll", "#btnSelectNone", "#btnClearAll"];
    setBusy(true);
    let done = 0, ok = 0;
    for (const it of items) {
      done++;
      setProgress(`解析中 ${done}/${items.length}：${it.file}`);
      try {
        await api("POST", "/api/parse", { path: it.path, force: false });
        ok++;
      } catch (e) {
        console.error(e, it.file);
      }
      await loadLibrary();
    }
    setBusy(false);
    setProgress(`解析完成：成功 ${ok}/${items.length}`);
    toast(`解析完成：${ok}/${items.length}`);
  }
  async function summarizeSelected() {
    let items = S.library.filter(x => S.selectedPaths.has(x.path));
    if (!items.length) { toast("请先勾选回放"); return; }
    setBusy(true);
    let done = 0, ok = 0;
    for (const it of items) {
      done++;
      setProgress(`生成单局总结 ${done}/${items.length}：${it.file}`);
      try {
        let parsed = getLibraryItem(it.path);
        if (!parsed || !parsed.parsed) {
          const d = await api("POST", "/api/parse", { path: it.path });
          await loadLibrary();
          parsed = getLibraryItem(it.path);
        }
        if (parsed && parsed.battle_id) {
          const cur = S.currentBattle && S.currentBattle.id === parsed.battle_id ? S.currentBattle : null;
          const already = cur ? !!((cur.summary || {}).full || {}).content : parsed.summary_full;
          if (already) { ok++; continue; }
          const r = await api("POST", `/api/battles/${parsed.battle_id}/summary`, { force: false });
          if (cur) cur.summary = Object.assign({}, cur.summary, { full: r.summary });
          ok++;
        }
      } catch (e) { console.error("summary fail", it.file, e); }
      await loadLibrary();
    }
    setBusy(false);
    setProgress(`单局总结完成：${ok}/${items.length}`);
    toast(`单局总结完成：${ok}/${items.length}`);
    if (S.currentBattle) renderSummaryTab();
  }
  function setBusy(busy) {
    ["#btnParseSelected", "#btnSummarySelected", "#btnProfile", "#btnSelectAll", "#btnSelectNone", "#btnFetchMapsAll"].forEach(id => {
      const el = $(id); if (el) el.disabled = busy;
    });
  }
  async function generateProfileSummary() {
    let items = S.library.filter(x => S.selectedPaths.has(x.path) && x.parsed);
    let ids = items.map(x => x.battle_id).filter(Boolean);
    if (!ids.length) {
      ids = S.library.filter(x => x.parsed && x.battle_id).map(x => x.battle_id);
    }
    if (!ids.length) { toast("没有已解析的回放，请先收录并解析"); return; }
    setBusy(true);
    setProgress(`正在生成整体总结（${ids.length} 局）…`);
    loading(`正在生成整体总结（${ids.length} 局）…`);
    try {
      const d = await api("POST", "/api/profile/generate", { battle_ids: ids });
      S.profile = d.profile;
      loading(false);
      renderProfile();
      await loadLibrary();
      setProgress("整体总结已生成");
      toast("整体总结已生成");
    } catch (e) { loading(false); toast("生成失败: " + e.message, 4000); setProgress(""); }
    setBusy(false);
  }

  // ------------------------------------------------------------- single battle
  async function openBattle(id) {
    try {
      loading("加载对局数据…");
      const d = await api("GET", `/api/battles/${id}`);
      S.currentBattle = d.battle;
      S.time = 0;
      S.activeNoteId = null;
      stopPlay();
      const it = S.library.find(x => x.battle_id === id);
      S.currentItem = it || { path: S.currentBattle.path, battle_id: id };
      localStorage.setItem("studio_last_battle", id);
      computeBounds();
      S.geoBounds = (S.currentBattle.meta || {}).map_bounds || null;
      S.mapKey = ((S.currentBattle.meta || {}).map_raw || (S.currentBattle.meta || {}).map_key || (S.currentBattle.meta || {}).map || "").replace(/^.*[\\/]/, "");
      S.mapImage = null;
      S.mapMeta = null;
      loading(false);
      renderBattleAll();
      renderSingleList();
      updateChatContextUI();
      loadMapForBattle();
    } catch (e) { loading(false); toast("加载对局失败: " + e.message, 4000); }
  }
  function computeBounds() {
    const b = S.currentBattle;
    let minx = Infinity, maxx = -Infinity, minz = Infinity, maxz = -Infinity;
    for (const p of b.players || []) {
      for (const s of p.track || []) {
        if (s[1] < minx) minx = s[1]; if (s[1] > maxx) maxx = s[1];
        if (s[2] < minz) minz = s[2]; if (s[2] > maxz) maxz = s[2];
      }
    }
    if (!isFinite(minx)) { minx = -625; maxx = 625; minz = -625; maxz = 625; }
    const padx = (maxx - minx) * 0.04 + 20, padz = (maxz - minz) * 0.04 + 20;
    S.mapBounds = { minx: minx - padx, maxx: maxx + padx, minz: minz - padz, maxz: maxz + padz };
  }
  function renderBattleAll() {
    const b = S.currentBattle;
    if (!b) return;
    const self = selfPlayer(b);
    renderBattleHeader();
    $("#timelineSlider").max = b.duration || 1;
    $("#timelineSlider").value = 0;
    renderTimelineMarks();
    renderTimelineEvents();
    renderNotes();
    renderSummaryTab();
    renderScoreboard();
    renderKillTimeline();
    renderTime(true);
    resizeCanvas();
    drawMap();
  }
  function renderBattleHeader() {
    const b = S.currentBattle; const meta = b.meta || {}; const res = b.result || {};
    const self = selfPlayer(b);
    const won = res.recorder_won;
    const resPill = won === true ? '<span class="pill win">胜利</span>' : won === false ? '<span class="pill lose">失败</span>' : "";
    $("#singleHeader").innerHTML = `<div class="battle-title">${esc(b.file)}</div>
      <div class="battle-sub">${esc(meta.map)} · ${esc(meta.game_type || "")}${meta.scenario ? " / " + esc(meta.scenario) : ""} · ${esc(meta.date_time || "")} · ${esc(b.version)} ${resPill}</div>
      <div class="battle-sub">主视角：${self ? esc(self.name) + " · " + esc(self.ship) + "（" + esc(self.ship_code) + "）" : "-"} · 时长 ${fmtTime(b.duration)}</div>`;
  }

  // time handling
  function updateEventHighlight(t) {
    $$(".tl-event-row").forEach(el => {
      const et = Number(el.dataset.t);
      el.style.background = (isFinite(et) && Math.abs(et - t) < 0.8) ? "rgba(255,209,102,.14)" : "";
    });
  }
  function renderTime(syncSeg) {
    if (!S.currentBattle) return;
    const t = S.time;
    $("#timeLabel").textContent = fmtTime(t);
    $("#timeSub").textContent = "/ " + fmtTime(S.currentBattle.duration);
    $("#timelineSlider").value = t;
    if (syncSeg !== false) syncSegmentInputs(t);
    renderSelfCard();
    renderStateTable();
    renderBattleHud(t);
    drawMap();
    updateEventHighlight(t);
  }
  function syncSegmentInputs(t) {
    const dur = S.currentBattle.duration || 1;
    $("#segStartInput").value = Math.max(0, Math.round(t - 45));
    $("#segEndInput").value = Math.min(Math.round(dur), Math.round(t + 45));
    updateSegHint();
  }
  function updateSegHint() {
    const s = Number($("#segStartInput").value) || 0, e = Number($("#segEndInput").value) || 0;
    $("#segRangeHint").textContent = `区间 ${fmtTime(s)} - ${fmtTime(e)}`;
  }
  function setTime(t, syncSeg) {
    if (!S.currentBattle) return;
    const dur = S.currentBattle.duration || 1;
    S.time = Math.max(0, Math.min(dur, Number(t) || 0));
    renderTime(syncSeg);
  }
  function togglePlay() {
    if (!S.currentBattle) return;
    if (S.playing) { stopPlay(); return; }
    if (S.time >= (S.currentBattle.duration || 0) - 0.1) S.time = 0;
    S.playing = true;
    S.lastTs = 0; S.lastRenderTs = 0;
    $("#btnPlay").textContent = "⏸ 暂停";
    const tick = (ts) => {
      if (!S.playing) return;
      if (!S.lastTs) S.lastTs = ts;
      const dt = Math.min(0.25, (ts - S.lastTs) / 1000);
      S.lastTs = ts;
      S.time = Math.min(S.currentBattle.duration || 0, S.time + dt * S.speed);
      if (ts - S.lastRenderTs > 70) { S.lastRenderTs = ts; renderTime(false); }
      if (S.time >= (S.currentBattle.duration || 0) - 0.01) { stopPlay(); renderTime(true); return; }
      S.rafId = requestAnimationFrame(tick);
    };
    S.rafId = requestAnimationFrame(tick);
  }
  function stopPlay() {
    S.playing = false;
    if (S.rafId) cancelAnimationFrame(S.rafId);
    S.rafId = null;
    const btn = $("#btnPlay");
    if (btn) btn.textContent = "▶ 播放";
  }

  // canvas
  function resizeCanvas() {
    const c = $("#mapCanvas");
    if (!c) return;
    const rect = c.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    c.width = Math.max(200, Math.round(rect.width * dpr));
    c.height = Math.max(200, Math.round(rect.height * dpr));
    c._dpr = dpr;
    c._w = rect.width; c._h = rect.height;
  }
  function mapPoint(x, z, W, H) {
    const b = geoBounds();
    const spanX = (b.maxX - b.minX) || 1, spanZ = (b.maxZ - b.minZ) || 1;
    const u = (x - b.minX) / spanX;
    const v = 1 - (z - b.minZ) / spanZ;
    return [u * W, v * H];
  }
  function tintMapImage(img) {
    const w = img.naturalWidth || 760, h = img.naturalHeight || 760;
    const off = document.createElement("canvas");
    off.width = w; off.height = h;
    const c = off.getContext("2d");
    c.drawImage(img, 0, 0, w, h);
    let id;
    try { id = c.getImageData(0, 0, w, h); } catch (e) { return off; }
    const d = id.data;
    // Detect image style: transparent-background island overlays (shinoaki) are tinted;
    // opaque full-terrain minimaps (bundled WoWSP minimaps) are drawn as-is.
    let transparent = 0, samples = 0;
    for (let i = 3; i < d.length; i += 4 * 97) { samples++; if (d[i] < 8) transparent++; }
    if (!samples || transparent / samples < 0.2) return off;
    for (let i = 0; i < d.length; i += 4) {
      const r = d[i], g = d[i + 1], b = d[i + 2], a = d[i + 3];
      if (a < 8) { d[i + 3] = 0; continue; }
      const lum = 0.299 * r + 0.587 * g + 0.114 * b;
      let land = a / 255;
      if (lum > 225 && a > 200) land = 0; // opaque white background -> sea
      const shade = Math.max(0.62, Math.min(1.0, 1.12 - lum / 520));
      d[i] = Math.round(80 * shade);
      d[i + 1] = Math.round(124 * shade);
      d[i + 2] = Math.round(164 * shade);
      d[i + 3] = Math.round(land * 218);
    }
    c.putImageData(id, 0, 0);
    return off;
  }
  function loadMapImageFromUrl(url) {
    return new Promise((resolve) => {
      const img = new Image();
      img.onload = () => { S.mapImage = tintMapImage(img); resolve(true); };
      img.onerror = () => { S.mapImage = null; resolve(false); };
      img.src = url;
    });
  }
  function mapLabel() {
    const name = ((S.currentBattle || {}).meta || {}).map || "";
    if (!S.mapKey) return name;
    if (!name || name === S.mapKey) return S.mapKey;
    return `${name}（${S.mapKey}）`;
  }
  function updateMapUI() {
    const st = $("#mapStatus"), btn = $("#btnFetchMap");
    if (!st || !btn) return;
    if (!S.mapKey) {
      st.textContent = "";
      btn.style.display = "none";
      return;
    }
    btn.style.display = "";
    const label = mapLabel();
    if (S.mapImage) {
      st.textContent = `底图: ${label}（已收录）`;
      btn.textContent = "重新收录地图";
    } else {
      st.textContent = `底图未收录（${label}）`;
      btn.textContent = "查询收录地图底图";
    }
  }
  async function loadMapForBattle() {
    const b = S.currentBattle;
    if (!b) return;
    const bid = b.id;
    const meta = b.meta || {};
    const key = (meta.map_raw || meta.map_key || meta.map || "").replace(/^.*[\\/]/, "");
    S.mapKey = key;
    S.mapImage = null;
    S.mapMeta = null;
    S.geoBounds = meta.map_bounds || S.geoBounds || null;
    updateMapUI();
    if (!key) return;
    try {
      const d = await api("GET", "/api/maps/" + encodeURIComponent(key));
      if (!S.currentBattle || S.currentBattle.id !== bid) return;
      S.mapMeta = d.map || { cached: false };
      if (S.mapMeta.bounds) S.geoBounds = S.mapMeta.bounds;
      if (S.mapMeta.cached && S.mapMeta.image_url) {
        await loadMapImageFromUrl(S.mapMeta.image_url);
      }
    } catch (e) {
      if (S.currentBattle && S.currentBattle.id === bid) S.mapMeta = { cached: false };
    }
    if (!S.currentBattle || S.currentBattle.id !== bid) return;
    updateMapUI();
    drawMap();
  }
  async function fetchMapForCurrent() {
    if (!S.mapKey) { toast("当前对局没有地图信息"); return; }
    try {
      loading("正在查询并收录地图底图…");
      const force = !!(S.mapMeta && S.mapMeta.cached);
      const d = await api("POST", "/api/maps/fetch", { map_key: S.mapKey, force });
      loading(false);
      S.mapMeta = d.map || { cached: true };
      if (S.mapMeta.bounds) S.geoBounds = S.mapMeta.bounds;
      if (d.map && d.map.image_url) await loadMapImageFromUrl(d.map.image_url);
      updateMapUI();
      drawMap();
      toast("地图底图已收录：" + mapLabel());
    } catch (e) {
      loading(false);
      toast("地图底图查询收录失败: " + e.message, 4500);
    }
  }
  async function fetchAllMapImages() {
    try {
      loading("正在收录已解析对局的地图底图…");
      const d = await api("POST", "/api/maps/fetch_all", { force: false });
      loading(false);
      const ok = (d.results || []).filter(x => x.cached).length;
      const bad = (d.results || []).filter(x => !x.cached);
      toast(`地图收录完成：成功 ${ok}${bad.length ? "，失败 " + bad.length : ""}`, 4000);
      if (S.currentBattle) await loadMapForBattle();
      setProgress(`地图底图收录：成功 ${ok} / ${(d.results || []).length}${bad.length ? "；失败: " + bad.map(x => x.key).join(", ") : ""}`);
    } catch (e) { loading(false); toast("地图收录失败: " + e.message, 4000); }
  }
  function drawMap() {
    const c = $("#mapCanvas");
    if (!c || !S.currentBattle || !S.mapBounds) return;
    const ctx = c.getContext("2d");
    const dpr = c._dpr || 1;
    const W = c.width / dpr, H = c.height / dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    // background
    const g = ctx.createLinearGradient(0, 0, W, H);
    g.addColorStop(0, "#0a1a2c"); g.addColorStop(0.5, "#081523"); g.addColorStop(1, "#0b1e31");
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    let mapX, mapY;
    const pad = 10;
    if (S.mapImage) {
      ctx.drawImage(S.mapImage, 0, 0, W, H);
      mapX = x => mapPoint(x, 0, W, H)[0];
      mapY = z => mapPoint(0, z, W, H)[1];
      // 10x10 grid aligned with the world bounds: columns 1-10 (bottom), rows A-J (right)
      ctx.strokeStyle = "rgba(210,230,255,.10)"; ctx.lineWidth = 1;
      for (let i = 0; i <= 10; i++) {
        const x = i * W / 10, y = i * H / 10;
        ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke();
      }
      ctx.fillStyle = "rgba(220,235,255,.6)"; ctx.font = "10px sans-serif";
      for (let i = 0; i < 10; i++) {
        ctx.textAlign = "center"; ctx.fillText(String(i + 1), (i + 0.5) * W / 10, H - 4);
        ctx.textAlign = "right"; ctx.fillText("ABCDEFGHIJ"[i], W - 4, (i + 0.5) * H / 10 + 4);
      }
      ctx.textAlign = "start";
      ctx.strokeStyle = "rgba(150,200,245,.35)"; ctx.lineWidth = 1.5;
      ctx.strokeRect(0.75, 0.75, W - 1.5, H - 1.5);
    } else {
      const b = S.mapBounds;
      const scale = Math.min((W - pad * 2) / (b.maxx - b.minx), (H - pad * 2) / (b.maxz - b.minz));
      const cx = (b.minx + b.maxx) / 2, cz = (b.minz + b.maxz) / 2;
      mapX = x => W / 2 + (x - cx) * scale;
      mapY = z => H / 2 + (z - cz) * scale;
      ctx.strokeStyle = "rgba(90,150,210,.12)"; ctx.lineWidth = 1;
      for (let i = 0; i <= 10; i++) {
        const x = pad + i * (W - pad * 2) / 10;
        ctx.beginPath(); ctx.moveTo(x, pad); ctx.lineTo(x, H - pad); ctx.stroke();
        const y = pad + i * (H - pad * 2) / 10;
        ctx.beginPath(); ctx.moveTo(pad, y); ctx.lineTo(W - pad, y); ctx.stroke();
      }
      ctx.strokeStyle = "rgba(100,170,240,.25)"; ctx.lineWidth = 1.5;
      ctx.strokeRect(pad, pad, W - pad * 2, H - pad * 2);
      ctx.fillStyle = "rgba(150,190,235,.34)"; ctx.font = "10px sans-serif";
      ctx.fillText("A", pad + 3, pad + 12);
      ctx.fillText("J", pad + 3, H - pad - 4);
    }
    // capture zones (position, radius, ownership, capture progress)
    const t = S.time;
    const zones = S.currentBattle.zones || [];
    if (zones.length) {
      const gb = geoBounds();
      const spanX = (gb.maxX - gb.minX) || 1, spanZ = (gb.maxZ - gb.minZ) || 1;
      const selfP = selfPlayer(S.currentBattle);
      const recTeam = selfP && selfP.team != null ? selfP.team : 0;
      const enemyTeam = 1 - recTeam;
      for (const z of zones) {
        const st = zoneStateAt(z, t);
        const pt = mapPoint(z.x, z.z, W, H);
        const cx = pt[0], cy = pt[1];
        const rx = Math.max(8, z.radius / spanX * W);
        const ry = Math.max(8, z.radius / spanZ * H);
        const ownerCol = st.team === recTeam ? "#4ea8ff" : (st.team === enemyTeam ? "#ff5d6c" : "#c7d4e8");
        const ownerFill = st.team === recTeam ? "rgba(78,168,255," : (st.team === enemyTeam ? "rgba(255,93,108," : "rgba(190,206,228,");
        ctx.save();
        ctx.beginPath(); ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
        ctx.fillStyle = ownerFill + (st.team === -1 ? "0.06)" : "0.13)");
        ctx.fill();
        ctx.lineWidth = 2.2; ctx.strokeStyle = ownerCol; ctx.globalAlpha = st.team === -1 ? 0.55 : 0.85; ctx.stroke();
        ctx.globalAlpha = 1;
        if (st.both) {
          ctx.setLineDash([5, 4]);
          ctx.strokeStyle = "rgba(255,220,120,.9)"; ctx.lineWidth = 1.6;
          ctx.beginPath(); ctx.ellipse(cx, cy, Math.max(2, rx * 0.84), Math.max(2, ry * 0.84), 0, 0, Math.PI * 2); ctx.stroke();
          ctx.setLineDash([]);
        }
        if (st.progress > 0.004) {
          const invCol = st.invader === recTeam ? "#4ea8ff" : (st.invader === enemyTeam ? "#ff5d6c" : "#d7e2f2");
          ctx.beginPath(); ctx.ellipse(cx, cy, Math.max(2, rx - 5), Math.max(2, ry - 5), 0, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * Math.max(0, Math.min(1, st.progress)));
          ctx.strokeStyle = invCol; ctx.lineWidth = 5; ctx.lineCap = "round"; ctx.stroke();
        }
        const lsize = Math.max(14, Math.min(26, Math.min(rx, ry) * 0.42));
        ctx.font = "bold " + lsize + "px sans-serif";
        ctx.textAlign = "center"; ctx.textBaseline = "middle";
        ctx.lineWidth = 3.5; ctx.strokeStyle = "rgba(4,10,18,.72)";
        ctx.strokeText(z.letter, cx, cy);
        ctx.fillStyle = st.team === -1 ? "rgba(230,239,252,.88)" : "#f3f8ff";
        ctx.fillText(z.letter, cx, cy);
        if (st.both || st.progress > 0.004) {
          const status = st.both ? "争夺中" : ("占领 " + Math.round(st.progress * 100) + "%");
          ctx.font = "10px sans-serif";
          const ly = cy + Math.max(12, Math.min(rx, ry) * 0.32);
          ctx.lineWidth = 2.5; ctx.strokeStyle = "rgba(4,10,18,.65)"; ctx.strokeText(status, cx, ly);
          ctx.fillStyle = st.both ? "#ffe08a" : "#e7f0ff"; ctx.fillText(status, cx, ly);
        }
        ctx.restore();
        ctx.textBaseline = "alphabetic"; ctx.textAlign = "start";
      }
    }
    // ships at time
    const players = (S.currentBattle.players || []).slice().sort((a, b2) => {
      const da = isAliveAt(a, t) ? 1 : 0, db = isAliveAt(b2, t) ? 1 : 0;
      if (da !== db) return da - db;
      return (a.is_self ? 1 : 0) - (b2.is_self ? 1 : 0);
    });
    const visData = (S.currentBattle.players || []).some(p => (p.vis || []).length > 0);
    for (const p of players) {
      const curPos = positionAt(p, t);
      if (!curPos) continue;
      const alive = isAliveAt(p, t);
      let pos = curPos;
      let ghost = false;
      if (alive && !p.is_self && !p.is_ally && visData) {
        const vs = visStateAt(p, t);
        if (!vs.visible) {
          if (vs.lastVisT == null) continue; // not spotted yet: keep hidden
          const lp = positionAt(p, vs.lastVisT);
          if (!lp) continue;
          pos = lp; // last known position while spotted
          ghost = true;
        }
      }
      const x = mapX(pos[1]), y = mapY(pos[2]);
      if (!isFinite(x) || !isFinite(y)) continue;
      const color = ghost ? "#eef2f8" : (!alive ? "#1b1f26" : p.is_self ? "#ffd166" : p.is_ally ? "#4ea8ff" : "#ff5d6c");
      const iconName = shipClassForIcon(p);
      const iconColor = ghost ? "#eef2f8" : (alive ? (p.is_self ? "#ffd166" : p.is_ally ? "#4ea8ff" : "#ff5d6c") : "#1b1f26");
      const icon = iconName ? tintShipIcon(iconName, iconColor) : null;
      const size = p.is_self ? (alive ? 28 : 22) : (alive ? 24 : 19);
      if (p.is_self) {
        ctx.beginPath(); ctx.arc(x, y, size * 0.68, 0, Math.PI * 2);
        ctx.strokeStyle = "rgba(255,209,102,.36)"; ctx.lineWidth = 2; ctx.stroke();
      }
      if (icon) {
        // Game ship-class icon points right (east) at 0°; yaw - 90° is the bow heading on the map.
        const yaw = Number(pos[3]) || 0;
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate((yaw - 90) * Math.PI / 180);
        if (ghost) ctx.globalAlpha = 0.42;
        ctx.drawImage(icon, -size / 2, -size / 2, size, size);
        ctx.restore();
      } else {
        ctx.save();
        if (ghost) ctx.globalAlpha = 0.42;
        ctx.beginPath(); ctx.arc(x, y, alive ? 5.5 : 4, 0, Math.PI * 2);
        ctx.fillStyle = color; ctx.fill();
        ctx.strokeStyle = "rgba(0,0,0,.5)"; ctx.lineWidth = 1; ctx.stroke();
        if (!alive) {
          ctx.strokeStyle = "rgba(180,195,215,.6)"; ctx.lineWidth = 1.3;
          ctx.beginPath(); ctx.moveTo(x - 3, y - 3); ctx.lineTo(x + 3, y + 3);
          ctx.moveTo(x + 3, y - 3); ctx.lineTo(x - 3, y + 3); ctx.stroke();
        }
        ctx.restore();
      }
      // label
      ctx.font = (p.is_self ? "bold 11px" : "10px") + " sans-serif";
      ctx.textAlign = "center";
      const label = p.is_self ? p.name : (p.ship || p.name);
      const tw = ctx.measureText(label).width;
      const labelTop = y + (icon ? size / 2 : 5) + 3;
      ctx.fillStyle = ghost ? "rgba(5,12,22,.32)" : "rgba(5,12,22,.72)";
      ctx.fillRect(x - tw / 2 - 3, labelTop, tw + 6, 13);
      ctx.fillStyle = ghost ? "rgba(232,238,248,.68)" : (alive ? (p.is_self ? "#ffe6a8" : "#d8e6f8") : "#8c9ab0");
      ctx.fillText(label, x, labelTop + 10);
      ctx.textAlign = "start";
    }
    // overlay map name/time
    ctx.fillStyle = "rgba(4,10,18,.65)";
    const title = `${(S.currentBattle.meta || {}).map || ""}  ·  ${fmtTime(t)}`;
    ctx.font = "12px sans-serif";
    ctx.fillRect(14, 12, ctx.measureText(title).width + 14, 24);
    ctx.fillStyle = "#cfe2f8";
    ctx.fillText(title, 20, 28);
  }

  function renderSelfCard() {
    const b = S.currentBattle; if (!b) return;
    const p = selfPlayer(b); const wrap = $("#selfState");
    if (!p) { wrap.innerHTML = ""; return; }
    const t = S.time;
    const hp = hpAt(p, t), maxhp = Number(p.hp_max) || 1;
    const alive = isAliveAt(p, t);
    const pos = positionAt(p, t);
    const pct = Math.max(0, Math.min(100, 100 * hp / maxhp));
    const deadTxt = !alive ? `阵亡 ${fmtTime(p.death_time)} · ${esc(p.death_cause || "")} by ${esc(p.killed_by || "")}` : "存活";
    wrap.innerHTML = `
      <div class="sc-top"><div><span class="sc-name">${esc(p.name)}</span> · <span class="sc-ship">${esc(p.ship)}</span> <span class="hint">${esc(p.ship_code)} T${p.tier || "?"}</span></div><span class="pill ${alive ? "win" : "lose"}">${alive ? "存活" : "阵亡"}</span></div>
      <div class="hpbar ${pct < 35 ? "low" : ""}"><i style="width:${pct}%"></i></div>
      <div class="sc-grid">
        <div><div class="k">当前 HP</div><div class="v">${Math.round(hp)} <span class="hint">/ ${maxhp}</span></div></div>
        <div><div class="k">位置格</div><div class="v">${pos ? gridOf(pos[1], pos[2]) : "-"}</div></div>
        <div><div class="k">全程伤害</div><div class="v">${(p.damage || 0).toLocaleString()} <span class="hint">击杀 ${p.kills || 0}</span></div></div>
      </div>
      <div class="hint" style="margin-left:0;margin-top:6px">${alive ? deadTxt : deadTxt}</div>`;
  }
  function renderStateTable() {
    const b = S.currentBattle; if (!b) return;
    const body = $("#stateBody"); if (!body) return;
    const t = S.time;
    const order = (b.players || []).slice().sort((a, c) => {
      if (a.is_self !== c.is_self) return a.is_self ? -1 : 1;
      if (a.is_ally !== c.is_ally) return a.is_ally ? -1 : 1;
      return (c.damage || 0) - (a.damage || 0);
    });
    const visData = (b.players || []).some(x => (x.vis || []).length > 0);
    body.innerHTML = order.map(p => {
      const hp = hpAt(p, t), maxhp = Number(p.hp_max) || 1;
      const alive = isAliveAt(p, t);
      const pos = positionAt(p, t);
      const pct = Math.max(0, Math.min(100, 100 * hp / maxhp));
      let posTxt = pos ? gridOf(pos[1], pos[2]) : "-";
      if (alive && !p.is_self && !p.is_ally && visData) {
        const vs = visStateAt(p, t);
        if (!vs.visible) {
          if (vs.lastVisT == null) posTxt = "未发现";
          else {
            const lp = positionAt(p, vs.lastVisT);
            posTxt = lp ? gridOf(lp[1], lp[2]) + "（失联）" : "未发现";
          }
        }
      }
      return `<tr class="${p.is_self ? "self-row" : ""} ${p.is_ally ? "ally-row" : "enemy-row"} ${alive ? "" : "dead-row"}">
        <td>${esc(p.name)}${p.is_self ? ' <span class="pill">你</span>' : ""}</td>
        <td>${esc(p.ship)} <span class="hint">${esc(p.ship_code)}</span></td>
        <td><div class="hpbar ${pct < 35 ? "low" : ""}" style="min-width:46px"><i style="width:${pct}%"></i></div><span class="hint" style="margin-left:0">${Math.round(hp)}</span></td>
        <td>${posTxt}</td>
        <td>${alive ? "存活" : "阵亡 " + fmtTime(p.death_time)}</td>
      </tr>`;
    }).join("");
  }
  function renderTimelineEvents() {
    const b = S.currentBattle; const wrap = $("#timelineEvents"); if (!b || !wrap) return;
    if (!b.kills || !b.kills.length) { wrap.innerHTML = '<div class="hint">本局没有击杀事件</div>'; return; }
    wrap.innerHTML = b.kills.map((k, idx) => {
      const kp = (b.players || []).find(p => p.name === k.killer_name);
      return `<div class="tl-event-row" data-t="${k.t}"><b>${fmtTime(k.t)}</b><span class="${kp && kp.is_ally ? "ally" : "enemy"}">${esc(k.killer_name)}</span><span>击沉</span><span class="${kp && kp.is_ally ? "enemy" : "ally"}">${esc(k.victim_name)}</span><span class="hint">${esc(k.cause)}</span></div>`;
    }).join("");
    $$(".tl-event-row", wrap).forEach(el => {
      el.style.cursor = "pointer";
      el.addEventListener("click", () => { pauseIfPlaying(); setTime(Number(el.dataset.t)); });
    });
  }
  function renderTimelineMarks() {
    const b = S.currentBattle; const wrap = $("#timelineMarks"); if (!b || !wrap) return;
    const dur = b.duration || 1;
    let html = "";
    for (const k of b.kills || []) {
      const pct = Math.max(0, Math.min(100, 100 * k.t / dur));
      html += `<div class="tl-kill" style="left:${pct}%" title="${esc(fmtTime(k.t) + " " + k.killer_name + " 击沉 " + k.victim_name)}"></div>`;
    }
    for (const n of b.notes || []) {
      const p1 = Math.max(0, Math.min(100, 100 * n.start / dur));
      const p2 = Math.max(p1 + 0.5, Math.min(100, 100 * n.end / dur));
      html += `<div class="tl-note" data-nid="${esc(n.id)}" style="left:${p1}%;width:${Math.max(0.5, p2 - p1)}%" title="${esc(n.title || "")}"></div>`;
    }
    wrap.innerHTML = html;
    $$(".tl-note", wrap).forEach(el => {
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const n = (b.notes || []).find(x => x.id === el.dataset.nid);
        if (n) { pauseIfPlaying(); S.activeNoteId = n.id; setTime(n.start); renderNotes(); }
      });
    });
  }
  function pauseIfPlaying() { if (S.playing) stopPlay(); }
  function renderNotes() {
    const b = S.currentBattle; const wrap = $("#segmentNotes"); if (!b || !wrap) return;
    const notes = (b.notes || []).slice().sort((a, c) => (a.start || 0) - (c.start || 0));
    if (!notes.length) {
      wrap.innerHTML = '<div class="empty">还没有时段解读。把时间轴拖到感兴趣的时刻，然后点击“解读当前时段”。</div>';
      return;
    }
    wrap.innerHTML = notes.map(n => {
      const active = n.id === S.activeNoteId;
      const src = n.source === "ai" ? `AI${n.model ? " · " + esc(n.model) : ""}` : "本地规则";
      return `<div class="note-card ${active ? "active" : ""}" data-nid="${esc(n.id)}">
        <div class="note-head">
          <div><span class="note-title" data-jump="${n.id}">${esc(n.title || ("时段 " + fmtTime(n.start) + " - " + fmtTime(n.end)))}</span>
            <span class="note-meta">${src} · ${esc(n.created_at || "")}</span></div>
          <div class="note-actions">
            <button class="mini" data-jump="${n.id}">定位</button>
            <button class="mini" data-regen="${n.id}">重新生成</button>
            <button class="mini" data-del="${n.id}">删除</button>
          </div>
        </div>
        <div class="note-body markdown-body">${mdToHtml(n.content || "")}</div>
      </div>`;
    }).join("");
    $$("[data-jump]", wrap).forEach(el => {
      el.addEventListener("click", () => {
        const n = notes.find(x => x.id === el.dataset.jump);
        if (n) { pauseIfPlaying(); S.activeNoteId = n.id; setTime(n.start); renderNotes(); }
      });
    });
    $$("[data-regen]", wrap).forEach(el => {
      el.addEventListener("click", () => regenerateNote(el.dataset.regen));
    });
    $$("[data-del]", wrap).forEach(el => {
      el.addEventListener("click", () => deleteNote(el.dataset.del));
    });
    renderTimelineMarks();
  }
  async function requestSegmentNote(opts) {
    const b = S.currentBattle; if (!b) return;
    try {
      S.segmentBusy = true;
      $("#btnSegmentAI").disabled = true;
      loading(opts.note_id ? "正在重新生成时段解读…" : "正在解读当前时段（如无整局总结会先生成）…");
      const d = await api("POST", `/api/battles/${b.id}/notes`, opts);
      loading(false);
      S.segmentBusy = false;
      $("#btnSegmentAI").disabled = false;
      if (d.created_full_summary) {
        b.summary = Object.assign({}, b.summary, { full: d.created_full_summary });
        renderSummaryTab();
      }
      b.notes = d.notes || [];
      S.activeNoteId = d.note && d.note.id;
      renderNotes();
      renderTimelineMarks();
      if (S.currentItem) { S.currentItem.notes_count = b.notes.length; }
      toast(opts.note_id ? "时段解读已重新生成" : "时段解读已保存并标定到时间轴");
    } catch (e) {
      loading(false); S.segmentBusy = false; $("#btnSegmentAI").disabled = false;
      toast("生成时段解读失败: " + e.message, 4000);
    }
  }
  async function generateSegmentFromInputs() {
    if (!S.currentBattle) { toast("请先选择一局回放"); return; }
    const dur = S.currentBattle.duration || 1;
    let start = Number($("#segStartInput").value), end = Number($("#segEndInput").value);
    if (!isFinite(start) || !isFinite(end) || end <= start) { toast("时间段无效"); return; }
    start = Math.max(0, start); end = Math.min(dur, end);
    await requestSegmentNote({ start, end });
  }
  async function regenerateNote(noteId) {
    const b = S.currentBattle; if (!b) return;
    const n = (b.notes || []).find(x => x.id === noteId);
    if (!n) return;
    if (!confirm("重新生成该时段的解读？会覆盖当前内容。")) return;
    await requestSegmentNote({ start: n.start, end: n.end, note_id: n.id });
  }
  async function deleteNote(noteId) {
    const b = S.currentBattle; if (!b) return;
    if (!confirm("删除这条时段解读？")) return;
    try {
      const d = await api("DELETE", `/api/battles/${b.id}/notes/${noteId}`);
      b.notes = d.notes || [];
      if (S.activeNoteId === noteId) S.activeNoteId = null;
      renderNotes(); renderTimelineMarks();
      toast("已删除");
    } catch (e) { toast("删除失败: " + e.message); }
  }

  // summary tab
  function renderSummaryTab() {
    const b = S.currentBattle; if (!b) return;
    const full = (b.summary || {}).full;
    const contentEl = $("#fullSummary");
    const btn = $("#btnFullAI");
    const metaEl = $("#fullSummaryMeta");
    if (full && full.content) {
      contentEl.innerHTML = mdToHtml(full.content);
      const src = full.source === "ai" ? `AI · ${full.model || ""}` : "本地规则";
      metaEl.textContent = `${src} · ${full.generated_at || ""}`;
      btn.textContent = "重新生成 AI 解读";
    } else {
      contentEl.innerHTML = '<div class="empty">还没有整局总结，点击右上角按钮生成。</div>';
      metaEl.textContent = "";
      btn.textContent = "生成 AI 解读";
    }
    renderScoreboard();
    renderKillTimeline();
  }
  function renderScoreboard() {
    const b = S.currentBattle; const wrap = $("#scoreboard"); if (!b || !wrap) return;
    const players = (b.players || []);
    const groups = { ally: [], enemy: [] };
    for (const p of players) (p.is_ally ? groups.ally : groups.enemy).push(p);
    const renderTeam = (name, isAlly) => {
      const grp = groups[isAlly ? "ally" : "enemy"].slice().sort((a, c) => (c.damage || 0) - (a.damage || 0));
      if (!grp.length) return "";
      return `<div class="team-block ${isAlly ? "ally" : "enemy"}">
        <h4>${name}（${grp.filter(p => p.survived).length}/${grp.length} 存活）</h4>
        <table><thead><tr><th>玩家</th><th>舰船</th><th class="num">伤害</th><th class="num">击杀</th><th class="num">经验</th><th>状态</th></tr></thead><tbody>
        ${grp.map(p => `<tr class="${p.is_self ? "self-row" : ""}">
          <td>${esc(p.name)}${p.is_self ? ' <span class="pill">你</span>' : ""}</td>
          <td>${esc(p.ship)} <span class="hint">${esc(p.ship_code)}</span></td>
          <td class="num">${(p.damage || 0).toLocaleString()}</td>
          <td class="num">${p.kills || 0}</td>
          <td class="num">${p.xp || 0}</td>
          <td>${p.survived ? "存活" : "阵亡 " + fmtTime(p.death_time)}</td>
        </tr>`).join("")}
        </tbody></table></div>`;
    };
    wrap.innerHTML = renderTeam("我方", true) + renderTeam("敌方", false);
  }
  function renderKillTimeline() {
    const b = S.currentBattle; const wrap = $("#killTimeline"); if (!b || !wrap) return;
    if (!b.kills || !b.kills.length) { wrap.innerHTML = '<div class="hint">本局没有击杀事件</div>'; return; }
    wrap.innerHTML = b.kills.map(k => {
      const kp = (b.players || []).find(p => p.name === k.killer_name);
      return `<div class="kill-row" data-t="${k.t}"><span class="kt">${fmtTime(k.t)}</span><span class="${kp && kp.is_ally ? "ka" : "kv"}">${esc(k.killer_name)}</span><span>击沉</span><span class="${kp && kp.is_ally ? "kv" : "ka"}">${esc(k.victim_name)}</span><span class="hint">${esc(k.cause)}</span></div>`;
    }).join("");
    $$(".kill-row", wrap).forEach(el => {
      el.addEventListener("click", () => {
        pauseIfPlaying();
        switchSubtab("live");
        setTime(Number(el.dataset.t));
      });
    });
  }
  async function generateFullSummary() {
    const b = S.currentBattle; if (!b) return;
    const existing = !!(((b.summary || {}).full) || {}).content;
    if (existing && !confirm("确定重新生成整局 AI 总结吗？已有内容会被覆盖。")) return;
    try {
      S.summaryBusy = true;
      $("#btnFullAI").disabled = true;
      loading("正在生成整局总结…（AI 调用可能需要十几秒）");
      const d = await api("POST", `/api/battles/${b.id}/summary`, { force: existing });
      loading(false);
      S.summaryBusy = false;
      $("#btnFullAI").disabled = false;
      b.summary = Object.assign({}, b.summary, { full: d.summary });
      renderSummaryTab();
      renderSingleList();
      if (S.currentItem) { S.currentItem.summary_full = true; S.currentItem.summary_source = d.summary.source; }
      toast("整局总结已生成");
    } catch (e) {
      loading(false); S.summaryBusy = false; $("#btnFullAI").disabled = false;
      toast("生成失败: " + e.message, 4000);
    }
  }

  // ------------------------------------------------------------- profile
  function renderProfileStats() {
    const wrap = $("#profileStats"); if (!wrap) return;
    const st = S.stats;
    if (!st) { wrap.innerHTML = ""; return; }
    const cards = [
      ["收录对局", st.battles],
      ["胜率", st.win_rate == null ? "-" : st.win_rate + "%"],
      ["场均伤害", (st.avg_damage || 0).toLocaleString()],
      ["场均击杀", st.avg_kills == null ? "-" : st.avg_kills],
      ["存活率", st.survival_rate == null ? "-" : st.survival_rate + "%"],
    ];
    let html = cards.map(([k, v]) => `<div class="stat-card"><div class="k">${k}</div><div class="v">${v}</div></div>`).join("");
    html += '<div style="grid-column:1/-1">';
    if (st.by_ship && st.by_ship.length) {
      html += `<div class="section-title">按舰船</div><table class="data-table"><thead><tr><th>舰船</th><th>类型</th><th class="num">场次</th><th class="num">胜率</th><th class="num">场均伤害</th><th class="num">存活率</th></tr></thead><tbody>` +
        st.by_ship.slice(0, 12).map(s => `<tr><td>${esc(s.ship)}</td><td>${esc(s.type || "")}</td><td class="num">${s.battles}</td><td class="num">${s.win_rate}%</td><td class="num">${s.avg_damage.toLocaleString()}</td><td class="num">${s.battles ? Math.round(100 * s.alive / s.battles) : 0}%</td></tr>`).join("") +
        `</tbody></table>`;
    }
    html += "</div>";
    wrap.innerHTML = html;
  }
  function renderProfile() {
    const wrap = $("#profileSummary");
    const meta = $("#profileMeta");
    if (!wrap) return;
    if (S.profile && S.profile.content) {
      wrap.innerHTML = mdToHtml(S.profile.content);
      const cnt = (S.profile.battle_ids || []).length;
      const src = S.profile.source === "ai" ? `AI · ${S.profile.model || ""}` : "本地规则";
      meta.textContent = `${cnt} 局 · ${src} · ${S.profile.generated_at || ""}`;
    } else {
      wrap.innerHTML = '<div class="empty">还没有整体总结。在上方勾选回放（或全选）后点击“生成整体总结”。</div>';
      meta.textContent = "";
    }
    renderProfileStats();
  }

  // ------------------------------------------------------------- chat
  function initChat() {
    S.chatOpen = window.innerWidth >= 1500;
    applyChatState();
    $("#chatToggle").addEventListener("click", () => { S.chatOpen = !S.chatOpen; applyChatState(); });
    $("#chatClear").addEventListener("click", () => {
      S.chatHistory = [];
      renderChatMessages();
    });
    $("#btnRefBattle").addEventListener("click", () => {
      if (!S.currentBattle) { toast("请先选择一局回放"); return; }
      S.chatCtx = { battle_id: S.currentBattle.id, file: S.currentBattle.file, start: null, end: null };
      updateChatContextUI(); toast("已引用当前对局");
    });
    $("#btnRefSegment").addEventListener("click", () => {
      if (!S.currentBattle) { toast("请先选择一局回放"); return; }
      const start = Number($("#segStartInput").value), end = Number($("#segEndInput").value);
      S.chatCtx = { battle_id: S.currentBattle.id, file: S.currentBattle.file, start: start, end: end };
      updateChatContextUI(); toast(`已引用时段 ${fmtTime(start)} - ${fmtTime(end)}`);
    });
    $("#btnClearCtx").addEventListener("click", () => { S.chatCtx = null; updateChatContextUI(); });
    $("#chatSend").addEventListener("click", sendChat);
    $("#chatInput").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); sendChat(); }
    });
    renderChatMessages();
  }
  function applyChatState() {
    const dr = $("#chatDrawer");
    if (S.chatOpen) { dr.classList.remove("collapsed"); document.body.classList.add("chat-open"); }
    else { dr.classList.add("collapsed"); document.body.classList.remove("chat-open"); }
  }
  function updateChatContextUI() {
    const el = $("#chatContext");
    if (!el) return;
    if (!S.chatCtx) { el.textContent = "未引用对局"; return; }
    let s = "引用: " + (S.chatCtx.file || S.chatCtx.battle_id);
    if (S.chatCtx.start != null && S.chatCtx.end != null) s += ` · 时段 ${fmtTime(S.chatCtx.start)} - ${fmtTime(S.chatCtx.end)}`;
    el.textContent = s;
  }
  function renderChatMessages() {
    const wrap = $("#chatMessages");
    if (!wrap) return;
    if (!S.chatHistory.length) {
      wrap.innerHTML = '<div class="chat-msg assistant">你好，我可以读取已生成的单局总结、时段解读和个人统计。你可以在左侧选择回放或时段，然后点击下方“引用当前对局 / 引用当前时段”再提问。</div>';
      return;
    }
    wrap.innerHTML = S.chatHistory.map(m => `<div class="chat-msg ${m.role === "user" ? "user" : "assistant"}">${esc(m.content)}</div>`).join("");
    wrap.scrollTop = wrap.scrollHeight;
  }
  async function sendChat() {
    const inp = $("#chatInput");
    const msg = inp.value.trim();
    if (!msg) return;
    const historyPrior = S.chatHistory.slice(-8).map(x => ({ role: x.role, content: x.content }));
    S.chatHistory.push({ role: "user", content: msg });
    inp.value = "";
    renderChatMessages();
    const btn = $("#chatSend");
    btn.disabled = true;
    // temporary thinking
    const wrap = $("#chatMessages");
    const think = document.createElement("div");
    think.className = "chat-msg assistant";
    think.textContent = "思考中…";
    wrap.appendChild(think); wrap.scrollTop = wrap.scrollHeight;
    try {
      const ctx = S.chatCtx ? { battle_id: S.chatCtx.battle_id, start: S.chatCtx.start, end: S.chatCtx.end } : {};
      const d = await api("POST", "/api/chat", { message: msg, history: historyPrior, context: ctx });
      think.remove();
      S.chatHistory.push({ role: "assistant", content: d.reply || "(无回复)" });
      renderChatMessages();
    } catch (e) {
      think.remove();
      S.chatHistory.push({ role: "assistant", content: "请求失败: " + e.message });
      renderChatMessages();
      toast("对话失败: " + e.message, 4000);
    }
    btn.disabled = false;
  }

  // ------------------------------------------------------------- view/tab switching
  function switchView(name) {
    $$(".tab-btn").forEach(b => b.classList.toggle("active", b.dataset.view === name));
    $$(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + name));
    if (name === "single") {
      setTimeout(() => { resizeCanvas(); drawMap(); }, 30);
    } else {
      loadLibrary();
      loadProfile();
    }
  }
  function switchSubtab(name) {
    $$(".subtab").forEach(b => b.classList.toggle("active", b.dataset.subtab === name));
    $$(".subview").forEach(v => v.classList.toggle("active", v.id === "tab-" + name));
    if (name === "live") setTimeout(() => { resizeCanvas(); drawMap(); }, 20);
  }

  // ------------------------------------------------------------- events/init
  function bindEvents() {
    $$(".tab-btn").forEach(b => b.addEventListener("click", () => switchView(b.dataset.view)));
    $$(".subtab").forEach(b => b.addEventListener("click", () => switchSubtab(b.dataset.subtab)));
    $("#btnSettings").addEventListener("click", openSettings);
    $("#btnCloseSettings").addEventListener("click", () => $("#settingsModal").classList.add("hidden"));
    $("#btnSaveSettings").addEventListener("click", saveSettings);
    $("#settingsModal").addEventListener("click", (ev) => { if (ev.target.id === "settingsModal") $("#settingsModal").classList.add("hidden"); });
    $("#btnAddProvider").addEventListener("click", addProvider);
    $("#btnSetActive").addEventListener("click", setActiveProvider);
    $("#btnTestProvider").addEventListener("click", testProvider);
    $("#btnDeleteProvider").addEventListener("click", deleteProvider);
    $$("[data-preset]").forEach(btn => btn.addEventListener("click", () => applyPreset(btn.dataset.preset)));
    $("#editProviderType").addEventListener("change", () => {
      const p = currentDraftProvider();
      if (p) { p.api_type = $("#editProviderType").value; updateModelSuggestions(p); }
    });
    $("#btnFetchMap").addEventListener("click", fetchMapForCurrent);
    $("#btnFetchMapsAll").addEventListener("click", fetchAllMapImages);
    $("#singleSearch").addEventListener("input", renderSingleList);
    $("#btnRefreshSingle").addEventListener("click", async () => { await loadLibrary(); await loadProfile(); toast("已刷新"); });
    $("#timelineSlider").addEventListener("input", () => { pauseIfPlaying(); setTime(Number($("#timelineSlider").value)); });
    $("#btnPlay").addEventListener("click", togglePlay);
    $("#playSpeed").addEventListener("change", () => { S.speed = Number($("#playSpeed").value) || 1; });
    $("#segStartInput").addEventListener("input", updateSegHint);
    $("#segEndInput").addEventListener("input", updateSegHint);
    $("#btnSegmentAI").addEventListener("click", generateSegmentFromInputs);
    $("#btnFullAI").addEventListener("click", generateFullSummary);
    // library
    $("#singleFolderSelect").addEventListener("change", (ev) => {
      S.singleFolder = ev.target.value;
      renderSingleList();
    });
    $("#libFolderSelect").addEventListener("change", (ev) => {
      S.libFolder = ev.target.value;
      renderLibraryTable();
    });
    $("#libCheckAll").addEventListener("change", (ev) => {
      const items = visibleLibrary();
      if (ev.target.checked) items.forEach(x => S.selectedPaths.add(x.path));
      else items.forEach(x => S.selectedPaths.delete(x.path));
      renderLibraryTable();
    });
    $("#btnSelectAll").addEventListener("click", () => { visibleLibrary().forEach(x => S.selectedPaths.add(x.path)); renderLibraryTable(); });
    $("#btnSelectNone").addEventListener("click", () => { visibleLibrary().forEach(x => S.selectedPaths.delete(x.path)); renderLibraryTable(); });
    $("#btnParseSelected").addEventListener("click", parseSelected);
    $("#btnSummarySelected").addEventListener("click", summarizeSelected);
    $("#btnProfile").addEventListener("click", generateProfileSummary);
    window.addEventListener("resize", () => { resizeCanvas(); drawMap(); });
    if (window.ResizeObserver) {
      const ro = new ResizeObserver(() => { resizeCanvas(); drawMap(); });
      const mw = $(".map-wrap"); if (mw) ro.observe(mw);
    }
  }

  async function init() {
    bindEvents();
    loadShipIcons();
    initChat();
    await loadSettings();
    await loadLibrary();
    await loadProfile();
    // auto-open last battle or first parsed battle
    let targetId = localStorage.getItem("studio_last_battle");
    let item = targetId ? S.library.find(x => x.battle_id === targetId) : null;
    if (!item) item = S.library.find(x => x.parsed && x.battle_id && (x.file || "").includes("大共26W")) || S.library.find(x => x.parsed && x.battle_id);
    if (item && item.battle_id) await openBattle(item.battle_id);
    else renderSingleList();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
