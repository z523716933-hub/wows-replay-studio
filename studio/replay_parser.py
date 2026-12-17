"""WoWS replay parser for the local replay analyst studio.

Decrypts via replayshark.exe (bundled) and decodes the raw packet stream directly,
so it works for replay builds even when matching game build data is not installed.
"""
import hashlib
import io
import json
import os
import pickle
import re
import struct
import subprocess
import tempfile
import time
import uuid

import mo_localization

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REPLAYS_DIR = os.path.dirname(BASE_DIR)
SHARK_EXE = os.path.join(REPLAYS_DIR, "bin", "replayshark.exe")
DATA_DIR = os.path.join(BASE_DIR, "data")
SHIPS_PATH = os.path.join(DATA_DIR, "ships_min.json")
TMP_DIR = os.path.join(DATA_DIR, "tmp")

CAUSE_MAP = {
    1: "其他",
    2: "副炮",
    3: "鱼雷",
    4: "深水鱼雷",
    5: "空投鱼雷",
    6: "起火",
    7: "撞击",
    8: "炸弹",
    9: "进水",
    10: "副炮",
    11: "飞机",
    12: "火灾",
    13: "防空炮",
    14: "空袭",
    15: "水雷",
    16: "其他",
    17: "AP弹",
    18: "HE弹",
    19: "SAP弹",
    20: "火箭弹",
    21: "炸弹",
    22: "其他",
    28: "航空深弹",
}
CLASS_MAP = {
    "Battleship": ("BB", "战列舰"),
    "Cruiser": ("CA", "巡洋舰"),
    "Destroyer": ("DD", "驱逐舰"),
    "AirCarrier": ("CV", "航空母舰"),
    "Submarine": ("SS", "潜艇"),
}

SHIPS = None


def ships_db():
    global SHIPS
    if SHIPS is None:
        try:
            SHIPS = json.load(open(SHIPS_PATH, encoding="utf-8"))
        except Exception:
            SHIPS = {}
    return SHIPS


_TYPE_BY_CODE = {"SB": "Battleship", "SC": "Cruiser", "SD": "Destroyer", "SA": "AirCarrier", "SS": "Submarine"}
_NATION_BY_CHAR = {
    "A": "usa", "B": "uk", "F": "france", "G": "germany", "H": "netherlands",
    "I": "italy", "J": "japan", "R": "ussr", "S": "spain", "U": "commonwealth",
    "V": "pan_america", "W": "europe", "Z": "pan_asia", "X": "event",
}
_TYPE_CN = {"Battleship": "战列舰", "Cruiser": "巡洋舰", "Destroyer": "驱逐舰", "AirCarrier": "航空母舰", "Submarine": "潜艇"}
_NATION_CN = {"usa": "M系", "germany": "D系", "japan": "R系", "uk": "Y系", "ussr": "S系", "france": "F系", "italy": "I系",
              "pan_asia": "C系", "europe": "E系", "pan_america": "FM系", "netherlands": "HL系", "commonwealth": "CW系",
              "spain": "X系", "event": "特殊"}


def _game_dir_for_data():
    mo_path = mo_localization.current_mo_path()
    if mo_path:
        d = os.path.dirname(os.path.abspath(mo_path))
        while d and os.path.basename(d).lower() != "bin" and os.path.dirname(d) != d:
            d = os.path.dirname(d)
        if d and os.path.basename(d).lower() == "bin":
            g = os.path.dirname(d)
            if os.path.isdir(g):
                return g
    for g in (r"D:\Steam\steamapps\common\World of Warships", r"C:\Steam\steamapps\common\World of Warships",
              r"D:\World_of_Warships", r"C:\World_of_Warships"):
        if os.path.isdir(g):
            return g
    return None


