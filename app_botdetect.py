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

import i18n as _i18n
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

# типи подій: (ключ i18n мітки, ключ i18n опису) — тексти беруться через tr() на рендері
TYPES = {
    "ssh_bruteforce": ("bots.type_ssh_bruteforce", "bots.type_ssh_bruteforce_desc"),
    "invalid_user_hunt": ("bots.type_invalid_user", "bots.type_invalid_user_desc"),
    "ssh_scanner": ("bots.type_ssh_scanner", "bots.type_ssh_scanner_desc"),
    "web_crawler": ("bots.type_web_crawler", "bots.type_web_crawler_desc"),
}

# ---------- i18n: ключі модуля bots (реєстрація на рівні імпорту) ----------
# uk-значення — дослівні рядки сторінки /bots; nav.bots і page.bots_* : nav.bots
# вже у спільному i18n.py, page.bots_* там немає (перевірено grep 'bots').
_i18n.register("bots", {
    "type_ssh_bruteforce":      {"uk": "SSH bruteforce", "en": "SSH bruteforce", "zh": "SSH bruteforce", "hi": "SSH bruteforce", "es": "SSH bruteforce", "fr": "SSH bruteforce", "ar": "SSH bruteforce", "pt": "SSH bruteforce", "de": "SSH bruteforce", "ja": "SSH bruteforce"},
    "type_ssh_bruteforce_desc": {"uk": "Failed password — підбір пароля", "en": "Failed password — password guessing", "zh": "Failed password——密码爆破", "hi": "Failed password — पासवर्ड का अनुमान लगाना", "es": "Failed password — prueba de contraseñas", "fr": "Failed password — essai de mots de passe", "ar": "Failed password — تخمين كلمة المرور", "pt": "Failed password — tentativa de senhas", "de": "Failed password — Passwörter raten", "ja": "Failed password — パスワード総当たり"},
    "type_invalid_user":        {"uk": "Invalid user", "en": "Invalid user", "zh": "Invalid user", "hi": "Invalid user", "es": "Invalid user", "fr": "Invalid user", "ar": "Invalid user", "pt": "Invalid user", "de": "Invalid user", "ja": "Invalid user"},
    "type_invalid_user_desc":   {"uk": "Перебір неіснуючих користувачів", "en": "Probing for non-existent users", "zh": "枚举不存在的用户", "hi": "गैर-मौजूद उपयोगकर्ताओं की जाँच", "es": "Sondeo de usuarios inexistentes", "fr": "Sondage d'utilisateurs inexistants", "ar": "تجربة مستخدمين غير موجودين", "pt": "Sondagem de usuários inexistentes", "de": "Ausprobieren nicht existierender Benutzer", "ja": "存在しないユーザーの総当たり"},
    "type_ssh_scanner":         {"uk": "SSH scanner", "en": "SSH scanner", "zh": "SSH scanner", "hi": "SSH scanner", "es": "SSH scanner", "fr": "SSH scanner", "ar": "SSH scanner", "pt": "SSH scanner", "de": "SSH scanner", "ja": "SSH scanner"},
    "type_ssh_scanner_desc":    {"uk": "≥3 розірваних [preauth]-з'єднань за годину", "en": "≥3 aborted [preauth] connections per hour", "zh": "每小时 ≥3 个中断的 [preauth] 连接", "hi": "प्रति घंटा ≥3 टूटे [preauth] कनेक्शन", "es": "≥3 conexiones [preauth] interrumpidas por hora", "fr": "≥3 connexions [preauth] interrompues par heure", "ar": "≥3 اتصالات [preauth] مقطوعة في الساعة", "pt": "≥3 conexões [preauth] interrompidas por hora", "de": "≥3 abgebrochene [preauth]-Verbindungen pro Stunde", "ja": "1時間に≥3回の切断された[preauth]接続"},
    "type_web_crawler":         {"uk": "Web crawler", "en": "Web crawler", "zh": "Web crawler", "hi": "Web crawler", "es": "Web crawler", "fr": "Web crawler", "ar": "Web crawler", "pt": "Web crawler", "de": "Web crawler", "ja": "Web crawler"},
    "type_web_crawler_desc":    {"uk": "bot/crawler/spider/curl/python-requests в User-Agent (Caddy)", "en": "bot/crawler/spider/curl/python-requests in User-Agent (Caddy)", "zh": "User-Agent 中含 bot/crawler/spider/curl/python-requests（Caddy）", "hi": "User-Agent में bot/crawler/spider/curl/python-requests (Caddy)", "es": "bot/crawler/spider/curl/python-requests en User-Agent (Caddy)", "fr": "bot/crawler/spider/curl/python-requests dans User-Agent (Caddy)", "ar": "bot/crawler/spider/curl/python-requests في User-Agent (Caddy)", "pt": "bot/crawler/spider/curl/python-requests no User-Agent (Caddy)", "de": "bot/crawler/spider/curl/python-requests im User-Agent (Caddy)", "ja": "User-Agent に bot/crawler/spider/curl/python-requests（Caddy）"},
    "score_sure":               {"uk": "впевнено бот", "en": "definitely a bot", "zh": "确定是机器人", "hi": "निश्चित रूप से बॉट", "es": "seguro que es un bot", "fr": "certainement un bot", "ar": "بوت مؤكد", "pt": "definitivamente um bot", "de": "sicher ein Bot", "ja": "確実にボット"},
    "score_prob":               {"uk": "ймовірно бот", "en": "probably a bot", "zh": "可能是机器人", "hi": "संभवतः बॉट", "es": "probablemente un bot", "fr": "probablement un bot", "ar": "بوت محتمل", "pt": "provavelmente um bot", "de": "wahrscheinlich ein Bot", "ja": "おそらくボット"},
    "score_maybe":              {"uk": "можливо бот", "en": "possibly a bot", "zh": "或许是机器人", "hi": "संभव बॉट", "es": "posiblemente un bot", "fr": "peut-être un bot", "ar": "ربما بوت", "pt": "talvez um bot", "de": "vielleicht ein Bot", "ja": "ボットの可能性"},
    "note_banned":              {"uk": "IP <code>{ip}</code> забанено через UFW.", "en": "IP <code>{ip}</code> banned via UFW.", "zh": "IP <code>{ip}</code> 已通过 UFW 封禁。", "hi": "IP <code>{ip}</code> UFW द्वारा बैन किया गया।", "es": "IP <code>{ip}</code> baneada mediante UFW.", "fr": "IP <code>{ip}</code> bannie via UFW.", "ar": "IP <code>{ip}</code> تم حظره عبر UFW.", "pt": "IP <code>{ip}</code> banido via UFW.", "de": "IP <code>{ip}</code> über UFW gebannt.", "ja": "IP <code>{ip}</code> を UFW で遮断しました。"},
    "err_sudo":                 {"uk": "Безпарольний sudo недоступний — забаньте вручну: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>", "en": "Passwordless sudo unavailable — ban manually: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>", "zh": "无密码 sudo 不可用——请手动封禁：<code>sudo ufw insert 1 deny from &lt;IP&gt;</code>", "hi": "बिना-पासवर्ड sudo उपलब्ध नहीं — मैन्युअल रूप से बैन करें: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>", "es": "sudo sin contraseña no disponible — banea manualmente: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>", "fr": "sudo sans mot de passe indisponible — bannissez manuellement : <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>", "ar": "sudo بدون كلمة مرور غير متاح — احظر يدويًا: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>", "pt": "sudo sem senha indisponível — bana manualmente: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>", "de": "Passwortloses sudo nicht verfügbar — manuell bannen: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>", "ja": "パスワードなし sudo が利用できません — 手動で遮断してください：<code>sudo ufw insert 1 deny from &lt;IP&gt;</code>"},
    "err_ip":                   {"uk": "Некоректний IP.", "en": "Invalid IP.", "zh": "IP 无效。", "hi": "अमान्य IP।", "es": "IP no válida.", "fr": "IP non valide.", "ar": "عنوان IP غير صالح.", "pt": "IP inválido.", "de": "Ungültige IP.", "ja": "無効な IP です。"},
    "ban":                      {"uk": "Забанити", "en": "Ban", "zh": "封禁", "hi": "बैन करें", "es": "Banear", "fr": "Bannir", "ar": "حظر", "pt": "Banir", "de": "Bannen", "ja": "遮断"},
    "empty":                    {"uk": "Немає даних", "en": "No data", "zh": "暂无数据", "hi": "कोई डेटा नहीं", "es": "Sin datos", "fr": "Aucune donnée", "ar": "لا توجد بيانات", "pt": "Sem dados", "de": "Keine Daten", "ja": "データなし"},
    "sudo_note":                {"uk": "Безпарольний sudo недоступний — кнопка «Забанити» повідомить про це; баньте вручну через <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>.", "en": "Passwordless sudo unavailable — the «Ban» button will report it; ban manually via <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>.", "zh": "无密码 sudo 不可用——「封禁」按钮会提示这一点；请通过 <code>sudo ufw insert 1 deny from &lt;IP&gt;</code> 手动封禁。", "hi": "बिना-पासवर्ड sudo उपलब्ध नहीं — «बैन करें» बटन इसकी सूचना देगा; <code>sudo ufw insert 1 deny from &lt;IP&gt;</code> के ज़रिए मैन्युअल रूप से बैन करें।", "es": "sudo sin contraseña no disponible — el botón «Banear» lo avisará; banea manualmente con <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>.", "fr": "sudo sans mot de passe indisponible — le bouton « Bannir » vous en informera ; bannissez manuellement via <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>.", "ar": "sudo بدون كلمة مرور غير متاح — سيفيدك زر «حظر» بذلك؛ احظر يدويًا عبر <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>.", "pt": "sudo sem senha indisponível — o botão «Banir» avisará; bana manualmente via <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>.", "de": "Passwortloses sudo nicht verfügbar — die Schaltfläche „Bannen“ weist darauf hin; manuell bannen über <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>.", "ja": "パスワードなし sudo が利用できません — 「遮断」ボタンがそれを通知します。<code>sudo ufw insert 1 deny from &lt;IP&gt;</code> で手動で遮断してください。"},
    "sub":                      {"uk": "Агрегація підозрілої активності за 24 години: sshd-журнал та Caddy access-логи", "en": "Aggregation of suspicious activity over 24 hours: sshd journal and Caddy access logs", "zh": "24 小时内可疑活动的汇总：sshd 日志与 Caddy 访问日志", "hi": "24 घंटों में संदिग्ध गतिविधि का समेकन: sshd जर्नल और Caddy एक्सेस लॉग", "es": "Agregación de actividad sospechosa en 24 horas: registro de sshd y access logs de Caddy", "fr": "Agrégation de l'activité suspecte sur 24 heures : journal sshd et logs d'accès Caddy", "ar": "تجميع النشاط المشبوه على مدى 24 ساعة: سجل sshd وسجلات وصول Caddy", "pt": "Agregação de atividade suspeita em 24 horas: journal do sshd e access logs do Caddy", "de": "Aggregation verdächtiger Aktivitäten über 24 Stunden: sshd-Journal und Caddy-Access-Logs", "ja": "24時間の不審なアクティビティの集計：sshd ジャーナルと Caddy アクセスログ"},
    "h2_ip":                    {"uk": "Активність за IP", "en": "Activity by IP", "zh": "按 IP 的活动", "hi": "IP के अनुसार गतिविधि", "es": "Actividad por IP", "fr": "Activité par IP", "ar": "النشاط حسب IP", "pt": "Atividade por IP", "de": "Aktivität je IP", "ja": "IP 別のアクティビティ"},
    "th_ip":                    {"uk": "IP", "en": "IP", "zh": "IP", "hi": "IP", "es": "IP", "fr": "IP", "ar": "IP", "pt": "IP", "de": "IP", "ja": "IP"},
    "th_types":                 {"uk": "Типи", "en": "Types", "zh": "类型", "hi": "प्रकार", "es": "Tipos", "fr": "Types", "ar": "الأنواع", "pt": "Tipos", "de": "Typen", "ja": "種類"},
    "th_events":                {"uk": "Подій", "en": "Events", "zh": "事件数", "hi": "घटनाएँ", "es": "Eventos", "fr": "Événements", "ar": "الأحداث", "pt": "Eventos", "de": "Ereignisse", "ja": "イベント数"},
    "th_first":                 {"uk": "Перша", "en": "First", "zh": "首次", "hi": "पहली", "es": "Primera", "fr": "Première", "ar": "الأولى", "pt": "Primeira", "de": "Erste", "ja": "初回"},
    "th_last":                  {"uk": "Остання", "en": "Last", "zh": "末次", "hi": "अंतिम", "es": "Última", "fr": "Dernière", "ar": "الأخيرة", "pt": "Última", "de": "Letzte", "ja": "最終"},
    "th_score":                 {"uk": "Оцінка", "en": "Score", "zh": "评分", "hi": "स्कोर", "es": "Puntuación", "fr": "Évaluation", "ar": "التقييم", "pt": "Pontuação", "de": "Bewertung", "ja": "評価"},
    "h2_types":                 {"uk": "Розбивка по типах", "en": "Breakdown by type", "zh": "按类型细分", "hi": "प्रकार के अनुसार विभाजन", "es": "Desglose por tipos", "fr": "Répartition par type", "ar": "التوزيع حسب النوع", "pt": "Detalhamento por tipos", "de": "Aufschlüsselung nach Typ", "ja": "種類別の内訳"},
    "period_24h":               {"uk": "(24 год)", "en": "(24 h)", "zh": "(24 小时)", "hi": "(24 घंटे)", "es": "(24 h)", "fr": "(24 h)", "ar": "(24 ساعة)", "pt": "(24 h)", "de": "(24 Std.)", "ja": "(24時間)"},
})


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
    """Оцінка за кількістю подій: (ключ i18n мітки, css-клас бейджа)."""
    if n > 50:
        return "bots.score_sure", "bad"
    if n >= 10:
        return "bots.score_prob", "warn"
    return "bots.score_maybe", ""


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
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    note = ""
    if "banned=" in q:
        ip = q.split("banned=", 1)[1].split("&")[0]
        note = f"<div class='top-note ok'>{tr('bots.note_banned').format(ip=e(ip))}</div>"
    elif "err=sudo" in q:
        note = f"<div class='top-note'><span class='err'>{tr('bots.err_sudo')}</span></div>"
    elif "err=ip" in q:
        note = f"<div class='top-note'><span class='err'>{e(tr('bots.err_ip'))}</span></div>"

    agg = _aggregate(_collect())

    # розбивка по типах
    type_totals: dict = {}
    for d in agg.values():
        for k, n in d["types"].items():
            type_totals[k] = type_totals.get(k, 0) + n
    trows = "".join(
        f"<div class='kv'><span data-tip='{e(tr(dkey))}'><span class='badge'>{e(tr(lkey))}</span></span>"
        f"<span>{type_totals.get(kind, 0)}</span></div>"
        for kind, (lkey, dkey) in TYPES.items())

    rows = ""
    for ip, d in sorted(agg.items(), key=lambda kv: -kv[1]["n"]):
        badges = " ".join(f"<span class='badge'>{e(tr(TYPES[k][0]))}</span>" for k in d["types"])
        lkey, cls = _score(d["n"])
        score = (f"<span class='badge {cls}'>{e(tr(lkey))}</span>" if cls
                 else f"<span class='badge'>{e(tr(lkey))}</span>")
        rows += (f"<tr><td><code>{e(ip)}</code></td><td>{badges}</td><td><b>{d['n']}</b></td>"
                 f"<td class='mut'>{_fmt(d['first'])}</td><td class='mut'>{_fmt(d['last'])}</td>"
                 f"<td>{score}</td>"
                 f"<td><form class='inline' method='post' action='/bots/ban'>"
                 f"<input type='hidden' name='ip' value='{e(ip)}'>"
                 f"<button class='danger' data-tip='sudo ufw insert 1 deny from {e(ip)}'>"
                 f"{e(tr('bots.ban'))}</button></form></td></tr>")
    if not rows:
        rows = f"<tr><td colspan='7' class='mut'>{e(tr('bots.empty'))}</td></tr>"

    sudo_note = "" if _sudo_ok() else f"<p class='mut'>{tr('bots.sudo_note')}</p>"

    empty_types = f"<p class='mut'>{e(tr('bots.empty'))}</p>"
    body = (head(e(tr("nav.bots")), e(tr("bots.sub")))
            + note
            + f"<h2>{e(tr('bots.h2_ip'))}</h2><div class='card'><table>"
              f"<tr><th>{e(tr('bots.th_ip'))}</th><th>{e(tr('bots.th_types'))}</th>"
              f"<th>{e(tr('bots.th_events'))}</th><th>{e(tr('bots.th_first'))}</th>"
              f"<th>{e(tr('bots.th_last'))}</th><th>{e(tr('bots.th_score'))}</th><th></th></tr>"
              + rows + "</table></div>" + sudo_note
            + f"<h2>{e(tr('bots.h2_types'))} <span class='mut' style='font-size:12px'>{e(tr('bots.period_24h'))}</span></h2>"
              f"<div class='card'>{trows or empty_types}</div>")
    return page(tr("nav.bots"), body, "/bots")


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
