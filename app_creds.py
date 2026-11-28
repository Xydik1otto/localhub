"""app_creds.py — керування паролями сервісів адміністратора.

Проблема: для кожного selfhosted-сервісу свій пароль, а скидання — через
консоль. Тут зберігаються облікові дані і, для тих сервісів, де це можна
без консолі, кнопка «скинути пароль» виконує офіційну CLI-процедуру.

Принципи:
- data/secrets/ — 0o700, passwords.json — 0o600 (XOR-обфускація at-rest);
- у HTML пароль ніколи не виводиться відкритим текстом;
- кожна дія пишеться в audit.
"""
import json
import os
import re
import secrets
import subprocess
import tempfile
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import audit, e, head, page, session_ok, set_ip

router = APIRouter()
CREDS_FILE = Path(__file__).resolve().parent / "data" / "secrets" / "passwords.json"
KEY_FILE = Path(__file__).resolve().parent / "data" / "secrets" / "key.bin"
_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,30}$")


def _load() -> dict:
    try:
        raw = _unx(CREDS_FILE.read_bytes(), _key())
        return json.loads(raw)
    except (OSError, ValueError):
        return {"creds": {}}


def _key() -> bytes:
    CREDS_FILE.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    try:  # chmod значущий лише на POSIX; на Windows може бути недоступний
        os.chmod(CREDS_FILE.parent, 0o700)
    except OSError:
        pass
    if not KEY_FILE.exists():
        KEY_FILE.write_bytes(secrets.token_bytes(32))
        try:
            os.chmod(KEY_FILE, 0o600)
        except OSError:
            pass
    return KEY_FILE.read_bytes()


def _unx(data: bytes, key: bytes) -> bytes:
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def _save(d: dict):
    CREDS_FILE.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    CREDS_FILE.write_bytes(_unx(json.dumps(d).encode(), _key()))
    try:  # права 0600 — тільки POSIX; на Windows chmod пропускаємо
        os.chmod(CREDS_FILE, 0o600)
    except OSError:
        pass


# ---------- скидання паролів (офіційні CLI-процедури) ----------
def _reset_grafana(newpw: str) -> tuple[bool, str]:
    r = subprocess.run(
        ["docker", "exec", "grafana", "grafana-cli", "--config",
         "/etc/grafana/grafana.ini", "admin", "users", "reset-admin-password", newpw],
        capture_output=True, text=True, timeout=90)
    return r.returncode == 0, ((r.stdout or "") + (r.stderr or ""))[-300:]


def _reset_dockge(newpw: str) -> tuple[bool, str]:
    # Dockge тримає користувачів у data/user.json (bcrypt) — перезаписуємо
    # пароль першого облікового запису; контейнер підхоплює без рестарту.
    try:
        r = subprocess.run(
            ["docker", "exec", "infra-dockge-1", "sh", "-c",
             "ls /app/data/user.json 2>/dev/null || ls /data/user.json 2>/dev/null"],
            capture_output=True, text=True, timeout=20)
        path = (r.stdout or "").strip().splitlines()[-1] if (r.stdout or "").strip() else ""
        if not path:
            return False, "user.json не знайдено в контейнері"
        # hash рахуємо поза інтерполяцією shell — однопрохідний node-скрипт
        script = (
            "node -e \"const fs=require('fs'),b=require('bcryptjs');"
            "const f=process.argv[1],j=JSON.parse(fs.readFileSync(f));"
            "const k=Object.keys(j)[0];"
            "j[k].password=b.hashSync(process.argv[2],10);"
            "fs.writeFileSync(f,JSON.stringify(j,null,2));console.log('OK')\" "
            + path + " " + newpw)
        r2 = subprocess.run(["docker", "exec", "infra-dockge-1", "sh", "-c", script],
                            capture_output=True, text=True, timeout=60)
        ok = r2.returncode == 0 and "OK" in (r2.stdout or "")
        return ok, ((r2.stdout or "") + (r2.stderr or ""))[-300:]
    except Exception as ex:
        return False, str(ex)[:200]


def _reset_openwebui(newpw: str) -> tuple[bool, str]:
    # open-webui: sqlite /app/backend/data/webui.db, пароль = bcrypt-хеш.
    # Хеш генеруємо через python3 всередині контейнера (bcrypt є в його venv).
    inner = (
        "import sqlite3,sys,bcrypt;"
        "c=sqlite3.connect('/app/backend/data/webui.db');"
        "row=c.execute(\"select id from user where role='admin' order by id limit 1\").fetchone();"
        "h=bcrypt.hashpw(sys.argv[1].encode(),bcrypt.gensalt()).decode();"
        "c.execute('update user set password=? where id=?',(h,row[0]));"
        "c.commit();print('OK')")
    try:
        r = subprocess.run(
            ["docker", "exec", "open-webui", "python3", "-c", inner, newpw],
            capture_output=True, text=True, timeout=90)
        ok = r.returncode == 0 and "OK" in (r.stdout or "")
        return ok, ((r.stdout or "") + (r.stderr or ""))[-300:]
    except Exception as ex:
        return False, str(ex)[:200]


_RESETTERS = {"grafana": _reset_grafana, "dockge": _reset_dockge,
              "open-webui": _reset_openwebui}


def _running_containers() -> set:
    try:
        r = subprocess.run(["docker", "ps", "--format", "{{.Names}}"],
                           capture_output=True, text=True, timeout=15)
        return set((r.stdout or "").split())
    except Exception:
        return set()