def resolve_unknown_ships(replay_path, ship_ids):
    """Fallback for brand-new ships missing from ships_min.json: ask replayshark's
    game-data resolver for the ship index, then build the entry from global.mo."""
    missing = [str(s) for s in ship_ids if s is not None and str(s) not in ships_db()]
    if not missing or not os.path.isfile(SHARK_EXE) or not os.path.isfile(replay_path):
        return
    game_dir = _game_dir_for_data()
    if not game_dir:
        return
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        p = subprocess.run(
            [SHARK_EXE, "-g", game_dir, "query", "players", "--json", replay_path],
            capture_output=True, timeout=90, creationflags=flags,
        )
        text = p.stdout.decode("utf-8", "replace")
    except Exception:
        return
    db = ships_db()
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        sid = str(row.get("ship_id"))
        if sid not in missing or sid in db:
            continue
        idx = row.get("ship_index") or ""
        typ = _TYPE_BY_CODE.get(idx[2:4]) if len(idx) >= 4 else None
        nation = _NATION_BY_CHAR.get(idx[1]) if len(idx) >= 2 else None
        name = None
        try:
            name = mo_localization.lookup_ids("IDS_" + idx)
        except Exception:
            pass
        name = (name.splitlines()[0] if name else None) or row.get("ship_name") or idx or "未知舰船"
        entry = {
            "name": name, "ba_name": row.get("ship_name") or name, "index": idx or None,
            "mo_key": ("IDS_" + idx) if idx else None, "tier": None, "type": typ,
            "vtype": _TYPE_CN.get(typ, "未知"), "nation": nation,
            "country": _NATION_CN.get(nation, nation or "?"), "hull_health": None,
        }
        db[sid] = entry
        missing.remove(sid)


def ship_info(ship_id):
    s = ships_db().get(str(ship_id))
    if not s:
        return {"name": "未知舰船", "tier": None, "type": None, "vtype": None, "nation": None}
    name = mo_localization.lookup_ship(index=s.get("index"), mo_key=s.get("mo_key"), fallback=s.get("name")) or s.get("name")
    if name != s.get("name"):
        s = dict(s)
        s["name"] = name
    return s


def _json_end(data, pos):
    depth = 0
    i = pos
    in_str = False
    esc = False
    while i < len(data):
        c = data[i]
        if in_str:
            if esc:
                esc = False
            elif c == 0x5C:
                esc = True
            elif c == 0x22:
                in_str = False
        elif c == 0x22:
            in_str = True
        elif c == 0x7B:
            depth += 1
        elif c == 0x7D:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("meta json not terminated")


def read_replay_meta(raw):
    p = raw.find(b'{"matchGroup')
    if p < 0:
        p = raw.find(b"{")
    if p < 0:
        raise ValueError("meta json not found")
    end = _json_end(raw, p)
    return json.loads(raw[p:end].decode("utf-8", "replace"))


def decrypt_replay(replay_path):
    os.makedirs(TMP_DIR, exist_ok=True)
    token = uuid.uuid4().hex
    meta_out = os.path.join(TMP_DIR, token + ".meta.json")
    pkt_out = os.path.join(TMP_DIR, token + ".pkts.bin")
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        p = subprocess.run(
            [SHARK_EXE, "decrypt", "-m", meta_out, "-p", pkt_out, replay_path],
            capture_output=True, timeout=180, creationflags=flags,
        )
        if p.returncode != 0 or not os.path.exists(pkt_out):
            err = p.stderr.decode("utf-8", "replace")[:500]
            raise RuntimeError("replayshark decrypt failed: " + err)
        data = open(pkt_out, "rb").read()
    finally:
        for f in (meta_out, pkt_out):
            try:
                os.remove(f)
            except OSError:
                pass
    return data


class _Dummy:
    def __new__(cls, *a, **k):
        return object.__new__(cls)

    def __init__(self, *a, **k):
        self.args = a


class _SafeUnpickler(pickle.Unpickler):
    def find_class(self, module, name):
        return type("X", (_Dummy,), {})


def _extract_roster(candidate_payloads, names):
    nameset = set(names)
    for payload in candidate_payloads:
        if len(payload) < 1000:
            continue
        offs = []
        st = 0
        while True:
            j = payload.find(b"\x80\x02", st)
            if j < 0:
                break
            offs.append(j)
            st = j + 1
            if len(offs) >= 8:
                break
        for off in offs:
            try:
                obj = _SafeUnpickler(io.BytesIO(payload[off:]), encoding="bytes").load()
            except Exception:
                continue
            if not isinstance(obj, list) or len(obj) != len(names):
                continue
            recs = []
            ok = 0
            for item in obj:
                if not isinstance(item, list):
                    recs = []
                    break
                d = {}
                for kv in item:
                    if isinstance(kv, tuple) and len(kv) == 2 and isinstance(kv[0], int):
                        d[kv[0]] = kv[1]
                nm = None
                for v in d.values():
                    if isinstance(v, bytes):
                        s = v.decode("utf-8", "replace")
                        if s in nameset:
                            nm = s
                            break
                if nm is None:
                    recs = []
                    break
                recs.append((nm, d))
                ok += 1
            if not recs or ok < max(20, len(names) - 4):
                continue
            # entity id is normally avatar_id + 1 (record key 2)
            out = {}
            for nm, d in recs:
                av = d.get(2)
                if isinstance(av, int):
                    out[nm] = {"avatar_id": av, "db_id": d.get(0)}
            if len(out) >= max(20, len(names) - 4):
                return out
    return {}


