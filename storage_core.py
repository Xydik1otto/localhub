#!/usr/bin/env python3
"""LocalHub — спільна логіка теки (storage core).

Один реєстр коренів для всіх панелей, яким потрібен пошук моделей/датасетів/ваг:
категорії (weights -> DATA/gguf, datasets -> DATA/datasets, uncensor ->
DATA/uncensor), користувацькі та авто-корені, повний доступ до файлової
системи, швидкий Rust-демон lh-explorer (explorer/) з Python-фолбеком тієї
ж JSON-форми, і автоскан тек із модельними файлами.

Використовують: app_storage (провідник), app_models (ваги по всіх коренях),
app_datasets (DATA/datasets як категорія) — замість власних копій.

Форма запису Entry (спільна для демона і фолбеку):
{"name", "path", "is_dir", "size", "mtime", "ext"}
"""
import json, os, subprocess, time
from pathlib import Path
from urllib.parse import urlencode

import urllib.request as _urlreq

from common import DATA
from json_store import write_json

ROOTS_FILE = DATA / "storage_roots.json"
AUTOSCAN_FILE = DATA / "explorer_autoscan.json"

# kind -> піттека DATA (окреме зберігання для кожного типу вмісту)
CATEGORIES = (("weights", "gguf"), ("datasets", "datasets"), ("uncensor", "uncensor"))
MODEL_EXTS = {"gguf", "safetensors", "ggml", "pt", "bin", "onnx", "ckpt", "pth"}
SKIP_DIRS = {".git", "node_modules", "target", "__pycache__", ".venv", ".cache",
             "venv", "site-packages", ".cargo", ".rustup", ".npm"}

DAEMON_PORT = int(os.environ.get("LH_EXPLORER_PORT", "8097"))
INDEX_TTL = 600
AUTOSCAN_TTL = 6 * 3600
AUTOSCAN_MAX = 24          # стеля авто-коренів
AUTOSCAN_CAP = 200_000     # стеля записів на одну базу скану
_MIN_TOTAL = 100 * 2**20   # тека qualifies: >=2 модельних файлів і >= 100 MiB
_BIG_FILE = 500 * 2**20    # або один файл >= 500 MiB
HOME = Path(os.path.expanduser("~"))
EX_BIN = Path(__file__).resolve().parent / "explorer" / "target" / "release" / (
    "lh-explorer.exe" if os.name == "nt" else "lh-explorer")


# ---------- демон ----------
def _health(timeout=0.4):
    try:
        with _urlreq.urlopen(f"http://127.0.0.1:{DAEMON_PORT}/health", timeout=timeout) as r:
            h = json.loads(r.read().decode("utf-8", "replace"))
            return h if isinstance(h, dict) and h.get("ok") else None
    except Exception:
        return None


def ensure_daemon():
    """Health-проба; якщо демон не живий — спавнить бінар (detached)."""
    h = _health()
    if h or not EX_BIN.is_file():
        return h
    try:
        argv = [str(EX_BIN), "--port", str(DAEMON_PORT),
                "--roots-file", str(ROOTS_FILE), "--home", str(HOME)]
        if os.name == "nt":
            subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=0x08000000)  # detached
        else:
            subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
    except OSError:
        return None
    for _ in range(12):
        time.sleep(0.25)
        h = _health()
        if h:
            return h
    return None


def _ex(route, params=None, post=False, timeout=0.6):
    url = f"http://127.0.0.1:{DAEMON_PORT}{route}"
    if params:
        url += "?" + urlencode(params)
    try:
        req = _urlreq.Request(url, method="POST" if post else "GET")
        with _urlreq.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


# ---------- Python-фолбек (та ж форма, що й у демона) ----------
def _ext(name: str) -> str:
    i = name.rfind(".")
    return name[i + 1:].lower() if i > 0 and i + 1 < len(name) else ""


def _entry(p: Path):
    try:
        st = p.stat()
    except OSError:
        return None
    is_dir = p.is_dir()
    return {"name": p.name, "path": str(p), "is_dir": is_dir,
            "size": 0 if is_dir else int(st.st_size),
            "mtime": int(getattr(st, "st_mtime", 0) or 0),
            "ext": "" if is_dir else _ext(p.name)}


def py_list(path, sort="name", desc=False):
    d = Path(path)
    entries = []
    try:
        for ch in d.iterdir():
            en = _entry(ch)
            if en:
                entries.append(en)
    except OSError:
        return {"path": str(d), "count": 0, "entries": []}
    key = (lambda e: e["size"]) if sort == "size" else \
          (lambda e: e["mtime"]) if sort == "mtime" else \
          (lambda e: e["ext"]) if sort == "ext" else \
          (lambda e: e["name"].lower())
    dirs = [e for e in entries if e["is_dir"]]
    files = [e for e in entries if not e["is_dir"]]
    dirs.sort(key=key, reverse=desc)
    files.sort(key=key, reverse=desc)
    out = dirs + files
    return {"path": str(d), "count": len(out), "entries": out}