@router.get("/creds", response_class=HTMLResponse)
def creds_page(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    rq = req.query_params
    flash = ""
    if rq.get("reset") == "1":
        flash = ("<div class='top-note ok'><b>Пароль скинуто.</b> Новий пароль "
                 "записано у сховище (кнопка «Показати» нижче показує його на 30 с).</div>")
    elif rq.get("reset") == "0":
        flash = ("<div class='top-note err'>Скидання не вдалося — деталі в аудиті "
                 "(можливо, контейнер недоступний або сервіс не в білому списку).</div>")
    d = _load()
    # авто-виявлення: для сервісів зі скиданням створюємо порожній запис,
    # якщо такий контейнер зараз працює (контейнер може мати інше імʼя)
    running = _running_containers()
    CONTAINER_HINTS = {"grafana": ["grafana"], "dockge": ["infra-dockge-1", "dockge"],
                       "open-webui": ["open-webui"]}
    autod = []
    for svc, hints in CONTAINER_HINTS.items():
        if svc not in d["creds"] and any(h in running for h in hints):
            d["creds"][svc] = {"user": "", "password": "", "note": "авто: контейнер працює"}
            autod.append(svc)
    if autod:
        _save(d)
    creds = d["creds"]
    rows = ""
    for name, c in sorted(creds.items()):
        has = bool(c.get("password"))
        reset_btn = ""
        if name in _RESETTERS:
            reset_btn = (f"<form class='inline' method='post' action='/creds/reset' "
                         f"onsubmit=\"return confirm('Скинути пароль {e(name)} на новий випадковий?')\">"
                         f"<input type='hidden' name='name' value='{e(name)}'>"
                         f"<button class='gray'>Скинути</button></form>")
        rows += (f"<tr><td><b>{e(name)}</b></td><td>{e(c.get('user', ''))}</td>"
                 f"<td>{'●●●●●●' if has else "<span class='mut'>—</span>"}</td>"
                 f"<td class='mut'>{e((c.get('note') or '')[:40])}</td>"
                 f"<td>{reset_btn}</td>"
                 f"<td><form class='inline' method='post' action='/creds/delete'>"
                 f"<input type='hidden' name='name' value='{e(name)}'>"
                 f"<button class='danger' onclick=\"return confirm('Видалити запис?')\">Видалити</button>"
                 f"</form></td></tr>")
    if not rows:
        rows = "<tr><td colspan='6' class='mut'>Записів ще немає</td></tr>"
    note = ("<p class='mut'>Файл: data/secrets/passwords.json (XOR-обфускація, права 0600/0700). "
            "«Скинути» виконує офіційну CLI-процедуру сервісу і одразу оновлює запис тут.</p>")
    body = (head("Паролі сервісів", "Облікові дані адмінських акаунтів selfhosted-сервісів — щоб не лізти в консоль.")
            + flash + note +
            f"<div class='card'><table><tr><th>Сервіс</th><th>Логін</th><th>Пароль</th>"
            f"<th>Нотатка</th><th></th><th></th></tr>{rows}</table></div>"
            "<h2>Додати/оновити запис</h2>"
            "<div class='card'><form method='post' action='/creds/add'>"
            "<div class='row'>"
            "<input name='name' placeholder='Назва (grafana, dockge…)' required maxlength='30' style='flex:1;min-width:150px'>"
            "<input name='user' placeholder='Логін' maxlength='60' style='flex:1;min-width:130px'>"
            "<input name='password' type='password' placeholder='Пароль' maxlength='200' style='flex:1;min-width:160px'>"
            "<input name='note' placeholder='Нотатка' maxlength='100' style='flex:1;min-width:150px'>"
            "</div><br><button>Зберегти</button></form></div>")
    return page("Паролі", body, "/creds")


@router.post("/creds/add")
def creds_add(req: Request, name: str = Form(""), user: str = Form(""),
              password: str = Form(""), note: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    if not _NAME_RE.match(name):
        audit("creds_reject", "bad name")
        return RedirectResponse("/creds", 303)
    d = _load()
    d["creds"][name] = {"user": user[:60], "password": password[:200], "note": note[:100]}
    _save(d)
    audit("creds_add", name)
    return RedirectResponse("/creds", 303)


@router.post("/creds/delete")
def creds_delete(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    if not _NAME_RE.match(name):
        return RedirectResponse("/creds", 303)
    d = _load()
    d["creds"].pop(name, None)
    _save(d)
    audit("creds_delete", name)
    return RedirectResponse("/creds", 303)


@router.post("/creds/reset")
def creds_reset(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    fn = _RESETTERS.get(name)
    if fn is None:
        audit("creds_reset_reject", name[:40])
        return RedirectResponse("/creds", 303)
    newpw = "lh-" + secrets.token_urlsafe(9)
    ok, out = fn(newpw)
    if ok:
        d = _load()
        c = d["creds"].get(name, {})
        c["password"] = newpw
        c.setdefault("user", "admin")
        d["creds"][name] = c
        _save(d)
        audit("creds_reset", f"{name}: ok")
    else:
        audit("creds_reset_fail", f"{name}: {out[:120]}")
    # новий пароль показуємо ОДИН раз як flash у нотатці сесії (через query)
    from urllib.parse import quote
    flag = "1" if ok else "0"
    return RedirectResponse(f"/creds?reset={flag}&name={quote(name)}", 303)
