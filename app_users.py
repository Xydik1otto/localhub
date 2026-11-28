#!/usr/bin/env python3
"""LocalHub v2 — мультикористувацькість з ролями: керування гостями (admin) + вхід гостя за PIN."""
import base64, hashlib, json, re, secrets, time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import (CSS, DATA, HOST_IP, NAV, audit, e, head, load_auth, page,
                    session_ok, set_ip, sign)

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)
GUEST_LOGIN = RedirectResponse("/users/guest-login", 303)
USERS_FILE = DATA / "users.json"
PIN_RE = re.compile(r"^\d{4,8}$")
DEFAULT_ALLOWED = ["/chat", "/rag"]
# шляхи, які гость бачить навіть без дозволу (вхід, вихід, сторінка відмови, мова)
ALWAYS_OK = ("/users/guest-login", "/users/login", "/users/guest-denied", "/lang")
NAV_PATHS = [h for (_, h, _) in NAV if h != "/"]  # розділи, які можна видавати гостю
NAME_RE = re.compile(r"^[\w \-'.\u0400-\u04FF]{1,32}$")


# ---------- users.json ----------
def load_users() -> dict:
    if not USERS_FILE.exists():
        USERS_FILE.write_text(json.dumps({"users": []}, ensure_ascii=False, indent=1))
    try:
        d = json.loads(USERS_FILE.read_text())
    except Exception:
        return {"users": []}
    if not isinstance(d.get("users"), list): d["users"] = []
    return d

def save_users(d): USERS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1))

def find_user(d, name):
    for u in d["users"]:
        if u.get("name") == name: return u
    return None

def eff_allowed(u, payload_allowed=None):
    """Ефективний список дозволених шляхів гостя (пусто = тільки чат і rag)."""
    a = u.get("allowed") if u is not None else None
    if a is None: a = payload_allowed or []
    return a or DEFAULT_ALLOWED


# ---------- токени ----------
def _token(req: Request):
    """Декодує підписаний токен (lh_session або lh_guest) -> dict | None."""
    for cname in ("lh_session", "lh_guest"):
        tok = req.cookies.get(cname, "")
        if not tok or "." not in tok: continue
        payload, sig = tok.rsplit(".", 1)
        try:
            a = load_auth()
            if not sign(payload, a["secret"]) == sig: continue
            return json.loads(base64.urlsafe_b64decode(payload))
        except Exception:
            continue
    return None

def is_admin(req: Request) -> bool:
    d = _token(req)
    return bool(d) and session_ok(req) and d.get("role") != "guest"

def require_path(req: Request, path: str) -> bool:
    """admin -> True; гость -> шлях у allowed (префіксно); неавторизований -> False."""
    d = _token(req)
    if d is None: return False
    if d.get("role") != "guest": return True
    u = find_user(load_users(), d.get("who", ""))
    if u and not u.get("enabled", True): return False
    for p in eff_allowed(u, d.get("allowed")):
        if path == p or path.startswith(p.rstrip("/") + "/"): return True
    return False


# ---------- cookie гостя ----------
def set_guest(resp, u):
    a = load_auth()
    payload = base64.urlsafe_b64encode(json.dumps({
        "who": u["name"], "role": "guest", "allowed": eff_allowed(u),
        "exp": time.time() + 12 * 3600}).encode()).decode()
    resp.set_cookie("lh_guest", f"{payload}.{sign(payload, a['secret'])}",
                    httponly=True, samesite="strict", max_age=12 * 3600)
    resp.delete_cookie("lh_session")  # спільний ПК: гость не успадковує адмінську сесію
    return resp


# ---------- сторінка керування (тільки admin) ----------
def _badges(paths):
    if not paths: return "<span class='badge'>чат + rag (за замовчуванням)</span>"
    return " ".join(f"<span class='badge'>{e(p)}</span>" for p in paths)

