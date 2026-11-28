#!/usr/bin/env python3
"""LocalHub v2 — вбудований uptime-моніторинг сервісів (Uptime Kuma-style):
http/tcp/docker-монітори, фон-цикл 30с, історія JSONL, спарклайни, алерти."""
import json, re, secrets, socket, threading, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from common import (DATA, HOST_IP, audit, e, get_services, head, page,
                    run_cmd, session_ok, set_ip, tcp_up)

router = APIRouter()

MONITORS_FILE = DATA / "uptime_monitors.json"
HISTORY_FILE = DATA / "uptime_history.jsonl"
ALERT_STATE_FILE = DATA / "uptime_alert_state.json"

HISTORY_MAX = 20000
LOOP_SEC = 30
HTTP_TIMEOUT = 5
DEDUP_SEC = 30 * 60          # сповіщення про монітор не частіше ніж раз на 30 хв
WINDOW_24H = 24 * 3600
INTERVALS = (30, 60, 300)
TYPES = ("http", "tcp", "docker")
NAME_RE = re.compile(r"^.{1,60}$", re.S)
DOCKER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,100}$")

_LOCK = threading.Lock()     # монітори-файл + стан алертів
_HLOCK = threading.Lock()    # history-файл

# ---------- дані ----------

def _mk_monitor(mid, name, mtype, target, interval=60, expected=200, enabled=True):
    return {"id": mid, "name": name, "type": mtype, "target": target,
            "interval_sec": interval, "enabled": bool(enabled),
            "expected_status": int(expected)}


def _default_monitors():
    out, used = [], set()
    nid = 1
    for s in get_services():
        name = str(s.get("name") or "").strip()
        if not name or name.lower() in used:
            continue
        used.add(name.lower())
        if s.get("url"):
            out.append(_mk_monitor(nid, name, "http", str(s["url"])))
        elif s.get("port"):
            out.append(_mk_monitor(nid, name, "tcp", str(s["port"])))
        else:
            continue
        nid += 1
    return out


def load_monitors():
    try:
        lst = json.loads(MONITORS_FILE.read_text())
        assert isinstance(lst, list)
    except Exception:
        lst = _default_monitors()
        _save_monitors(lst)
    out = []
    for m in lst:
        if not isinstance(m, dict) or "id" not in m:
            continue
        m.setdefault("name", "монітор")
        m.setdefault("type", "http")
        m.setdefault("target", "")
        m.setdefault("interval_sec", 60)
        m.setdefault("enabled", True)
        m.setdefault("expected_status", 200)
        if m["interval_sec"] not in INTERVALS:
            m["interval_sec"] = 60
        if m["type"] not in TYPES:
            m["type"] = "http"
        out.append(m)
    return out


def _save_monitors(lst):
    MONITORS_FILE.write_text(json.dumps(lst, ensure_ascii=False, indent=1))


def _next_id(lst):
    return max([m["id"] for m in lst if isinstance(m.get("id"), int)], default=0) + 1


def load_alert_state():
    try:
        d = json.loads(ALERT_STATE_FILE.read_text())
    except Exception:
        d = {}
    d.setdefault("prev", {})   # id -> bool (остання відома status для детекції переходу)
    d.setdefault("sent", {})   # id -> epoch останнього сповіщення
    return d


def save_alert_state(d):
    ALERT_STATE_FILE.write_text(json.dumps(d))


# ---------- перевірки ----------

def check_http(url, expected=200):
    t0 = time.monotonic()
    try:
        req = _Req(url, headers={"User-Agent": "LocalHub-uptime/1.0"})
        with _urlopen(req, timeout=HTTP_TIMEOUT) as r:
            r.read(16)
            ms = int((time.monotonic() - t0) * 1000)
            ok = getattr(r, "status", 0) == expected
            return ok, ms, "" if ok else f"HTTP {getattr(r, 'status', '?')} != {expected}"
    except Exception as ex:
        return False, int((time.monotonic() - t0) * 1000), str(ex)[:120]


