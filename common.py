#!/usr/bin/env python3
"""LocalHub v2 — спільний каркас: auth, конфіг, хелпери, стилі, layout."""
import base64, hashlib, hmac, html, json, os, re, secrets, socket, subprocess, threading, time
from datetime import datetime, timezone
from contextvars import ContextVar
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n

from data_paths import DATA
from json_store import write_json

HOME = Path.home()
DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
if os.name != 'nt':
    DATA.chmod(0o700)

# версія панелі — єдине джерело правди (app_update реекспортує як APP_VERSION)
PANEL_VERSION = "0.7.1"
PROCESS_T0 = time.time()          # для аптайму в статус-барі

# ---------- крос-платформа ----------
import platform as _platform
import sys as _sys

IS_LINUX = _sys.platform.startswith("linux")
IS_WINDOWS = _sys.platform == "win32"
IS_MAC = _sys.platform == "darwin"
PLATFORM_NAME = {"linux": "Linux", "win32": "Windows", "darwin": "macOS"}.get(
    _sys.platform, _platform.system() or _i18n.tr("sys.unknown_os"))

try:                                  # psutil — опційний, дає портативні метрики
    import psutil as _psutil
except Exception:
    _psutil = None

def mem_info():
    """(всього, зайнято) у байтах — Linux /proc, далі psutil, далі (0, 0)."""
    try:
        m = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v, *_ = line.split(); m[k.rstrip(":")] = int(v)
        return m["MemTotal"] * 1024, (m["MemTotal"] - m["MemAvailable"]) * 1024
    except OSError:
        pass
    if _psutil is not None:
        vm = _psutil.virtual_memory()
        return vm.total, vm.total - vm.available
    return 0, 0

def load_avg():
    """(1, 5, 15) хв або None — os.getloadavg відсутній на Windows."""
    try:
        return os.getloadavg()
    except (AttributeError, OSError):
        return None
AUTH_FILE = DATA / "auth.json"
AUDIT_FILE = DATA / "audit.jsonl"
SERVICES_FILE = DATA / "services.json"
DATASETS_DIR = DATA / "datasets"
DATASETS_DIR.mkdir(exist_ok=True)
KEYS_FILE = HOME / ".ssh" / "authorized_keys"
# IP/SSH-порт сервера читаються з localhub.cfg (поза репозиторієм) або env;
# у коді — нейтральні дефолти, щоб у відкритому репозиторії не було адрес машини.
import configparser as _cp
import ipaddress

def _load_cfg():
    cfg = _cp.ConfigParser()
    for cand in (Path(os.environ.get("LOCALHUB_CFG", "")) if os.environ.get("LOCALHUB_CFG") else None,
                 Path.home() / ".config" / "localhub.cfg"):
        try:
            if cand and cand.exists():
                cfg.read(cand, encoding="utf-8")
                return cfg
        except OSError:
            continue
    return cfg

_cfg = _load_cfg()
HOST_IP = os.environ.get("LOCALHUB_HOST_IP") or _cfg.get("server", "host_ip", fallback="127.0.0.1")
SSH_PORT = os.environ.get("LOCALHUB_SSH_PORT") or _cfg.get("server", "ssh_port", fallback="22")
HOST_LABEL = _cfg.get("server", "label", fallback="local server")
HOST_HOME = Path(_cfg.get("server", "home", fallback=str(Path.home())))
STACKS_DIR = Path(os.environ.get("LOCALHUB_STACKS_DIR") or _cfg.get(
    "server", "stacks_dir", fallback=str(HOST_HOME / "infra"))).expanduser().resolve()
OLLAMA = (os.environ.get("LOCALHUB_OLLAMA_URL") or _cfg.get(
    "server", "ollama_url", fallback="http://127.0.0.1:11434")).rstrip("/")
PROFILE_FILE = DATA / "profile.json"


def server_label():
    try:
        label = json.loads(PROFILE_FILE.read_text(encoding="utf-8")).get("label", "")
        return str(label)[:80] or HOST_LABEL
    except (OSError, ValueError, AttributeError):
        return HOST_LABEL
DISK_PATHS = tuple(p.strip() for p in (os.environ.get('LOCALHUB_DISK_PATHS') or
    _cfg.get('server', 'disk_paths', fallback=Path.home().anchor or '/')).split(',') if p.strip())


class _LocalAddresses:
    def match(self, address):
        try:
            ip = ipaddress.ip_address(address)
            networks = ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8', '::1/128', 'fc00::/7')
            return any(ip in ipaddress.ip_network(n) for n in networks)
        except ValueError:
            return False


LAN_RE = _LocalAddresses()

# білий список рестарту з дашборда; фактичні імена стеків — у localhub.cfg (server.docker_whitelist, через кому)
_whitelist_cfg = [x.strip() for x in (_cfg.get("server", "docker_whitelist", fallback="").split(",")
                                      if _cfg.get("server", "docker_whitelist", fallback="") else [])]
DOCKER_WHITELIST = set(_whitelist_cfg)
KEY_RE = re.compile(r"^(ssh-(ed25519|rsa)|ecdsa-sha2-\S+|sk-(ssh-ed25519|ssh-rsa)@openssh\.com) [A-Za-z0-9+/=]+( \S.*)?$")

