#!/usr/bin/env python3
"""LocalHub v2 — Telegram-сповіщення безпеки: КІЛЬКА цілей (бот+чат),
налаштування, тест, фон-моніторинг SSH з дедупом 30 хв."""
import json, re, secrets, threading, time
from pathlib import Path
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from common import (AUDIT_FILE, DATA, IS_LINUX, LAN_RE, audit, e, head, page,
                    run_cmd, session_ok, set_ip)

router = APIRouter()

ALERTS_FILE = DATA / "alerts.json"
STATE_FILE = DATA / "alerts_state.json"
TOKEN_RE = re.compile(r"^[0-9]+:[A-Za-z0-9_-]+$")
CHAT_RE = re.compile(r"^-?[0-9]+$")
DEDUP_SEC = 30 * 60
MONITOR_PERIOD = 60
MAX_TARGETS = 10

EVENT_LABELS = {
    "failed_ssh": "Невдалі входи SSH",
    "ban": "Бани fail2ban",
    "login_lockout": "Блокування входу (LocalHub)",
    "external_session": "Успішний вхід із зовнішнього IP",
}
DEFAULT_EVENTS = {k: True for k in EVENT_LABELS}

_OK_RE = re.compile(r"Accepted \S+ for (\S+) from (\d+\.\d+\.\d+\.\d+)")
_BAN_IP_RE = re.compile(r"Ban\s+(\d+\.\d+\.\d+\.\d+)\s*$")


def _mask(token: str) -> str:
    return token[:6] + "…" + token[-4:] if len(token) > 12 else "•••"


def load_alerts() -> dict:
    """Міграція: старий одиночний tg_token/tg_chat_id -> targets[0]."""
    try:
        d = json.loads(ALERTS_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        d = {}
    targets = d.get("targets")
    if not isinstance(targets, list):
        targets = []
        if d.get("tg_token") and d.get("tg_chat_id"):
            targets.append({"id": secrets.token_hex(4), "label": "Основний",
                            "token": d["tg_token"], "chat_id": d["tg_chat_id"],
                            "enabled": True})
        d["targets"] = targets
    for t in targets:
        t.setdefault("id", secrets.token_hex(4))
        t.setdefault("label", "")
        t.setdefault("token", "")
        t.setdefault("chat_id", "")
        t.setdefault("enabled", True)
    d["targets"] = targets
    d.pop("tg_token", None)
    d.pop("tg_chat_id", None)
    ev = DEFAULT_EVENTS.copy()
    ev.update(d.get("events") or {})
    d["events"] = ev
    d.setdefault("enabled", False)
    return d


def save_alerts(d: dict):
    ALERTS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1))