def check_tcp(target):
    t0 = time.monotonic()
    try:
        if ":" in target:
            host, port = target.rsplit(":", 1)
            port = int(port)
        else:
            host, port = None, int(target)
    except ValueError:
        return False, 0, f"невірний формат host:port: {target[:80]}"
    ok = tcp_up(port, host or None)
    ms = int((time.monotonic() - t0) * 1000)
    return ok, ms, "" if ok else f"порт {port} не відповідає"


def check_docker(name):
    t0 = time.monotonic()
    out = run_cmd(["docker", "inspect", "--format", "{{.State.Status}}", name], timeout=10).strip()
    ms = int((time.monotonic() - t0) * 1000)
    ok = out == "running"
    return ok, ms, "" if ok else (out or "docker inspect: порожня відповідь")


def check_one(m):
    if m["type"] == "http":
        return check_http(m["target"], m.get("expected_status", 200))
    if m["type"] == "tcp":
        return check_tcp(m["target"])
    return check_docker(m["target"])


# ---------- алерти ----------

def _maybe_alert(m, ok):
    """Повідомлення при переході up->down і down->up, дедуп 30 хв на монітор."""
    try:
        from app_alerts import load_alerts, send_all, active_targets
    except Exception:
        return
    try:
        cfg = load_alerts()
        if not cfg.get("enabled") or not active_targets(cfg):
            return
        mid = str(m["id"])
        now = time.time()
        with _LOCK:
            st = load_alert_state()
            if now - float(st["sent"].get(mid, 0)) < DEDUP_SEC:
                return
            st["sent"][mid] = now       # слот резервуємо до відправки
            save_alert_state(st)
        if ok:
            text = f"🟢 LocalHub: «{m['name']}» знову в мережі ({m['target']})"
        else:
            text = f"🔴 LocalHub: «{m['name']}» НЕДОСТУПНИЙ ({m['target']})"
        send_all(cfg, text)
        try:
            from app_notify import send_notify
            send_notify("LocalHub: " + ("відновлено" if ok else "СЕРВІС ВПАВ"),
                        text)
        except Exception:
            pass
    except Exception:
        pass


# ---------- історія ----------

def _append_history(rec):
    with _HLOCK:
        with HISTORY_FILE.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        try:
            lines = HISTORY_FILE.read_text().splitlines()
        except OSError:
            return
        if len(lines) > HISTORY_MAX:
            HISTORY_FILE.write_text("\n".join(lines[-HISTORY_MAX:]) + "\n")


def read_history(cutoff=0.0, mid=None):
    try:
        lines = HISTORY_FILE.read_text().splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            d = json.loads(ln)
        except Exception:
            continue
        if d.get("t", 0) < cutoff:
            continue
        if mid is not None and d.get("id") != mid:
            continue
        out.append(d)
    return out


# ---------- головний цикл ----------

def check_all(force=False):
    """Один цикл перевірок. Повертає [(monitor, ok, ms, err), ...]."""
    with _LOCK:
        st = load_alert_state()
        mons = [m for m in load_monitors() if m.get("enabled") or force]
        now = time.time()
        todo = [m for m in mons
                if force or now - float(st.get("last_run", {}).get(str(m["id"]), 0)) >= m["interval_sec"]]
    results = []
    for m in todo:
        ok, ms, err = check_one(m)          # мережеві перевірки поза блокуванням
        results.append((m, ok, ms, err))
    with _LOCK:
        st = load_alert_state()             # злиття з можливими паралельними змінами
        now = time.time()
        for m, ok, ms, err in results:
            mid = str(m["id"])
            st.setdefault("last_run", {})[mid] = now
            prev = st["prev"].get(mid)
            _append_history({"t": int(now), "id": m["id"], "ok": bool(ok),
                             "ms": int(ms), "err": str(err)[:120]})
            if prev is not None and bool(prev) != bool(ok):
                _maybe_alert(m, ok)
            st["prev"][mid] = bool(ok)
        save_alert_state(st)
    return results