# ---------- auth ----------
def read_json_compat(path):
    """Байти -> текст для JSON-файлів користувача: строгий UTF-8; якщо байти
    не валідний UTF-8 — строгий cp1251 (єдина legacy-гіпотеза: до фікса UTF-8
    ensure_ascii=False міг писати кирилицю в cp1251 на Windows). Без вгадувань
    і без замін символів: невідомі cp1251-байти (0x98) і невалідний JSON
    дають виняток, як і раніше. Отримані дані наступний save пише вже в UTF-8
    (міграція без втрати даних)."""
    data = path.read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1251")

AUTH_LOCK = threading.RLock()


def load_auth():
    with AUTH_LOCK:
        return _load_auth_unlocked()


def _load_auth_unlocked():
    if not AUTH_FILE.exists():
        pw = "lh-" + secrets.token_urlsafe(9)
        salt = secrets.token_bytes(16)
        h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000)
        write_json(AUTH_FILE, {"salt": salt.hex(), "hash": h.hex(),
            "fails": 0, "locked_until": 0, "secret": secrets.token_hex(32),
            "setup_required": True}, private=True)
        (DATA / "INITIAL_PASSWORD.txt").write_text(pw + "\n", encoding='utf-8')
        os.chmod(DATA / "INITIAL_PASSWORD.txt", 0o600)
    return json.loads(read_json_compat(AUTH_FILE))

def save_auth(a): write_json(AUTH_FILE, a, private=True)

def check_pw(pw, a):
    return hmac.compare_digest(
        hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(a["salt"]), 200_000).hex(), a["hash"])

def sign(payload, secret):
    return base64.urlsafe_b64encode(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()).decode()

def session_payload(req):
    a = load_auth()
    tok = req.cookies.get("lh_session", "") or req.cookies.get("lh_guest", "")
    if not tok or len(tok) > 8192 or "." not in tok: return {}
    payload, sig = tok.rsplit(".", 1)
    try:
        if not hmac.compare_digest(sign(payload, a["secret"]), sig): return {}
        d = json.loads(base64.urlsafe_b64decode(payload))
        if not isinstance(d, dict) or not float(d.get('exp', 0)) > time.time(): return {}
    except (ValueError, TypeError, UnicodeError):
        return {}
    return d


def session_ok(req):
    d = session_payload(req)
    if not d:
        return False
    # --- multiuser: гості (role=guest) — перевірка доступу за шляхом ---
    if d.get("role") == "guest":
        path = req.url.path
        if path not in ("/users/guest-denied", "/users/guest-login",
                        "/users/login", "/lang") and not path.startswith("/static"):
            allowed, ok_user = d.get("allowed") or [], False
            try:
                for u in json.loads(read_json_compat(DATA / "users.json")).get("users", []):
                    if u.get("name") == d.get("who"):
                        ok_user = bool(u.get("enabled", True))
                        if u.get("allowed") is not None: allowed = u["allowed"]
                        break
            except (OSError, ValueError, AttributeError, TypeError):
                ok_user = False
            if not ok_user:
                raise HTTPException(status_code=303, headers={"Location": "/users/guest-login"})
            if not any(path == p or path.startswith(p.rstrip("/") + "/")
                       for p in (allowed or ["/chat", "/rag"])):
                raise HTTPException(status_code=303, headers={"Location": "/users/guest-denied"})
        return True
    return d.get("who") == "user"

def set_session(resp):
    a = load_auth()
    payload = base64.urlsafe_b64encode(json.dumps({"who": "user", "exp": time.time() + 12 * 3600}).encode()).decode()
    resp.set_cookie("lh_session", f"{payload}.{sign(payload, a['secret'])}", httponly=True, samesite="strict", max_age=12 * 3600)
    return resp

_request_ip = ContextVar('localhub_request_ip', default='?')

