#!/usr/bin/env python3
"""LocalHub v2 — розпізнавання ботів і сканерів.

Джерела (24 години):
  • journalctl -u ssh/sshd: Failed password -> 'ssh_bruteforce';
    Invalid user -> 'invalid_user_hunt'; 'Connection closed by … [preauth]'
    без автентифікації -> 'ssh_scanner' (лише якщо ≥3 рази за годину з одного IP);
  • /var/log/caddy/ access-логи (якщо існують): User-Agent
    bot|crawler|spider|curl|python-requests -> 'web_crawler'.

GET /bots — агрегація за IP: типи (badge-и), кількість подій, перший/останній
час, оцінка (>50 «впевнено бот», 10–50 «ймовірно», <10 «можливо»), кнопка
«Забанити» (sudo -n ufw insert 1 deny from IP — той самий graceful-патерн,
що /security/ban в app_admin). audit('bot_view') — не частіше разу на 10 хв.
"""
import json, re, time
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import audit, e, head, page, run_cmd, session_ok, set_ip

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

_IP_ONLY_RE = re.compile(r"^(\d{1,3}\.){3}\d{1,3}$")
_FAIL_RE = re.compile(r"Failed password for (?:invalid user )?\S+ from (\d{1,3}(?:\.\d{1,3}){3})")
_INVALID_RE = re.compile(r"Invalid user \S+ from (\d{1,3}(?:\.\d{1,3}){3})")
_CLOSED_USER_RE = re.compile(r"Connection closed by (?:invalid user |authenticating user )?"
                             r"\S+ (\d{1,3}(?:\.\d{1,3}){3}) port \d+")
_CLOSED_RE = re.compile(r"Connection closed by (\d{1,3}(?:\.\d{1,3}){3}) port \d+")
BOT_UA_RE = re.compile(r"bot|crawler|spider|curl|python-requests", re.I)
CADDY_DIR = Path("/var/log/caddy")
SCANNER_MIN_PER_HOUR = 3
VIEW_DEDUP_S = 10 * 60          # audit('bot_view') не частіше разу на 10 хв
_last_view = [0.0]

TYPES = {
    "ssh_bruteforce": ("SSH bruteforce", "Failed password — підбір пароля"),
    "invalid_user_hunt": ("Invalid user", "Перебір неіснуючих користувачів"),
    "ssh_scanner": ("SSH scanner", "≥3 розірваних [preauth]-з'єднань за годину"),
    "web_crawler": ("Web crawler", "bot/crawler/spider/curl/python-requests в User-Agent (Caddy)"),
}

# мітка NAV: реєструємо переклад у власному модулі, щоб не чіпати common.py / i18n.py
try:
    import i18n as _i18n_mod
    _i18n_mod.T.setdefault("/bots", {
        "uk": "Боти/сканери", "en": "Bots/scanners", "zh": "机器人/扫描器",
        "hi": "बॉट/स्कैनर", "es": "Bots/escáneres", "fr": "Bots/scanneurs",
        "ar": "البوتات/الماسحات", "pt": "Bots/scanners", "de": "Bots/Scanner",
        "ja": "ボット/スキャナー"})
except Exception:
    pass


def _parse_iso(tok: str):
    """'2026-11-05T10:23:01+0200' -> naive datetime (UTC-агностично) або None."""
    try:
        dt = datetime.fromisoformat(tok)
        return dt.replace(tzinfo=None)
    except (ValueError, TypeError):
        return None