def _loop():
    while True:
        try:
            check_all()
        except Exception:
            pass
        time.sleep(LOOP_SEC)


_t = threading.Thread(target=_loop, daemon=True, name="uptime-monitor")
_t.start()


# ---------- аналітика ----------

def _series(recs):
    """Хронологічний список (t, ok) для одного монітора."""
    return sorted((r["t"], bool(r.get("ok"))) for r in recs)


def transitions(recs, mons_by_id):
    """Останні переходи up<->down по всіх моніторах, новіші спочатку."""
    by_mid = {}
    for r in recs:
        by_mid.setdefault(str(r.get("id")), []).append(r)
    evs = []
    for mid, lst in by_mid.items():
        m = mons_by_id.get(mid)
        if not m:
            continue
        prev = None
        for t, ok in _series(lst):
            if prev is not None and prev != ok:
                evs.append((t, m["name"], ok))
            prev = ok
    evs.sort(key=lambda x: x[0])
    return evs[-50:][::-1]


def uptime_pct(recs):
    if not recs:
        return None
    ok = sum(1 for r in recs if r.get("ok"))
    return ok / len(recs) * 100


def _spark_uptime(recs, W=200, H=40):
    """Міні-спарклайн аптайм-% за 24 год (24 годинні бакети)."""
    now = time.time()
    t0 = now - WINDOW_24H
    buckets = [None] * 24
    for r in recs:
        if r["t"] < t0:
            continue
        b = min(int((r["t"] - t0) / 3600), 23)
        if buckets[b] is None:
            buckets[b] = [0, 0]
        buckets[b][0] += 1
        if r.get("ok"):
            buckets[b][1] += 1
    pts = []
    for i, b in enumerate(buckets):
        if not b:
            continue
        pts.append(((i + 0.5) / 24 * (W - 8) + 4, H - 5 - b[1] / b[0] * (H - 10)))
    if len(pts) < 2:
        return "<span class='mut' style='font-size:11px'>немає даних за 24 год</span>"
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    return (f"<svg viewBox='0 0 {W} {H}' style='width:100%;height:{H}px;display:block'>"
            f"<rect width='{W}' height='{H}' fill='#12151c'/>"
            f"<line x1='4' y1='{H - 5}' x2='{W - 4}' y2='{H - 5}' stroke='#262c38'/>"
            f"<polyline points='{poly}' fill='none' stroke='#3fb950' stroke-width='2' "
            f"stroke-linejoin='round'/></svg>")


def _spark_ms(recs, W=720, H=120):
    """Спарклайн часу відповіді (ms) по точках, як _sparkline в app_stats."""
    pts = sorted((r["t"], int(r["ms"])) for r in recs if r.get("ok"))
    if len(pts) < 2:
        return ("<p class='mut'>Поки недостатньо даних — перевірка йде кожні "
                f"{LOOP_SEC} с.</p>")
    W2, H2, PAD = W, H, 10
    t0, t1 = pts[0][0], pts[-1][0]
    span = max(t1 - t0, 1)
    mx = max(v for _, v in pts) or 1

    def xy(t, v):
        return PAD + (t - t0) / span * (W2 - 2 * PAD), H2 - PAD - v / mx * (H2 - 2 * PAD)

    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(t, v) for t, v in pts))
    lx, ly = xy(*pts[-1])
    t0_s = datetime.fromtimestamp(t0).strftime("%H:%M")
    t1_s = datetime.fromtimestamp(t1).strftime("%H:%M")
    avg = sum(v for _, v in pts) // len(pts)
    return f"""
<svg viewBox='0 0 {W2} {H2}' style='width:100%;max-width:{W2}px;height:auto;display:block' role='img'>
  <rect x='0' y='0' width='{W2}' height='{H2}' rx='10' fill='#12151c'/>
  <line x1='{PAD}' y1='{H2 - PAD}' x2='{W2 - PAD}' y2='{H2 - PAD}' stroke='#262c38'/>
  <line x1='{PAD}' y1='{PAD}' x2='{PAD}' y2='{H2 - PAD}' stroke='#262c38'/>
  <polyline points='{poly}' fill='none' stroke='#5b8cff' stroke-width='2'
            stroke-linejoin='round' stroke-linecap='round'/>
  <circle cx='{lx:.1f}' cy='{ly:.1f}' r='3.5' fill='#5b8cff'/>
  <text x='{PAD + 4}' y='{PAD + 12}' fill='#8b94a6' font-size='11'>{mx} ms</text>
  <text x='{PAD + 4}' y='{H2 - PAD - 4}' fill='#8b94a6' font-size='11'>0 ms</text>
  <text x='{W2 - PAD - 90}' y='{PAD + 12}' fill='#8b94a6' font-size='11'>
    {t0_s} → {t1_s} · сер {avg} ms</text>
</svg>"""


