#!/usr/bin/env python3
"""LocalHub — локальна адмін-панель сервера (LAN-only)."""
import common
import base64, hashlib, hmac, json, os, re, secrets, shutil, socket, subprocess, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import urlopen
from urllib.error import URLError

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse

HOME = Path.home()
DATA = HOME / "localhub" / "data"
DATA.mkdir(parents=True, exist_ok=True)
AUTH_FILE = DATA / "auth.json"
AUDIT_FILE = DATA / "audit.jsonl"
KEYS_FILE = HOME / ".ssh" / "authorized_keys"
OLLAMA = "http://127.0.0.1:11434"

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

# ---------- secret / auth store ----------
def _load_auth():
    if not AUTH_FILE.exists():
        pw = "lh-" + secrets.token_urlsafe(9)
        salt = secrets.token_bytes(16)
        h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000)
        AUTH_FILE.write_text(json.dumps({
            "salt": salt.hex(), "hash": h.hex(),
            "fails": 0, "locked_until": 0,
            "secret": secrets.token_hex(32),
        }), encoding="utf-8")
        (DATA / "INITIAL_PASSWORD.txt").write_text(pw + "\n")
        os.chmod(DATA / "INITIAL_PASSWORD.txt", 0o600)
    return json.loads(common.read_json_compat(AUTH_FILE))

def _save_auth(a):
    AUTH_FILE.write_text(json.dumps(a), encoding="utf-8")

def _chk(pw, a):
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(a["salt"]), 200_000)
    return hmac.compare_digest(h.hex(), a["hash"])

def _sign(payload: str, secret: str) -> str:
    return base64.urlsafe_b64encode(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()).decode()

def _session_ok(req: Request) -> bool:
    a = _load_auth()
    tok = req.cookies.get("lh_session", "")
    if not tok or "." not in tok:
        return False
    payload, sig = tok.rsplit(".", 1)
    if not hmac.compare_digest(_sign(payload, a["secret"]), sig):
        return False
    try:
        data = json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return False
    return data.get("exp", 0) > time.time() and data.get("who") == "user"

