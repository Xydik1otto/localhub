"""app_genlog.py — Журнал генерацій: витяг історії генерацій з журналу
ollama (journalctl) у структурований вигляд: хто, коли, яка модель,
скільки токенів і з якою швидкістю.

Ollama сам не зберігає історію запитів, тому джерело — systemd-journal
сервісу ollama. Розбираємо рядки [GIN] (час | статус | тривалість | IP |
метод | шлях) і блоки timings (prompt eval count/rate, eval count/rate),
склеюємо їх у записи генерації, пишемо в data/genlog.jsonl інкрементально
(запамʼятаовуємо останню оброблену мітку часу — повторних дублів немає).

Історичні обмеження честно описані на сторінці: точність залежить від
рядків логу; якщо ollama пише у файл, а не в journald — можна вказати
файл логу вручну.
"""
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DATA, IS_WINDOWS, audit, e, head, page, run_cmd, session_ok, set_ip

router = APIRouter()
GENLOG_FILE = DATA / "genlog.jsonl"
STATE_FILE = DATA / "genlog_state.json"
RECORDS_CAP = 8000

_GIN_RE = re.compile(
    r"\[GIN\]\s+(\d{4}/\d{2}/\d{2})\s+-\s+(\d{2}:\d{2}:\d{2})"
    r"\s+\|\s+(\d{3})\s+\|\s+(\S+)\s+\|\s+(\S+)\s+\|\s+(\w+)\s+\"([^\"]+)\"")
_TIMINGS_RE = re.compile(
    r"timings:.*?prompt eval count=(\d+).*?prompt eval rate=([\d.]+)"
    r".*?eval count=(\d+).*?eval rate=([\d.]+)", re.S)
_MODEL_RE = re.compile(r"model=(?:\"|\x27)?([\w./:+-]+)")

INTERESTING_PATHS = ("/api/chat", "/api/generate", "/api/embeddings", "/api/embed")

# Підказка для платформ без journalctl (Windows, macOS без journald)
GENLOG_HINT = ("Журнал генерацій через journalctl доступний на Linux; "
               "на цій платформі журналювання залежить від налаштування сервісу. "
               "Якщо ollama пише лог у файл — вкажи шлях у блоці «Джерело» нижче.")


def _state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {"service": "ollama", "last_ts": "", "log_file": ""}


def _save_state(st: dict):
    STATE_FILE.write_text(json.dumps(st))


def _dur_s(tok: str) -> float:
    """'5.21s' / '1.2m30s' / '850ms' / '120µs' -> секунди."""
    m = re.match(r"^([\d.]+)(ns|µs|ms|s|m|h)?$", tok.strip())
    if not m:
        return 0.0
    val, unit = float(m.group(1)), m.group(2) or "s"
    return val * {"ns": 1e-9, "µs": 1e-6, "ms": 1e-3, "s": 1, "m": 60, "h": 3600}[unit]


def parse_journal(text: str) -> list:
    """Рядки журналу -> записи генерацій. timings прикріплюємо до останнього
    GIN-запиту; модель беремо з останнього model=... у логу."""
    records = []
    cur = None
    model = "—"
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        m = _MODEL_RE.search(ln)
        if m:
            model = m.group(1)
        gm = _GIN_RE.search(ln)
        if gm:
            date, tm, status, dur, ip, method, path = gm.groups()
            if path.split("?")[0] in INTERESTING_PATHS:
                cur = {"ts": f"{date} {tm}", "status": int(status),
                       "dur_s": _dur_s(dur), "ip": ip, "method": method,
                       "path": path.split("?")[0], "model": model,
                       "ptok": 0, "prate": 0.0, "gtok": 0, "grate": 0.0}
            continue
        tm_ = _TIMINGS_RE.search(ln)
        if tm_ and cur is not None:
            cur["ptok"], cur["prate"], cur["gtok"], cur["grate"] = (
                int(tm_.group(1)), float(tm_.group(2)),
                int(tm_.group(3)), float(tm_.group(4)))
            records.append(cur)
            cur = None
    return records


def _read_records() -> list:
    try:
        out = []
        for line in GENLOG_FILE.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out
    except OSError:
        return []


def _append_records(recs: list) -> int:
    if not recs:
        return 0
    old = _read_records()
    merged = old + recs
    # дедуплікація за ts+path+gtok (логи можуть перечитуватися)
    seen, uniq = set(), []
    for r in merged:
        key = (r["ts"], r["path"], r.get("gtok", 0), r.get("ip", ""))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(r)
    uniq.sort(key=lambda r: r["ts"])
    if len(uniq) > RECORDS_CAP:
        uniq = uniq[-RECORDS_CAP:]
    GENLOG_FILE.write_text("".join(json.dumps(r) + "\n" for r in uniq))
    return len(recs)


