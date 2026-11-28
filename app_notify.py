#!/usr/bin/env python3
"""LocalHub v2 — центральний хаб сповіщень (мультиканальний).

Канали: webhook / discord / ntfy / gotify / email_smtp.
Дані: DATA/notify_channels.json, лог: DATA/notify_log.jsonl (cap 5000).
Інші модулі: from app_notify import send_notify  (або NOTIFY_HOOK).
"""
import json, secrets, smtplib, threading, time
from datetime import datetime, timezone
from email.message import EmailMessage
from urllib.parse import quote
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DATA, audit, e, head, page, session_ok, set_ip

router = APIRouter()

CHANNELS_FILE = DATA / "notify_channels.json"
LOG_FILE = DATA / "notify_log.jsonl"
LOG_CAP = 5000
TYPES = ("webhook", "discord", "ntfy", "gotify", "email_smtp")
MAX_CHANNELS = 20
_lock = threading.Lock()


# ---------- зберігання ----------
def load_channels() -> dict:
    try:
        d = json.loads(CHANNELS_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        d = {}
    chans = d.get("channels")
    if not isinstance(chans, list):
        chans = []
    for c in chans:
        c.setdefault("id", secrets.token_hex(4))
        c.setdefault("type", "webhook")
        c.setdefault("name", "")
        c.setdefault("url", "")
        c.setdefault("token", "")
        c.setdefault("email_to", "")
        c.setdefault("smtp_host", "")
        c.setdefault("smtp_port", 587)
        c.setdefault("smtp_user", "")
        c.setdefault("smtp_pass", "")
        c.setdefault("enabled", True)
        c.setdefault("created", _now())
    d["channels"] = chans
    return d


def save_channels(d: dict):
    with _lock:
        CHANNELS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_log() -> list:
    try:
        return LOG_FILE.read_text().splitlines()
    except OSError:
        return []


def _log(entry: dict):
    with _lock:
        try:
            with LOG_FILE.open("a") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            lines = LOG_FILE.read_text().splitlines()
            if len(lines) > LOG_CAP:
                LOG_FILE.write_text("\n".join(lines[-LOG_CAP:]) + "\n")
        except OSError:
            pass


def _mask(s: str) -> str:
    """Маска секрету на сторінці: перші 4 символи + ***."""
    s = s or ""
    return (s[:4] + "***") if len(s) > 4 else "***"


# ---------- HTTP-хелпер ----------
def _post(url: str, data: bytes, headers: dict, timeout: int = 10):
    req = _Req(url, data=data, headers=headers, method="POST")
    with _urlopen(req, timeout=timeout) as r:
        r.read()
    return True, "OK — надіслано"


# ---------- канали ----------
def _send_webhook(ch: dict, title: str, body: str):
    payload = {"title": title, "body": body, "ts": int(time.time())}
    return _post(ch["url"], json.dumps(payload).encode(),
                 {"Content-Type": "application/json"})


def _send_discord(ch: dict, title: str, body: str):
    payload = {"content": ("**" + title + "**\n" + body)[:2000]}
    return _post(ch["url"], json.dumps(payload).encode(),
                 {"Content-Type": "application/json"})


def _send_ntfy(ch: dict, title: str, body: str):
    url, headers = ch["url"], {}
    try:
        title.encode("ascii")
        headers["Title"] = title
    except UnicodeEncodeError:
        # не-ASCII у заголовку HTTP заборонено — ntfy приймає ?title=
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}title={quote(title)}"
    if ch.get("token"):
        headers["Authorization"] = "Bearer " + ch["token"]
    return _post(url, body.encode("utf-8"), headers)


def _send_gotify(ch: dict, title: str, body: str):
    url = ch["url"].rstrip("/")
    if "/message" not in url:
        url += "/message"
    tok = ch.get("token") or ""
    if tok and "token=" not in url:
        url += ("&" if "?" in url else "?") + "token=" + quote(tok)
    payload = {"title": title, "message": body, "priority": 5}
    return _post(url, json.dumps(payload).encode(),
                 {"Content-Type": "application/json"})