# ---------- джерело 1: sshd ----------
def _ssh_events() -> list:
    """Події sshd за 24 год: [{"kind","ip","dt"}]. Scanner — лише якщо ≥3/год з IP."""
    out = run_cmd(["journalctl", "-u", "ssh", "-u", "sshd", "--since", "-24 hours",
                   "--no-pager", "-o", "short-iso"], timeout=20)
    events, preauth = [], []
    for line in out.splitlines():
        dt = _parse_iso(line.split(" ", 1)[0]) if line else None
        if "Failed password" in line:
            m = _FAIL_RE.search(line)
            if m:
                events.append({"kind": "ssh_bruteforce", "ip": m.group(1), "dt": dt})
        elif "Invalid user" in line:
            m = _INVALID_RE.search(line)
            if m:
                events.append({"kind": "invalid_user_hunt", "ip": m.group(1), "dt": dt})
        elif "Connection closed by" in line and "[preauth]" in line:
            m = _CLOSED_USER_RE.search(line) or _CLOSED_RE.search(line)
            if m:
                preauth.append({"kind": "ssh_scanner", "ip": m.group(1), "dt": dt})
    # scanner-фільтр: ≥3 preauth за одну годину з одного IP
    hourly: dict = {}
    for ev in preauth:
        if ev["dt"] is None:
            continue
        key = (ev["ip"], ev["dt"].replace(minute=0, second=0, microsecond=0))
        hourly[key] = hourly.get(key, 0) + 1
    hot = {ip for (ip, _h), n in hourly.items() if n >= SCANNER_MIN_PER_HOUR}
    events.extend(ev for ev in preauth if ev["ip"] in hot)
    return events


# ---------- джерело 2: caddy access-логи ----------
def _caddy_events(cutoff: datetime) -> list:
    if not CADDY_DIR.is_dir():
        return []
    events = []
    try:
        files = [p for p in CADDY_DIR.iterdir() if p.is_file()]
    except OSError:
        return []
    for p in files:
        try:
            lines = p.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines[-5000:]:
            ip, ua, dt = "", "", None
            try:
                d = json.loads(line)
                rq = d.get("request") or {}
                ip = str(rq.get("client_ip") or rq.get("remote_ip") or "")
                h = (rq.get("headers") or {}).get("User-Agent") or []
                ua = str(h[0]) if h else ""
                ts = d.get("ts")
                if isinstance(ts, (int, float)) and ts > 0:
                    dt = datetime.fromtimestamp(ts).replace(tzinfo=None)
                elif isinstance(ts, str):
                    dt = _parse_iso(ts)
            except (json.JSONDecodeError, ValueError, TypeError, AttributeError):
                # fallback: common log format — IP першим полем, UA — останні лапки
                toks = line.split()
                if toks:
                    ip = toks[0]
                quotes = re.findall(r'"([^"]*)"', line)
                ua = quotes[-1] if quotes else ""
            if dt and dt < cutoff:
                continue
            if ip and ua and BOT_UA_RE.search(ua):
                events.append({"kind": "web_crawler", "ip": ip, "dt": dt})
    return events


def _collect() -> list:
    cutoff = datetime.now() - timedelta(hours=24)
    return _ssh_events() + _caddy_events(cutoff)


def _aggregate(events: list) -> dict:
    agg: dict = {}
    for ev in events:
        ip = ev["ip"]
        if not _IP_ONLY_RE.match(ip):
            continue
        d = agg.setdefault(ip, {"n": 0, "types": {}, "first": None, "last": None})
        d["n"] += 1
        d["types"][ev["kind"]] = d["types"].get(ev["kind"], 0) + 1
        dt = ev["dt"]
        if dt:
            if d["first"] is None or dt < d["first"]:
                d["first"] = dt
            if d["last"] is None or dt > d["last"]:
                d["last"] = dt
    return agg


def _score(n: int):
    if n > 50:
        return "впевнено бот", "bad"
    if n >= 10:
        return "ймовірно бот", "warn"
    return "можливо бот", ""


def _fmt(dt) -> str:
    return dt.strftime("%d.%m %H:%M") if dt else "—"


def _sudo_ok() -> bool:
    return bool(run_cmd(["sudo", "-n", "true"]))