@router.get("/users", response_class=HTMLResponse)
def users_page(req: Request):
    if not is_admin(req): return LOGIN
    set_ip(req)
    d = load_users()
    rows = ""
    for u in d["users"]:
        on = u.get("enabled", True)
        last = u.get("last_login", "—")
        rows += (f"<tr><td><b>{e(u['name'])}</b></td>"
                 f"<td><span class='badge {'ok' if u.get('role') == 'admin' else ''}'>{e(u.get('role', 'guest'))}</span></td>"
                 f"<td>{_badges(eff_allowed(u))}</td>"
                 f"<td><span class='badge {'ok' if on else 'bad'}'>{'активний' if on else 'вимкнений'}</span></td>"
                 f"<td class='mut'>{e(str(last))}</td>"
                 f"<td><form class='inline' method='post' action='/users/toggle'>"
                 f"<input type='hidden' name='id' value='{e(u['id'])}'>"
                 f"<button class='gray' title='Увімкнути/вимкнути'>{'Вимкнути' if on else 'Увімкнути'}</button></form> "
                 f"<form class='inline' method='post' action='/users/delete'>"
                 f"<input type='hidden' name='id' value='{e(u['id'])}'>"
                 f"<button class='danger' title='Видалити'>Видалити</button></form></td></tr>")
    table = (f"<table><tr><th>Ім'я</th><th>Роль</th><th>Дозволені розділи</th><th>Стан</th>"
             f"<th>Останній вхід</th><th></th></tr>{rows}</table>"
             if rows else "<p class='mut'>Гостей ще немає. Додайте першого користувача нижче.</p>")
    opts = "".join(f"<option value='{e(p)}'>{e(p)}</option>" for p in NAV_PATHS)
    form = (f"<h2>Додати користувача</h2><div class='card'>"
            f"<form method='post' action='/users/add'>"
            f"<input name='name' placeholder=\"Ім'я\" maxlength='32' required style='width:220px'> "
            f"<input name='pin' type='password' inputmode='numeric' pattern='\\d{{4,8}}' "
            f"placeholder='PIN 4-8 цифр' required style='width:170px'>"
            f"<br><br><label class='mut'>Дозволені розділи (Ctrl/Cmd + клік — вибір кількох; нічого не вибрано = чат і база знань):</label><br>"
            f"<select name='allowed' multiple size='7' style='width:100%;max-width:420px'>{opts}</select>"
            f"<br><br><button>Додати</button></form></div>")
    note = ("<div class='top-note'>Гость входить на сторінці <a href='/users/guest-login'>/users/guest-login</a> "
            "за ім'ям і PIN. Адміністратор бачить усі розділи; гость — лише вибрані. "
            "Всі дії фіксуються в аудиті.</div>")
    return page("Користувачі", head("Користувачі", "Ролі та доступи членів родини до розділів панелі.")
                + note + f"<h2>Гості ({len(d['users'])})</h2><div class='card'>{table}</div>" + form, "/users")