def refresh(force: bool = False) -> tuple[int, int, str]:
    """Дочитує журнал з останньої мітки часу. -> (додано, всього, повідомлення)"""
    st = _state()
    svc = st.get("service") or "ollama"
    text = ""
    log_file = str(st.get("log_file") or "").strip()
    if log_file:
        # файл логу — універсальне джерело, працює на будь-якій платформі
        try:
            data = Path(log_file).expanduser().read_text(errors="replace")
            text = data[-2_000_000:]  # хвіст до ~2 МБ — достатньо для дедуплікації
        except OSError as ex:
            return 0, len(_read_records()), f"файл логу недоступний: {ex}"
    elif IS_WINDOWS or not shutil.which("journalctl"):
        # Windows / macOS без journald: не падаємо, а показуємо підказку
        return 0, len(_read_records()), GENLOG_HINT
    else:
        since = []
        if st.get("last_ts") and not force:
            # --since розуміє 'YYYY-MM-DD HH:MM:SS'
            since = ["--since", st["last_ts"]]
        else:
            since = ["--since", "-7days"]
        args = ["journalctl", "-u", svc, "-o", "cat", "--no-pager"] + since
        try:
            r = subprocess.run(args, capture_output=True, text=True, timeout=60,
                               errors="replace")
            text = r.stdout or ""
        except Exception as ex:
            return 0, len(_read_records()), f"журнал недоступний: {ex}"
    recs = parse_journal(text)
    # оновлюємо last_ts на останній GIN-мітці у тексті
    for ln in reversed(text.splitlines()):
        gm = _GIN_RE.search(ln)
        if gm:
            st["last_ts"] = f"{gm.group(1)} {gm.group(2)}"
            break
    _save_state(st)
    added = _append_records(recs)
    return added, len(_read_records()), ("додано %d записів" % added) if recs else "нових генерацій немає"


