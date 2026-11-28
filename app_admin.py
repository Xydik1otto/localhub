#!/usr/bin/env python3
"""LocalHub v2 — адмін-модуль: безпека, сервіси, SSH-ключі, аудит, налаштування."""
import base64, hashlib, hmac, json, os, re, secrets, shutil, socket, struct, time
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import common                       # IS_LINUX/PLATFORM_NAME — платформений гейт розділу безпеки
from common import (AUDIT_FILE, DATA, HOST_IP, KEYS_FILE, KEY_RE, LAN_RE, SSH_PORT,
                    audit, check_pw, e, get_services, head, load_auth, page,
                    run_cmd, save_auth, save_services, session_ok, set_ip,
                    set_session, sign, tcp_up)

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

IP_RE = re.compile(r"\b(\d+\.\d+\.\d+\.\d+)\b")
KNOWN_PORTS = {22, 11434, 53, 139, 445, 631}


# ---------- платформений гейт: розвідка безпеки працює лише на Linux ----------
def _plat_ok() -> bool:
    """journalctl/ss/ufw/fail2ban є тільки на Linux — на інших ОС розділ «Безпека» не працює."""
    return common.IS_LINUX


def _plat_note() -> str:
    """Акуратний блок «недоступно» замість порожніх таблиць/помилок на не-Linux платформах."""
    return (f"<div class='top-note'><b>Недоступно на цій платформі</b> ({e(common.PLATFORM_NAME)}) — "
            "моніторинг безпеки використовує journalctl, ss, ufw і fail2ban, які є лише на Linux.</div>")


# ---------- SSH security summary (використовується також дашбордом) ----------
def ssh_summary() -> dict:
    """Статистика SSH за 24 години: failed/ok, бани fail2ban, зовнішні IP."""
    if not _plat_ok():   # не Linux: journalctl відсутній — нулі, щоб дашборд/алерти не падали
        return {"failed": 0, "ok": 0, "bans": 0, "ips": {}}
    out = run_cmd(["journalctl", "-u", "ssh", "-u", "sshd", "--since", "-24 hours",
                   "--no-pager", "-o", "short"], timeout=20)
    failed = ok = 0
    ips: dict = {}
    for line in out.splitlines():
        is_fail = ("Failed password" in line or "Invalid user" in line
                   or "Connection closed by authenticating" in line)
        if is_fail:
            failed += 1
        elif "Accepted" in line:
            ok += 1
        if is_fail:
            for m in IP_RE.finditer(line):
                ip = m.group(1)
                if not LAN_RE.match(ip):
                    ips[ip] = ips.get(ip, 0) + 1
    bans = run_cmd(["journalctl", "-u", "fail2ban", "--since", "-24 hours",
                    "--no-pager"], timeout=20).count("Ban")
    return {"failed": failed, "ok": ok, "bans": bans, "ips": ips}


def _ip_badge(n: int) -> str:
    if n >= 50: return "bad"
    if n >= 10: return "warn"
    return "ok"


def _stat(label: str, value, cls: str, tip: str = "", href: str = "") -> str:
    t = f" data-tip='{e(tip)}' data-href='{e(href)}'" if tip else ""
    inner = (f"<div class='card stat'{t}><div class='v {cls}'>{value}</div>"
             f"<div class='l'>{label}</div></div>")
    if href:
        return f"<a href='{e(href)}' style='text-decoration:none;color:inherit;flex:1;display:block'>{inner}</a>"
    return inner