@router.post("/users/add")
def users_add(req: Request, name: str = Form(""), pin: str = Form(""),
              allowed: list[str] = Form([])):
    if not is_admin(req): return LOGIN
    set_ip(req)
    name = name.strip()
    if not NAME_RE.match(name) or not PIN_RE.match(pin):
        audit("users_add_reject", name); return RedirectResponse("/users", 303)
    d = load_users()
    if find_user(d, name):
        audit("users_add_dup", name); return RedirectResponse("/users", 303)
    ok_paths = [p for p in allowed if p in NAV_PATHS]
    a = load_auth()
    pin_hash = hashlib.sha256((a["salt"] + pin).encode()).hexdigest()
    d["users"].append({"id": secrets.token_hex(4), "name": name, "pin_hash": pin_hash,
                       "role": "guest", "allowed": ok_paths, "enabled": True,
                       "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "last_login": "", "fails": 0, "locked_until": 0})
    save_users(d); audit("users_add", f"{name}; allowed={','.join(ok_paths) or 'default'}")
    return RedirectResponse("/users", 303)


@router.post("/users/toggle")
def users_toggle(req: Request, id: str = Form("")):
    if not is_admin(req): return LOGIN
    set_ip(req)
    d = load_users()
    for u in d["users"]:
        if u["id"] == id:
            u["enabled"] = not u.get("enabled", True)
            save_users(d); audit("users_toggle", f"{u['name']}: {'on' if u['enabled'] else 'off'}")
            break
    return RedirectResponse("/users", 303)


@router.post("/users/delete")
def users_delete(req: Request, id: str = Form("")):
    if not is_admin(req): return LOGIN
    set_ip(req)
    d = load_users()
    for u in list(d["users"]):
        if u["id"] == id:
            d["users"].remove(u); save_users(d); audit("users_delete", u["name"])
            break
    return RedirectResponse("/users", 303)


# ---------- вхід гостя ----------
def _guest_shell(title: str, inner: str) -> HTMLResponse:
    return HTMLResponse(f"<!doctype html><html lang='uk'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{title} · LocalHub</title>"
        f"<style>{CSS}</style></head><body style='display:block'>"
        f"<div style='max-width:360px;margin:16vh auto' class='card'>{inner}</div></body></html>")

@router.get("/users/guest-login", response_class=HTMLResponse)
def guest_login_form(req: Request):
    err = ""
    q = req.query_params.get("err", "")
    if q == "locked": err = "<p class='err'>Заблоковано. Спробуйте пізніше.</p>"
    elif q == "pin": err = "<p class='err'>Невірне ім'я або PIN.</p>"
    inner = (f"<h1>Вхід гостя</h1><p class='sub'>Сервер {e(HOST_IP)}</p>{err}"
             f"<form method='post' action='/users/login'>"
             f"<input name='name' placeholder=\"Ім'я\" maxlength='32' required style='width:100%' autofocus>"
             f"<br><input name='pin' type='password' inputmode='numeric' pattern='\\d{{4,8}}' "
             f"placeholder='PIN' required style='width:100%'>"
             f"<br><br><button style='width:100%'>Увійти</button></form>"
             f"<p class='mut' style='font-size:12px'><a href='/login'>Вхід адміністратора</a></p>")
    return _guest_shell("Вхід гостя", inner)


@router.post("/users/login")
def guest_login(name: str = Form(""), pin: str = Form("")):
    name = name.strip()
    a = load_auth()
    fails_limit = int(a.get("fails_limit", 5))
    lockout_seconds = int(a.get("lockout_seconds", 900))
    d = load_users()
    u = find_user(d, name)
    if u and u.get("locked_until", 0) > time.time():
        audit("guest_login_locked", name)
        return RedirectResponse("/users/guest-login?err=locked", 303)
    pin_hash = hashlib.sha256((a["salt"] + pin).encode()).hexdigest()
    if u and u.get("enabled", True) and pin_hash == u.get("pin_hash"):
        u["fails"] = 0; u["locked_until"] = 0
        u["last_login"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        save_users(d); audit("guest_login_ok", name)
        return set_guest(RedirectResponse(eff_allowed(u)[0], 303), u)
    if u:
        u["fails"] = int(u.get("fails", 0)) + 1
        if u["fails"] >= fails_limit:
            u["locked_until"] = time.time() + lockout_seconds; u["fails"] = 0
            audit("guest_login_lockout", name)
        save_users(d)
    audit("guest_login_fail", name)
    return RedirectResponse("/users/guest-login?err=pin", 303)


@router.get("/users/guest-denied", response_class=HTMLResponse)
def guest_denied(req: Request):
    d = _token(req)
    if d is None: return GUEST_LOGIN
    if d.get("role") != "guest": return RedirectResponse("/", 303)
    set_ip(req)
    u = find_user(load_users(), d.get("who", ""))
    links = "".join(f"<a href='{e(p)}'>{e(p)}</a> " for p in eff_allowed(u, d.get("allowed")))
    audit("guest_denied", req.query_params.get("from", ""))
    inner = (f"<h1>Немає доступу</h1><p class='sub'>Немає доступу до цього розділу.</p>"
             f"<p>Дозволені вам розділи:<br>{links}</p>"
             f"<p class='mut' style='font-size:12px'>Зверніться до адміністратора, щоб розширити доступ.</p>")
    return _guest_shell("Немає доступу", inner)