def _send_email(ch: dict, title: str, body: str):
    host = (ch.get("smtp_host") or "").strip()
    to = (ch.get("email_to") or "").strip()
    if not host or not to:
        return False, "skip: SMTP не налаштовано (потрібні smtp_host і email_to)"
    user = (ch.get("smtp_user") or "").strip()
    try:
        port = int(ch.get("smtp_port") or 587)
    except (TypeError, ValueError):
        port = 587
    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = user or "localhub@localhost"
    msg["To"] = to
    msg.set_content(body)
    with smtplib.SMTP(host, port, timeout=10) as s:
        try:
            s.starttls()
        except smtplib.SMTPException:
            pass  # сервер без STARTTLS — шлемо як є
        if user and ch.get("smtp_pass"):
            s.login(user, ch["smtp_pass"])
        s.send_message(msg)
    return True, f"OK — лист надіслано на {to}"


_SENDERS = {"webhook": _send_webhook, "discord": _send_discord,
            "ntfy": _send_ntfy, "gotify": _send_gotify,
            "email_smtp": _send_email}


def _send_one(ch: dict, title: str, body: str):
    fn = _SENDERS.get(ch.get("type"))
    if fn is None:
        return False, f"невідомий тип каналу: {ch.get('type')}"
    try:
        return fn(ch, title, body)
    except Exception as ex:
        return False, str(ex)[:200]


def send_notify(title: str, body: str) -> list:
    """Синхронно шле у ВСІ enabled-канали; логує кожен результат. -> [(id, ok, err)]."""
    results = []
    for ch in load_channels()["channels"]:
        if not ch.get("enabled"):
            continue
        ok, err = _send_one(ch, title, body)
        _log({"t": _now(), "channel": ch["id"], "ok": ok, "err": err})
        results.append((ch["id"], ok, err))
    return results


NOTIFY_HOOK = send_notify


# ---------- лог: агрегати ----------
def _last_send(channels: list) -> dict:
    last = {}
    for line in _read_log():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        last[d.get("channel", "")] = d
    return {c["id"]: last[c["id"]] for c in channels if c["id"] in last}


def _stats24(channels: list) -> dict:
    cutoff = time.time() - 86400
    st = {c["id"]: [0, 0] for c in channels}  # [ok, fail]
    for line in _read_log():
        try:
            d = json.loads(line)
            ts = datetime.fromisoformat(d["t"]).timestamp()
        except (json.JSONDecodeError, KeyError, ValueError):
            continue
        if ts < cutoff or d.get("channel") not in st:
            continue
        st[d["channel"]][0 if d.get("ok") else 1] += 1
    return st


def _log_tail(n: int) -> list:
    out = []
    for line in reversed(_read_log()):
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
        if len(out) >= n:
            break
    return out


# ---------- сторінка ----------
def _target_html(ch: dict) -> str:
    t = ch["type"]
    if t == "email_smtp":
        port = ch.get("smtp_port") or 587
        return (f"{e(ch.get('smtp_host') or '—')}: {e(port)} → "
                f"{e(ch.get('email_to') or '—')} · user {e(_mask(ch.get('smtp_user', '')))}")
    s = e(_mask(ch.get("url", "")))
    if t in ("ntfy", "gotify") and ch.get("token"):
        s += f" · token {e(_mask(ch['token']))}"
    if t == "email_smtp" and ch.get("smtp_pass"):
        s += f" · pass {e(_mask(ch['smtp_pass']))}"
    return s


_TYPE_LABEL = {"webhook": "Webhook", "discord": "Discord", "ntfy": "ntfy",
               "gotify": "Gotify", "email_smtp": "Email (SMTP)"}