# ---------- Безпека ----------
@router.get("/security", response_class=HTMLResponse)
def security(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _plat_ok():   # не Linux: акуратне повідомлення замість порожніх таблиць
        body = (head("Безпека", "Статистика SSH-атак, активні сесії та стан захисту за 24 години")
                + _plat_note())
        return page("Безпека", body, "/security")
    s = ssh_summary()

    failed_cls = "ok" if s["failed"] == 0 else "warn"
    bans_cls = "ok" if s["bans"] == 0 else "warn"
    stats = "<div class='row'>" + "".join([
        _stat("Failed password / 24 год", s["failed"], failed_cls,
              "Невдалі спроби входу за останні 24 години (Failed password, Invalid user, розірвані з'єднання).",
              "/security/detail/failed"),
        _stat("Успішних входів / 24 год", s["ok"], "ok",
              "Успішні входи (Accepted) за останні 24 години.",
              "/security/detail/success"),
        _stat("Банів fail2ban / 24 год", s["bans"], bans_cls,
              "Кількість 'Ban' у журналі fail2ban за 24 години.",
              "/security/detail/bans"),
    ]) + "</div>"

    ip_rows = ""
    top = sorted(s["ips"].items(), key=lambda kv: -kv[1])[:8]
    for ip, n in top:
        ip_rows += (f"<tr><td><code>{e(ip)}</code></td><td>{n}</td>"
                    f"<td><span class='badge {_ip_badge(n)}'>{n}</span></td></tr>")
    if not ip_rows:
        ip_rows = "<tr><td colspan='3' class='mut'>Зовнішніх спроб не зафіксовано</td></tr>"
    ip_table = (f"<h2>Зовнішні IP зі спробами підбору <span class='badge'>топ-8</span> "
                f"<a href='/security/detail/failed' style='font-size:12.5px'>розгорнуто</a></h2>"
                f"<div class='card'><table><tr><th>IP</th><th>Спроб</th><th>Рівень</th></tr>"
                f"{ip_rows}</table></div>")

    # Активні SSH-сесії
    out = run_cmd(["ss", "-tn", f"sport = :{SSH_PORT}"])
    seen: dict = {}
    for line in out.splitlines()[1:]:
        p = line.split()
        if len(p) < 5 or ":" not in p[-1]:
            continue
        ip = p[-1].rsplit(":", 1)[0].strip("[]")
        if not ip or IP_RE.match(ip) is None:
            continue
        seen[ip] = True
    ses_rows = ""
    for ip in sorted(seen):
        if LAN_RE.match(ip):
            ses_rows += (f"<tr><td><code>{e(ip)}</code></td>"
                         f"<td><span class='badge ok'>LAN</span></td></tr>")
        else:
            ses_rows += (f"<tr><td><code>{e(ip)}</code></td>"
                         f"<td><span class='badge bad'>ЗОВНІШНІЙ</span></td></tr>")
    if not ses_rows:
        ses_rows = "<tr><td colspan='2' class='mut'>Активних сесій немає</td></tr>"
    ses = (f"<h2 data-tip='Живі TCP-з\'єднання з портом SSH ({SSH_PORT}) right now'>"
           f"Активні SSH-сесії зараз "
           f"<a href='/security/detail/success' style='font-size:12.5px'>історія входів</a></h2>"
           f"<div class='card'><table><tr><th>IP клієнта</th><th>Тип</th></tr>"
           f"{ses_rows}</table></div>")

    # Прослуховувані порти
    out = run_cmd(["ss", "-tln"])
    known = {svc.get("port") for svc in get_services()} | KNOWN_PORTS
    ports: set = set()
    for line in out.splitlines()[1:]:
        p = line.split()
        if len(p) < 4 or ":" not in p[3]:
            continue
        try:
            ports.add(int(p[3].rsplit(":", 1)[1]))
        except ValueError:
            continue
    unknown = sorted(ports - known)
    if unknown:
        up_list = " ".join(f"<span class='badge warn'>{p}</span>" for p in unknown)
        ports_html = f"<p>{up_list}</p><p class='mut'>Незнайомі порти — перевірте, що це ваші сервіси.</p>"
    else:
        ports_html = "<p class='ok'>Незнайомих портів не знайдено.</p>"
    ports_block = (f"<h2 data-tip='ss -tln мінус відомі порти сервісів та системні (22, 11434, 53, 139, 445, 631)'>"
                   f"Прослуховувані порти <a href='/security/detail/ports' style='font-size:12.5px'>детально</a></h2>"
                   f"<div class='card'>{ports_html}</div>")

    statics = "<div class='card'>" + "".join([
        "<div class='kv'><span data-tip='fail2ban активний і моніторить журнал sshd'>fail2ban</span>"
        "<span class='badge ok'>active</span></div>",
        "<div class='kv'><span data-tip='УПК: все вхідне заборонено за замовчуванням'>UFW</span>"
        "<span class='badge ok'>default deny</span></div>",
    ]) + "</div>"

    body = (head("Безпека", "Статистика SSH-атак, активні сесії та стан захисту за 24 години")
            + stats + ip_table + ses + ports_block
            + f"<h2>Захист <a href='/security/detail/protect' style='font-size:12.5px'>методи захисту</a></h2>" + statics
            + "<div class='top-note'>При підозрілій активності: подивіться "
              "<code>fail2ban-client status sshd</code>, заблокуйте адреси через "
              "<code>sudo ufw deny from &lt;IP&gt;</code>, змініть порт SSH або "
              "тимчасово вимкніть доступ ззовні.</div>")
    return page("Безпека", body, "/security")


# ---------- Сервіси ----------
@router.get("/services", response_class=HTMLResponse)
def services(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    err = "?err=1" if req.url.query and "err=1" in req.url.query else ""
    banner = ("<p class='err'>Перевірте поля: назва, URL і порт 1–65535.</p>"
              if err else "")
    rows = ""
    for i, svc in enumerate(get_services()):
        up = tcp_up(svc.get("port", 0))
        enabled = svc.get("enabled", True)
        if not enabled:
            dot = "<span class='dot off'></span>"
        else:
            dot = "<span class='dot up'></span>" if up else "<span class='dot down'></span>"
        name_cell = e(svc.get("name", ""))
        if not enabled:
            name_cell = f"<span class='mut' style='text-decoration:line-through'>{name_cell}</span>"
        rows += (f"<tr><td>{dot}{name_cell}</td>"
                 f"<td>{e(svc.get('group', ''))}</td>"
                 f"<td><a href='{e(svc.get('url', ''))}'>{e(svc.get('url', ''))}</a>"
                 f"<br><span class='mut'>{e(svc.get('desc', ''))}</span></td>"
                 f"<td>{svc.get('port', '')}</td>"
                 f"<td><form class='inline' method='post' action='/services/toggle'>"
                 f"<input type='hidden' name='idx' value='{i}'>"
                 f"<button class='gray' data-tip=\"{'Вимкнути у списку і моніторингу' if enabled else 'Знову перевіряти і показувати'}\">"
                 f"{'Вимкнути' if enabled else 'Увімкнути'}</button></form> "
                 f"<form class='inline' method='post' action='/services/delete'>"
                 f"<input type='hidden' name='idx' value='{i}'>"
                 f"<button class='danger' data-tip='Видалити сервіс зі списку' "
                 f"onclick=\"return confirm('Видалити цей сервіс зі списку?')\">Видалити</button>"
                 f"</form></td></tr>")
    if not rows:
        rows = "<tr><td colspan='5' class='mut'>Список порожній</td></tr>"
    form = f"""
<div class='card'><form method='post' action='/services/add'>
<div class='row'>
<input name='name' placeholder='Назва (до 40 симв.)' maxlength='40' required style='flex:1;min-width:180px'>
<input name='group' placeholder='Група (до 30 симв.)' maxlength='30' style='flex:1;min-width:160px'>
<input name='url' placeholder='URL http://…' maxlength='120' required style='flex:2;min-width:220px'>
<input name='port' type='number' min='1' max='65535' placeholder='Порт' required style='width:110px'>
<input name='desc' placeholder='Опис (до 100 симв.)' maxlength='100' style='flex:2;min-width:200px'>
</div><br><button>Додати сервіс</button></form></div>"""
    body = (head("Сервіси", "Ярлики на локальні сервіси сервера; стан перевіряється TCP-пінгом порту")
            + banner
            + f"<div class='card'><table><tr><th data-tip='Зелений — порт відповідає, червоний — ні'>Сервіс</th>"
              f"<th>Група</th><th>URL / опис</th><th>Порт</th><th></th></tr>{rows}</table></div>"
            + "<h2>Додати сервіс</h2>" + form)
    return page("Сервіси", body, "/services")


@router.post("/services/add")
def services_add(req: Request, name: str = Form(""), url: str = Form(""),
                 port: int = Form(0), group: str = Form(""), desc: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    name = name.strip()[:40]
    url = url.strip()[:120]
    group = group.strip()[:30]
    desc = desc.strip()[:100]
    if not name or not url or not (1 <= port <= 65535):
        audit("service_add_reject", f"{name[:20]}:{port}")
        return RedirectResponse("/services?err=1", 303)
    lst = get_services()
    lst.append({"name": name, "url": url, "port": port,
                "group": group or "Інше", "desc": desc})
    save_services(lst)
    audit("service_add", f"{name} ({port})")
    return RedirectResponse("/services", 303)


@router.post("/services/toggle")
def services_toggle(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    svcs = get_services()
    if 0 <= idx < len(svcs):
        svc = svcs[idx]
        svc["enabled"] = not svc.get("enabled", True)
        save_services(svcs)
        audit("services_toggle", f"{svc.get('name', '')[:40]} -> {svc['enabled']}")
    return RedirectResponse("/services", 303)


@router.post("/services/delete")
def services_delete(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lst = get_services()
    if 0 <= idx < len(lst):
        gone = lst.pop(idx)
        save_services(lst)
        audit("service_delete", gone.get("name", ""))
    else:
        audit("service_delete_reject", str(idx))
    return RedirectResponse("/services", 303)


# ---------- SSH-ключі ----------
def _key_lines() -> list:
    try:
        return [l for l in KEYS_FILE.read_text().splitlines()
                if l.strip() and not l.lstrip().startswith("#")]
    except (FileNotFoundError, OSError):
        return []


@router.get("/keys", response_class=HTMLResponse)
def keys(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    rows = ""
    for i, line in enumerate(_key_lines()):
        parts = line.split()
        kind = parts[0] if parts else "?"
        fp = (parts[1][:28] + "…") if len(parts) > 1 else "?"
        comment = " ".join(parts[2:]) if len(parts) > 2 else ""
        rows += (f"<tr><td><span class='badge'>{e(kind)}</span></td>"
                 f"<td><code>{e(fp)}</code></td><td>{e(comment)}</td>"
                 f"<td><form class='inline' method='post' action='/keys/delete'>"
                 f"<input type='hidden' name='idx' value='{i}'>"
                 f"<button class='danger' data-tip='Видалення ключа з authorized_keys' "
                 f"onclick=\"return confirm('Видалити ключ? Якщо це останній ключ — ви втратите доступ до сервера по SSH!')\">"
                 f"Видалити</button></form></td></tr>")
    if not rows:
        rows = "<tr><td colspan='4' class='mut'>Ключів немає</td></tr>"
    form = f"""
<div class='card'><form method='post' action='/keys/add'>
<input name='key' placeholder='ssh-ed25519 AAAA… comment' style='width:100%' required>
<br><br><button>Додати ключ</button></form>
<p class='mut'>Вставте <b>публічний</b> ключ целиком — одним рядком, як у <code>~/.ssh/id_*.pub</code>.
Ключ дописується у <code>{e(KEYS_FILE)}</code>. Приватний ключ (.key) сюди не вставляти!</p></div>"""
    body = (head("SSH-ключі", f"Вміст authorized_keys ({len(_key_lines())} ключів) — доступ до сервера по SSH")
            + f"<div class='card'><table><tr><th>Тип</th><th>Відбиток</th><th>Коментар</th><th></th></tr>"
              f"{rows}</table></div>"
            + "<h2>Додати ключ</h2>" + form)
    return page("SSH-ключі", body, "/keys")


@router.post("/keys/add")
def keys_add(req: Request, key: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    key = key.strip()
    if not KEY_RE.match(key):
        audit("key_add_reject", key[:40])
        return RedirectResponse("/keys?err=1", 303)
    KEYS_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    existing = KEYS_FILE.read_text() if KEYS_FILE.exists() else ""
    KEYS_FILE.write_text(existing.rstrip("\n") + "\n" + key + "\n")
    os.chmod(KEYS_FILE, 0o600)
    audit("key_add", key.split()[1][:16] + "…")
    return RedirectResponse("/keys", 303)


@router.post("/keys/delete")
def keys_delete(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lines = _key_lines()
    if 0 <= idx < len(lines):
        gone = lines.pop(idx)
        KEYS_FILE.write_text("\n".join(lines) + ("\n" if lines else ""))
        os.chmod(KEYS_FILE, 0o600)
        audit("key_delete", gone.split()[1][:16] + "…" if len(gone.split()) > 1 else gone[:16])
    else:
        audit("key_delete_reject", str(idx))
    return RedirectResponse("/keys", 303)


# ---------- Аудит ----------
@router.get("/audit", response_class=HTMLResponse)
def audit_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    try:
        lines = AUDIT_FILE.read_text().strip().splitlines()[-150:][::-1]
    except (FileNotFoundError, OSError):
        lines = []
    rows = ""
    for line in lines:
        try:
            d = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        hhmm, date = "—", "—"
        try:
            dt = datetime.fromisoformat(d.get("t", ""))
            hhmm, date = dt.strftime("%H:%M"), dt.strftime("%d.%m.%Y")
        except (ValueError, TypeError):
            pass
        rows += (f"<tr><td>{e(hhmm)}</td><td class='mut'>{e(date)}</td>"
                 f"<td>{e(d.get('ip', ''))}</td><td><b>{e(d.get('action', ''))}</b></td>"
                 f"<td class='mut'>{e(d.get('detail', ''))}</td></tr>")
    if not rows:
        rows = "<tr><td colspan='5' class='mut'>Журнал порожній</td></tr>"
    body = (head("Аудит", "Останні 150 подій (нові зверху, час UTC) — входи, зміни ключів, сервісів і пароля")
            + f"<div class='card'><table><tr><th>Час</th><th>Дата</th><th>IP</th>"
              f"<th>Дія</th><th>Деталі</th></tr>{rows}</table></div>")
    return page("Аудит", body, "/audit")


# ---------- Налаштування ----------
@router.get("/settings", response_class=HTMLResponse)
def settings(req: Request):
    if not session_ok(req):
        return LOGIN
    ip = set_ip(req)
    q = req.url.query
    banner = ""
    if "ok=1" in q:
        banner = "<p class='ok'>Пароль змінено.</p>"
    elif "err=1" in q:
        banner = "<p class='err'>Помилка: поточний пароль невірний, нові паролі не збігаються або коротші за 8 символів.</p>"
    form = f"""
<div class='card'><form method='post' action='/settings/password'>
<div class='row'>
<input type='password' name='current' placeholder='Поточний пароль' required style='flex:1;min-width:200px'>
<input type='password' name='new1' placeholder='Новий пароль (мін. 8)' minlength='8' required style='flex:1;min-width:200px'>
<input type='password' name='new2' placeholder='Повторіть новий пароль' minlength='8' required style='flex:1;min-width:200px'>
</div><br><button>Змінити пароль</button></form></div>"""
    a = load_auth()
    fl = int(a.get("fails_limit", 5))
    ls_min = int(a.get("lockout_seconds", 900)) // 60
    if "lockout=1" in q:
        banner += "<p class='ok'>Налаштування блокування збережено.</p>"
    if "err=lockout" in q:
        banner += "<p class='err'>Некоректні значення блокування (3–10 спроб, 5–120 хв).</p>"

    # --- 2FA ---
    if a.get("totp_enabled"):
        tfa = ("<div class='card'><div class='kv'><span>Стан</span>"
               "<span class='badge ok'>увімкнено</span></div>"
               "<div class='kv'><span>Вхід</span>"
               "<span class='mut'>пароль + 6-значний код (або recovery-код)</span></div></div>")
    elif a.get("totp_pending"):
        tfa = ("<div class='card'><p class='mut'>Налаштування 2FA розпочато, але код ще не підтверджено.</p>"
               "<a href='/settings/2fa/setup'><button>Продовжити налаштування</button></a></div>")
    else:
        tfa = ("<div class='card'><form method='post' action='/settings/2fa/start'>"
               "<button>Увімкнути 2FA</button> "
               "<span class='mut' data-tip='Google Authenticator / Aegis: після пароля потрібен "
               "одноразовий 6-значний код TOTP'> пароль + одноразовий 6-значний код</span></form></div>")

    # --- мережа ---
    ext_ip = "неможливо визначити"
    try:
        with urlopen("https://api.ipify.org", timeout=4) as r:
            ext_ip = r.read().decode("utf-8", "replace").strip()[:45] or ext_ip
    except Exception:
        pass
    lan_ip = HOST_IP
    try:
        _s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        _s.connect(("1.1.1.1", 80))
        lan_ip = _s.getsockname()[0]
        _s.close()
    except OSError:
        pass
    net = ("<div class='card'>"
           f"<div class='kv'><span data-tip='Адреса, за якою сервер видно з інтернету'>Зовнішня IP</span>"
           f"<span><code>{e(ext_ip)}</code></span></div>"
           f"<div class='kv'><span data-tip='Адреса у локальній мережі'>LAN IP</span>"
           f"<span><code>{e(lan_ip)}</code></span></div>"
           "</div>")

    # --- блокування входу ---
    lock = f"""
<div class='card'><form method='post' action='/settings/lockout'>
<div class='row'>
<input type='number' name='max_fails' min='3' max='10' value='{fl}' required
       data-tip='Скільки невдалих спроб підряд перед блокуванням (3–10)' style='width:120px'>
<input type='number' name='lockout_minutes' min='5' max='120' value='{ls_min}' required
       data-tip='На скільки хвилин блокується вхід (5–120)' style='width:140px'>
</div><br><button>Зберегти</button>
<span class='mut' style='font-size:12px'> Зараз: {fl} невдалих -> {ls_min} хв блокування.</span></form></div>"""

    info = "<div class='card'>" + "".join([
        f"<div class='kv'><span data-tip='Адреса, з якої ви зараз зайшли'>Ваш IP</span><span>{e(ip)}</span></div>",
        "<div class='kv'><span>Тривалість сесії</span><span class='mut'>12 годин</span></div>",
        f"<div class='kv'><span data-tip='Після цієї кількості невдалих спроб вхід блокується'>Блокування входу</span>"
        f"<span class='mut'>{fl} невдалих -> {ls_min} хв</span></div>",
    ]) + "</div>"
    body = (head("Налаштування", "Пароль, 2FA, мережа та блокування входу")
            + banner + "<h2>Зміна пароля</h2>" + form
            + "<h2>Двофакторна автентифікація (TOTP)</h2>" + tfa
            + "<h2>Мережа</h2>" + net
            + "<h2>Блокування входу</h2>" + lock
            + "<h2>Інформація</h2>" + info
            + "<h2>Сесія</h2><div class='card'>"
              "<a href='/logout'><button class='gray'>Вийти</button></a> "
              "<span class='mut'>Завершити поточну сесію на цій панелі</span></div>")
    return page("Налаштування", body, "/settings")


@router.post("/settings/password")
def settings_password(req: Request, current: str = Form(""),
                      new1: str = Form(""), new2: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    a = load_auth()
    if not check_pw(current, a) or new1 != new2 or len(new1) < 8:
        audit("password_change_reject")
        return RedirectResponse("/settings?err=1", 303)
    a["salt"] = secrets.token_bytes(16).hex()
    a["hash"] = hashlib.pbkdf2_hmac("sha256", new1.encode(),
                                    bytes.fromhex(a["salt"]), 200_000).hex()
    save_auth(a)
    audit("password_change")
    return RedirectResponse("/settings?ok=1", 303)


@router.get("/logout")
def logout(req: Request):
    if session_ok(req):
        set_ip(req)
        audit("logout")
    r = RedirectResponse("/login", 303)
    r.delete_cookie("lh_session")
    return r


# ==================== Частина A: drill-down безпеки ====================

_FAIL_RE = re.compile(
    r"Failed password for (?:invalid user )?(?P<user>\S+) from (?P<ip>\S+)(?: port (?P<port>\d+))?")
_INVALID_RE = re.compile(r"Invalid user (?P<user>\S+) from (?P<ip>\S+)(?: port (?P<port>\d+))?")
_CLOSED_RE = re.compile(r"Connection closed by (?:invalid user |authenticating user )?"
                        r"(?P<user>\S+) (?P<ip>\d+\.\d+\.\d+\.\d+) port (?P<port>\d+)")
_CLOSED_NOUSER_RE = re.compile(r"Connection closed by (?P<ip>\d+\.\d+\.\d+\.\d+) port (?P<port>\d+)")
_ACCEPTED_RE = re.compile(r"Accepted (?P<method>\S+) for (?P<user>\S+) from (?P<ip>\S+) port (?P<port>\d+)")
_PWD_RE = re.compile(r"\b(?:password|pass|pwd)\s*[=:]\s*(?P<pw>\S+)", re.I)
_IP_ONLY_RE = re.compile(r"^(\d{1,3}\.){3}\d{1,3}$")


def _ssh_events() -> list:
    """Події SSH за 24 години (хронологічно): t, kind, ip, port, user, method, password."""
    out = run_cmd(["journalctl", "-u", "ssh", "-u", "sshd", "--since", "-24 hours",
                   "--no-pager", "-o", "short"], timeout=20)
    events = []
    for line in out.splitlines():
        m = _ACCEPTED_RE.search(line)
        if m:
            ev = {"kind": "Accepted", "method": m.group("method"), "user": m.group("user"),
                  "ip": m.group("ip"), "port": m.group("port")}
        else:
            if "Failed password" not in line and "Invalid user" not in line \
                    and "Connection closed by" not in line:
                continue
            m = (_FAIL_RE.search(line) or _INVALID_RE.search(line)
                 or _CLOSED_RE.search(line) or _CLOSED_NOUSER_RE.search(line))
            if not m:
                continue
            d = m.groupdict()
            kind = ("Failed password" if "Failed password" in line
                    else "Invalid user" if "Invalid user" in line else "Connection closed")
            ev = {"kind": kind, "method": "", "user": d.get("user") or "—",
                  "ip": d.get("ip") or "—", "port": d.get("port") or "—"}
        pw = _PWD_RE.search(line)
        ev["password"] = pw.group("pw") if pw else ""
        parts = line.split()
        ev["t"] = " ".join(parts[:3]) if len(parts) >= 3 else "—"
        events.append(ev)
    return events


def _sudo_ok() -> bool:
    return bool(run_cmd(["sudo", "-n", "true"]))


@router.get("/security/detail/failed", response_class=HTMLResponse)
def detail_failed(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _plat_ok():   # не Linux: вкладка недоступна, кнопки бану не показуємо
        body = (head("Невдалі входи",
                     "Події sshd за 24 години: Failed password / Invalid user / розірвані з'єднання")
                + _plat_note() + "<p><a href='/security'>Назад до «Безпека»</a></p>")
        return page("Невдалі входи", body, "/security")
    q = req.url.query
    note = ""
    if "banned=" in q:
        note = f"<div class='top-note ok'>IP <code>{e(q.split('banned=', 1)[1].split('&')[0])}</code> забанено через UFW.</div>"
    elif "err=sudo" in q:
        note = ("<div class='top-note'><span class='err'>Безпарольний sudo недоступний — "
                "забаньте вручну: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code></span></div>")
    elif "err=ip" in q:
        note = "<div class='top-note'><span class='err'>Некоректний IP.</span></div>"

    events = _ssh_events()
    failed = [ev for ev in events if ev["kind"] != "Accepted"][-150:][::-1]

    rows = ""
    for ev in failed:
        ip = ev["ip"] if _IP_ONLY_RE.match(ev["ip"]) else ""
        ban_btn = (f"<form class='inline' method='post' action='/security/ban'>"
                   f"<input type='hidden' name='ip' value='{e(ip)}'>"
                   f"<button class='danger' data-tip='sudo ufw insert 1 deny from {e(ip)}'>"
                   f"Забанити назавжди</button></form>" if ip else "")
        rows += (f"<tr><td class='mut'>{e(ev['t'])}</td><td><code>{e(ev['ip'])}</code></td>"
                 f"<td>{e(ev['port'])}</td><td><span class='badge bad'>{e(ev['kind'])}</span></td>"
                 f"<td>{e(ev['user'])}</td>"
                 f"<td class='mut' data-tip='Пароль зустрічається у журналі лише при дебазі MySQL/PAM'>{e(ev['password'] or '—')}</td>"
                 f"<td>{ban_btn}</td></tr>")
    if not rows:
        rows = "<tr><td colspan='7' class='mut'>Невдалих спроб не зафіксовано</td></tr>"

    agg: dict = {}
    for ev in events:
        if ev["kind"] == "Accepted" or not _IP_ONLY_RE.match(ev["ip"]):
            continue
        d = agg.setdefault(ev["ip"], {"n": 0, "first": ev["t"], "last": ev["t"]})
        d["n"] += 1
        d["first"] = min(d["first"], ev["t"])
        d["last"] = max(d["last"], ev["t"])
    arows = ""
    for ip, d in sorted(agg.items(), key=lambda kv: -kv[1]["n"]):
        arows += (f"<tr><td><code>{e(ip)}</code></td><td><b>{d['n']}</b></td>"
                  f"<td class='mut'>{e(d['first'])}</td><td class='mut'>{e(d['last'])}</td>"
                  f"<td><form class='inline' method='post' action='/security/ban'>"
                  f"<input type='hidden' name='ip' value='{e(ip)}'>"
                  f"<button class='danger'>Забанити назавжди</button></form></td></tr>")
    if not arows:
        arows = "<tr><td colspan='5' class='mut'>Зовнішніх агресорів немає</td></tr>"

    body = (head("Невдалі входи", "Події sshd за 24 години: Failed password / Invalid user / розірвані з'єднання")
            + note
            + f"<h2>Агрегація за IP</h2><div class='card'><table>"
              f"<tr><th>IP</th><th>Спроб</th><th>Перша</th><th>Остання</th><th></th></tr>{arows}</table></div>"
            + f"<h2>Останні 150 подій</h2><div class='card'><table>"
              f"<tr><th>Час</th><th>IP</th><th>Порт</th><th>Подія</th><th>Користувач</th>"
              f"<th>Пароль</th><th></th></tr>{rows}</table></div>"
            + "<p><a href='/security'>Назад до «Безпека»</a></p>")
    return page("Невдалі входи", body, "/security")


@router.post("/security/ban")
def security_ban(req: Request, ip: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _plat_ok():   # ufw є лише на Linux
        audit("ip_ban_reject", f"{ip[:40]}: платформа не Linux")
        return RedirectResponse("/security/detail/failed", 303)
    ip = ip.strip()
    if not _IP_ONLY_RE.match(ip):
        audit("ip_ban_reject", ip[:40])
        return RedirectResponse("/security/detail/failed?err=ip", 303)
    if not _sudo_ok():
        audit("ip_ban_fail", f"{ip}: sudo -n недоступний")
        return RedirectResponse("/security/detail/failed?err=sudo", 303)
    run_cmd(["sudo", "-n", "ufw", "insert", "1", "deny", "from", ip], timeout=30)
    audit("ip_ban", ip)
    return RedirectResponse(f"/security/detail/failed?banned={ip}", 303)


@router.get("/security/detail/bans", response_class=HTMLResponse)
def detail_bans(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _plat_ok():   # не Linux: вкладка недоступна
        body = (head("Бани fail2ban", "Поточні заблоковані IP у jail sshd та розбан")
                + _plat_note() + "<p><a href='/security'>Назад до «Безпека»</a></p>")
        return page("Бани fail2ban", body, "/security")
    q = req.url.query
    note = ""
    if "unbanned=" in q:
        note = f"<div class='top-note ok'>IP <code>{e(q.split('unbanned=', 1)[1].split('&')[0])}</code> розбанено.</div>"
    elif "err=sudo" in q:
        note = ("<div class='top-note'><span class='err'>Безпарольний sudo недоступний — "
                "розбаніть вручну: <code>sudo fail2ban-client set sshd unbanip &lt;IP&gt;</code></span></div>")
    elif "err=ip" in q:
        note = "<div class='top-note'><span class='err'>Некоректний IP або jail.</span></div>"

    sudo_ok = _sudo_ok()
    ips: list = []
    meta: dict = {}  # ip -> (jail, "date time")
    src = "fail2ban-client"
    if sudo_ok:
        out = run_cmd(["sudo", "-n", "fail2ban-client", "status", "sshd"], timeout=15)
        m = re.search(r"IP list:\s*(\S.*)", out)
        if m:
            ips = m.group(1).split()
        log = run_cmd(["sudo", "-n", "cat", "/var/log/fail2ban.log"], timeout=15)
    else:
        try:
            log = Path("/var/log/fail2ban.log").read_text(errors="replace")
            src = "/var/log/fail2ban.log"
        except OSError:
            log = ""
            src = ""
    for line in log.splitlines():
        m = re.search(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}).*?\[([\w.-]+)\]\s+Ban\s+(\d+\.\d+\.\d+\.\d+)\s*$", line)
        if m:
            meta[m.group(3)] = (m.group(2), m.group(1))
            if m.group(3) not in ips and not sudo_ok:
                ips.append(m.group(3))

    rows = ""
    for ip in sorted(set(ips)):
        jail, bt = meta.get(ip, ("sshd", "—"))
        can_unban = sudo_ok and jail == "sshd"
        btn = (f"<form class='inline' method='post' action='/security/unban'>"
               f"<input type='hidden' name='ip' value='{e(ip)}'>"
               f"<input type='hidden' name='jail' value='{e(jail)}'>"
               f"<button class='gray'>Розбанити</button></form>" if can_unban
               else "<span class='mut'>вручну</span>")
        rows += (f"<tr><td><code>{e(ip)}</code></td><td class='mut'>{e(bt)}</td>"
                 f"<td><span class='badge'>{e(jail)}</span></td><td>{btn}</td></tr>")
    if not rows:
        rows = "<tr><td colspan='4' class='mut'>Активних банів немає</td></tr>"

    if not sudo_ok and not src:
        note += ("<div class='top-note'><span class='err'>Безпарольний sudo недоступний і журнал "
                 "/var/log/fail2ban.log не читається. Дізнатися бан неможливо — перевірте права "
                 "або налаштуйте NOPASSWD для fail2ban-client.</span></div>")
    elif not sudo_ok and src == "/var/log/fail2ban.log":
        note += ("<div class='top-note' data-tip='Список з журналу може містити IP, які вже розбанені'>"
                 "Дані з журналу fail2ban (client без sudo недоступний).</div>")

    body = (head("Бани fail2ban", "Поточні заблоковані IP у jail sshd та розбан")
            + note
            + f"<div class='card'><table><tr><th>IP</th><th>Час бану</th><th>Jail</th><th></th></tr>"
              f"{rows}</table></div>"
            + "<p><a href='/security'>Назад до «Безпека»</a></p>")
    return page("Бани fail2ban", body, "/security")


@router.post("/security/unban")
def security_unban(req: Request, ip: str = Form(""), jail: str = Form("sshd")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _plat_ok():   # fail2ban-client є лише на Linux
        audit("ip_unban_reject", f"{ip[:40]}: платформа не Linux")
        return RedirectResponse("/security/detail/bans", 303)
    ip = ip.strip()
    jail = jail.strip() if re.match(r"^[\w.-]+$", jail.strip()) else "sshd"
    if not _IP_ONLY_RE.match(ip):
        audit("ip_unban_reject", f"{ip} ({jail})")
        return RedirectResponse("/security/detail/bans?err=ip", 303)
    if not _sudo_ok():
        audit("ip_unban_fail", f"{ip}: sudo -n недоступний")
        return RedirectResponse("/security/detail/bans?err=sudo", 303)
    run_cmd(["sudo", "-n", "fail2ban-client", "set", jail, "unbanip", ip], timeout=15)
    audit("ip_unban", f"{ip} ({jail})")
    return RedirectResponse(f"/security/detail/bans?unbanned={ip}", 303)


@router.get("/security/detail/success", response_class=HTMLResponse)
def detail_success(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _plat_ok():   # не Linux: вкладка недоступна
        body = (head("Успішні входи", "Accepted-події sshd за 24 години: хто, звідки і яким методом")
                + _plat_note() + "<p><a href='/security'>Назад до «Безпека»</a></p>")
        return page("Успішні входи", body, "/security")
    events = [ev for ev in _ssh_events() if ev["kind"] == "Accepted"][-150:][::-1]
    rows = ""
    for ev in events:
        badge = ("<span class='badge ok'>LAN</span>" if LAN_RE.match(ev["ip"])
                 else "<span class='badge bad'>ЗОВНІШНІЙ</span>")
        rows += (f"<tr><td class='mut'>{e(ev['t'])}</td><td><b>{e(ev['user'])}</b></td>"
                 f"<td><code>{e(ev['ip'])}</code></td><td>{e(ev['method'])}</td>"
                 f"<td>{badge}</td></tr>")
    if not rows:
        rows = "<tr><td colspan='5' class='mut'>Успішних входів за 24 години немає</td></tr>"
    body = (head("Успішні входи", "Accepted-події sshd за 24 години: хто, звідки і яким методом")
            + f"<div class='card'><table><tr><th>Час</th><th>Користувач</th><th>IP</th>"
              f"<th>Метод</th><th>Джерело</th></tr>{rows}</table></div>"
            + "<p><a href='/security'>Назад до «Безпека»</a></p>")
    return page("Успішні входи", body, "/security")


@router.get("/security/detail/ports", response_class=HTMLResponse)
def detail_ports(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _plat_ok():   # ss/nc — Linux-інструменти
        body = (head("Прослуховувані порти", "ss -tlnp: адреса, процес, відомий сервіс, активні з'єднання")
                + _plat_note() + "<p><a href='/security'>Назад до «Безпека»</a></p>")
        return page("Порти", body, "/security")
    q = req.url.query
    port_f = None
    mp = re.search(r"(?:^|&)port=(\d+)", q)
    if mp:
        port_f = int(mp.group(1))
    note = ""
    if "scan=" in q:
        scan = q.split("scan=", 1)[1].split("&")[0]
        p_ok = "succeeded" in scan or "open" in scan
        note = (f"<div class='top-note'>Сканування: <span class='{'ok' if p_ok else 'err'}'>"
                f"{e(scan[:200])}</span></div>")

    out = run_cmd(["ss", "-tlnp"])
    ports: dict = {}  # port -> {"addr": set, "proc": str}
    for line in out.splitlines()[1:]:
        p = line.split()
        if len(p) < 4 or p[0] != "LISTEN":
            continue
        local = p[3]
        addr, _, ps = local.rpartition(":")
        try:
            port = int(ps)
        except ValueError:
            continue
        mu = re.search(r'users:\(\("([^"]+)"', line)
        d = ports.setdefault(port, {"addr": set(), "proc": mu.group(1) if mu else "—"})
        d["addr"].add(addr or "*")

    est = run_cmd(["ss", "-tn", "state", "established"])
    counts: dict = {}
    for line in est.splitlines()[1:]:
        p = line.split()
        if len(p) >= 4 and ":" in p[3]:
            try:
                lp = int(p[3].rsplit(":", 1)[1])
            except ValueError:
                continue
            counts[lp] = counts.get(lp, 0) + 1

    known = {svc.get("port"): svc.get("name", "") for svc in get_services() if svc.get("port")}
    shown = sorted([p for p in ports if port_f is None or p == port_f])
    rows = ""
    for port in shown:
        d = ports[port]
        svc = known.get(port, "")
        svc_html = f"<span class='badge ok'>{e(svc)}</span>" if svc else "<span class='mut'>невідомий</span>"
        n = counts.get(port, 0)
        rows += (f"<tr><td><a href='/security/detail/ports?port={port}'><b>{port}</b></a></td>"
                 f"<td class='mut'>{e(', '.join(sorted(d['addr'])))}</td>"
                 f"<td>{e(d['proc'])}</td><td>{svc_html}</td>"
                 f"<td>{n}</td>"
                 f"<td><form class='inline' method='post' action='/security/portscan'>"
                 f"<input type='hidden' name='port' value='{port}'>"
                 f"<button class='gray' data-tip='nc -zv localhost {port} на сервері'>Сканувати</button></form></td></tr>")
    if not rows:
        rows = "<tr><td colspan='6' class='mut'>Прослуховуваних портів не знайдено</td></tr>"
    if port_f is not None:
        note += (f"<div class='top-note'>Фільтр: порт <b>{port_f}</b>. "
                 f"<a href='/security/detail/ports'>Показати всі</a></div>")

    body = (head("Прослуховувані порти", "ss -tlnp: адреса, процес, відомий сервіс, активні з'єднання")
            + note
            + f"<div class='card'><table><tr><th>Порт</th><th>Адреса</th><th>Процес</th>"
              f"<th>Сервіс</th><th>З'єднань зараз</th><th></th></tr>{rows}</table></div>"
            + "<p class='mut'>ss без sudo показує процеси лише власних з'єднань — «—» означає системний процес.</p>"
              "<p><a href='/security'>Назад до «Безпека»</a></p>")
    return page("Порти", body, "/security")


@router.post("/security/portscan")
def security_portscan(req: Request, port: int = Form(0)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _plat_ok():   # nc — Linux-інструмент
        audit("portscan_reject", f"{port}: платформа не Linux")
        return RedirectResponse("/security/detail/ports", 303)
    if not (1 <= port <= 65535):
        audit("portscan_reject", str(port))
        return RedirectResponse("/security/detail/ports", 303)
    out = run_cmd(["bash", "-c", f"nc -zv localhost {port} 2>&1"], timeout=15)
    audit("portscan", f"localhost:{port}")
    msg = (out.strip().splitlines()[-1] if out.strip()
           else f"nc: порт {port} не відповів або nc недоступний")
    from urllib.parse import quote
    return RedirectResponse(f"/security/detail/ports?port={port}&scan={quote(msg[:200])}", 303)


# ---------- методи захисту ----------
PROTECT_ITEMS = {
    "auto_updates": {
        "label": "Автооновлення (unattended-upgrades)",
        "tip": "Автоматичні security-оновлення пакетів щодня, без вашої участі.",
        "cmd": "sudo apt install unattended-upgrades\n"
               "sudo dpkg-reconfigure --priority=low unattended-upgrades\n"
               "sudo systemctl enable --now unattended-upgrades",
    },
    "apparmor": {
        "label": "AppArmor",
        "tip": "Мандатний контроль доступу для програм: обмежує шкоду від скомпромісованого сервісу.",
        "cmd": "sudo apt install apparmor apparmor-utils\n"
               "sudo systemctl enable --now apparmor\n"
               "sudo aa-status",
    },
    "antivirus": {
        "label": "Антивірус (ClamAV)",
        "tip": "Періодичне сканування файлів, які завантажуються на сервер.",
        "cmd": "sudo apt install clamav clamav-daemon\n"
               "sudo freshclam\n"
               "sudo systemctl enable --now clamav-freshclam\n"
               "# разовий скан:\n"
               "sudo clamscan -r --bell -i /home",
    },
    "rkhunter": {
        "label": "Перевірка rootkit (rkhunter)",
        "tip": "Шукає ознаки rootkit'ів і бекдорів у системі.",
        "cmd": "sudo apt install rkhunter\n"
               "sudo rkhunter --update\n"
               "sudo rkhunter --propupd\n"
               "sudo rkhunter --check --sk",
    },
    "auditd": {
        "label": "auditd",
        "tip": "Журналювання системних подій: входи, зміни файлів, виклики.",
        "cmd": "sudo apt install auditd\n"
               "sudo systemctl enable --now auditd\n"
               "sudo ausearch -k sshd",
    },
    "portknock": {
        "label": "Port-knocking (knockd)",
        "tip": "SSH-порт відкривається лише після правильної послідовності «стуків».",
        "cmd": "sudo apt install knockd\n"
               "# у /etc/knockd.conf задайте послідовність портів і дію ufw allow:\n"
               "sudo nano /etc/knockd.conf\n"
               "sudo systemctl enable --now knockd",
    },
}

PROTECT_FILE = DATA / "protect.json"


def _load_protect() -> dict:
    try:
        return json.loads(PROTECT_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _save_protect(p: dict):
    PROTECT_FILE.write_text(json.dumps(p, ensure_ascii=False, indent=1))


def _protect_detected(item: str) -> bool:
    if item == "auto_updates":
        return (run_cmd(["systemctl", "is-active", "unattended-upgrades"]).strip() == "active"
                or Path("/usr/bin/unattended-upgrade").exists())
    if item == "apparmor":
        return Path("/sys/kernel/security/apparmor").exists()
    if item == "antivirus":
        return any(shutil.which(x) for x in ("clamd", "clamscan", "freshclam"))
    if item == "rkhunter":
        return shutil.which("rkhunter") is not None
    if item == "auditd":
        return run_cmd(["systemctl", "is-active", "auditd"]).strip() == "active"
    if item == "portknock":
        return run_cmd(["systemctl", "is-active", "knockd"]).strip() == "active"
    return False


@router.get("/security/detail/protect", response_class=HTMLResponse)
def detail_protect(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _plat_ok():   # systemctl/ufw/sshd_config — Linux-специфіка
        body = (head("Методи захисту", "Поточний стан захисту сервера та чекліст додаткових заходів")
                + _plat_note() + "<p><a href='/security'>Назад до «Безпека»</a></p>")
        return page("Методи захисту", body, "/security")
    note = ""
    if "ok=1" in req.url.query:
        note = "<div class='top-note ok'>Стан збережено.</div>"

    # поточний стан базових захистів
    f2b = run_cmd(["systemctl", "is-active", "fail2ban"]).strip() == "active"
    ufw_out = run_cmd(["sudo", "-n", "ufw", "status"], timeout=15)
    if ufw_out:
        ufw_active = ufw_out.strip().splitlines()[0].strip().lower() == "active"
        ufw_html = ("<span class='badge ok'>active</span>" if ufw_active
                    else "<span class='badge warn'>inactive</span>")
    else:
        ufw_html = "<span class='badge'>невідомо (нема sudo)</span>"
    sshd_cfg = ""
    try:
        sshd_cfg = Path("/etc/ssh/sshd_config").read_text(errors="replace")
    except OSError:
        sshd_cfg = run_cmd(["sshd", "-T"])
    mport = re.search(r"^\s*Port\s+(\d+)", sshd_cfg, re.M)
    mroot = re.search(r"^\s*PermitRootLogin\s+(\S+)", sshd_cfg, re.M)
    base = "<div class='card'>" + "".join([
        f"<div class='kv'><span data-tip='Демон, який автоматично банить IP за підбір пароля'>fail2ban</span>"
        f"<span class='badge {'ok' if f2b else 'bad'}'>{'active' if f2b else 'не активний'}</span></div>",
        f"<div class='kv'><span data-tip='Мережевий фільтр: все вхідне заборонено за замовчуванням'>UFW</span>{ufw_html}</div>",
        f"<div class='kv'><span data-tip='Нестандартний порт зменшує шум від ботів'>SSH порт</span>"
        f"<span class='badge'>{e(mport.group(1) if mport else SSH_PORT)}</span></div>",
        f"<div class='kv'><span data-tip='Краще prohibit-password: root лише по ключу, не по паролю'>"
        f"PermitRootLogin</span><span class='badge {'' if (mroot and mroot.group(1) == 'prohibit-password') else 'warn'}'>"
        f"{e(mroot.group(1) if mroot else '—')}</span></div>",
    ]) + "</div>"

    saved = _load_protect()
    rows = ""
    for item, info in PROTECT_ITEMS.items():
        st = saved.get(item, {}).get("state", "")
        det = _protect_detected(item)
        if st == "applied":
            st_html = "<span class='badge ok'>застосовано</span>"
        elif st == "skipped":
            st_html = "<span class='badge warn'>пропущено</span>"
        else:
            st_html = ("<span class='badge ok'>в системі</span>" if det
                       else "<span class='badge'>не виявлено</span>")
        rows += (f"<tr><td><span data-tip='{e(info['tip'])}'><b>{e(info['label'])}</b></span></td>"
                 f"<td>{st_html}</td>"
                 f"<td><form class='inline' method='post' action='/security/protect/toggle'>"
                 f"<input type='hidden' name='item' value='{item}'>"
                 f"<input type='hidden' name='state' value='applied'>"
                 f"<button class='gray' data-tip='Позначити: я застосував це вручну'>Застосовано</button></form> "
                 f"<form class='inline' method='post' action='/security/protect/toggle'>"
                 f"<input type='hidden' name='item' value='{item}'>"
                 f"<input type='hidden' name='state' value='skipped'>"
                 f"<button class='gray' data-tip='Позначити: пропускаю'>Пропустити</button></form></td>"
                 f"<td><details><summary class='mut' style='cursor:pointer'>Інструкція</summary>"
                 f"<pre>{e(info['cmd'])}</pre>"
                 f"<p class='mut'>Скопіюйте sudo-команди та виконайте самі у SSH-сесії.</p></details></td></tr>")

    body = (head("Методи захисту", "Поточний стан захисту сервера та чекліст додаткових заходів")
            + note + f"<h2>Поточний стан</h2>" + base
            + "<h2>Рекомендовані додаткові заходи</h2>"
              f"<div class='card'><table><tr><th>Захід</th><th>Стан</th><th>Відмітка</th><th></th></tr>"
              f"{rows}</table></div>"
            + "<p><a href='/security'>Назад до «Безпека»</a></p>")
    return page("Методи захисту", body, "/security")


@router.post("/security/protect/toggle")
def protect_toggle(req: Request, item: str = Form(""), state: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if item not in PROTECT_ITEMS or state not in ("applied", "skipped"):
        audit("protect_toggle_reject", f"{item}={state}")
        return RedirectResponse("/security/detail/protect", 303)
    p = _load_protect()
    p[item] = {"state": state, "t": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    _save_protect(p)
    audit("protect_toggle", f"{item}={state}")
    return RedirectResponse("/security/detail/protect?ok=1", 303)


# ==================== Частина B: 2FA (TOTP), мережа, блокування ====================

PRE_AUTH = "lh_pre_auth"
PRE_AUTH_TTL = 5 * 60


def set_pre_auth(resp):
    """Cookie-претендент після вірного пароля: 5 хв, чекає TOTP-код."""
    a = load_auth()
    payload = base64.urlsafe_b64encode(
        json.dumps({"pre": "user", "exp": time.time() + PRE_AUTH_TTL}).encode()).decode()
    resp.set_cookie(PRE_AUTH, f"{payload}.{sign(payload, a['secret'])}",
                    httponly=True, samesite="strict", max_age=PRE_AUTH_TTL)
    return resp


def pre_auth_ok(req: Request) -> bool:
    a = load_auth()
    tok = req.cookies.get(PRE_AUTH, "")
    if not tok or "." not in tok:
        return False
    payload, sig = tok.rsplit(".", 1)
    if not hmac.compare_digest(sign(payload, a["secret"]), sig):
        return False
    try:
        d = json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return False
    return d.get("pre") == "user" and d.get("exp", 0) > time.time()


def _totp(secret_b32: str, counter: int) -> str:
    key = base64.b32decode(secret_b32, casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = digest[19] & 0x0F
    val = ((digest[o] & 0x7F) << 24 | digest[o + 1] << 16 | digest[o + 2] << 8 | digest[o + 3]) % 10 ** 6
    return f"{val:06d}"


def totp_check(secret_b32: str, code: str, window: int = 1) -> bool:
    """RFC 6238: HMAC-SHA1, крок 30 с, 6 цифр, вікно ±1 крок."""
    code = code.strip()
    if not code.isdigit() or len(code) != 6 or not secret_b32:
        return False
    counter = int(time.time()) // 30
    for off in range(-window, window + 1):
        if hmac.compare_digest(_totp(secret_b32, counter + off), code):
            return True
    return False


def _recovery_hash(code: str) -> str:
    return hashlib.sha256(code.strip().lower().replace(" ", "").replace("-", "").encode()).hexdigest()


@router.post("/settings/2fa/start")
def tfa_start(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    a = load_auth()
    if a.get("totp_enabled"):
        return RedirectResponse("/settings", 303)
    a["totp_secret"] = base64.b32encode(secrets.token_bytes(20)).decode()
    a["totp_pending"] = True
    save_auth(a)
    audit("2fa_start")
    return RedirectResponse("/settings/2fa/setup", 303)


@router.get("/settings/2fa/setup", response_class=HTMLResponse)
def tfa_setup(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    a = load_auth()
    if a.get("totp_enabled") or not a.get("totp_pending") or not a.get("totp_secret"):
        return RedirectResponse("/settings", 303)
    secret = a["totp_secret"]
    otpauth = f"otpauth://totp/LocalHub:user?secret={secret}&issuer=LocalHub&digits=6&period=30"
    qr_html = f"""
<div id='qrbox' style='background:#fff;padding:12px;border-radius:10px;width:204px;margin:10px 0'></div>
<div id='qrmanual' style='display:none'>
  <p class='mut'>QR-код недоступний (CDN недосяжний). Введіть секрет вручну:</p>
  <pre style='user-select:all'>{e(secret)}</pre>
  <p class='mut'>Тип: TOTP · Алгоритм: SHA1 · Цифр: 6 · Період: 30 с</p>
</div>
<script src='https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js'
        onerror="document.getElementById('qrbox').style.display='none';document.getElementById('qrmanual').style.display='block'"></script>
<script>
try {{
  new QRCode(document.getElementById('qrbox'),
    {{ text: {json.dumps(otpauth)}, width: 180, height: 180, correctLevel: QRCode.CorrectLevel.M }});
}} catch (err) {{
  document.getElementById('qrbox').style.display='none';
  document.getElementById('qrmanual').style.display='block';
}}
</script>"""
    err = "<p class='err'>Невірний код — перевірте час на телефоні та спробуйте ще раз.</p>" \
        if "err" in req.url.query else ""
    body = (head("Увімкнення 2FA", "Крок 1: відскануйте QR-код у Google Authenticator або Aegis · "
                           "Крок 2: введіть 6-значний код")
            + err + qr_html
            + "<div class='card'><form method='post' action='/settings/2fa/enable'>"
              "<input name='code' placeholder='6-значний код' maxlength='6' "
              "pattern='\\d{6}' inputmode='numeric' required style='width:160px'> "
              "<button>Підтвердити</button></form></div>"
            + "<p><a href='/settings'>Назад до «Налаштування»</a></p>")
    return page("Увімкнення 2FA", body, "/settings")


@router.post("/settings/2fa/enable")
def tfa_enable(req: Request, code: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    a = load_auth()
    if a.get("totp_enabled") or not a.get("totp_pending") or not a.get("totp_secret"):
        audit("2fa_enable_reject", "немає pending-секрету")
        return RedirectResponse("/settings", 303)
    if not totp_check(a["totp_secret"], code):
        audit("2fa_enable_fail", "невірний код")
        return RedirectResponse("/settings/2fa/setup?err=1", 303)
    a["totp_enabled"] = True
    a["totp_pending"] = False
    codes_plain = [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(8)]
    a["totp_recovery"] = [_recovery_hash(c) for c in codes_plain]
    a["totp_recovery_plain"] = codes_plain
    save_auth(a)
    audit("2fa_enable")
    return RedirectResponse("/settings/2fa/codes", 303)


@router.get("/settings/2fa/codes", response_class=HTMLResponse)
def tfa_codes(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    a = load_auth()
    plain = a.pop("totp_recovery_plain", None)
    if not plain:
        return RedirectResponse("/settings", 303)
    save_auth(a)  # показуємо один раз: прибрали відкритий текст, лишились лише хеші
    codes_html = "<div class='card'>" + "".join(
        f"<div class='kv'><span class='mut'>код {i + 1}</span>"
        f"<code style='user-select:all;font-size:16px'>{e(c)}</code></div>"
        for i, c in enumerate(plain)) + "</div>"
    body = (head("Recovery-коди 2FA", "8 одноразових кодів — єдиний спосіб увійти, якщо застосунок з TOTP втрачено")
            + codes_html
            + "<p class='err'>Запишіть їх зараз — після виходу зі сторінки вони більше НЕ відобразяться "
              "(зберігаються лише у вигляді хешів).</p>"
            + "<p><a href='/settings'><button>Збережено, назад</button></a></p>")
    return page("Recovery-коди", body, "/settings")


@router.post("/settings/lockout")
def settings_lockout(req: Request, max_fails: int = Form(0), lockout_minutes: int = Form(0)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not (3 <= max_fails <= 10 and 5 <= lockout_minutes <= 120):
        audit("lockout_reject", f"{max_fails}/{lockout_minutes}")
        return RedirectResponse("/settings?err=lockout", 303)
    a = load_auth()
    a["fails_limit"] = max_fails
    a["lockout_seconds"] = lockout_minutes * 60
    save_auth(a)
    audit("lockout_set", f"{max_fails} спроб / {lockout_minutes} хв")
    return RedirectResponse("/settings?lockout=1", 303)


# ---------- двоетапний вхід: /login/2fa ----------

def _tfa_login_page(err: str = "") -> HTMLResponse:
    from common import CSS
    banner = "<p class='err'>Невірний код. Спробуйте ще раз.</p>" if err else ""
    return HTMLResponse(
        "<!doctype html><html lang='uk'><head><meta charset='utf-8'><title>LocalHub · 2FA</title>"
        f"<style>{CSS}</style></head><body><div style='max-width:360px;margin:16vh auto' class='card'>"
        "<h1>LocalHub</h1><p class='sub'>Двофакторна автентифікація</p>"
        + banner +
        "<form method='post' action='/login/2fa'>"
        "<input name='code' placeholder='6-значний код або recovery-код' "
        "style='width:100%' required autofocus autocomplete='one-time-code'>"
        "<br><br><button style='width:100%'>Підтвердити</button></form>"
        "<p class='mut' style='font-size:12px'>Код з Google Authenticator / Aegis або один із 8 recovery-кодів.</p>"
        "</div></body></html>")


@router.get("/login/2fa", response_class=HTMLResponse)
def tfa_login_form(req: Request):
    a = load_auth()
    if not a.get("totp_enabled") or not pre_auth_ok(req):
        return RedirectResponse("/login", 303)
    return _tfa_login_page("err" in req.url.query)


@router.post("/login/2fa")
def tfa_login(req: Request, code: str = Form("")):
    a = load_auth()
    if not a.get("totp_enabled") or not pre_auth_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ok = totp_check(a.get("totp_secret", ""), code)
    if not ok:
        norm = _recovery_hash(code)
        for h in list(a.get("totp_recovery", [])):
            if hmac.compare_digest(h, norm):
                a["totp_recovery"].remove(h)
                save_auth(a)
                ok = True
                break
    if not ok:
        audit("2fa_fail")
        return RedirectResponse("/login/2fa?err=1", 303)
    resp = RedirectResponse("/", 303)
    set_session(resp)
    resp.delete_cookie(PRE_AUTH)
    audit("login_ok")
    return resp
