#!/usr/bin/env python3
"""LocalHub v2 — статистика використання: снапшоти Ollama/GPU кожні 5 хв, історія 24 год."""
import json, threading, time
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DATA, audit, e, fmt_size, gpu_info, head, ollama_api, page, session_ok, set_ip

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

STATS_FILE = DATA / "stats_history.jsonl"
MAX_LINES = 5000
INTERVAL_S = 300
WINDOW_S = 24 * 3600

_lock = threading.Lock()
_started = [False]


# ---------- фоновий знімач ----------
def _append(rec: dict):
    with _lock:
        try:
            lines = STATS_FILE.read_text().splitlines() if STATS_FILE.exists() else []
            lines.append(json.dumps(rec, ensure_ascii=False))
            if len(lines) > MAX_LINES:
                lines = lines[-MAX_LINES:]
            STATS_FILE.write_text("\n".join(lines) + "\n")
        except OSError:
            pass


def _snapshot():
    ps = ollama_api("/api/ps") or {}
    models = [{"name": m.get("name", ""), "size_vram": m.get("size_vram", 0),
               "expires_at": m.get("expires_at", "")} for m in ps.get("models", [])]
    u, mu, _mt = gpu_info()
    _append({"t": int(time.time()), "models": models, "gpu_util": u, "gpu_mem": mu})


def _loop():
    while True:
        try:
            _snapshot()
        except Exception:
            pass
        time.sleep(INTERVAL_S)


def _start_thread():
    if _started[0]:
        return
    _started[0] = True
    threading.Thread(target=_loop, daemon=True, name="lh-stats").start()


_start_thread()


def _read_history():
    try:
        out = []
        for line in STATS_FILE.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except (ValueError, TypeError):
                continue
        return out
    except OSError:
        return []


# ---------- спарклайн ----------
def _sparkline(recs) -> str:
    pts = [(r["t"], r["gpu_util"]) for r in recs
           if isinstance(r.get("gpu_util"), int)]
    if len(pts) < 2:
        return ("<p class='mut'>Поки недостатньо даних — снапшот робиться кожні 5 хв "
                "(24 год ≈ 288 точок).</p>")
    W, H, PAD = 720, 150, 10
    t0, t1 = pts[0][0], pts[-1][0]
    span = max(t1 - t0, 1)

    def xy(t, v):
        x = PAD + (t - t0) / span * (W - 2 * PAD)
        y = H - PAD - max(0, min(100, v)) / 100 * (H - 2 * PAD)
        return x, y

    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(t, v) for t, v in pts))
    last_x, last_y = xy(*pts[-1])
    t0_hm = datetime.fromtimestamp(t0).strftime("%H:%M")
    t1_hm = datetime.fromtimestamp(t1).strftime("%d.%m %H:%M")
    avg = round(sum(v for _, v in pts) / len(pts))
    mx = max(v for _, v in pts)
    return f"""
<svg viewBox='0 0 {W} {H}' style='width:100%;max-width:{W}px;height:auto;display:block' role='img'
     aria-label='GPU за 24 години'>
  <rect x='0' y='0' width='{W}' height='{H}' rx='10' fill='#12151c'/>
  <line x1='{PAD}' y1='{H - PAD}' x2='{W - PAD}' y2='{H - PAD}' stroke='#262c38'/>
  <line x1='{PAD}' y1='{PAD}' x2='{PAD}' y2='{H - PAD}' stroke='#262c38'/>
  <line x1='{PAD}' y1='{PAD}' x2='{W - PAD}' y2='{PAD}' stroke='#1c222d' stroke-dasharray='4 4'/>
  <polyline points='{poly}' fill='none' stroke='#5b8cff' stroke-width='2'
            stroke-linejoin='round' stroke-linecap='round'/>
  <circle cx='{last_x}' cy='{last_y}' r='3.5' fill='#5b8cff'/>
  <text x='{PAD + 4}' y='{PAD + 12}' fill='#8b94a6' font-size='11'>100%</text>
  <text x='{PAD + 4}' y='{H - PAD - 4}' fill='#8b94a6' font-size='11'>0%</text>
  <text x='{PAD + 4}' y='{H - 2}' fill='#8b94a6' font-size='11'>{t0_hm}</text>
  <text x='{W - PAD - 90}' y='{H - 2}' fill='#8b94a6' font-size='11'>{t1_hm}</text>
  <text x='{W - PAD}' y='{PAD + 12}' fill='#8b94a6' font-size='11' text-anchor='end'>сер {avg}% · макс {mx}%</text>
</svg>"""