@router.get("/notify", response_class=HTMLResponse)
def notify_page(req: Request, test: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    chans = load_channels()["channels"]
    last = _last_send(chans)
    stats = _stats24(chans)
    names = {c["id"]: (c.get("name") or c["id"]) for c in chans}

    note = ""
    topic = req.query_params.get("topic", "")
    if topic:
        note = (f"<div class='top-note'><b>Канал створено.</b> Топік: "
                f"<code>{e(topic)}</code><br>"
                f"1) У застосунку ntfy на телефоні: <b>+</b> → Subscribe to topic → "
                f"<code>{e(topic)}</code><br>"
                f"2) Готово — push приде на телефон. Топік більше не показуватиметься "
                f"повністю (лише маскований у списку каналів).</div>")
    if test:
        from urllib.parse import unquote as _uq
        if test == "ok":
            note = "<div class='top-note'><span class='ok'>✓</span> Тестове повідомлення надіслано.</div>"
        elif test.startswith("fail:"):
            note = (f"<div class='top-note'><span class='err'>✗</span> Помилка тесту: "
                    f"{e(_uq(test[5:]))}</div>")
        elif test == "notfound":
            note = "<div class='top-note'><span class='err'>✗</span> Канал не знайдено.</div>"
        elif test == "max":
            note = f"<div class='top-note'><span class='err'>✗</span> Максимум {MAX_CHANNELS} каналів.</div>"
        elif test == "fmt":
            note = ("<div class='top-note'><span class='err'>✗</span> Заповни поля потрібні "
                    "для цього типу каналу (URL / email + SMTP-сервер).</div>")

    rows = ""
    for c in chans:
        st = last.get(c["id"])
        if st:
            ok = bool(st.get("ok"))
            last_cell = (f"<span class='{'ok' if ok else 'err'}'>{'✓' if ok else '✗'}</span> "
                         f"<span class='mut'>{e(st.get('t', '')[11:16])} UTC "
                         f"{e((st.get('err') or '')[:60])}</span>")
        else:
            last_cell = "<span class='mut'>—</span>"
        s = stats.get(c["id"], [0, 0])
        stat_cell = f"<span class='ok'>{s[0]} ok</span> / <span class='err'>{s[1]} fail</span>"
        rows += (f"<tr><td><b>{e(_TYPE_LABEL.get(c['type'], c['type']))}</b></td>"
                 f"<td>{e(c.get('name') or '—')}</td>"
                 f"<td><code>{_target_html(c)}</code></td>"
                 f"<td><span class='badge {'ok' if c.get('enabled') else ''}'>"
                 f"{'увімкнений' if c.get('enabled') else 'вимкнений'}</span></td>"
                 f"<td>{stat_cell}</td><td>{last_cell}</td>"
                 f"<td><form class='inline' method='post' action='/notify/test'>"
                 f"<input type='hidden' name='id' value='{e(c['id'])}'>"
                 f"<button class='gray'>Тест</button></form> "
                 f"<form class='inline' method='post' action='/notify/toggle'>"
                 f"<input type='hidden' name='id' value='{e(c['id'])}'>"
                 f"<button class='gray'>{'⏸ Вимкнути' if c.get('enabled') else '▶ Увімкнути'}</button></form> "
                 f"<form class='inline' method='post' action='/notify/delete' "
                 f"onsubmit=\"return confirm('Видалити цей канал?')\">"
                 f"<input type='hidden' name='id' value='{e(c['id'])}'>"
                 f"<button class='danger'>✕</button></form></td></tr>")
    if not rows:
        rows = ("<tr><td colspan='7' class='mut'>Каналів ще немає — додай перший нижче "
                "(найпростіше — ntfy: безкоштовний push на телефон).</td></tr>")

    stat_rows = "".join(
        f"<div class='kv'><span>{e(names.get(cid, cid))}</span>"
        f"<span><span class='ok'>{v[0]} ok</span> / <span class='err'>{v[1]} fail</span></span></div>"
        for cid, v in stats.items()) or "<span class='mut'>За 24 год відправок не було.</span>"

    log_rows = ""
    for d in _log_tail(30):
        ok = bool(d.get("ok"))
        log_rows += (f"<tr><td class='mut'>{e(str(d.get('t', ''))[11:19])}</td>"
                     f"<td>{e(names.get(d.get('channel'), d.get('channel', '—')))}</td>"
                     f"<td><span class='badge {'ok' if ok else 'bad'}'>{'ok' if ok else 'fail'}</span></td>"
                     f"<td class='mut'>{e(str(d.get('err') or ''))}</td></tr>")
    if not log_rows:
        log_rows = "<tr><td colspan='4' class='mut'>Лог порожній.</td></tr>"

    body = f"""
{head('Хаб сповіщень', 'Мультиканальна відправка: webhook, Discord, ntfy, Gotify, Email (SMTP). send_notify(title, body) шле в усі увімкнені канали одразу.')}
{note}
<h2>Канали <span class='mut' data-tip='Кожне повідомлення йде в усі увімкнені канали одночасно. Кожен канал — окремий try з таймаутом 10 с, результат пишеться в notify_log.jsonl.'>ⓘ</span></h2>
<div class='card'>
<table><tr><th>Тип</th><th>Назва</th><th>Ціль</th><th>Стан</th><th>24 год</th><th>Остання відправка</th><th>Дії</th></tr>{rows}</table>
</div>
<h2>Додати канал</h2>
<div class='card'>
<form method='post' action='/notify/add'>
<div class='row'>
<select name='type' id='nt-type' onchange='ntShow(this.value)' style='min-width:170px'>
<option value='webhook'>Webhook</option>
<option value='discord'>Discord</option>
<option value='ntfy'>ntfy</option>
<option value='gotify'>Gotify</option>
<option value='email_smtp'>Email (SMTP)</option>
</select>
<input name='name' placeholder='Назва (напр. Телефон, Robota)' style='flex:1;min-width:180px'>
</div>
<div id='f-url' style='margin-top:8px'><input name='url' placeholder='URL (webhook / ntfy.sh/topic / gotify-URL)' style='width:100%'
 data-tip='webhook — будь-який URL, що приймає JSON; ntfy — https://ntfy.sh/mій-топік; gotify — https://сервер (token окремо)'></div>
<div id='f-token' style='margin-top:8px;display:none'><input name='token' placeholder='Token (опційно для ntfy / обовʼязковий для Gotify)' style='width:100%'></div>
<div id='f-email_to' style='margin-top:8px;display:none'><input name='email_to' placeholder='Кому (email_to)' style='width:100%'></div>
<div id='f-smtp_host' style='margin-top:8px;display:none'><div class='row'>
<input name='smtp_host' placeholder='SMTP-сервер (напр. smtp.gmail.com)' style='flex:2;min-width:200px'>
<input name='smtp_port' placeholder='Порт (587)' style='flex:1;min-width:90px' value='587'>
</div></div>
<div id='f-smtp_user' style='margin-top:8px;display:none'><input name='smtp_user' placeholder='SMTP-користувач (= адреса From)' style='width:100%'></div>
<div id='f-smtp_pass' style='margin-top:8px;display:none'><input name='smtp_pass' type='password' placeholder='SMTP-пароль (опційно)' style='width:100%'></div>
<br><button>Додати канал</button>
<span class='mut' style='margin-left:12px'>Максимум {MAX_CHANNELS}. Секрети зберігаються в JSON на сервері, на сторінці маскуються.</span>
</form>
</div>
<script>
function ntShow(t){{
var m={{webhook:['f-url'],discord:['f-url'],ntfy:['f-url','f-token'],gotify:['f-url','f-token'],
email_smtp:['f-email_to','f-smtp_host','f-smtp_port','f-smtp_user','f-smtp_pass']}};
['f-url','f-token','f-email_to','f-smtp_host','f-smtp_port','f-smtp_user','f-smtp_pass'].forEach(function(id){{
var el=document.getElementById(id); if(el) el.style.display=(m[t]||[]).indexOf(id)>=0?'':'none';}});
}}
ntShow(document.getElementById('nt-type').value);
</script>
<h2>Статистика за 24 год</h2>
<div class='card'>{stat_rows}</div>
<h2>Останні події логу <span class='mut' data-tip='DATA/notify_log.jsonl — до 5000 останніх записів {{t, channel, ok, err}}.'>ⓘ</span></h2>
<div class='card'>
<table><tr><th>Час (UTC)</th><th>Канал</th><th>Результат</th><th>Помилка</th></tr>{log_rows}</table>
</div>
{_hooks_html()}
<h2>Швидкий ntfy-майстер</h2>
<div class='card'><form method='post' action='/notify/wizard'>
<div class='row'>
<input name='server' value='https://ntfy.sh' maxlength='120' style='flex:1;min-width:200px' data-tip='Публічний ntfy.sh або власний сервер (https://…). Топік згенерується випадково автоматично.'>
<button>Створити приватний канал</button>
</div>
<p class='mut' style='margin:8px 0 0'>Топік згенерується випадково (lh-XXXXXXXXXX), канал одразу зʼявиться у списку. Підпишись на нього в застосунку ntfy — і push готовий.</p>
</form></div>
<h2>Як підключити ntfy на телефоні</h2>
<div class='card'>
<ol style='margin:4px 0 0;padding-left:20px;line-height:1.8'>
<li>Встанови застосунок <b>ntfy</b> (App Store / Google Play / F-Droid).</li>
<li>У застосунку натисни <b>+</b> → «Subscribe to topic» і введи вигаданий топік, напр. <code>my-hub-7f3k</code> (чим довше і випадковіше — тим краще).</li>
<li>Додай тут канал типу <b>ntfy</b> з URL <code>https://ntfy.sh/my-hub-7f3k</code>.</li>
<li>Готово: ntfy.sh — безкоштовний, push іде без власного сервера. Для приватності можна підняти self-hosted ntfy і вказати його URL.</li>
</ol>
<span class='mut'>Топік знати = мати доступ до сповіщень, тому не публікуй його.</span>
</div>"""
    return page("Хаб сповіщень", body, active="/notify")


# ---------- дії ----------
def _find(chans: list, cid: str):
    for c in chans:
        if c["id"] == cid:
            return c
    return None


@router.post("/notify/add")
async def notify_add(req: Request, type: str = Form(""), name: str = Form(""),
                     url: str = Form(""), token: str = Form(""),
                     email_to: str = Form(""), smtp_host: str = Form(""),
                     smtp_port: str = Form(""), smtp_user: str = Form(""),
                     smtp_pass: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    type = type.strip()
    if type not in TYPES:
        return RedirectResponse("/notify?test=fail:" + quote("невідомий тип каналу"), 303)
    d = load_channels()
    if len(d["channels"]) >= MAX_CHANNELS:
        return RedirectResponse("/notify?test=max", 303)
    url, token = url.strip(), token.strip()
    email_to, smtp_host, smtp_user = email_to.strip(), smtp_host.strip(), smtp_user.strip()
    ok = True
    if type in ("webhook", "discord", "ntfy", "gotify") and not url.startswith("http"):
        ok = False
    if type == "gotify" and not token:
        ok = False
    if type == "email_smtp" and (not smtp_host or not email_to):
        ok = False
    if not ok:
        audit("notify_add_reject", type)
        return RedirectResponse("/notify?test=fmt", 303)
    try:
        port = int(smtp_port) if smtp_port.strip() else 587
    except ValueError:
        port = 587
    d["channels"].append({"id": secrets.token_hex(4), "type": type,
                          "name": (name.strip() or _TYPE_LABEL[type])[:40],
                          "url": url, "token": token, "email_to": email_to,
                          "smtp_host": smtp_host, "smtp_port": port,
                          "smtp_user": smtp_user, "smtp_pass": smtp_pass,
                          "enabled": True, "created": _now()})
    save_channels(d)
    audit("notify_add", f"{type}:{(name.strip() or type)[:30]}")
    return RedirectResponse("/notify", 303)


@router.post("/notify/toggle")
async def notify_toggle(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    d = load_channels()
    c = _find(d["channels"], id)
    if not c:
        return RedirectResponse("/notify?test=notfound", 303)
    c["enabled"] = not c.get("enabled", True)
    save_channels(d)
    audit("notify_toggle", f"{c.get('name', c['id'])[:30]} -> {c['enabled']}")
    return RedirectResponse("/notify", 303)


@router.post("/notify/delete")
async def notify_delete(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    d = load_channels()
    c = _find(d["channels"], id)
    if not c:
        return RedirectResponse("/notify?test=notfound", 303)
    d["channels"].remove(c)
    save_channels(d)
    audit("notify_delete", f"{c.get('type', '')}:{c.get('name', c['id'])[:30]}")
    return RedirectResponse("/notify", 303)


@router.post("/notify/test")
async def notify_test(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    d = load_channels()
    c = _find(d["channels"], id)
    if not c:
        return RedirectResponse("/notify?test=notfound", 303)
    ok, err = _send_one(c, "LocalHub test", "Тестове повідомлення з хабу сповіщень LocalHub.")
    _log({"t": _now(), "channel": c["id"], "ok": ok, "err": err})
    audit("notify_test", f"{c.get('name', c['id'])[:30]}: {'ok' if ok else err[:80]}")
    if ok:
        return RedirectResponse("/notify?test=ok", 303)
    return RedirectResponse("/notify?test=fail:" + quote(f"{c.get('name', c['id'])}: {err[:140]}"), 303)


# ---------- ntfy-майстер: приватний топік в один клік ----------
def _new_topic() -> str:
    return "lh-" + secrets.token_hex(5)   # 10 випадкових символів


@router.post("/notify/wizard")
async def notify_wizard(req: Request, server: str = Form("")):
    """Створює ntfy-канал з автоматично згенерованим випадковим топіком.
    Топік показуємо ОДИН раз у нотатці — далі він лише в маскованому вигляді."""
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    base = (server.strip() or "https://ntfy.sh").rstrip("/")
    if not base.startswith("http"):
        return RedirectResponse("/notify?test=fail:" + quote("URL сервера має починатися з http"), 303)
    topic = _new_topic()
    d = load_channels()
    if len(d["channels"]) >= MAX_CHANNELS:
        return RedirectResponse("/notify?test=max", 303)
    d["channels"].append({"id": secrets.token_hex(4), "type": "ntfy",
                          "name": "Телефон (ntfy)", "url": f"{base}/{topic}",
                          "token": "", "email_to": "", "smtp_host": "",
                          "smtp_port": 587, "smtp_user": "", "smtp_pass": "",
                          "enabled": True, "created": _now()})
    save_channels(d)
    audit("notify_wizard", "ntfy topic created")
    # топік у query — безпечено тим, що сторінка лише за сесією; показуємо один раз
    return RedirectResponse("/notify?topic=" + quote(topic), 303)


# ---------- хуки подій: авто-повідомлення ----------
HOOKS_FILE = DATA / "notify_hooks.json"
HOOK_STATE = DATA / "notify_hooks_state.json"

HOOKS_META = {
    "docker_down": {"label": "Контейнер зупинився/впав",
                    "title": "Docker: {name} не працює",
                    "body": "Контейнер {name} зник зі списку запущених ({time}).",
                    "debounce_min": 30},
    "docker_up": {"label": "Контейнер знову запущений",
                  "title": "Docker: {name} запущений",
                  "body": "Контейнер {name} знову працює ({time}).",
                  "debounce_min": 30},
    "disk_high": {"label": "Диск заповнений понад поріг",
                  "title": "Диск: {pct}% зайнято",
                  "body": "Кореневий розділ: {pct}% ({free} вільно). Поріг {threshold}%.",
                  "debounce_min": 360, "threshold": 90},
    "gen_error": {"label": "Помилки генерації (HTTP 5xx від ollama)",
                  "title": "Ollama: помилки генерації",
                  "body": "За останний цикл: {count} запитів з HTTP 5xx. Останній: {last}.",
                  "debounce_min": 10},
    "update_available": {"label": "Нова версія панелі",
                         "title": "LocalHub: доступне оновлення {tag}",
                         "body": "Нова версія панелі: {tag}. Онови у розділі «Оновлення панелі».",
                         "debounce_min": 1440},
    "dataset_done": {"label": "Завантаження датасету завершилося",
                     "title": "Датасет завантажено: {name}",
                     "body": "Завантаження завершено: {name} ({size}).",
                     "debounce_min": 0},
}


def _load_hooks() -> dict:
    try:
        return json.loads(HOOKS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _save_hooks(d: dict):
    HOOKS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1))


def fire_event(event: str, **vars) -> int:
    """Публічний API: інші моделі викликають fire_event('dataset_done', name=...).
    Повертає кількість каналів, куди реально пішло повідомлення."""
    hooks = _load_hooks()
    meta = HOOKS_META.get(event)
    if meta is None:
        return 0
    conf = hooks.get(event, {})
    if conf.get("enabled") is False:
        return 0
    st = _load_state_js()
    now = time.time()
    last = st.get("last_fire", {}).get(event, 0)
    deb = conf.get("debounce_min", meta["debounce_min"]) * 60
    if deb and now - last < deb:
        return 0
    title = (conf.get("title") or meta["title"]).format(
        **{**{k: "—" for k in ("name", "pct", "free", "threshold", "count", "last", "tag", "size", "time")}, **vars})
    body = (conf.get("body") or meta["body"]).format(
        **{**{k: "—" for k in ("name", "pct", "free", "threshold", "count", "last", "tag", "size", "time")}, **vars})
    results = send_notify(title, body)
    st.setdefault("last_fire", {})[event] = now
    _save_state_js(st)
    return len([r for r in results if r[1]])


def _load_state_js() -> dict:
    try:
        return json.loads(HOOK_STATE.read_text())
    except (OSError, ValueError):
        return {}


def _save_state_js(st: dict):
    HOOK_STATE.write_text(json.dumps(st))


def _running_set() -> set:
    import subprocess as _sp
    try:
        r = _sp.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True,
                    text=True, timeout=20)
        return set((r.stdout or "").split())
    except Exception:
        return set()


def _disk_pct() -> tuple[int, str]:
    import shutil as _sh
    u = _sh.disk_usage("/")
    pct = int(u.used / u.total * 100)
    free = f"{u.free / 2**30:.0f} ГБ"
    return pct, free


def _watcher_once():
    st = _load_state_js()
    hooks = _load_hooks()
    now_s = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())

    # docker зникнення/повернення
    cur = _running_set()
    prev = st.get("docker_running")
    if prev is not None:
        for name in sorted(prev - cur):
            fire_event("docker_down", name=name, time=now_s)
        for name in sorted(cur - prev):
            if st.get("docker_known_down"):   # повідомляємо лише про раніше впалих
                fire_event("docker_up", name=name, time=now_s)
    st["docker_running"] = sorted(cur)
    st["docker_known_down"] = sorted((set(st.get("docker_known_down", [])) - cur) | (set(prev or []) - cur))

    # диск
    try:
        pct, free = _disk_pct()
        thr = int(hooks.get("disk_high", {}).get("threshold", HOOKS_META["disk_high"]["threshold"]))
        st["disk_pct"] = pct
        if pct >= thr:
            fire_event("disk_high", pct=pct, free=free, threshold=thr)
    except Exception:
        pass

    # помилки генерації: нові 5xx у genlog
    try:
        import app_genlog as _g
        recs = _g._read_records()
        n_seen = st.get("genlog_seen", 0)
        new = recs[n_seen:] if n_seen <= len(recs) else recs
        errs = [r for r in new if int(r.get("status", 0)) >= 500]
        if errs:
            fire_event("gen_error", count=len(errs),
                       last=f"{errs[-1].get('ts')} {errs[-1].get('path')} {errs[-1].get('status')}")
        st["genlog_seen"] = len(recs)
    except Exception:
        pass

    # оновлення панелі (тихо, 1 раз/24год через debounce)
    try:
        import app_release as _r
        repo = _r._load_settings().get("repo") or ""
        if repo:
            rel = _r._fetch_release(repo)
            tag = rel.get("tag_name", "")
            if tag and _r._is_newer(tag):
                fire_event("update_available", tag=tag)
    except Exception:
        pass

    _save_state_js(st)


_watcher_started = [False]
def _start_watcher():
    if _watcher_started[0]:
        return
    _watcher_started[0] = True
    def _loop():
        time.sleep(30)
        while True:
            try:
                _watcher_once()
            except Exception:
                pass
            time.sleep(60)
    threading.Thread(target=_loop, daemon=True).start()
_start_watcher()


def _hooks_html() -> str:
    hooks = _load_hooks()
    rows = ""
    for ev, meta in HOOKS_META.items():
        conf = hooks.get(ev, {})
        en = conf.get("enabled", True)
        thr = (f"<input name='threshold_{ev}' value='{e(conf.get('threshold', meta.get('threshold', '')))}' "
               f"style='width:70px'> " if "threshold" in meta else "")
        rows += (f"<tr><td><b>{e(meta['label'])}</b><br><span class='mut'><code>{ev}</code></span></td>"
                 f"<td>{thr}</td>"
                 f"<td><input name='deb_{ev}' value='{e(conf.get('debounce_min', meta['debounce_min']))}' style='width:70px'></td>"
                 f"<td><form class='inline' method='post' action='/notify/hook/toggle'>"
                 f"<input type='hidden' name='event' value='{ev}'>"
                 f"<button class='gray'>{'⏸' if en else '▶'}</button></form></td></tr>")
    tmpl = "".join(
        f"<div class='kv'><span><b>{e(m['label'])}</b> (<code>{ev}</code>)</span></div>"
        f"<div class='row'><input name='title_{ev}' value='{e(hooks.get(ev, {}).get('title', m['title']))}' style='flex:1;min-width:240px'>"
        f"<input name='body_{ev}' value='{e(hooks.get(ev, {}).get('body', m['body']))}' style='flex:2;min-width:320px'></div>"
        for ev, m in HOOKS_META.items())
    return (f"<h2>Хуки подій <span class='mut' data-tip='Фоновий спостерігач перевіряє кожні 60 с: docker, диск, помилки генерацій, нова версія панелі. Поріг і пауза — тут; fire_event(event, **vars) доступний іншим модулям.'>ⓘ</span></h2>"
            f"<div class='card'><table><tr><th>Подія</th><th>Поріг</th><th>Пауза (хв)</th><th></th></tr>{rows}</table>"
            f"<form method='post' action='/notify/hooks/save'>{tmpl}"
            f"<br><button>Зберегти шаблони</button></form></div>")


@router.post("/notify/hook/toggle")
async def hook_toggle(req: Request, event: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if event not in HOOKS_META:
        return RedirectResponse("/notify?test=notfound", 303)
    hooks = _load_hooks()
    conf = hooks.get(event, {})
    conf["enabled"] = not conf.get("enabled", True)
    hooks[event] = conf
    _save_hooks(hooks)
    audit("notify_hook_toggle", f"{event} -> {conf['enabled']}")
    return RedirectResponse("/notify", 303)


@router.post("/notify/hooks/save")
async def hooks_save(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    form = await req.form()
    hooks = _load_hooks()
    for ev, meta in HOOKS_META.items():
        conf = hooks.setdefault(ev, {})
        # поріг (лише для подій, де він є)
        tv = form.get(f"threshold_{ev}")
        if tv is not None and str(tv).strip().isdigit():
            conf["threshold"] = max(10, min(99, int(str(tv))))
        dv = form.get(f"deb_{ev}")
        if dv is not None and str(dv).strip().isdigit():
            conf["debounce_min"] = max(0, min(10080, int(str(dv))))
        tt = str(form.get(f"title_{ev}") or "").strip()
        bb = str(form.get(f"body_{ev}") or "").strip()
        if tt and tt != meta["title"]:
            conf["title"] = tt[:120]
        elif "title" in conf and tt == meta["title"]:
            conf.pop("title", None)
        if bb and bb != meta["body"]:
            conf["body"] = bb[:300]
        elif "body" in conf and bb == meta["body"]:
            conf.pop("body", None)
    _save_hooks(hooks)
    audit("notify_hooks_save", "ok")
    return RedirectResponse("/notify", 303)