def py_walk(roots, max_depth=8, cap=200_000):
    out = []
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        stack = [(root, 0)]
        while stack and len(out) < cap:
            d, depth = stack.pop()
            try:
                kids = list(d.iterdir())
            except OSError:
                continue
            for ch in kids:
                try:
                    is_dir = ch.is_dir()
                except OSError:
                    continue
                if is_dir:
                    if ch.name.startswith(".") or ch.name in SKIP_DIRS:
                        continue
                    if depth + 1 >= max_depth:
                        continue
                    stack.append((ch, depth + 1))
                else:
                    en = _entry(ch)
                    if en:
                        out.append(en)
                        if len(out) >= cap:
                            return out
    return out


def py_search(files, q, ext, limit):
    q = (q or "").strip().lower()
    ext = (ext or "").strip().lstrip(".").lower()
    hits, trunc = [], False
    for e in files:
        if q and q not in e["name"].lower():
            continue
        if ext and e["ext"] != ext:
            continue
        if len(hits) >= limit:
            trunc = True
            break
        hits.append(e)
    return hits, trunc


def py_models(files):
    groups = {}
    for e in files:
        if e["ext"] not in MODEL_EXTS:
            continue
        parent = str(Path(e["path"]).parent)
        g = groups.setdefault(parent, {"dir": parent, "count": 0, "total_size": 0,
                                       "kinds": set(), "samples": []})
        g["count"] += 1
        g["total_size"] += int(e["size"])
        g["kinds"].add(e["ext"])
        if len(g["samples"]) < 5:
            g["samples"].append(e["name"])
    out = []
    for g in groups.values():
        g["kinds"] = sorted(g["kinds"])
        out.append(g)
    out.sort(key=lambda g: (-g["total_size"], g["dir"]))
    return out[:60]


def py_size(root):
    total = files = dirs = 0
    stack = [(Path(root), 0)]
    while stack and files + dirs <= 1_000_000:
        d, depth = stack.pop()
        if depth > 12:
            continue
        try:
            kids = list(d.iterdir())
        except OSError:
            continue
        for ch in kids:
            try:
                if ch.is_dir():
                    dirs += 1
                    stack.append((ch, depth + 1))
                else:
                    files += 1
                    total += int(ch.stat().st_size)
            except OSError:
                continue
    return total, files, dirs


# ---------- уніфікований доступ (демон > фолбек) ----------
def list_dir(path, sort="name", desc=False):
    d = _ex("/list", {"path": str(path), "sort": sort, "desc": "1" if desc else ""})
    if isinstance(d, dict) and isinstance(d.get("entries"), list):
        return d
    return py_list(path, sort, desc)


def tree(path):
    d = _ex("/tree", {"path": str(path)})
    if isinstance(d, dict) and isinstance(d.get("dirs"), list):
        return d
    lst = py_list(path)
    return {"path": lst["path"], "dirs": [e for e in lst["entries"] if e["is_dir"]]}


def _roots_files(cap=120_000):
    out = []
    for r in roots_raw():
        rp = Path(str(r["path"])).expanduser()
        if rp.is_dir():
            out.extend(py_walk([rp], 8, cap - len(out)))
        if len(out) >= cap:
            break
    return out


def search(q, ext="", limit=300):
    d = _ex("/search", {"q": q, "ext": ext, "limit": str(limit)})
    if isinstance(d, dict) and isinstance(d.get("files"), list):
        return d
    hits, trunc = py_search(_roots_files(), q, ext, limit)
    return {"q": q, "count": len(hits), "truncated": trunc, "files": hits}


def models_scan():
    d = _ex("/models")
    if isinstance(d, dict) and isinstance(d.get("dirs"), list):
        return d
    return {"dirs": py_models(_roots_files())}


def size(path):
    d = _ex("/size", {"path": str(path)})
    if isinstance(d, dict) and "size" in d:
        return d
    t, f, dr = py_size(Path(path))
    return {"path": str(path), "size": t, "files": f, "dirs": dr}


def refresh_index():
    _ex("/refresh", post=True, timeout=1.0)


# ---------- корені ----------
def roots_raw():
    """[{name,path,kind}]; kind ∈ weights|datasets|uncensor|user|auto."""
    try:
        data = json.loads(ROOTS_FILE.read_text(encoding="utf-8"))
        out = []
        if isinstance(data, list):
            for it in data:
                if isinstance(it, dict) and str(it.get("path") or "").strip():
                    p = str(it["path"]).strip()
                    name = str(it.get("name") or "").strip() or Path(p).name or "root"
                    kind = str(it.get("kind") or "user").strip() or "user"
                    out.append({"name": name[:40], "path": p, "kind": kind[:12]})
        if out:
            return out
    except (OSError, ValueError):
        pass
    default = ROOTS_FILE.parent / "gguf"
    try:
        default.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    roots = [{"name": default.name, "path": str(default), "kind": "weights"}]
    save_roots(roots)
    return roots