# ---------- сторінка ----------
@router.get("/stats", response_class=HTMLResponse)
def stats_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    q = req.url.query
    note = "<div class='top-note ok'>Історію скинуто.</div>" if "ok=1" in q else ""
    now = time.time()
    hist = [r for r in _read_history() if isinstance(r, dict)
            and isinstance(r.get("t"), (int, float))
            and r["t"] > now - WINDOW_S]

    # поточні завантажені моделі
    ps = ollama_api("/api/ps")
    if ps is None:
        cur = "<p class='mut'>Ollama недоступний.</p>"
        cur_n = 0
    else:
        cur_n = len(ps.get("models", []))
        if not cur_n:
            cur = "<p class='mut'>Немає завантажених моделей.</p>"
        else:
            rows = ""
            for m in ps.get("models", []):
                if not isinstance(m, dict): continue
                exp = ""
                raw_exp = m.get("expires_at") or ""
                try:
                    exp = datetime.fromisoformat(str(raw_exp).replace("Z", "+00:00")) \
                        .strftime("%H:%M") if raw_exp else ""
                except Exception:
                    exp = str(raw_exp)
                try:
                    size_vram = float(m.get("size_vram") or 0)
                except (TypeError, ValueError):
                    size_vram = 0
                rows += (f"<tr><td><b>{e(m.get('name', ''))}</b></td>"
                         f"<td>{fmt_size(size_vram)}</td>"
                         f"<td class='mut'>{e(exp)} UTC</td></tr>")
            cur = (f"<div class='card'><table><tr><th>Модель</th><th>VRAM</th>"
                   f"<th>Вивантаження</th></tr>{rows}</table></div>")

    # агрегати за 24 год: скільки снапшотів модель була в пам'яті, середній %GPU
    agg = {}
    for r in hist:
        u = r.get("gpu_util")
        models = r.get("models")
        if not isinstance(models, list): models = []
        for m in models:
            if not isinstance(m, dict): continue
            a = agg.setdefault(m.get("name", "?") or "?", {"n": 0, "gpu": []})
            a["n"] += 1
            if isinstance(u, int):
                a["gpu"].append(u)
    arows = ""
    for name, a in sorted(agg.items(), key=lambda kv: -kv[1]["n"]):
        minutes = a["n"] * INTERVAL_S // 60
        avg_gpu = f"{round(sum(a['gpu']) / len(a['gpu']))}%" if a["gpu"] else "—"
        arows += (f"<tr><td><b>{e(name)}</b></td><td>~{minutes} хв</td>"
                  f"<td>{avg_gpu}</td>"
                  f"<td class='mut'>{a['n']} із {len(hist)} снапшотів</td></tr>")
    if not arows:
        arows = "<tr><td colspan='4' class='mut'>За останні 24 год даних ще немає</td></tr>"

    n_snap = len(hist)
    gu_now, gmu_now, gmt_now = gpu_info()
    cards = f"""
<div class='row'>
<div class='card stat'><div class='v'>{cur_n}</div><div class='l'>Моделей у пам'яті зараз</div></div>
<div class='card stat'><div class='v'>{'—' if gu_now is None else str(gu_now) + '%'}</div>
<div class='l'>GPU зараз{' ' + str(gmu_now) + '/' + str(gmt_now) + ' МБ' if gu_now is not None else ''}</div></div>
<div class='card stat'><div class='v'>{n_snap}</div><div class='l'>Снапшотів за 24 год</div></div>
</div>"""

    body = (head("Статистика використання", "Завантажені моделі Ollama, GPU-навантаження за 24 години (снапшот кожні 5 хв)")
            + note + cards
            + f"<h2>GPU за останні 24 години</h2><div class='card'>{_sparkline(hist)}</div>"
            + "<h2>Моделі за 24 години</h2>"
              f"<div class='card'><table><tr><th>Модель</th><th>Час у пам'яті</th>"
              f"<th>Середній GPU</th><th>Присутність</th></tr>{arows}</table></div>"
            + "<h2>Журнал генерацій</h2><div class='card'>"
              "<p class='mut'>Ollama не веде історію запитів, тому точну статистику генерацій "
              "(хто, коли, якою моделлю) тут показати неможливо. Її можна переглянути в журналі сервісу:</p>"
              "<pre>journalctl -u ollama --since -24 hours</pre></div>"
            + "<h2>Історія</h2><div class='card'>"
              "<form method='post' action='/stats/reset'>"
              "<button class='danger'>Скинути історію</button> "
              "<span class='mut'>очистити stats_history.jsonl (усі снапшоти)</span></form></div>")
    return page("Статистика", body, "/stats")


@router.post("/stats/reset")
def stats_reset(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    try:
        STATS_FILE.unlink(missing_ok=True)
        audit("stats_reset")
    except OSError as ex:
        audit("stats_reset_fail", str(ex)[:100])
    return RedirectResponse("/stats?ok=1", 303)