def _parse_row(v, meta_names):
    n = len(v)
    if n >= 550:
        # 15.10 / 15.11 layout
        d = {
            "damage": v[438] or 0,
            "xp": v[415] or 0,
            "raw_xp": v[416] or 0,
            "spotting": v[424] or 0,
            "potential_art": v[428] or 0,
            "potential_torp": v[429] or 0,
            "damage_ap": v[160] or 0,
            "damage_he": 0,
            "damage_fire": 0,
        }
    else:
        # 15.7 layout (len 538)
        d = {
            "damage": v[426] if n > 426 else 0,
            "xp": v[403] if n > 403 else 0,
            "raw_xp": v[404] if n > 404 else 0,
            "spotting": v[412] if n > 412 else 0,
            "potential_art": v[416] if n > 416 else 0,
            "potential_torp": v[417] if n > 417 else 0,
            "damage_ap": v[155] if n > 155 else 0,
            "damage_he": v[157] if n > 157 else 0,
            "damage_fire": v[176] if n > 176 else 0,
        }
    d.update({
        "db_id": v[0],
        "name": v[1],
        "team": v[6] if n > 6 else 0,
        "ship_id": v[7] if n > 7 else 0,
        "hp_max": v[15] if n > 15 else 0,
        "survived": bool(v[21]) if n > 21 else False,
        "time_lived": v[22] if n > 22 else 0,
        "distance_km": round(v[23], 2) if n > 23 and isinstance(v[23], (int, float)) else 0,
    })
    return d


def _clean_map_name(meta):
    s = meta.get("mapDisplayName") or meta.get("mapName") or ""
    s = re.sub(r"^\d+_", "", str(s))
    return s


def _map_key(meta):
    s = str(meta.get("mapDisplayName") or meta.get("mapName") or "").strip()
    s = s.replace("\\", "/").strip("/")
    if "/" in s:
        s = s.split("/")[-1]
    return s


def _map_name(meta):
    """Localized map name from the game's global.mo (IDS_SPACES/<KEY>), like WoWSP."""
    key = _map_key(meta)
    try:
        v = mo_localization.lookup_ids("IDS_SPACES/" + key.upper())
        if v:
            return v.splitlines()[0]
    except Exception:
        pass
    return _clean_map_name(meta)