def load_state() -> dict:
    try:
        d = json.loads(STATE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        d = {}
    d.setdefault("last_failed", 0)
    d.setdefault("last_bans", 0)
    d.setdefault("last_ok", [])
    d.setdefault("last_sent", {})
    d.setdefault("last_lockout", 0)
    return d


def save_state(d: dict):
    STATE_FILE.write_text(json.dumps(d, ensure_ascii=False))


def active_targets(cfg: dict) -> list:
    if not cfg.get("enabled"):
        return []
    return [t for t in cfg.get("targets", [])
            if t.get("enabled") and TOKEN_RE.match(t.get("token", ""))
            and CHAT_RE.match(t.get("chat_id", ""))]


# ---------- Telegram ----------
def tg_send(token: str, chat_id: str, text: str, timeout: int = 10):
    """POST https://api.telegram.org/bot{token}/sendMessage -> (ok, message)."""
    try:
        body = json.dumps({"chat_id": chat_id, "text": text[:4000]}).encode()
        req = _Req(f"https://api.telegram.org/bot{token}/sendMessage", data=body,
                   headers={"Content-Type": "application/json"}, method="POST")
        with _urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
        if d.get("ok"):
            return True, "OK — повідомлення надіслано"
        return False, f"Telegram: {d.get('description', 'невідома помилка')}"
    except Exception as ex:
        return False, str(ex)[:200]


def send_all(cfg: dict, text: str) -> list:
    """Надіслати текст у всі активні цілі. Повертає [(label, ok, msg), ...]."""
    results = []
    for t in active_targets(cfg):
        ok, msg = tg_send(t["token"], t["chat_id"], text)
        results.append((t.get("label") or _mask(t["token"]), ok, msg))
    return results


# ---------- джерела подій ----------
def _ssh_data():
    # journalctl є лише на Linux: на Windows/macOS SSH-статистика недоступна
    if not IS_LINUX:
        return None
    try:
        from app_admin import ssh_summary
        return ssh_summary()
    except Exception:
        return None


def _accepted_external() -> list:
    # journalctl — тільки Linux; на інших ОС зовнішніх входів не бачимо
    if not IS_LINUX:
        return []
    out = run_cmd(["journalctl", "-u", "ssh", "-u", "sshd", "--since", "-1 hour",
                   "--no-pager", "-o", "short"], timeout=20)
    evs = []
    for line in out.splitlines():
        if "Accepted" not in line:
            continue
        m = _OK_RE.search(line)
        if m and not LAN_RE.match(m.group(2)):
            evs.append((m.group(1), m.group(2)))
    return evs


def _ban_ips() -> list:
    # fail2ban/journalctl — лише Linux; на інших ОС перевірка недоступна
    if not IS_LINUX:
        return []
    ips = []
    out = run_cmd(["sudo", "-n", "fail2ban-client", "status", "sshd"], timeout=15)
    m = re.search(r"IP list:\s*(\S.*)", out)
    if m:
        ips = m.group(1).split()
    if not ips:
        log = run_cmd(["journalctl", "-u", "fail2ban", "--since", "-24 hours",
                       "--no-pager"], timeout=15)
        if not log:
            try:
                log = Path("/var/log/fail2ban.log").read_text(errors="replace")
            except OSError:
                log = ""
        for line in log.splitlines():
            m2 = _BAN_IP_RE.search(line)
            if m2:
                ips.append(m2.group(1))
    return list(dict.fromkeys(ips))


def _lockout_count() -> int:
    try:
        return AUDIT_FILE.read_text().count('"login_lockout"')
    except OSError:
        return 0


# ---------- фон-моніторинг ----------
def _dedup(state: dict, key: str, now: float) -> bool:
    if now - state["last_sent"].get(key, 0) < DEDUP_SEC:
        return False
    state["last_sent"][key] = now
    state["last_sent"] = {k: v for k, v in state["last_sent"].items()
                          if now - v < 24 * 3600}
    return True


def _monitor_once():
    cfg = load_alerts()
    if not active_targets(cfg):
        return
    ev = cfg.get("events") or DEFAULT_EVENTS
    s = _ssh_data()  # None на не-Linux: SSH/fail2ban події пропускаються
    state = load_state()
    now = time.time()
    changed = False

    def notify(text):
        for label, ok, msg in send_all(cfg, text):
            if not ok:
                audit("alerts_send_fail", f"{label}: {msg[:80]}")

    if s:
        # --- невдалі входи SSH (тільки Linux) ---
        failed = int(s.get("failed", 0))
        prev_failed = int(state.get("last_failed", 0))
        if failed < prev_failed:
            state["last_failed"] = failed
            changed = True
        elif failed > prev_failed and ev.get("failed_ssh"):
            ips = s.get("ips") or {}
            top = sorted(ips.items(), key=lambda kv: -kv[1])[:3]
            top_s = ", ".join(f"{ip} ({n})" for ip, n in top) or "—"
            key = "failed:" + (top[0][0] if top else "general")
            if _dedup(state, key, now):
                notify(f"Невдалих входів: {failed} за останню добу, топ IP: {top_s}")
                changed = True
            state["last_failed"] = failed
            changed = True

        # --- нові бани fail2ban (тільки Linux) ---
        ban_ips = _ban_ips()
        known_bans = set(state.get("known_bans", []))
        new_bans = [ip for ip in ban_ips if ip not in known_bans]
        if new_bans and ev.get("ban"):
            for ip in new_bans:
                if _dedup(state, "ban:" + ip, now):
                    notify(f"Новий бан fail2ban: {ip}")
                    changed = True
        if ban_ips or new_bans:
            state["known_bans"] = ban_ips
            state["last_bans"] = len(ban_ips)
            changed = True

        # --- успішний вхід із зовнішнього IP (тільки Linux) ---
        if ev.get("external_session"):
            seen = state.get("last_ok", [])
            for user, ip in _accepted_external():
                tag = f"{user}@{ip}"
                if tag not in seen and _dedup(state, "ok:" + ip, now):
                    notify(f"Зовнішній вхід: {tag}")
                    changed = True
                if tag not in seen:
                    seen.append(tag)
            state["last_ok"] = seen[-50:]

    # --- блокування входу в сам LocalHub (крос-платформенно, через аудит-файл) ---
    locks = _lockout_count()
    if locks > int(state.get("last_lockout", 0)) and ev.get("login_lockout"):
        if _dedup(state, "lockout", now):
            notify(f"LocalHub: блокування входу (login_lockout), всього подій: {locks}")
        state["last_lockout"] = locks
        changed = True
    elif locks < int(state.get("last_lockout", 0)):
        state["last_lockout"] = locks
        changed = True

    if changed:
        try:
            save_state(state)
        except OSError:
            pass


def _monitor():
    while True:
        time.sleep(MONITOR_PERIOD)
        try:
            _monitor_once()
        except Exception:
            pass


_monitor_started = [False]
if not _monitor_started[0]:
    _monitor_started[0] = True
    threading.Thread(target=_monitor, daemon=True).start()


# ---------- сторінка /alerts ----------
@router.get("/alerts", response_class=HTMLResponse)
def alerts_page(req: Request, err: str = "", test: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_alerts()
    state = load_state()

    note = ""
    if err == "fmt":
        note = ("<div class='top-note'>Некоректний формат token "
                "(має бути 123456:ABC-DEF…) або chat_id (ціле число, можливо з мінусом).</div>")
    elif err == "max":
        note = f"<div class='top-note'>Максимум {MAX_TARGETS} цілей.</div>"
    elif err == "notfound":
        note = "<div class='top-note'>Ціль не знайдена.</div>"
    if test:
        from urllib.parse import unquote as _uq
        if test == "ok":
            note += "<div class='top-note'>Тестове повідомлення надіслано — перевір Telegram.</div>"
        elif test.startswith("fail:"):
            note += (f"<div class='top-note'>Помилка тесту: "
                     f"{e(_uq(test[5:]))}</div>")
    if not IS_LINUX:
        # SSH/fail2ban-перевірки недоступні поза Linux; сповіщення працюють незалежно
        note += ("<div class='top-note'><span class='mut'>SSH- та fail2ban-перевірки недоступні "
                 "на цій ОС (потрібен Linux). Надсилання сповіщень і подія блокування входу "
                 "працюють як зазвичай.</span></div>")

    boxes = "".join(
        f"<label style='display:block;margin:4px 0'><input type='checkbox' name='{k}' "
        f"value='1'{' checked' if cfg['events'].get(k) else ''}> {v}</label>"
        for k, v in EVENT_LABELS.items())

    rows = ""
    for i, t in enumerate(cfg.get("targets", [])):
        label = t.get("label") or "—"
        tok = _mask(t["token"]) if t.get("token") else "не задано"
        rows += (f"<tr><td><b>{e(label)}</b></td><td><code>{e(tok)}</code></td>"
                 f"<td><code>{e(t.get('chat_id', ''))}</code></td>"
                 f"<td><span class='badge {'ok' if t.get('enabled') else ''}'>"
                 f"{'увімкнена' if t.get('enabled') else 'вимкнена'}</span></td>"
                 f"<td><form class='inline' method='post' action='/alerts/target/test'>"
                 f"<input type='hidden' name='idx' value='{i}'><button class='gray'>Тест</button></form> "
                 f"<form class='inline' method='post' action='/alerts/target/toggle'>"
                 f"<input type='hidden' name='idx' value='{i}'><button class='gray'>"
                 f"{'Вимкнути' if t.get('enabled') else 'Увімкнути'}</button></form> "
                 f"<form class='inline' method='post' action='/alerts/target/delete' "
                 f"onsubmit=\"return confirm('Видалити цю ціль?')\">"
                 f"<input type='hidden' name='idx' value='{i}'><button class='danger'>Видалити</button></form></td></tr>")
    if not rows:
        rows = ("<tr><td colspan='5' class='mut'>Цілей ще немає — додай першу: "
                "бот від @BotFather + chat_id.</td></tr>")

    status = "enabled" if cfg.get("enabled") else "disabled"
    s = _ssh_data() or {}
    top = sorted((s.get("ips") or {}).items(), key=lambda kv: -kv[1])[:5]
    # SSH/fail2ban-джерела є лише на Linux — на інших ОС показуємо «недоступно»
    if IS_LINUX:
        stat_failed = (f"<div class='kv'><span>Останній рівень failed (24 год)</span>"
                       f"<span>{e(state.get('last_failed', 0))}</span></div>")
        stat_bans = (f"<div class='kv'><span>Відстежуваних банів</span>"
                     f"<span>{e(state.get('last_bans', 0))}</span></div>")
        stat_ips = (f"<div class='kv'><span>Топ зовнішніх IP</span>"
                    f"<span class='mut'>{e(', '.join(ip for ip, _ in top) or '—')}</span></div>")
    else:
        _na = "<span class='mut'>недоступно (потрібен Linux)</span>"
        stat_failed = f"<div class='kv'><span>Останній рівень failed (24 год)</span>{_na}</div>"
        stat_bans = f"<div class='kv'><span>Відстежуваних банів</span>{_na}</div>"
        stat_ips = f"<div class='kv'><span>Топ зовнішніх IP</span>{_na}</div>"
    stat_rows = "".join([
        f"<div class='kv'><span>Моніторинг</span><span class='badge {'ok' if cfg.get('enabled') else ''}'>{status}</span></div>",
        f"<div class='kv'><span>Активних цілей</span><span>{len(active_targets(cfg))} з {len(cfg.get('targets', []))}</span></div>",
        stat_failed,
        stat_bans,
        f"<div class='kv'><span>Дедуп повідомлень</span><span class='mut'>30 хв на IP</span></div>",
        stat_ips,
    ])

    body = f"""
{head('Сповіщення', 'Telegram-сповіщення про події безпеки. Можна додати кілька ботів/чатів — всі активні отримають повідомлення.')}
{note}
<h2>Цілі (боти/чати) <span class='mut' data-tip='Кожна ціль — пара токен бота + chat_id. Повідомлення надсилаються всім активним одночасно.'>деталі</span></h2>
<div class='card'>
<table><tr><th>Назва</th><th>Токен</th><th>Chat ID</th><th>Стан</th><th>Дії</th></tr>{rows}</table>
<h2 style='margin-top:18px'>Додати ціль</h2>
<form method='post' action='/alerts/target/add'>
<div class='row'>
<input name='label' placeholder='Назва (напр. Особистий, Робочий)' style='flex:1;min-width:180px'>
<input name='tg_token' placeholder='123456789:AA… bot token' style='flex:2;min-width:260px'
       data-tip='Токен бота від @BotFather'>
<input name='tg_chat_id' placeholder='chat_id (напр. 123456789 або -100…)' style='flex:1;min-width:180px'
       data-tip='ID чату: напиши боту повідомлення і подивись https://api.telegram.org/bot&lt;token&gt;/getUpdates'>
</div>
<br><button>Додати ціль</button>
<span class='mut' style='margin-left:12px'>Максимум {MAX_TARGETS} цілей. Токен зберігається лише на сервері, в панелі маскується.</span>
</form></div>
<h2>Загальні налаштування</h2>
<div class='card'>
<form method='post' action='/alerts/save'>
<label style='margin-right:14px'><input type='checkbox' name='enabled' value='1'{' checked' if cfg.get('enabled') else ''}> Увімкнути моніторинг (перевірка кожні 60 с)</label>
<div style='margin-top:8px'>{boxes}</div>
<br><button>Зберегти</button>
</form></div>
<h2>Тест всіх активних цілей</h2>
<div class='card'>
<form method='post' action='/alerts/test'>
<button class='gray'>Тестове повідомлення всім</button>
<span class='mut' style='margin-left:12px'>Надішле «LocalHub test» у всі активні чати.</span>
</form></div>
<h2>Стан моніторингу</h2>
<div class='card'>{stat_rows}</div>"""
    return page("Сповіщення", body, active="/alerts")


@router.post("/alerts/save")
async def alerts_save(req: Request, enabled: str = Form(""),
                      failed_ssh: str = Form(""), ban: str = Form(""),
                      login_lockout: str = Form(""), external_session: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_alerts()
    cfg["enabled"] = enabled == "1"
    cfg["events"] = {"failed_ssh": failed_ssh == "1", "ban": ban == "1",
                     "login_lockout": login_lockout == "1",
                     "external_session": external_session == "1"}
    try:
        save_alerts(cfg)
    except OSError:
        return RedirectResponse("/alerts?err=save", 303)
    audit("alerts_save", f"enabled={cfg['enabled']}")
    return RedirectResponse("/alerts", 303)


@router.post("/alerts/target/add")
async def alerts_target_add(req: Request, label: str = Form(""),
                            tg_token: str = Form(""), tg_chat_id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    tg_token, tg_chat_id = tg_token.strip(), tg_chat_id.strip()
    if not TOKEN_RE.match(tg_token) or not CHAT_RE.match(tg_chat_id):
        audit("alerts_target_reject", f"token:{bool(tg_token)} chat:{tg_chat_id[:16]}")
        return RedirectResponse("/alerts?err=fmt", 303)
    cfg = load_alerts()
    if len(cfg["targets"]) >= MAX_TARGETS:
        return RedirectResponse("/alerts?err=max", 303)
    cfg["targets"].append({"id": secrets.token_hex(4),
                           "label": (label.strip() or "Ціль")[:30],
                           "token": tg_token, "chat_id": tg_chat_id, "enabled": True})
    try:
        save_alerts(cfg)
    except OSError:
        return RedirectResponse("/alerts?err=save", 303)
    audit("alerts_target_add", f"разом {len(cfg['targets'])}")
    return RedirectResponse("/alerts", 303)


def _get_target(cfg: dict, idx: int):
    if 0 <= idx < len(cfg["targets"]):
        return cfg["targets"][idx]
    return None


@router.post("/alerts/target/delete")
async def alerts_target_delete(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_alerts()
    t = _get_target(cfg, idx)
    if not t:
        return RedirectResponse("/alerts?err=notfound", 303)
    cfg["targets"].pop(idx)
    save_alerts(cfg)
    audit("alerts_target_delete", t.get("label", "")[:30])
    return RedirectResponse("/alerts", 303)


@router.post("/alerts/target/toggle")
async def alerts_target_toggle(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_alerts()
    t = _get_target(cfg, idx)
    if not t:
        return RedirectResponse("/alerts?err=notfound", 303)
    t["enabled"] = not t.get("enabled", True)
    save_alerts(cfg)
    audit("alerts_target_toggle", f"{t.get('label', '')[:30]} -> {t['enabled']}")
    return RedirectResponse("/alerts", 303)


@router.post("/alerts/target/test")
async def alerts_target_test(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_alerts()
    t = _get_target(cfg, idx)
    if not t:
        return RedirectResponse("/alerts?err=notfound", 303)
    if not TOKEN_RE.match(t.get("token", "")) or not CHAT_RE.match(t.get("chat_id", "")):
        return RedirectResponse("/alerts?err=fmt", 303)
    ok, msg = tg_send(t["token"], t["chat_id"], "LocalHub test", timeout=10)
    audit("alerts_test", f"{t.get('label', '')[:20]}: {'ok' if ok else msg[:80]}")
    if ok:
        return RedirectResponse("/alerts?test=ok", 303)
    from urllib.parse import quote
    return RedirectResponse(f"/alerts?test=fail:{quote(msg[:160])}", 303)


@router.post("/alerts/test")
async def alerts_test(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_alerts()
    if not active_targets(cfg):
        audit("alerts_test_reject", "немає активних цілей")
        return RedirectResponse("/alerts?err=notest", 303)
    results = send_all(cfg, "LocalHub test")
    ok_all = all(ok for _, ok, _ in results)
    audit("alerts_test", f"{sum(1 for _, o, _ in results if o)}/{len(results)} ok")
    if ok_all:
        return RedirectResponse("/alerts?test=ok", 303)
    from urllib.parse import quote
    fails = "; ".join(f"{label}: {msg}" for label, ok, msg in results if not ok)
    return RedirectResponse(f"/alerts?test=fail:{quote(fails[:160])}", 303)