# ---------- сторінка ----------
@router.get("/bots", response_class=HTMLResponse)
def bots(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if time.time() - _last_view[0] > VIEW_DEDUP_S:
        audit("bot_view")
        _last_view[0] = time.time()
    q = req.url.query
    note = ""
    if "banned=" in q:
        ip = q.split("banned=", 1)[1].split("&")[0]
        note = f"<div class='top-note ok'>IP <code>{e(ip)}</code> забанено через UFW.</div>"
    elif "err=sudo" in q:
        note = ("<div class='top-note'><span class='err'>Безпарольний sudo недоступний — "
                "забаньте вручну: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code></span></div>")
    elif "err=ip" in q:
        note = "<div class='top-note'><span class='err'>Некоректний IP.</span></div>"

    agg = _aggregate(_collect())

    # розбивка по типах
    type_totals: dict = {}
    for d in agg.values():
        for k, n in d["types"].items():
            type_totals[k] = type_totals.get(k, 0) + n
    trows = "".join(
        f"<div class='kv'><span data-tip='{e(desc)}'><span class='badge'>{e(label)}</span></span>"
        f"<span>{type_totals.get(kind, 0)}</span></div>"
        for kind, (label, desc) in TYPES.items())

    rows = ""
    for ip, d in sorted(agg.items(), key=lambda kv: -kv[1]["n"]):
        badges = " ".join(f"<span class='badge'>{e(TYPES[k][0])}</span>" for k in d["types"])
        label, cls = _score(d["n"])
        score = f"<span class='badge {cls}'>{label}</span>" if cls else f"<span class='badge'>{label}</span>"
        rows += (f"<tr><td><code>{e(ip)}</code></td><td>{badges}</td><td><b>{d['n']}</b></td>"
                 f"<td class='mut'>{_fmt(d['first'])}</td><td class='mut'>{_fmt(d['last'])}</td>"
                 f"<td>{score}</td>"
                 f"<td><form class='inline' method='post' action='/bots/ban'>"
                 f"<input type='hidden' name='ip' value='{e(ip)}'>"
                 f"<button class='danger' data-tip='sudo ufw insert 1 deny from {e(ip)}'>"
                 f"Забанити</button></form></td></tr>")
    if not rows:
        rows = "<tr><td colspan='7' class='mut'>Немає даних</td></tr>"

    sudo_note = "" if _sudo_ok() else ("<p class='mut'>Безпарольний sudo недоступний — "
                                       "кнопка «Забанити» повідомить про це; баньте вручну через "
                                       "<code>sudo ufw insert 1 deny from &lt;IP&gt;</code>.</p>")

    empty_types = "<p class='mut'>Немає даних</p>"
    body = (head("Боти/сканери", "Агрегація підозрілої активності за 24 години: sshd-журнал та Caddy access-логи")
            + note
            + "<h2>Активність за IP</h2><div class='card'><table>"
              "<tr><th>IP</th><th>Типи</th><th>Подій</th><th>Перша</th><th>Остання</th>"
              "<th>Оцінка</th><th></th></tr>" + rows + "</table></div>" + sudo_note
            + f"<h2>Розбивка по типах <span class='mut' style='font-size:12px'>(24 год)</span></h2>"
              f"<div class='card'>{trows or empty_types}</div>")
    return page("Боти/сканери", body, "/bots")


@router.post("/bots/ban")
def bots_ban(req: Request, ip: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    ip = ip.strip()
    if not _IP_ONLY_RE.match(ip):
        audit("bot_ban_reject", ip[:40])
        return RedirectResponse("/bots?err=ip", 303)
    if not _sudo_ok():
        audit("bot_ban_fail", f"{ip}: sudo -n недоступний")
        return RedirectResponse("/bots?err=sudo", 303)
    run_cmd(["sudo", "-n", "ufw", "insert", "1", "deny", "from", ip], timeout=30)
    audit("bot_ban", ip)
    return RedirectResponse(f"/bots?banned={ip}", 303)
