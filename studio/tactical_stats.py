"""Historical tactical tendency lookup for the replay studio.

Adapted from the ideas and bundled dataset of wows-stats-box 2.1
(https://github.com/Unfoxfoot/wows-stats-box): for a given map, time, position,
ship class and heading, report how often similar historical situations were
followed by spotting / being spotted / taking damage / dying within a horizon,
with sample sizes and Wilson confidence intervals.

The compact SQLite index is built from the archive's `wows-data/experiences`,
`enemy` and `meta` files; see data/tactical_stats.sqlite.
"""
import math
import os
import sqlite3
import threading

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "data", "tactical_stats.sqlite")
UNITS_PER_KM = 25.0
HORIZONS = (30, 60, 120)

_LOCK = threading.Lock()
_MAP_CACHE = {}
_AVAILABLE = None


def available():
    global _AVAILABLE
    if _AVAILABLE is None:
        _AVAILABLE = os.path.isfile(DB_PATH) and os.path.getsize(DB_PATH) > 10000
    return _AVAILABLE


def _load_map(map_key):
    if not available():
        return []
    key = str(map_key or "").strip()
    with _LOCK:
        if key in _MAP_CACHE:
            return _MAP_CACHE[key]
        rows = []
        try:
            con = sqlite3.connect("file:%s?mode=ro" % DB_PATH, uri=True)
            cur = con.execute(
                "SELECT bid, eid, t, x, z, yaw, cls, s0, f30, d30, f60, d60, f120, d120 "
                "FROM samples WHERE map = ?", (key,))
            rows = cur.fetchall()
            con.close()
        except Exception:
            rows = []
        _MAP_CACHE[key] = rows
        return rows


def wilson(k, n):
    if n <= 0:
        return 0.0, 0.0, 0.0
    p = k / n
    z = 1.96
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return p, max(0.0, centre - half), min(1.0, centre + half)


def query(map_key, t, x=None, z=None, cls=None, yaw=None, horizon=60, time_tol=60,
          km=3.0, yaw_tol=45, min_n=1):
    """Look up historical outcomes for a situation.

    Rows are sampled every 5 seconds from the stats-box experiences; each
    experience is rotated 180° as a mirror candidate (north/south symmetry).
    Returns the same shape as wows-stats-box `retrieve_live.query`.
    """
    map_key = str(map_key or "").strip()
    rows = _load_map(map_key)
    if not rows:
        return {"ok": False, "n": 0, "n_battles": 0, "reason": "没有该地图的历史参考数据"}
    try:
        t = float(t)
        horizon = int(horizon)
        if horizon not in HORIZONS:
            horizon = min(HORIZONS, key=lambda h: abs(h - horizon))
        col = {30: (8, 9), 60: (10, 11), 120: (12, 13)}[horizon]
        if x is None or z is None:
            return {"ok": False, "n": 0, "n_battles": 0, "reason": "缺少位置坐标"}
        qx, qz = float(x), float(z)
        tol = max(0.5, float(km)) * UNITS_PER_KM
        time_tol = max(0.0, float(time_tol))
        use_yaw = yaw is not None and yaw_tol and yaw_tol > 0
        picked = {}
        for row in rows:
            bid, eid, rt, rx, rz, ryaw, rcls, s0, f30, d30, f60, d60, f120, d120 = row
            if cls and rcls != cls:
                continue
            dt = rt - t
            if dt < 0 or dt > time_tol:
                continue
            best = None
            # original and 180° mirrored candidate
            for mx, mz, my in ((rx, rz, ryaw), (-rx, -rz, (ryaw + 180) % 360)):
                dist = math.hypot(mx - qx, mz - qz)
                if dist > tol:
                    continue
                if use_yaw:
                    diff = abs((my - yaw + 180) % 360 - 180)
                    if diff > yaw_tol:
                        continue
                key = (dt, dist)
                if best is None or key < best[0]:
                    best = (key, row)
            if best is None:
                continue
            # one sample per (experience); original and mirrored copy collapse
            prev = picked.get(eid)
            if prev is None or best[0] < prev[0]:
                picked[eid] = best

        n = len(picked)
        if n == 0:
            return {"ok": False, "n": 0, "n_battles": 0,
                    "reason": "附近没有匹配的历史经历", "horizon": horizon, "km": km}
        if min_n and n < min_n:
            return {"ok": False, "n": n, "n_battles": len({v[1][0] for v in picked.values()}),
                    "reason": "样本不足 n=%d" % n, "horizon": horizon, "km": km}

        k_spot = k_self = k_hurt = k_die = 0
        pct_sum = 0.0
        lethal_hits = 0
        battles = set()
        for _key, row in picked.values():
            bid, eid, rt, rx, rz, ryaw, rcls, s0, f30, d30, f60, d60, f120, d120 = row
            flags, dmg = (row[col[0]], row[col[1]])
            battles.add(bid)
            if flags & 1:
                k_spot += 1
            if flags & 2:
                k_self += 1
            if flags & 4:
                k_hurt += 1
            if flags & 8:
                k_die += 1
            pct_sum += dmg
            if dmg >= 30:
                lethal_hits += 1
        lethal_rate = lethal_hits / n
        return {
            "ok": True, "n": n, "n_battles": len(battles),
            "map": map_key, "horizon": horizon, "km": km,
            "yaw_tol": yaw_tol if use_yaw else 0,
            "spot_enemy": wilson(k_spot, n),
            "be_spotted": wilson(k_self, n),
            "damaged": wilson(k_hurt, n),
            "died": wilson(k_die, n),
            "avg_damage_pct": pct_sum / n,
            "lethal": {"rate": lethal_rate, "hits": lethal_hits, "n": n,
                       "threshold": 30.0, "warn": lethal_rate >= 0.5},
        }
    except Exception as e:
        return {"ok": False, "n": 0, "n_battles": 0, "reason": "查询失败: %s" % e}


def format_context(res, label="历史相似局面统计"):
    """Compact Chinese text for prompts / local summaries."""
    if not res or not res.get("ok"):
        reason = (res or {}).get("reason") or "无样本"
        return "%s：暂无可用样本（%s）" % (label, reason)
    def pct(t):
        return "%d%% [%d-%d%%]" % (round(t[0] * 100), round(t[1] * 100), round(t[2] * 100))
    parts = [
        "样本 %d 条/%d 局（%g km 内、未来 %d 秒）" % (res["n"], res["n_battles"], res.get("km", 3.0), res["horizon"]),
        "被点亮 %s" % pct(res["be_spotted"]),
        "发现新敌 %s" % pct(res["spot_enemy"]),
        "受到伤害 %s" % pct(res["damaged"]),
        "阵亡 %s" % pct(res["died"]),
        "平均掉血 %.0f%%" % res.get("avg_damage_pct", 0),
    ]
    if res.get("lethal", {}).get("warn"):
        parts.append("高损血风险(%d%%样本掉血≥30%%)" % round(res["lethal"]["rate"] * 100))
    if res.get("n", 0) < 8:
        parts.append("样本偏少仅供参考")
    return "%s：%s。" % (label, "，".join(parts))