def _audit(action: str, detail: str = ""):
    with AUDIT_FILE.open("a") as f:
        f.write(json.dumps({"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            "ip": _last_ip[0], "action": action, "detail": detail}) + "\n")

_last_ip = ["?"]

# ---------- helpers ----------
SERVICES = [(n, f"{u.split('://')[0]}://{common.HOST_IP}:{port}", port) for n, u, port in [
    ("Cockpit",     "https://0.0.0.0:9090",  9090),
    ("Dockge",      "http://0.0.0.0:5001",   5001),
    ("Open WebUI",  "http://0.0.0.0:3001",   3001),
    ("Homepage",    "http://0.0.0.0:8080",   8080),
    ("Cloudbeaver", "http://0.0.0.0:8978",   8978),
    ("AdGuard",     "http://0.0.0.0:3000",   3000),
    ("Glances",     "http://0.0.0.0:61208",  61208),
    ("Ollama API",  "http://0.0.0.0:11434",  11434),
    ("LocalHub",    "http://0.0.0.0:8090",   8090),
]]
DOCKER_WHITELIST = {
    "glances", "infra-dockge-1", "infra-cloudbeaver-1", "open-webui", "homepage",
}
KEY_RE = re.compile(r"^(ssh-(ed25519|rsa)|ecdsa-sha2-\S+|sk-(ssh-ed25519|ssh-rsa)@openssh\.com) [A-Za-z0-9+/=]+( \S.*)?$")

def _tcp_up(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.7):
            return True
    except OSError:
        return False

def _mem():
    m = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v, *_ = line.split()
        m[k.rstrip(":")] = int(v)
    total, avail = m["MemTotal"], m["MemAvailable"]
    return total, total - avail

def _ollama(path):
    try:
        with urlopen(OLLAMA + path, timeout=4) as r:
            return json.loads(r.read())
    except (URLError, OSError, json.JSONDecodeError):
        return None

CSS = """
body{background:#0f1115;color:#d6dae2;font:15px/1.5 system-ui,'Segoe UI',sans-serif;margin:0}
a{color:#7aa2f7;text-decoration:none} a:hover{text-decoration:underline}
.wrap{max-width:1100px;margin:0 auto;padding:24px}
h1{font-size:22px} h2{font-size:16px;margin:28px 0 8px;color:#9aa3b2}
.top{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:10px}
.card{background:#171a21;border:1px solid #262b36;border-radius:10px;padding:12px 14px}
.card b{font-size:15px}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:7px}
.up{background:#3fb950}.down{background:#f85149}
.kv{display:flex;justify-content:space-between;border-bottom:1px solid #262b36;padding:6px 2px;font-size:14px}
input,button,select{font:inherit;border-radius:8px;border:1px solid #343b49;background:#1d2230;color:#d6dae2;padding:8px 12px}
button{cursor:pointer;background:#2d5bff;border-color:#2d5bff;color:#fff}
button.gray{background:#252b38;border-color:#343b49;color:#c9d1dd}
button.danger{background:#8b2f2f;border-color:#a33}
.bar{height:8px;background:#262b36;border-radius:4px;overflow:hidden;margin:4px 0}
.bar i{display:block;height:100%;background:#58a6ff}
.warn{color:#f0b72f}.err{color:#f85149}
table{border-collapse:collapse;width:100%;font-size:14px}
td,th{border-bottom:1px solid #232833;padding:6px 8px;text-align:left}
form.inline{display:inline}
"""

def page(title, body, session=True):
    nav = f'<div class="top"><h1>{title}</h1><div><a href="/">Панель</a> · <a href="/keys">SSH-ключі</a> · <a href="/audit">Аудит</a> · <form class="inline" method="post" action="/logout"><button class="gray">Вийти</button></form></div></div>' if session else ""
    return HTMLResponse(f"<!doctype html><html lang='uk'><head><meta charset='utf-8'><title>{title}</title><style>{CSS}</style></head><body><div class='wrap'>{nav}{body}</div></body></html>")

LOGIN_FORM = f"""
<form method="post" action="/login" style="max-width:340px;margin:14vh auto" class="card">
<h1>LocalHub</h1><p>Вхід на сервер</p>
<input type="password" name="pw" placeholder="Пароль" style="width:100%" autofocus>
<br><br><button style="width:100%">Увійти</button>
</form>"""

@app.get("/login", response_class=HTMLResponse)
def login_form():
    a = _load_auth()
    if a["locked_until"] > time.time():
        left = int(a["locked_until"] - time.time())
        return page("LocalHub", f"<p class='err'>Заблоковано. Спроба через {left//60+1} хв.</p>", session=False)
    return page("LocalHub", LOGIN_FORM, session=False)

@app.post("/login")
def login(pw: str = Form("")):
    a = _load_auth()
    if a["locked_until"] > time.time():
        return RedirectResponse("/login", 303)
    if _chk(pw, a):
        a["fails"] = 0; _save_auth(a)
        payload = base64.urlsafe_b64encode(json.dumps({"who": "user", "exp": time.time() + 12 * 3600}).encode()).decode()
        resp = RedirectResponse("/", 303)
        resp.set_cookie("lh_session", f"{payload}.{_sign(payload, a['secret'])}", httponly=True, samesite="strict", max_age=12 * 3600)
        _audit("login_ok")
        return resp
    a["fails"] += 1
    if a["fails"] >= 5:
        a["locked_until"] = (time.time() + 900)  # 15 хв
        a["fails"] = 0
        _audit("login_lockout")
    _save_auth(a)
    _audit("login_fail")
    return RedirectResponse("/login", 303)

@app.get("/logout")
def logout():
    r = RedirectResponse("/login", 303)
    r.delete_cookie("lh_session")
    return r

@app.get("/", response_class=HTMLResponse)
def dash(req: Request):
    if not _session_ok(req):
        return RedirectResponse("/login", 303)
    _last_ip[0] = req.client.host if req.client else "?"
    tiles = ""
    for name, href, port in SERVICES:
        up = _tcp_up(port)
        tiles += f"<div class='card'><span class='dot {'up' if up else 'down'}'></span><b>{name}</b><br><a href='{href}'>{href}</a></div>"
    load1, _, _ = os.getloadavg()
    mem_t, mem_u = _mem()
    mem_pct = round(mem_u / mem_t * 100)
    disks = ""
    for mp in ("/", "/media/user/DATA_HUB"):
        try:
            t, u, _f = shutil.disk_usage(mp)
            pct = round(u / t * 100)
            color = "" if pct < 85 else " class='warn'"
            disks += f"<div class='kv'><span>{mp}</span><span{color}>{u//2**30} / {t//2**30} ГБ ({pct}%)</span></div>"
        except OSError:
            pass
    tags = _ollama("/api/tags")
    models = ""
    if tags:
        for m in tags.get("models", []):
            models += f"<div class='kv'><span>{m['name']}</span><span>{m['size']//2**30} ГБ</span></div>"
    else:
        models = "<p class='err'>Ollama недоступна</p>"
    # контейнери
    try:
        out = subprocess.check_output(["docker", "ps", "--format", "{{.Names}}|{{.Status}}"], text=True, timeout=6)
        rows = ""
        for line in out.strip().splitlines():
            n, s = line.split("|", 1)
            btn = f"<form class='inline' method='post' action='/action/restart'><input type='hidden' name='name' value='{n}'><button class='gray' {'disabled' if n not in DOCKER_WHITELIST else ''}>Перезапустити</button></form>"
            rows += f"<tr><td>{n}</td><td>{s}</td><td>{btn}</td></tr>"
        ct = f"<table><tr><th>Контейнер</th><th>Статус</th><th></th></tr>{rows}</table>"
    except Exception as e:
        ct = f"<p class='err'>docker: {e}</p>"
    body = f"""
<h2>Сервіси</h2><div class='grid'>{tiles}</div>
<h2>Система</h2><div class='card'>
<div class='kv'><span>Load (1 хв) / 8 ядер</span><span>{load1:.2f}</span></div>
<div class='kv'><span>RAM</span><span>{mem_u//2**20} / {mem_t//2**20} МБ ({mem_pct}%)</span></div>
{disks}</div>
<h2>Ollama — моделі</h2><div class='card'>{models}</div>
<h2>Docker-контейнери</h2><div class='card'>{ct}</div>
<p style='color:#5c6575;font-size:12px'>Перезапуск системних сервісів (ollama, ssh) — через Cockpit -> Services.</p>"""
    return page("LocalHub", body)

@app.get("/keys", response_class=HTMLResponse)
def keys(req: Request):
    if not _session_ok(req):
        return RedirectResponse("/login", 303)
    try:
        lines = [l for l in KEYS_FILE.read_text().splitlines() if l.strip() and not l.startswith("#")]
    except FileNotFoundError:
        lines = []
    rows = ""
    for i, l in enumerate(lines):
        parts = l.split()
        kind, fp = parts[0], parts[1][:24] + "…"
        comment = parts[2] if len(parts) > 2 else ""
        rows += f"<tr><td>{kind}</td><td><code>{fp}</code></td><td>{comment}</td><td><form class='inline' method='post' action='/keys/delete'><input type='hidden' name='idx' value='{i}'><button class='danger'>Видалити</button></form></td></tr>"
    if not rows:
        rows = "<tr><td colspan=4>Ключів немає</td></tr>"
    body = f"""<h2>SSH-ключі ({len(lines)})</h2>
<div class='card'><table><tr><th>Тип</th><th>Відбиток</th><th>Коментар</th><th></th></tr>{rows}</table></div>
<h2>Додати ключ</h2><div class='card'>
<form method='post' action='/keys/add'>
<input name='key' placeholder='ssh-ed25519 AAAA... comment' style='width:90%'>
<br><br><button>Додати</button></form>
<p style='color:#5c6575;font-size:12px'>Ключ пишеться у {KEYS_FILE}. Публічна частина (.pub) — вставляти рядок целиком.</p></div>"""
    return page("SSH-ключі", body)

@app.post("/keys/add")
def keys_add(req: Request, key: str = Form("")):
    if not _session_ok(req):
        return RedirectResponse("/login", 303)
    key = key.strip()
    if not KEY_RE.match(key):
        _audit("key_add_reject", key[:40])
        return RedirectResponse("/keys?err=1", 303)
    KEYS_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    existing = KEYS_FILE.read_text() if KEYS_FILE.exists() else ""
    KEYS_FILE.write_text(existing.rstrip("\n") + "\n" + key + "\n")
    os.chmod(KEYS_FILE, 0o600)
    _audit("key_add", key.split()[1][:16] + "…")
    return RedirectResponse("/keys", 303)

@app.post("/keys/delete")
def keys_del(req: Request, idx: int = Form(-1)):
    if not _session_ok(req):
        return RedirectResponse("/login", 303)
    lines = [l for l in KEYS_FILE.read_text().splitlines() if l.strip() and not l.startswith("#")]
    if 0 <= idx < len(lines):
        gone = lines.pop(idx)
        KEYS_FILE.write_text("\n".join(lines) + ("\n" if lines else ""))
        _audit("key_delete", gone.split()[1][:16] + "…")
    return RedirectResponse("/keys", 303)

@app.get("/audit", response_class=HTMLResponse)
def audit(req: Request):
    if not _session_ok(req):
        return RedirectResponse("/login", 303)
    try:
        lines = AUDIT_FILE.read_text().strip().splitlines()[-100:][::-1]
    except FileNotFoundError:
        lines = []
    rows = "".join(f"<tr><td>{json.loads(l)['t']}</td><td>{json.loads(l)['ip']}</td><td>{json.loads(l)['action']}</td><td>{json.loads(l)['detail']}</td></tr>" for l in lines)
    return page("Аудит", f"<div class='card'><table><tr><th>Час (UTC)</th><th>IP</th><th>Дія</th><th>Деталі</th></tr>{rows}</table></div>")

@app.post("/action/restart")
def action_restart(req: Request, name: str = Form("")):
    if not _session_ok(req):
        return RedirectResponse("/login", 303)
    if name not in DOCKER_WHITELIST:
        _audit("restart_rejected", name)
        return RedirectResponse("/", 303)
    try:
        subprocess.run(["docker", "restart", name], timeout=60, check=True)
        _audit("docker_restart", name)
    except Exception as e:
        _audit("docker_restart_fail", f"{name}: {e}")
    return RedirectResponse("/", 303)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8090, log_level="warning")