@router.get("/genlog", response_class=HTMLResponse)
def genlog_page(req: Request, model: str = "", hours: int = 0, auto: int = 0,
               refresh_act: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    st = _state()
    added, total, msg = "", "", ""
    # авто-дочитування, якщо дані старші за 5 хв
    try:
        stale = not GENLOG_FILE.exists() or (time.time() - GENLOG_FILE.stat().st_mtime) > 300
    except OSError:
        stale = True
    if stale or refresh_act:
        _n, _t, msg = refresh(force=bool(refresh_act))
        added, total = _n, _t
    recs = _read_records()
    models = sorted({r["model"] for r in recs})
    if model:
        recs = [r for r in recs if r["model"] == model]
    if hours:
        import datetime as _dt
        cutoff = (time.strftime("%Y/%m/%d %H:%M:%S",
                                time.gmtime(time.time() - hours * 3600)))
        # ts у логу — локальний час хоста; порівнюємо лексично лише коли той самий формат
        recs = [r for r in recs if r["ts"] >= cutoff]

    # агрегати (по відфільтрованих)
    n = len(recs)
    gtok = sum(r.get("gtok", 0) for r in recs)
    rates = [r["grate"] for r in recs if r.get("grate")]
    avg_rate = sum(rates) / len(rates) if rates else 0.0
    top_models = {}
    top_clients = {}
    for r in recs:
        top_models[r["model"]] = top_models.get(r["model"], 0) + 1
        top_clients[r["ip"]] = top_clients.get(r["ip"], 0) + 1
    _tm = sorted(top_models.items(), key=lambda kv: -kv[1])[:5]
    _tc = sorted(top_clients.items(), key=lambda kv: -kv[1])[:5]

    rows = ""
    for r in reversed(recs[-120:]):
        rows += (f"<tr><td class='mut'>{e(r['ts'][5:16])}</td>"
                 f"<td><code>{e(r['model'])}</code></td>"
                 f"<td>{e(r['ip'])}</td>"
                 f"<td><code>{e(r['path'].replace('/api/', ''))}</code></td>"
                 f"<td>{r.get('ptok', 0)}</td><td>{r.get('gtok', 0)}</td>"
                 f"<td>{r.get('grate', 0):.1f}</td>"
                 f"<td>{r.get('dur_s', 0):.1f}с</td>"
                 f"<td>{r.get('status', 0)}</td></tr>")
    if not rows:
        rows = ("<tr><td colspan='9' class='mut'>Записів немає — генерації ще не було, "
                "або журнал недоступний (перевір імʼя сервісу нижче).</td></tr>")
    mopts = "".join(f"<option value='{e(mm)}'{' selected' if mm == model else ''}>{e(mm)}</option>"
                    for mm in models)
    auto_meta = ("<meta http-equiv='refresh' content='30'>" if auto else "")
    note = f"<div class='top-note'>{e(msg)}</div>" if msg else ""
    # journalctl є лише на Linux — на інших платформах команду не показуємо
    manual_hint = (f"<p class='mut'>Команда вручну: <code>journalctl -u {e(st.get('service'))} --since -24 hours</code>."
                   f"Дані панелі: <code>data/genlog.jsonl</code> (до {RECORDS_CAP} записів, інкрементально).</p>"
                   if not IS_WINDOWS and shutil.which("journalctl") else
                   f"<p class='mut'>Дані панелі: <code>data/genlog.jsonl</code> (до {RECORDS_CAP} записів, інкрементально).</p>")
    body = f"""{auto_meta}{head('Журнал генерацій',
        'Ollama не тримає історію запитів — тому її витягнуто з журналу сервісу (journalctl): хто, коли, модель, токени і швидкість.')}{note}
<div class='row'>
<div class='card stat'><div class='v'>{n}</div><div class='l'>генерацій у журналі даних</div></div>
<div class='card stat'><div class='v'>{gtok}</div><div class='l'>згенерованих токенів</div></div>
<div class='card stat'><div class='v'>{avg_rate:.1f}</div><div class='l'>сер. tok/s</div></div>
<div class='card stat'><div class='v'>{len(models)}</div><div class='l'>моделей у записах</div></div>
</div>
<div class='card'><div class='kv'><span>Топ моделей</span><span>{e(', '.join(f'{mm} ({cnt})' for mm, cnt in _tm) or '—')}</span></div>
<div class='kv'><span>Топ клієнтів (IP)</span><span>{e(', '.join(f'{ip} ({cnt})' for ip, cnt in _tc) or '—')}</span></div></div>
<div class='card'><form class='inline' method='get' action='/genlog'>
<select name='model' style='min-width:180px'><option value=''>всі моделі</option>{mopts}</select>
<select name='hours' style='min-width:140px'>
<option value='0'{' selected' if not hours else ''}>весь час</option>
<option value='24'{' selected' if hours == 24 else ''}>24 год</option>
<option value='168'{' selected' if hours == 168 else ''}>7 днів</option>
</select>
<button class='gray'>Фільтрувати</button>
<a class='gray' style='display:inline-block;padding:8px 12px;border:1px solid #3a424f;border-radius:9px;text-decoration:none' href='/genlog?auto={0 if auto else 1}'>{'Стоп авто' if auto else 'Авто 30с'}</a>
</form>
<form class='inline' method='post' action='/genlog/refresh'><button>Дочитати журнал</button></form>
<span class='mut' style='margin-left:10px'>Сервіс: <code>{e(st.get('service'))}</code></span></div>
<h2>Генерації <span class='mut' style='font-size:12px'>(останні 120)</span></h2>
<div class='card'><table>
<tr><th>Час</th><th>Модель</th><th>Клієнт</th><th>Endpoint</th><th>Prompt tok</th><th>Gen tok</th><th>tok/s</th><th>Тривалість</th><th>HTTP</th></tr>
{rows}</table></div>
<h2>Джерело</h2>
<div class='card'><form method='post' action='/genlog/settings'>
<div class='row'>
<input name='service' value='{e(st.get('service'))}' maxlength='60' style='flex:1;min-width:180px' placeholder='імʼя systemd-сервісу (ollama)'>
<input name='log_file' value='{e(st.get('log_file'))}' maxlength='200' style='flex:2;min-width:220px' placeholder='(опційно) шлях до файлу логу, якщо не journald'>
<button>Зберегти</button></div></form>
<p class='mut'>{manual_hint}</p></div>"""
    return page("Журнал генерацій", body, "/genlog")


@router.post("/genlog/refresh")
def genlog_refresh(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    _n, _t, msg = refresh(force=True)
    audit("genlog_refresh", msg[:80])
    from urllib.parse import quote
    return RedirectResponse("/genlog?refresh_act=1", 303)


@router.post("/genlog/settings")
def genlog_settings(req: Request, service: str = Form(""), log_file: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    if not re.match(r"^[A-Za-z0-9_.@-]{1,60}$", service or ""):
        return RedirectResponse("/genlog", 303)
    st = _state()
    st["service"] = service
    st["log_file"] = log_file[:200]
    st["last_ts"] = ""  # перечитаємо з початку
    _save_state(st)
    audit("genlog_settings", service)
    return RedirectResponse("/genlog?refresh_act=1", 303)