def _fmt_ts(t):
    return datetime.fromtimestamp(t).strftime("%d.%m %H:%M:%S")


def _fmt_dur(sec):
    sec = int(sec)
    if sec < 90: return f"{sec} с"
    if sec < 5400: return f"{sec // 60} хв"
    if sec < 172800: return f"{sec // 3600} год {sec % 3600 // 60} хв"
    return f"{sec // 86400} дн {sec % 86400 // 3600} год"


# ---------- сторінки ----------

_NOTE_OK = {"checked": "Перевірку всіх моніторів виконано", "added": "Монітор додано",
            "toggled": "Статус монітора змінено", "deleted": "Монітор видалено"}
_NOTE_ERR = {"add": "Невірні дані форми", "notfound": "Монітор не знайдено"}


def _note(ok="", err=""):
    if ok:
        return f"<div class='top-note ok'>{e(_NOTE_OK.get(ok.split(':', 1)[0], ok))}</div>"
    if err:
        return f"<div class='top-note err'>{e(_NOTE_ERR.get(err, err))}</div>"
    return ""


@router.get("/uptime")
def uptime_page(req: Request, ok: str = "", err: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    mons = load_monitors()
    by_id = {str(m["id"]): m for m in mons}
    recs = read_history(cutoff=time.time() - WINDOW_24H)
    by_mid = {}
    for r in recs:
        by_mid.setdefault(str(r.get("id")), []).append(r)
    evs = transitions(recs, by_id)

    cards = ""
    for m in mons:
        mid = str(m["id"])
        h = by_mid.get(mid, [])
        pct = uptime_pct(h)
        last = max(h, key=lambda r: r["t"]) if h else None
        dot = "up" if (last and last.get("ok")) else "down"
        if not last:
            dot = "down"
            status = "<span class='mut'>немає даних</span>"
        else:
            status = (f"<span class='ok'>up · {last['ms']} ms</span>" if last.get("ok")
                      else f"<span class='err'>down · {e(str(last.get('err'))[:40])}</span>")
        when = _fmt_ts(last["t"]) + " (" + _fmt_dur(time.time() - last["t"]) + " тому)" if last else "—"
        pct_s = f"{pct:.1f} %" if pct is not None else "—"
        en = "" if m.get("enabled") else " <span class='badge warn'>викл</span>"
        cards += f"""
<div class='card'>
  <div style='display:flex;justify-content:space-between;align-items:center;gap:8px'>
    <b><span class='dot {dot}'></span>{e(m['name'])}</b>
    <span class='badge'>{e(m['type'])}{en}</span>
  </div>
  <div class='mut' style='font-size:12px;word-break:break-all'>{e(m['target'])}</div>
  <div class='kv'><span>Статус</span><span>{status}</span></div>
  <div class='kv'><span>Аптайм 24 год</span><span>{pct_s}</span></div>
  <div class='kv'><span>Остання перевірка</span><span>{e(when)}</span></div>
  {_spark_uptime(h)}
  <div style='margin-top:8px;display:flex;gap:6px;flex-wrap:wrap'>
    <a class='badge' href='/uptime/detail?id={m['id']}'>деталі</a>
    <form class='inline' method='post' action='/uptime/toggle'>
      <input type='hidden' name='id' value='{m['id']}'>
      <button class='gray' type='submit'>{'увімкнути' if not m.get('enabled') else 'вимкнути'}</button></form>
    <form class='inline' method='post' action='/uptime/delete'
          onsubmit="return confirm('Видалити монітор «{e(m['name'])}»?')">
      <input type='hidden' name='id' value='{m['id']}'>
      <button class='danger' type='submit'>видалити</button></form>
  </div>
</div>"""
    if not cards:
        cards = "<p class='mut'>Моніторів ще немає — додайте перший нижче.</p>"

    ev_rows = "".join(
        f"<tr><td>{e(_fmt_ts(t))}</td><td>{e(name)}</td>"
        f"<td>{'<span class=ok>знову в мережі (up)</span>' if ok is True else '<span class=err>став недоступним (down)</span>'}</td></tr>"
        for t, name, ok in evs) or "<tr><td colspan='3' class='mut'>переходів ще не було</td></tr>"

    iv_opts = "".join(f"<option value='{s}'>{s} с</option>" for s in INTERVALS)
    tp_opts = "".join(f"<option value='{t}'>{t}</option>" for t in TYPES)
    body = head("Моніторинг", "Статус домашніх сервісів: http / tcp / docker, історія та сповіщення") + _note(ok=ok, err=err) + f"""
<div class='row' style='margin:12px 0'>
  <form class='inline' method='post' action='/uptime/check-now'>
    <button type='submit'>⟳ Перевірити все зараз</button></form>
</div>
<h2>Монітори ({len(mons)})</h2>
<div class='grid'>{cards}</div>
<h2>Останні переходи up↔down</h2>
<div class='card'><table>
<tr><th>Час</th><th>Монітор</th><th>Подія</th></tr>
{ev_rows}
</table></div>
<h2>Додати монітор</h2>
<div class='card'>
<form method='post' action='/uptime/add'>
  <div class='row'>
    <input name='name' placeholder='Назва (напр. Jellyfin)' required maxlength='60' style='flex:1;min-width:180px'>
    <select name='type'>{tp_opts}</select>
    <input name='target' placeholder='http://… або host:port або імʼя контейнера' required maxlength='300' style='flex:2;min-width:240px'>
    <select name='interval'>{iv_opts}</select>
    <button type='submit'>Додати</button>
  </div>
</form>
</div>"""
    return page("Моніторинг", body, active="/uptime")


@router.get("/uptime/detail")
def uptime_detail(req: Request, id: int = 0):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    m = next((x for x in load_monitors() if x["id"] == id), None)
    if not m:
        return RedirectResponse("/uptime?err=notfound", 303)
    mid = m["id"]
    recs = read_history(cutoff=time.time() - WINDOW_24H, mid=mid)
    pts = recs[-200:]
    pct = uptime_pct(recs)
    avg = (sum(r["ms"] for r in pts if r.get("ok")) // max(1, sum(1 for r in pts if r.get("ok")))
           ) if pts else None
    evs = transitions(recs, {str(mid): m})[::-1]

    rows = "".join(
        f"<tr><td>{e(_fmt_ts(r['t']))}</td>"
        f"<td>{'<span class=ok>up</span>' if r.get('ok') else '<span class=err>down</span>'}</td>"
        f"<td>{r['ms']} ms</td><td class='mut'>{e(str(r.get('err'))[:80])}</td></tr>"
        for r in reversed(pts)) or "<tr><td colspan='4' class='mut'>історія порожня</td></tr>"
    ev_rows = "".join(
        f"<tr><td>{e(_fmt_ts(t))}</td>"
        f"<td>{'<span class=ok>up</span>' if ok is True else '<span class=err>down</span>'}</td></tr>"
        for t, _, ok in evs) or "<tr><td colspan='2' class='mut'>переходів не було</td></tr>"

    body = head(f"Монітор: {e(m['name'])}",
                f"{e(m['type'])} · {e(m['target'])} · інтервал {m['interval_sec']} с · "
                f"аптайм 24 год: {f'{pct:.1f} %' if pct is not None else '—'}"
                + (f" · середній час відповіді: {avg} ms" if avg is not None else "")) + f"""
<p><a href='/uptime'>← до списку моніторів</a></p>
<h2>Час відповіді (останні {len(pts)} точок)</h2>
<div class='card'>{_spark_ms(pts)}</div>
<h2>Події</h2>
<div class='card'><table><tr><th>Час</th><th>Переход</th></tr>{ev_rows}</table></div>
<h2>Історія ({len(pts)} точок)</h2>
<div class='card' style='max-height:480px;overflow-y:auto'><table>
<tr><th>Час</th><th>Статус</th><th>Час відповіді</th><th>Помилка</th></tr>
{rows}
</table></div>"""
    return page(f"Монітор: {m['name']}", body, active="/uptime")


# ---------- дії ----------

@router.post("/uptime/add")
async def uptime_add(req: Request, name: str = Form(""), type: str = Form(""),
                     target: str = Form(""), interval: int = Form(0)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    name, type_, target = name.strip(), type.strip(), target.strip()
    valid = (bool(NAME_RE.match(name)) and type_ in TYPES and 0 < len(target) <= 300
             and interval in INTERVALS)
    if valid and type_ == "http" and not re.match(r"^https?://", target):
        valid = False
    if valid and type_ == "tcp":
        try:
            if ":" in target:
                int(target.rsplit(":", 1)[1])
            else:
                int(target)
        except ValueError:
            valid = False
    if valid and type_ == "docker" and not DOCKER_RE.match(target):
        valid = False
    if not valid:
        audit("uptime_add", "відхилено: невірні дані")
        return RedirectResponse("/uptime?err=add", 303)
    with _LOCK:
        lst = load_monitors()
        m = _mk_monitor(_next_id(lst), name, type_, target, interval=interval)
        lst.append(m)
        _save_monitors(lst)
    audit("uptime_add", f"{name} [{type_}] {target[:80]}")
    return RedirectResponse("/uptime?ok=added", 303)


@router.post("/uptime/delete")
async def uptime_delete(req: Request, id: int = Form(-1)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    with _LOCK:
        lst = load_monitors()
        m = next((x for x in lst if x["id"] == id), None)
        if not m:
            return RedirectResponse("/uptime?err=notfound", 303)
        lst = [x for x in lst if x["id"] != id]
        _save_monitors(lst)
    audit("uptime_delete", f"id={id} {m['name'][:40]}")
    return RedirectResponse("/uptime?ok=deleted", 303)


@router.post("/uptime/toggle")
async def uptime_toggle(req: Request, id: int = Form(-1)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    with _LOCK:
        lst = load_monitors()
        m = next((x for x in lst if x["id"] == id), None)
        if not m:
            return RedirectResponse("/uptime?err=notfound", 303)
        m["enabled"] = not m.get("enabled", True)
        _save_monitors(lst)
    audit("uptime_toggle", f"id={id} {m['name'][:40]} -> {m['enabled']}")
    return RedirectResponse("/uptime?ok=toggled", 303)


@router.post("/uptime/check-now")
async def uptime_check_now(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    results = check_all(force=True)
    up = sum(1 for _, ok, _, _ in results if ok)
    audit("uptime_check_now", f"{up}/{len(results)} up")
    return RedirectResponse(f"/uptime?ok=checked:{up}/{len(results)}", 303)