def save_roots(roots):
    write_json(ROOTS_FILE, roots)


def root_paths():
    return [Path(str(r["path"])).expanduser() for r in roots_raw()]


def _resolved(p: Path):
    try:
        return str(p.resolve())
    except (OSError, ValueError):
        return str(p)


def _under(p: Path, root: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def register(path, name="", kind="user"):
    """Додає корінь (mkdir, дедуп). None — дублікат/стика/кап."""
    p = Path(str(path).strip()).expanduser()
    if not str(p):
        return None
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    rs = roots_raw()
    rp = _resolved(p)
    if any(_resolved(Path(str(r["path"])).expanduser()) == rp or r["path"] == rp for r in rs):
        return None
    if kind == "auto" and sum(1 for r in rs if r.get("kind") == "auto") >= AUTOSCAN_MAX:
        return None
    if len(rs) >= 40:
        return None
    entry = {"name": (name.strip() or p.name)[:40], "path": rp, "kind": kind[:12]}
    rs.append(entry)
    save_roots(rs)
    return entry


def unregister(path):
    rs = roots_raw()
    keep = [r for r in rs if r["path"] != str(path)
            and str(Path(str(r["path"])).expanduser()) != str(path)]
    if len(keep) == len(rs):
        return False
    if not keep:
        keep = rs  # останній корінь не зникає
    save_roots(keep)
    return True


def category_dirs():
    """Типові теки категорій — створити і зареєструвати коренями (ідемпотентно)."""
    out = []
    for kind, sub in CATEGORIES:
        d = DATA / sub
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        out.append((kind, d))
        if not any(str(Path(str(r["path"])).expanduser()) == d for r in roots_raw()):
            register(d, name=sub, kind=kind)
    return out


# ---------- автоскан тек із моделями ----------
def scan(base, depth=6, cap=AUTOSCAN_CAP):
    d = _ex("/scan", {"path": str(base), "depth": str(depth), "cap": str(cap)}, timeout=8)
    if isinstance(d, dict) and isinstance(d.get("dirs"), list):
        return d
    files = py_walk([Path(base)], depth, cap)
    return {"path": str(base), "files": len(files), "dirs": py_models(files)}


def _autoscan_state():
    try:
        d = json.loads(AUTOSCAN_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def autoscan(force=False):
    """Автопошук тек із модельними файлами. Бази: home + батьки коренів + DATA +
    каталоги пошуку агента (SEARCH_DIRS). Кваліфіковані теки реєструються
    automatично (kind=auto). Throttle 6 год."""
    st = _autoscan_state()
    now = time.time()
    if not force and now - float(st.get("t0") or 0) < AUTOSCAN_TTL and "dirs" in st:
        return {"dirs": st.get("dirs") or [], "new": st.get("new") or [],
                "files": int(st.get("files") or 0), "cached": True}
    bases, seen = [], set()

    def add(b):
        try:
            bp = Path(str(b)).expanduser()
        except (ValueError, OSError):
            return
        k = str(bp).lower()
        if bp.is_dir() and k not in seen:
            seen.add(k)
            bases.append(bp)

    add(HOME)
    for r in root_paths():
        add(r.parent)
    add(DATA)
    try:
        from app_agent import SEARCH_DIRS as _ag_dirs
        for _d in _ag_dirs:
            add(_d)
    except Exception:
        pass
    found, new, files_total = [], [], 0
    for b in bases:
        d = scan(b, depth=6, cap=AUTOSCAN_CAP)
        files_total += int(d.get("files") or 0)
        cur_roots = roots_raw()
        for slot in d.get("dirs") or []:
            dirp = str(slot.get("dir") or "")
            if not dirp:
                continue
            sz = int(slot.get("total_size") or 0)
            cnt = int(slot.get("count") or 0)
            if not ((cnt >= 2 and sz >= _MIN_TOTAL) or sz >= _BIG_FILE):
                continue
            found.append(slot)
            p = Path(dirp)
            dup = False
            for r in cur_roots:
                rp = Path(str(r["path"])).expanduser()
                if _resolved(p) == _resolved(rp) or _under(p, rp) or _under(rp, p):
                    dup = True
                    break
            if dup:
                continue
            reg = register(p, kind="auto")
            if reg:
                new.append(reg)
                cur_roots.append(reg)
    found.sort(key=lambda s: -int(s.get("total_size") or 0))
    write_json(AUTOSCAN_FILE, {"t0": now, "dirs": found[:60], "new": new,
                               "files": files_total})
    refresh_index()
    return {"dirs": found[:60], "new": new, "files": files_total, "cached": False}