def parse_replay(replay_path):
    raw = open(replay_path, "rb").read()
    bid = hashlib.sha1(raw).hexdigest()[:16]
    meta = read_replay_meta(raw)
    vehicles = meta.get("vehicles") or []
    names = [str(v.get("name")) for v in vehicles]
    try:
        resolve_unknown_ships(replay_path, [v.get("shipId") for v in vehicles])
    except Exception:
        pass

    pkt = decrypt_replay(replay_path)
    pos = 0
    positions = {}      # entity -> [[t,x,z,yaw], ...]
    orient_pos = {}     # entity -> [[t,x,z,yaw], ...]
    hp_updates = {}     # entity -> [[t,hp], ...]
    vis_updates = {}    # entity -> [[t,visibilityFlags], ...] (non-zero = spotted by enemy team)
    zones = {}          # entity -> {id,index,letter,x,z,radius,capture_time}
    zone_events = []    # [[t, zone_id, key, value], ...]
    score_events = []   # [[t, team, score], ...]
    raw_kills = []
    roster_candidates = []
    battle_results = None
    max_clock = 0.0
    while pos + 12 <= len(pkt):
        size, typ, clock = struct.unpack_from("<IIf", pkt, pos)
        if pos + 12 + size > len(pkt):
            break
        payload = pkt[pos + 12:pos + 12 + size]
        pos += 12 + size
        if clock > max_clock:
            max_clock = clock
        if typ == 10 and len(payload) >= 45:
            pid, space = struct.unpack_from("<II", payload, 0)
            x, y, z, dx, dy, dz, yaw, pitch, roll = struct.unpack_from("<9f", payload, 8)
            # Placeholder/attach packets can carry ~0 coordinates; ignore them.
            if abs(x) > 0.5 or abs(z) > 0.5:
                positions.setdefault(pid, []).append([round(clock, 2), round(x, 2), round(z, 2), round(yaw * 57.2957795 % 360, 1)])
        elif typ == 44 and len(payload) >= 32:
            pid, parent = struct.unpack_from("<II", payload, 0)
            x, y, z, yaw, pitch, roll = struct.unpack_from("<6f", payload, 8)
            # Some replays emit PlayerOrientation packets for attached objects with
            # x ~= 3e-5, z = 0 (camera/attachment placeholders). They must not be
            # treated as real ship positions (and must not propagate to the parent).
            if abs(x) > 0.5 or abs(z) > 0.5:
                item = [round(clock, 2), round(x, 2), round(z, 2), round(yaw * 57.2957795 % 360, 1)]
                orient_pos.setdefault(pid, []).append(item)
                if parent and parent != pid:
                    orient_pos.setdefault(parent, []).append(item)
        elif typ == 5 and len(payload) >= 126:
            # EntityCreate: InteractiveZone (spec 14) = capture point geometry
            try:
                ent = struct.unpack_from("<I", payload, 0)[0]
                spec = struct.unpack_from("<H", payload, 4)[0]
                if spec == 14 and len(payload) >= 147:
                    zx = struct.unpack_from("<f", payload, 14)[0]
                    zz = struct.unpack_from("<f", payload, 22)[0]
                    zr = struct.unpack_from("<f", payload, 56)[0]
                    zi = payload[125]
                    if 0 <= zi <= 9 and 5 <= zr <= 1000 and abs(zx) <= 5000 and abs(zz) <= 5000:
                        zones[ent] = {
                            "id": ent, "index": int(zi), "letter": chr(65 + zi),
                            "x": round(zx, 2), "z": round(zz, 2), "radius": round(zr, 2),
                            "capture_time": 60.0,
                        }
            except Exception:
                pass
        elif typ == 7 and len(payload) >= 12:
            ent, prop, plen = struct.unpack_from("<III", payload, 0)
            data = payload[12:12 + plen]
            if prop == 28 and plen == 4:
                try:
                    hp = struct.unpack("<f", data)[0]
                    if hp == hp and -1000 <= hp <= 500000:
                        hp_updates.setdefault(ent, []).append([round(clock, 2), round(hp, 1)])
                except Exception:
                    pass
            elif prop == 35 and plen == 4:
                # visibilityFlags: 0 = not spotted, non-zero bitmask = spotted (bits = source)
                try:
                    flags = struct.unpack("<I", data)[0]
                    vis_updates.setdefault(ent, []).append([round(clock, 2), int(flags)])
                except Exception:
                    pass
            elif prop == 0 and plen == 1 and ent in zones:
                # control point owner team (-1 neutral, 0/1 team)
                try:
                    team = struct.unpack("<b", data[:1])[0]
                    zone_events.append([round(clock, 2), ent, "team", int(team)])
                except Exception:
                    pass
        elif typ == 35 and len(payload) >= 12:
            # PropertyUpdate: captureLogic progress / invader flags and team scores
            try:
                ent = struct.unpack_from("<I", payload, 0)[0]
                if ent in zones:
                    if (len(payload) >= 15 and payload[4:8] == b"\x00\x06\x00\x00"
                            and payload[8:10] == b"\x00\xd6" and payload[10] == 0x00):
                        prog = struct.unpack_from("<f", payload, 11)[0]
                        if prog == prog:
                            zone_events.append([round(clock, 2), ent, "progress", round(max(0.0, min(1.0, prog)), 4)])
                    elif payload[4:8] == b"\x00\x03\x00\x00" and payload[8:10] == b"\x00\xd6":
                        kc, vb = payload[10], payload[11]
                        if kc == 0x20:
                            zone_events.append([round(clock, 2), ent, "invader", vb - 256 if vb > 127 else vb])
                        elif kc == 0x40:
                            zone_events.append([round(clock, 2), ent, "both", vb])
                        elif kc == 0x60:
                            zone_events.append([round(clock, 2), ent, "hasInvaders", vb])
                if (len(payload) >= 14 and payload[4:8] == b"\x00\x05\x00\x00"
                        and payload[8:10] == b"\x00\xbc" and payload[10] == 0xf7):
                    team = 0 if payload[11] == 0x90 else (1 if payload[11] == 0xd0 else None)
                    if team is not None:
                        score = struct.unpack_from("<H", payload, 12)[0]
                        score_events.append([round(clock, 2), team, int(score)])
            except Exception:
                pass
        elif typ == 8 and len(payload) >= 12:
            ent, mid, plen = struct.unpack_from("<III", payload, 0)
            if mid == 83 and plen == 12:
                a, b, c = struct.unpack_from("<III", payload, 12)
                # raw order: victim, killer, cause
                raw_kills.append({"t": round(clock, 2), "victim": a, "killer": b, "cause_code": c})
            if plen > 3000 and clock < 150:
                roster_candidates.append(payload)
        elif typ == 34 and len(payload) >= 4:
            try:
                n = struct.unpack_from("<I", payload, 0)[0]
                if 4 + n <= len(payload):
                    battle_results = json.loads(payload[4:4 + n].decode("utf-8", "replace"))
            except Exception:
                pass

    # roster -> entity mapping (avatar_id + 1 == vehicle entity normally)
    roster = _extract_roster(roster_candidates, names)
    known_entities = set(positions.keys()) | set(hp_updates.keys())
    name_to_entity = {}
    for nm, rec in roster.items():
        avatar = rec.get("avatar_id")
        if isinstance(avatar, int):
            name_to_entity[nm] = avatar + 1
    # sanity check; if poor coverage try raw avatar id
    if name_to_entity:
        cov = sum(1 for e in name_to_entity.values() if e in known_entities)
        if cov < max(1, len(name_to_entity) // 2):
            alt = {nm: rec.get("avatar_id") for nm, rec in roster.items() if isinstance(rec.get("avatar_id"), int)}
            cov2 = sum(1 for e in alt.values() if e in known_entities)
            if cov2 > cov:
                name_to_entity = alt

    # BattleResults rows keyed by player name
    row_by_name = {}
    common_list = []
    if battle_results:
        common_list = battle_results.get("commonList") or []
        for key, v in (battle_results.get("playersPublicInfo") or {}).items():
            try:
                r = _parse_row(v, names)
                row_by_name[r["name"]] = r
            except Exception:
                continue

    # Build players from meta vehicles order
    players = []
    ent_to_name = {}
    for v in vehicles:
        nm = str(v.get("name"))
        sid = v.get("shipId")
        si = ship_info(sid)
        r = row_by_name.get(nm, {})
        ent = name_to_entity.get(nm)
        if ent is None:
            # fallback: find entity from kill events? leave None
            ent = None
        team = r.get("team", 1 if v.get("relation") != 2 else 0)
        t = si.get("type")
        code, cn = CLASS_MAP.get(t, ("??", "未知"))
        p = {
            "entity": ent,
            "db_id": r.get("db_id", v.get("id")),
            "name": nm,
            "team": team,
            "is_self": nm == meta.get("playerName"),
            "is_ally": None,
            "ship_id": sid,
            "ship": si.get("name") or str(meta.get("playerVehicle") or ""),
            "ship_type": t,
            "ship_code": code,
            "ship_class_cn": cn,
            "tier": si.get("tier"),
            "nation": si.get("nation"),
            "hp_max": r.get("hp_max") or si.get("hull_health") or 0,
            "damage": r.get("damage", 0),
            "kills": 0,
            "xp": r.get("xp", 0),
            "raw_xp": r.get("raw_xp", 0),
            "spotting": r.get("spotting", 0),
            "potential_art": r.get("potential_art", 0),
            "potential_torp": r.get("potential_torp", 0),
            "potential": (r.get("potential_art", 0) or 0) + (r.get("potential_torp", 0) or 0),
            "damage_ap": r.get("damage_ap", 0),
            "damage_he": r.get("damage_he", 0),
            "damage_fire": r.get("damage_fire", 0),
            "survived": r.get("survived", True),
            "time_lived": r.get("time_lived", 0),
            "distance_km": r.get("distance_km", 0),
            "death_time": None,
            "killer": None,
            "death_cause": None,
            "killed_by": None,
            "track": [],
            "hp": [],
            "vis": [],
        }
        players.append(p)
        if ent is not None:
            ent_to_name[ent] = nm

    # fill unknown entity ids by scanning kills? use roster dict lookup
    for p in players:
        if p["entity"] is None:
            # try match by meta id? leave None
            pass
    # is_ally based on recorder team
    self_p = next((p for p in players if p["is_self"]), None)
    if self_p is None and players:
        self_p = players[0]
        self_p["is_self"] = True
    rec_team = self_p["team"] if self_p else 0
    for p in players:
        p["is_ally"] = (p["team"] == rec_team)

    # kills
    kills = []
    by_entity = {p["entity"]: p for p in players if p["entity"] is not None}
    for k in raw_kills:
        victim = by_entity.get(k["victim"])
        killer = by_entity.get(k["killer"])
        cause = CAUSE_MAP.get(k["cause_code"], "其他(%s)" % k["cause_code"])
        item = {
            "t": k["t"],
            "victim": k["victim"],
            "killer": k["killer"],
            "victim_name": victim["name"] if victim else str(k["victim"]),
            "killer_name": killer["name"] if killer else str(k["killer"]),
            "cause": cause,
        }
        kills.append(item)
        if victim:
            victim["death_time"] = k["t"]
            victim["killed_by"] = item["killer_name"]
            victim["death_cause"] = cause
            victim["survived"] = False
        if killer:
            killer["kills"] += 1
    kills.sort(key=lambda x: x["t"])

    # tracks + hp series
    for p in players:
        ent = p["entity"]
        if ent is None:
            continue
        tr = positions.get(ent) or []
        if not tr:
            tr = list(orient_pos.get(ent, []))
        if not tr:
            # Older builds may report the recording player's own ship only under
            # its avatar id (entity - 1). Never merge it when the entity itself
            # already has a valid track: that id can also carry camera/plane data.
            tr = list(orient_pos.get(ent - 1, []))
        tr = sorted(tr, key=lambda s: s[0])
        # thin to 1 sample per 0.5s if duplicated closely
        clean = []
        last_t = -999
        for s in tr:
            if s[0] - last_t >= 0.3:
                clean.append(s)
                last_t = s[0]
        p["track"] = clean
        hpm = p["hp_max"] or 1
        hp_series = [[0, round(hpm, 1)]]
        for t, hp in sorted(hp_updates.get(ent, []), key=lambda s: s[0]):
            if 0 <= hp <= hpm * 1.5:
                hp_series.append([t, round(hp, 1)])
        if p["death_time"] is not None:
            hp_series.append([p["death_time"], 0])
        # collapse consecutive duplicate hp
        merged = []
        for t, hp in hp_series:
            if merged and merged[-1][1] == hp and t - merged[-1][0] < 5:
                merged[-1][0] = t
            else:
                merged.append([t, hp])
        p["hp"] = merged
        # spotted/visibility change points (collapse consecutive identical flags)
        vclean = []
        for t, flags in sorted(vis_updates.get(ent, []), key=lambda s: s[0]):
            if vclean and vclean[-1][1] == flags:
                continue
            vclean.append([t, flags])
        p["vis"] = vclean

    if max_clock <= 0:
        for p in players:
            for s in p["track"]:
                max_clock = max(max_clock, s[0])
            for s in p["hp"]:
                max_clock = max(max_clock, s[0])
        for k in kills:
            max_clock = max(max_clock, k["t"])
    max_clock = max(max_clock, 1.0)

    # result
    winner_team = common_list[3] if len(common_list) > 3 else None
    played_duration = common_list[8] if len(common_list) > 8 else None
    scenario = common_list[10] if len(common_list) > 10 else meta.get("scenario")
    result = {
        "winner_team": winner_team,
        "recorder_team": rec_team,
        "recorder_won": (winner_team == rec_team) if winner_team is not None else None,
        "played_duration": played_duration,
        "scenario": scenario,
    }
    game_type = meta.get("gameType") or ""
    meta_out = {
        "map": _map_name(meta),
        "map_raw": _map_key(meta),
        "map_key": _map_key(meta),
        "map_en": _clean_map_name(meta),
        "game_type": game_type,
        "match_group": meta.get("matchGroup"),
        "scenario": scenario,
        "game_mode_id": meta.get("gameMode"),
        "date_time": meta.get("dateTime"),
        "recorder": meta.get("playerName"),
        "player_vehicle": meta.get("playerVehicle"),
        "client_version": meta.get("clientVersionFromExe"),
    }
    version = meta.get("clientVersionFromExe") or ""
    score_start = 150 if "domination" in str(scenario or "").lower() else 0
    battle = {
        "id": bid,
        "file": os.path.basename(replay_path),
        "path": os.path.abspath(replay_path),
        "size": len(raw),
        "parsed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "version": version,
        "meta": meta_out,
        "result": result,
        "duration": round(max_clock, 2),
        "players": players,
        "kills": kills,
        "zones": sorted(zones.values(), key=lambda z: z["index"]),
        "zone_events": zone_events,
        "score_events": score_events,
        "score_start": [score_start, score_start],
        "summary": {},
        "notes": [],
    }
    return battle
