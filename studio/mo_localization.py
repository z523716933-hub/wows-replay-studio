"""Read World of Warships global.mo (zh) for authoritative ship/localization names."""
import glob
import json
import os
import re
import struct

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DESIGN_NAMES_PATH = os.path.join(BASE_DIR, "data", "design_names.json")
_CACHE = {"path": None, "mtime": None, "catalog": {}}
_DESIGN_CACHE = {"mtime": None, "map": {}}


def _po_unquote(s):
    s = s.strip()
    if s.startswith('"') and s.endswith('"'):
        s = s[1:-1]
    try:
        return s.encode("utf-8").decode("unicode_escape").encode("latin1").decode("utf-8")
    except Exception:
        return s.replace('\\n', '\n').replace('\\"', '"').replace('\\\\', '\\')


def parse_po(path):
    """Parse a gettext .po text file into {msgid: msgstr}."""
    lines = open(path, encoding="utf-8-sig", errors="replace").read().splitlines()
    entries = {}
    cur_id = None
    cur_str = None
    mode = None

    def flush():
        nonlocal cur_id, cur_str, mode
        if cur_id is not None:
            entries[cur_id] = cur_str if cur_str is not None else ""
        cur_id = None
        cur_str = None
        mode = None

    for ln in lines:
        if ln.startswith("msgid "):
            flush()
            cur_id = _po_unquote(ln[6:])
            mode = "id"
        elif ln.startswith("msgstr "):
            cur_str = _po_unquote(ln[7:])
            mode = "str"
        elif ln.startswith('"') and mode == "id":
            cur_id += _po_unquote(ln)
        elif ln.startswith('"') and mode == "str":
            cur_str += _po_unquote(ln)
    flush()
    return entries


def design_names():
    """Newer name overrides extracted from the 设计.txt PO localization version."""
    try:
        st = os.stat(DESIGN_NAMES_PATH)
    except OSError:
        return {}
    mt = (st.st_mtime_ns, st.st_size)
    if _DESIGN_CACHE["mtime"] != mt:
        try:
            _DESIGN_CACHE["map"] = json.load(open(DESIGN_NAMES_PATH, encoding="utf-8"))
            _DESIGN_CACHE["mtime"] = mt
        except Exception:
            _DESIGN_CACHE["map"] = {}
    return _DESIGN_CACHE["map"]


def parse_mo(path):
    data = open(path, "rb").read()
    if len(data) < 28:
        return {}
    magic, rev, n, off_orig, off_trans, _hash_size, _hash_off = struct.unpack_from("<7I", data, 0)
    if magic not in (0x950412DE, 0xDE120495):
        return {}
    out = {}
    for i in range(n):
        l1, o1 = struct.unpack_from("<II", data, off_orig + i * 8)
        l2, o2 = struct.unpack_from("<II", data, off_trans + i * 8)
        k = data[o1:o1 + l1]
        v = data[o2:o2 + l2]
        try:
            ks = k.decode("utf-8")
        except Exception:
            try:
                ks = k.decode("gb18030")
            except Exception:
                ks = k.decode("latin1")
        try:
            vs = v.decode("utf-8")
        except Exception:
            try:
                vs = v.decode("gb18030")
            except Exception:
                vs = v.decode("latin1")
        out[ks] = vs
    return out


def _game_locale(game_dir):
    """Read the client's selected locale from preferences.xml (e.g. zh_sg)."""
    try:
        txt = open(os.path.join(game_dir, "preferences.xml"), encoding="utf-8", errors="replace").read()
        m = re.search(r"<locale>\s*([A-Za-z0-9_-]+)\s*</locale>", txt)
        if m:
            return m.group(1).strip()
    except OSError:
        pass
    return None


def candidate_mo_paths():
    paths = []
    env = os.environ.get("WOWS_GLOBAL_MO")
    if env:
        paths.append(env)
    try:
        import ai_service
        cfg = ai_service.load_settings()
        if cfg.get("mo_path"):
            paths.append(cfg["mo_path"])
    except Exception:
        pass
    game_candidates = [
        r"D:\Steam\steamapps\common\World of Warships",
        r"C:\Steam\steamapps\common\World of Warships",
        r"D:\World_of_Warships", r"C:\World_of_Warships",
        r"E:\World_of_Warships", r"E:\Steam\steamapps\common\World of Warships",
    ]
    for g in game_candidates:
        if not os.path.isdir(g):
            continue
        loc = _game_locale(g)
        locales = []
        for lang in [loc, "zh_sg", "zh", "zh_cn", "zh_tw"]:
            if lang and lang not in locales:
                locales.append(lang)
        builds = []
        try:
            for name in os.listdir(os.path.join(g, "bin")):
                if name.isdigit():
                    builds.append((int(name), os.path.join(g, "bin", name)))
        except OSError:
            pass
        for _, bdir in sorted(builds, reverse=True):
            for lang in locales:
                p = os.path.join(bdir, "res", "texts", lang, "LC_MESSAGES", "global.mo")
                if os.path.isfile(p):
                    paths.append(p)
    return paths


def find_mo_path():
    for p in candidate_mo_paths():
        if p and os.path.isfile(p):
            return p
    return None


def catalog():
    p = find_mo_path()
    if not p:
        return {}
    try:
        st = os.stat(p)
    except OSError:
        return {}
    if _CACHE["path"] == p and _CACHE["mtime"] == (st.st_mtime_ns, st.st_size):
        return _CACHE["catalog"]
    cat = parse_mo(p)
    _CACHE.update({"path": p, "mtime": (st.st_mtime_ns, st.st_size), "catalog": cat})
    return cat


def current_mo_path():
    return _CACHE["path"] or find_mo_path()


def lookup_ship(index=None, mo_key=None, fallback=None):
    cat = catalog()
    design = design_names()
    keys = []
    if mo_key:
        keys.append(mo_key)
        if not mo_key.endswith("_FULL"):
            keys.append(mo_key + "_FULL")
    if index:
        idx = str(index).upper()
        keys.extend(["IDS_" + idx, "IDS_" + idx + "_FULL"])
    for k in keys:
        if design.get(k):
            return design[k]
    for k in keys:
        if cat.get(k):
            return cat[k]
    return fallback


def lookup_ids(key, fallback=None):
    return catalog().get(key, fallback)


def build_reverse_name_map():
    """value -> preferred single-level IDS key (for ships whose index is unknown)."""
    cat = catalog()
    rev = {}
    for k, v in cat.items():
        if isinstance(k, str) and k.startswith("IDS_") and k.count("_") == 1 and not k.endswith("_FULL") and len(k) <= 26:
            if isinstance(v, str) and 0 < len(v) <= 40 and "\n" not in v:
                rev.setdefault(v, k)
    return rev