def audit(action, detail=""):
    with AUDIT_FILE.open("a") as f:
        f.write(json.dumps({"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            "ip": _request_ip.get(), "action": action, "detail": detail}) + "\n")

def set_ip(req):
    address = req.client.host if req.client else '?'
    _request_ip.set(address)
    return address

# ---------- helpers ----------
def e(s): return html.escape(str(s), quote=True)

def tcp_up(port, host=None):
    try:
        with socket.create_connection((host or HOST_IP, port), timeout=0.7): return True
    except OSError: return False

def gpu_info():
    try:
        out = subprocess.check_output(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total",
                                       "--format=csv,noheader,nounits"], text=True, timeout=5)
        u, mu, mt = [int(x.strip()) for x in out.split(",")]
        return u, mu, mt
    except Exception: return None, None, None

def ollama_api(path, method="GET", body=None, timeout=8):
    try:
        data = json.dumps(body).encode() if body is not None else None
        r = urllib_request(path, method, data, timeout)
        return json.loads(r)
    except Exception: return None

def urllib_request(path, method, data, timeout):
    import urllib.request
    r = urllib.request.Request(OLLAMA + path, data=data, method=method,
                               headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return resp.read()

def run_cmd(cmd, timeout=15):
    try: return subprocess.check_output(cmd, text=True, timeout=timeout, stderr=subprocess.DEVNULL)
    except Exception: return ""

# ---------- легкий TTL-кеш повільних проб (дашборд, /services, /swap) ----------
# Рендери сторінок раніше щоразу платили за послідовні tcp_up (0.7 с на сервіс),
# повний таймаут ollama_api (8 с, коли Ollama відсутня), docker ps (бюджет 8 с)
# і nvidia-smi (5 с). Тут результат проби (включно з невдачею) кешується на TTL,
# а tcp-проби списка сервісів можна ганяти паралельно. Старі tcp_up/ollama_api/
# gpu_info/run_cmd лишаються недоторканими — сумісність для решти модулів.
_probe_cache = {}                                  # ключ -> (час проби, результат)

def _probe_cached(key, ttl, fn):
    """Повертає кешований результат проби або робить свіжу пробу і кешує її."""
    now = time.time()
    hit = _probe_cache.get(key)
    if hit is not None and now - hit[0] < ttl:
        return hit[1]
    val = fn()
    _probe_cache[key] = (now, val)
    return val

def tcp_up_cached(port, ttl=8, host=None):
    """tcp_up з TTL-кешем: повторний рендер у межах TTL не стукає в мережу."""
    return _probe_cached(("tcp", host, port), ttl, lambda: tcp_up(port, host))

def ollama_models_cached(ttl=10):
    """Список моделей Ollama для рендерів: короткий таймаут і TTL-кеш результату."""
    return _probe_cached("ollama_tags", ttl, lambda: ollama_api("/api/tags", timeout=2))

def gpu_info_cached(ttl=5):
    """gpu_info з TTL-кешем: /swap викликає його двічі, nvidia-smi може висіти до 5 с."""
    return _probe_cached("gpu", ttl, gpu_info)

def docker_ps_cached(ttl=10):
    """Кешований docker ps (ім'я|статус) для рендерів — бюджет 8 с не платиться щоразу."""
    return _probe_cached("docker_ps", ttl,
                         lambda: run_cmd(["docker", "ps", "--format", "{{.Names}}|{{.Status}}"], 8))

def fmt_size(b): return f"{b/2**30:.1f} {_i18n.tr('unit.gb')}"

DEFAULT_SERVICES = []


def get_services():
    if not SERVICES_FILE.exists():
        SERVICES_FILE.write_text(json.dumps(DEFAULT_SERVICES, ensure_ascii=False, indent=1), encoding='utf-8')
    return json.loads(read_json_compat(SERVICES_FILE))

def save_services(lst): write_json(SERVICES_FILE, lst)

# ---------- UI ----------
CSS = """
:root{--bg:#15181c;--side:#191d22;--card:#1e232a;--bord:#2e3540;--tx:#dadee4;--mut:#98a0ad;--acc:#7f9cc4;--ok:#5aa874;--bad:#d06a63;--warn:#cfa54e;--side-w:192px;--sbar-h:calc(1.28rem + 11px)}
/* --side-w: sidebar width; .side width and .sbar offset both read it; _DRAG_JS rewrites it on drag */
html{font-size:15px}
*{box-sizing:border-box}
@font-face{font-family:Inter;font-style:normal;font-weight:400;font-display:swap;src:url(/fonts/inter-400-cyrillic.woff2) format('woff2');unicode-range:U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116}
@font-face{font-family:Inter;font-style:normal;font-weight:400;font-display:swap;src:url(/fonts/inter-400-latin.woff2) format('woff2');unicode-range:U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+2000-206F,U+20AC,U+2122,U+2212,U+2215,U+FEFF,U+FFFD}
@font-face{font-family:Inter;font-style:normal;font-weight:600;font-display:swap;src:url(/fonts/inter-600-cyrillic.woff2) format('woff2');unicode-range:U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116}
@font-face{font-family:Inter;font-style:normal;font-weight:600;font-display:swap;src:url(/fonts/inter-600-latin.woff2) format('woff2');unicode-range:U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+2000-206F,U+20AC,U+2122,U+2212,U+2215,U+FEFF,U+FFFD}
body{background:var(--bg);color:var(--tx);font:1rem/1.6 Inter,'Segoe UI',system-ui,Roboto,'Helvetica Neue',Arial,sans-serif;margin:0;display:flex;-webkit-font-smoothing:antialiased}
a{color:var(--acc);text-decoration:none}a:hover{color:#93a7c4}a:visited{color:#93a7c4}
.side{width:var(--side-w,192px);flex-shrink:0;align-self:flex-start;background:var(--side);border-right:1px solid var(--bord);padding:18px 12px;position:sticky;top:0;height:100vh;height:100dvh;overflow-y:auto;overflow-x:hidden;scrollbar-width:thin;scrollbar-color:#333b4c transparent}
.side::-webkit-scrollbar{width:6px}
.side::-webkit-scrollbar-thumb{background:#333b4c;border-radius:3px}
.side::-webkit-scrollbar-track{background:transparent}
.side .logo{flex-shrink:0}
.side form{flex-shrink:0}
.logo{font-size:1.1333rem;font-weight:600;margin:2px 6px 16px}
.logo small{display:block;color:var(--mut);font-size:0.7333rem;font-weight:400}
.nav{display:block;padding:6px 10px;padding-inline-start:24px;border-radius:8px;color:var(--tx);margin-bottom:1px;font-size:0.9rem;overflow-wrap:anywhere}
.nav:hover{background:#1b2029;text-decoration:none}
.nav.on{background:#2b3545;color:#f0f3f8}
.nav .ic{display:inline-block;width:20px;text-align:center}
.navgroup{margin-bottom:2px}
.navgroup>summary{cursor:pointer;list-style:none;padding:7px 10px;color:var(--mut);font-size:0.7667rem;font-weight:600;text-transform:uppercase;letter-spacing:.4px;border-radius:8px;user-select:none;overflow-wrap:anywhere}
.navgroup>summary::-webkit-details-marker{display:none}
.navgroup>summary::before{content:"▸";display:inline-block;width:12px;transition:transform .12s}
.navgroup[open]>summary::before{transform:rotate(90deg)}
.navgroup>summary:hover{background:#1b2029;color:#c9d1e0}
.side .foot{margin-top:18px;padding:8px 12px;color:var(--mut);font-size:0.7667rem;border-top:1px solid var(--bord)}
.sidegrip{position:absolute;top:0;bottom:0;right:0;width:12px;touch-action:none;cursor:col-resize;z-index:5}
.skiplink{position:absolute;inset-inline-start:-9999px;top:0;z-index:60;padding:8px 14px;background:var(--acc);color:#fff;border-radius:0 0 8px 0;font-size:0.9333rem}
.skiplink:focus{inset-inline-start:0}
body.dragging{cursor:col-resize;user-select:none}
main{flex:1;padding:22px 26px;max-width:1150px;min-width:0}
.row>.card{min-width:0}
h1{font-size:1.4rem;margin:0 0 2px}
h2{font-size:1.0333rem;margin:26px 0 4px;color:#aab3c5}
.sub{color:var(--mut);font-size:0.8333rem;margin:0 0 14px}
.row{display:flex;gap:12px;flex-wrap:wrap}
.card{background:var(--card);border:1px solid var(--bord);border-radius:12px;padding:14px 16px}
.card:has(table){overflow-x:auto}
.stat{flex:1;min-width:170px}
.stat a{color:inherit;text-decoration:none;display:block}
.stat .v{font-size:1.4rem;font-weight:600}
.stat .l{color:var(--mut);font-size:0.8rem}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-inline-end:7px}
.up{background:var(--ok)}.down{background:var(--bad)}
.off{background:#565f6e}
.kv{display:flex;justify-content:space-between;gap:14px;border-bottom:1px solid #212734;padding:6px 2px;font-size:0.9rem}
.kv:last-child{border-bottom:none}
.bar{height:7px;background:#242a36;border-radius:4px;overflow:hidden;margin:5px 0}
.bar i{display:block;height:100%;background:var(--acc)}
.bar.g i{background:var(--ok)}.bar.w i{background:var(--warn)}.bar.b i{background:var(--bad)}
input,button,select,textarea{font:inherit;border-radius:9px;border:1px solid #3a424f;background:#232830;color:var(--tx);padding:9px 12px}
textarea{width:100%}
button{cursor:pointer;background:#3a4a63;border-color:#4a5d7d;color:#eaf0f8}button:hover{background:#425570}
button.gray{background:#272d36;border-color:#3a424f;color:#c9cfd9}
button.danger{background:#5a3030;border-color:#6d3a3a;color:#f0d4d2}
button:disabled{opacity:.45;cursor:default}
table{border-collapse:collapse;width:100%;font-size:0.9rem}
td,th{border-bottom:1px solid #212734;padding:7px 9px;text-align:start;vertical-align:top}
th{color:var(--mut);font-weight:500;font-size:0.8333rem}
.badge{display:inline-block;padding:1px 9px;border-radius:20px;font-size:0.7667rem;background:#232a37;color:#aeb7c6}
.badge.ok{background:#1e3527;color:#7cc792}.badge.warn{background:#3a3018;color:#d8b866}.badge.bad{background:#3d2323;color:#dd8a84}
[data-tip]{position:relative;cursor:help}
[data-tip]:hover::after{content:attr(data-tip);position:absolute;inset-inline-start:0;top:calc(100% + 6px);z-index:9;background:#262c36;border:1px solid #3a424f;color:#dadee4;padding:7px 10px;border-radius:8px;font-size:0.8rem;width:280px;white-space:normal;box-shadow:0 6px 24px rgba(0,0,0,.4)}
.mut{color:var(--mut)}.err{color:var(--bad)}.ok{color:var(--ok)}
form.inline{display:inline}
.top-note{background:#20242c;border:1px solid #3a424f;border-radius:10px;padding:10px 14px;margin:10px 0 0}
pre{background:#191d23;border:1px solid #2e3540;border-radius:8px;padding:8px 10px;overflow-x:auto}
.mrow{display:flex;align-items:center;gap:12px;padding:13px 12px;border-bottom:1px solid #262c36;color:var(--tx);text-decoration:none;font-size:1rem}
.mrow:last-child{border-bottom:none}
.mrow:hover{background:#232932;text-decoration:none}
.mrow .ic{width:24px;text-align:center;color:var(--mut)}
.mrow .arr{margin-inline-start:auto;color:var(--mut)}
.gname{color:var(--mut);font-size:0.7667rem;text-transform:uppercase;letter-spacing:.4px;padding:8px 12px 4px;font-weight:600}
@media(max-width:1200px){main{padding:18px}.grid{grid-template-columns:repeat(auto-fill,minmax(200px,1fr))}}
@media(max-width:820px){body{flex-direction:column}.side{display:none}main{padding:14px 14px 74px}.card{overflow-x:auto}.tabs{display:flex}.row{gap:10px}.card{padding:12px}td,th{padding:9px 8px}input,button,select,textarea{min-height:42px;font-size:1.0333rem}.stat .v{font-size:1.2667rem}}
@media(max-width:820px){.tabs{position:fixed;left:0;right:0;bottom:0;z-index:50;background:#191d22;border-top:1px solid var(--bord);padding:4px 4px calc(4px + env(safe-area-inset-bottom));justify-content:space-around}
.tab{display:flex;flex-direction:column;align-items:center;gap:1px;color:var(--mut);font-size:0.7rem;padding:6px 10px;border-radius:9px;min-width:56px;text-decoration:none}
.tab .ic{font-size:1.1333rem}
.tab.on{color:#eaf0f8;background:#262d38}}
@media(min-width:821px){.tabs{display:none}}
@media(max-width:820px){main{max-width:100%}}
/* статус-бар версії (тільки десктоп; на мобілці внизу таб-бар) */
.sbar{position:fixed;left:var(--side-w,192px);right:0;bottom:0;z-index:40;display:flex;justify-content:space-between;align-items:center;gap:14px;background:#191d22;border-top:1px solid var(--bord);padding:5px 16px;font-size:0.8rem;color:var(--mut);overflow:hidden;white-space:nowrap}
.sbar b{color:var(--tx);font-weight:600}
.sbar a{color:var(--warn)}
.sbar .warn{color:var(--warn)}
.sbar .acc-bar{position:absolute;left:0;right:0;bottom:0;height:2px;background:var(--warn)}
.toast{position:fixed;inset-inline-end:18px;bottom:58px;z-index:60;background:#232830;border:1px solid #4a5d7d;border-radius:12px;padding:12px 14px;max-width:320px;box-shadow:0 8px 30px rgba(0,0,0,.5);font-size:0.9rem;line-height:1.5}
.toast .tbtns{display:flex;gap:8px;margin-top:10px}
.toast button{padding:6px 12px;font-size:0.8667rem}
@media(min-width:821px){main{padding-bottom:52px}}
@media(max-width:820px){.sbar{display:none}.toast{bottom:86px}}
@media(max-width:480px){.stat{min-width:100%}.grid{grid-template-columns:1fr}input[type=text],input[type=password],input[type=number],input[type=email],textarea,select{width:100%!important;min-width:0}.kv{flex-wrap:wrap}.row{flex-direction:column}h1{font-size:1.2667rem}}

/* Physical placement matches Left/Right in every locale. */
.sidegrip:focus-visible{outline:2px solid var(--acc);outline-offset:-2px}
@media(min-width:821px){
 html[dir=rtl] body{flex-direction:row-reverse}
 body[data-side=right]{flex-direction:row-reverse}
 html[dir=rtl] body[data-side=right]{flex-direction:row}
 body[data-side=right] .side{border-right:0;border-left:1px solid var(--bord)}
 body[data-side=right] .sidegrip{left:0;right:auto}
 body[data-side=right] .sbar{left:0;right:var(--side-w,192px)}
 body[data-side=right] .toast{left:18px;right:auto}
 body[data-sbar=top]{padding-top:var(--sbar-h)}
 body[data-sbar=top] .sbar{top:0;bottom:auto;border-top:0;border-bottom:1px solid var(--bord)}
 body[data-sbar=top] .side{top:var(--sbar-h);height:calc(100vh - var(--sbar-h));height:calc(100dvh - var(--sbar-h))}
 body[data-sbar=top] .sbar .acc-bar{top:0;bottom:auto}
 body[data-sbar=top] .toast{bottom:18px}
}
@media(max-width:820px){
 .tab{flex:1;min-width:0;max-width:20%;padding:8px 4px;min-height:44px;text-align:center;justify-content:center;line-height:1.25;overflow-wrap:anywhere}
 main{padding-bottom:calc(5rem + env(safe-area-inset-bottom))}
}
"""

# Розділи меню: заголовок (ключ i18n) -> [(посилання, ключ назви, іконка), ...]
# — іконки порожні: вигляд без смайлів/піктограм, тільки текст
# (іконковий слот лишено для сумісності)
NAV_GROUPS = [
    ("nav.group_main", [("/", "nav.dash", ""), ("/services", "nav.services", ""),
                        ("/disks", "nav.disks", ""), ("/uptime", "nav.uptime", ""),
                        ("/stats", "nav.stats", ""), ("/console", "nav.console", "")]),
    ("nav.group_ai_models", [("/models", "nav.models", ""), ("/storage", "nav.storage", ""),
                             ("/catalog", "nav.catalog", ""), ("/datasets", "nav.datasets", ""),
                             ("/usage", "nav.usage", "")]),
    ("nav.group_ai_lab", [("/forge", "nav.forge", ""), ("/uncensor", "nav.uncensor", ""),
                          ("/qwen", "nav.qwen", ""), ("/swap", "nav.swap", ""),
                          ("/bench", "nav.bench", "")]),
    ("nav.group_ai_chat", [("/chat", "nav.chat", ""), ("/rag", "nav.rag", ""),
                            ("/apigw", "nav.apigw", ""), ("/genlog", "nav.genlog", ""),
                            ("/agent", "agent.nav", "")]),
    ("nav.group_data", [("/install", "nav.install", ""),
                        ("/service-updates", "nav.service_updates", ""),
                        ("/updates", "nav.updates", ""), ("/backup", "nav.backup", ""),
                        ("/offsite", "nav.offsite", "")]),
    ("nav.group_access", [("/keys", "nav.keys", ""), ("/security", "nav.security", ""),
                          ("/bots", "nav.bots", ""), ("/creds", "nav.creds", ""),
                          ("/audit", "nav.audit", ""), ("/users", "nav.users", "")]),
    ("nav.group_infra", [("/proxy", "nav.proxy", ""), ("/composer", "nav.composer", ""),
                         ("/docker", "nav.docker", ""), ("/alerts", "nav.alerts", ""),
                         ("/notify", "nav.notify", "")]),
    ("nav.group_panel", [("/settings", "nav.settings", ""), ("/bugs", "nav.bugs", ""),
                         ("/look", "nav.look", ""), ("/updates/panel", "nav.panel_updates", ""),
                         ("/pwa", "nav.pwa", ""), ("/docs", "nav.docs", "")]),
]

def _flat_nav():
    return [it for _g, items in NAV_GROUPS for it in items]

NAV = _flat_nav()  # сумісність: плаский список для старих імпортів

_NAV_KEYS = {"/": "nav.dash", "/models": "nav.models", "/catalog": "nav.catalog",
             "/datasets": "nav.datasets", "/services": "nav.services", "/install": "nav.install",
             "/keys": "nav.keys", "/security": "nav.security", "/audit": "nav.audit",
             "/settings": "nav.settings", "/bench": "nav.bench", "/alerts": "nav.alerts",
             "/backup": "nav.backup", "/stats": "nav.stats", "/updates": "nav.updates",
             "/bots": "nav.bots", "/updates/panel": "nav.panel_updates", "/uptime": "nav.uptime",
             "/disks": "nav.disks", "/swap": "nav.swap", "/apigw": "nav.apigw",
             "/service-updates": "nav.service_updates", "/chat": "nav.chat", "/rag": "nav.rag",
    "/agent": "agent.nav",
             "/console": "nav.console", "/genlog": "nav.genlog", "/menu": "nav.menu",
             "/creds": "nav.creds", "/docker": "nav.docker",
             "/notify": "nav.notify", "/usage": "nav.usage", "/proxy": "nav.proxy",
             "/users": "nav.users", "/composer": "nav.composer", "/pwa": "nav.pwa",
             "/offsite": "nav.offsite", "/bugs": "nav.bugs", "/look": "nav.look",
             "/uncensor": "nav.uncensor", "/qwen": "nav.qwen",
             "/forge": "nav.forge", "/storage": "nav.storage"}

# текстові значення у файлах даних (services.json тощо): відомі uk-рядки ->
# ключі i18n; невідоме (користувацький текст) проходить без перекладу
_TXT_KEYS = {
    "Панель керування": "svc.group.panel", "ШІ": "svc.group.ai", "Моніторинг": "svc.group.mon",
    "Система, диски, сервіси, оновлення": "svc.cockpit.desc", "Docker-стеки": "svc.dockge.desc",
    "Чат з локальними моделями": "svc.openwebui.desc", "Дашборд сервісів": "svc.homepage.desc",
    "Керування базами даних": "svc.cloudbeaver.desc", "DNS, блокування реклами": "svc.adguard.desc",
    "CPU/RAM/GPU/мережа": "svc.glances.desc", "OpenAI-сумісний API": "svc.ollama.desc",
    "Ця панель": "svc.localhub.desc",
}

def tr_maybe(v, lang=None):
    """Значення з даних: переклад за відомим uk-рядком, інакше — як є."""
    if not isinstance(v, str) or not v:
        return v
    key = _TXT_KEYS.get(v)
    return _i18n.tr(key, lang) if key else v

def nav_group_label(gkey, lang=None):
    """Заголовок розділу меню: у NAV_GROUPS групи носять ключ i18n напряму."""
    return _i18n.tr(gkey, lang)

LANGS_UI = lambda lang: "".join(f"<option value='{c}'{' selected' if c == lang else ''}>{_i18n.NAMES[c]}</option>"
                   for c in _i18n.SUPPORTED)

# ---- статус-бар: версія/аптайм/стан оновлень ----
def _rel_state() -> dict:
    """Стан останньої перевірки релізів (пише app_release) — без імпорту модуля."""
    try:
        d = json.loads(read_json_compat(DATA / "release_check.json"))
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    return {}

def _uptime_str() -> str:
    s = int(time.time() - PROCESS_T0)
    d, r = divmod(s, 86400); h, r = divmod(r, 3600); m = r // 60
    lang = _i18n._user_lang()
    if d: return _i18n.tr("time.d_h", lang).format(d=d, h=h)
    if h: return _i18n.tr("time.h_m", lang).format(h=h, m=m)
    return _i18n.tr("time.m_only", lang).format(m=m)

# JS попапа оновлення: {} у коді — тому %(-стиль), не f-рядок
_UPD_JS = """<script>(async function(){
 var Q="%(q)s",Y="%(yes)s",L="%(later)s",NET=%(net)s;
 try{
  var r=await fetch('/updates/panel/state',{credentials:'same-origin'});
  if(!r.ok)return;var s=await r.json();
  if(!s||!s.tag)return;
  var el=document.getElementById('sbupd');
  if(el&&s.newer){var a=document.createElement("a");a.href="/updates/panel";a.textContent="# "+s.tag+" · "+%(upd)s;el.textContent="";el.appendChild(a);}
  var lp=null;try{lp=localStorage.getItem('lh_upd_later')}catch(e){}
  if(s.newer&&(!lp||+lp<Date.now())){
   var t=document.createElement('div');t.className='toast';
   var h=document.createElement('div');h.innerHTML='<b>'+%(title)s+'</b>';
   var p=document.createElement('div');p.textContent=Q.replace('{tag}',s.tag);
   var b=document.createElement('div');b.className='tbtns';
   var y=document.createElement('button');y.textContent=Y;
   var n=document.createElement('button');n.className='gray';n.textContent=L;
   b.appendChild(y);b.appendChild(n);t.appendChild(h);t.appendChild(p);t.appendChild(b);document.body.appendChild(t);
   n.onclick=function(){try{localStorage.setItem('lh_upd_later',String(Date.now()+86400000))}catch(e){};t.remove()};
   y.onclick=function(){y.disabled=true;
    fetch('/updates/panel/apply',{method:'POST',credentials:'same-origin',
     headers:{'Content-Type':'application/x-www-form-urlencoded'},
     body:'tag='+encodeURIComponent(s.tag)})
     .then(function(r){location.href=(r.redirected&&r.url)?r.url:'/updates/panel';})
     .catch(function(){y.disabled=false;
      var m=document.createElement('div');m.className='err';m.textContent=NET;p.appendChild(m);});};
  }
 }catch(e){}
})();</script>"""

def _statusbar(lang) -> str:
    st = _rel_state()
    tag = st.get("tag_name", "")
    checked = st.get("checked", "")
    upd = ""
    if tag:
        if st.get("newer"):
            upd = f"<span class='warn'># {e(tag)} · {_i18n.tr('sb.update', lang)}</span>"
        else:
            upd = f"# {e(tag)} · {e(checked) if checked else _i18n.tr('sb.noverify', lang)}"
    js_vals = {"q": _i18n.tr("upd.q", lang), "yes": _i18n.tr("upd.yes", lang),
               "later": _i18n.tr("upd.later", lang),
               "upd": json.dumps(_i18n.tr("sb.update", lang), ensure_ascii=False),
               "title": json.dumps(_i18n.tr("upd.title", lang), ensure_ascii=False),
               "net": json.dumps(_i18n.tr("ui.net_err", lang), ensure_ascii=False)}
    bar = "<span class='acc-bar'></span>" if st.get("newer") else ""
    return (f"<footer class='sbar'>{bar}"
            f"<span class='sb-l'><b>v{e(PANEL_VERSION)}</b> · {'beta' if '-' in PANEL_VERSION else _i18n.tr('sb.stable', lang)}"
            f"<span class='mut'> · {_i18n.tr('sb.uptime', lang)} {_uptime_str()}</span></span>"
            f"<span class='sb-r' id='sbupd'>{e(upd) if not tag else upd}</span></footer>"
            + _UPD_JS % js_vals)

# Перетягування сайдбара за край до вмісту: плавна зміна ширини через
# requestAnimationFrame. Ширина живе в CSS-змінній --side-w (:root), яку читають
# і .side, і .sbar — тому статус-бар рухається
# синхронно з межею меню. Значення зберігається у localStorage і відновлюється
# на завантаженні; без localStorage (try/catch) лишаються дефолти. На мобільних
# розмір лишається системним (грип не показується).
_DRAG_JS = """
<script>(function(){
 var g=document.querySelector('.sidegrip'),s=document.getElementById('side');
 if(!g||!s)return;
 var de=document.documentElement,drag=null,raf=null,pending=null;
 function setw(n){
  n=Math.min(380,Math.max(150,Math.round(n)));
  de.style.setProperty('--side-w',n+'px');g.setAttribute('aria-valuenow',String(n));
 }
 function persist(){try{localStorage.setItem('lh_side_w',Math.round(s.getBoundingClientRect().width))}catch(e){}}
 try{var w=Number(localStorage.getItem('lh_side_w'));if(w>=150&&w<=380)setw(w)}catch(e){}
 function paint(){raf=null;if(pending!==null){setw(pending);pending=null}}
 function end(ev){
  if(!drag||(ev&&ev.pointerId!==drag.id))return;
  if(raf!==null){cancelAnimationFrame(raf);paint()}
  var id=drag.id;drag=null;document.body.classList.remove('dragging');persist();
  if(g.hasPointerCapture(id))g.releasePointerCapture(id);
 }
 g.addEventListener('pointerdown',function(ev){
  if(ev.button!==0||window.matchMedia('(max-width:820px)').matches)return;
  var r=s.getBoundingClientRect();
  drag={id:ev.pointerId,x:ev.clientX,width:r.width,right:r.left>de.clientWidth-r.right};
  g.setPointerCapture(ev.pointerId);document.body.classList.add('dragging');ev.preventDefault();
 });
 g.addEventListener('pointermove',function(ev){
  if(!drag||ev.pointerId!==drag.id)return;
  pending=drag.width+(ev.clientX-drag.x)*(drag.right?-1:1);
  if(raf===null)raf=requestAnimationFrame(paint);
 });
 g.addEventListener('pointerup',end);g.addEventListener('pointercancel',end);
 g.addEventListener('keydown',function(ev){
  var r=s.getBoundingClientRect(),right=r.left>de.clientWidth-r.right,n=r.width;
  if(ev.key==='Home')n=150;else if(ev.key==='End')n=380;
  else if(ev.key==='ArrowRight')n+=right?-10:10;
  else if(ev.key==='ArrowLeft')n+=right?10:-10;else return;
  ev.preventDefault();setw(n);persist();
 });
})();</script>"""


def page(title, body, active="/"):
    lang = _i18n._user_lang()
    nav_parts = []
    for gname, items in NAV_GROUPS:
        # розділ відкритий, якщо активна сторінка всередині нього
        has_active = any(h == active for h, _t, _i in items)
        rows = ""
        for href, t, icon in items:
            label = _i18n.tr(t, lang)
            cls = "nav on" if href == active else "nav"
            # іконковий слот лишається в розмітці для сумісності, але без іконок він порожній
            if icon:
                rows += f"<a class='{cls}' href='{href}'><span class='ic'>{icon}</span> {label}</a>"
            else:
                rows += f"<a class='{cls}' href='{href}'>{label}</a>"
        details_attr = " open" if has_active else ""
        glabel = nav_group_label(gname, lang)
        nav_parts.append(
            f"<details class='navgroup'{details_attr}><summary>{e(glabel)}</summary>{rows}</details>")
    nav = "".join(nav_parts)
    # фільтр розділів: приховує непідхожі пункти й порожні групи (без залежностей)
    _ph = e(_i18n.tr("nav.filter", lang))
    navfilter = (f"<div style='padding:8px 8px 0'><input id='navfilter' type='search' autocomplete='off'"
                 f" placeholder='{_ph}' aria-label='{_ph}'"
                 f" style='width:100%;padding:7px 10px;border:1px solid #333b4c;border-radius:9px;"
                 f"background:transparent;color:inherit;font-size:0.8333rem'></div>")
    navfilter_js = ("<script>(function(){var f=document.getElementById('navfilter');if(!f)return;"
                    "f.addEventListener('input',function(){var q=f.value.trim().toLowerCase();"
                    "var gs=document.querySelectorAll('#side .navgroup');"
                    "for(var i=0;i<gs.length;i++){var g=gs[i],any=false,as=g.querySelectorAll('a.nav');"
                    "for(var j=0;j<as.length;j++){var hit=!q||as[j].textContent.toLowerCase().indexOf(q)>=0;"
                    "as[j].style.display=hit?'':'none';if(hit)any=true;}"
                    "g.style.display=any?'':'none';if(q&&any)g.open=true;}});})();</script>")
    switcher = (f"<form class='langform' method='post' action='/lang' style='margin-top:10px;padding:0 6px'>"
                f"<select name='code' aria-label='{e(_i18n.tr('ui.language', lang))}' onchange='this.form.submit()' style='width:100%;font-size:0.8333rem'>{LANGS_UI(lang)}</select></form>")
    sidebar = (f"<div class='side' id='side'><div class='sidegrip' role='separator' tabindex='0' aria-orientation='vertical' aria-valuemin='150' aria-valuemax='380' aria-valuenow='192' aria-label='{e(_i18n.tr('ui.resize_sidebar', lang))}'></div>"
               f"<div class='logo'>LocalHub<small>{e(server_label())}</small></div>{navfilter}{nav}"
               f"{switcher}<div class='foot'>{_i18n.tr('app.lan_note', lang)}</div></div>")
    # мобільна нижня панель: 4 головні + «Ще» (посилання на /menu)
    _tabs = [("/", "nav.dash"), ("/console", "nav.console"),
             ("/docker", "page.docker"), ("/datasets", "nav.datasets")]
    tabs = ""
    for _th, _tl in _tabs:
        _tc = "tab on" if _th == active else "tab"
        tabs += f"<a class='{_tc}' href='{_th}'>{_i18n.tr(_tl, lang)}</a>"
    tabs += (f"<a class='{'tab on' if active == '/menu' else 'tab'}' href='/menu'>"
             f"{_i18n.tr('nav.more', lang)}</a>")
    tabbar = f"<nav class='tabs'>{tabs}</nav>"
    dir_attr = "dir='rtl'" if _i18n.is_rtl(lang) else ""
    html = (f"<!doctype html><html lang='{lang}' {dir_attr}><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<meta name='theme-color' content='#15181c'><link rel='manifest' href='/manifest.webmanifest'>"
        f"<link rel='apple-touch-icon' href='/pwa/icon-192.png'>"
        f"<title>{e(title)} · LocalHub</title>"
        f"<style>{CSS}</style></head><body><a class='skiplink' href='#main'>{_i18n.tr('ui.skip_content')}</a>{sidebar}{navfilter_js}<main id='main' tabindex='-1'>{body}</main>{tabbar}{_statusbar(lang)}{_DRAG_JS}</body></html>")
    # користувацька тема вигляду (app_look) перекриває дефолти, якщо модуль є
    try:
        import app_look as _look
        html = _look.inject_look(html)
    except Exception:
        pass
    return HTMLResponse(html)

def head(title, sub):
    return f"<h1>{title}</h1><p class='sub'>{sub}</p>"
