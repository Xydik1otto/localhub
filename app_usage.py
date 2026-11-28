#!/usr/bin/env python3
"""LocalHub v2 — трекінг використання: запити, токени, енергія GPU.

Снапшоти (daemon-thread кожні 15 хв + при відкритті сторінки з дедупом 5 хв)
пишуться в DATA/usage_history.jsonl: {t, gpu_power_w, gpu_util, models_loaded}.
Енергія — інтеграція power.draw по часу (трапеція) -> кВт·год за 24 год / 7 днів.
Запити — з apigw_log.jsonl, swap-події — з swap_log.jsonl.
Токени — через record_usage(model, pt, et) з інших модулів (usage_tokens.jsonl).
"""
import json, threading, time
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DATA, audit, e, gpu_info, head, ollama_api, page, run_cmd, session_ok, set_ip

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

HIST_FILE = DATA / "usage_history.jsonl"
TOKENS_FILE = DATA / "usage_tokens.jsonl"
SETTINGS_FILE = DATA / "usage_settings.json"
APIGW_LOG = DATA / "apigw_log.jsonl"
SWAP_LOG = DATA / "swap_log.jsonl"

MAX_LINES = 10000
SNAP_INTERVAL = 15 * 60      # фоновий цикл: 15 хв
SNAP_MIN_GAP = 5 * 60        # дедуп снапшота при відкритті сторінки: 5 хв
MAX_GAP = SNAP_INTERVAL * 2.5   # сегменти історії з більшим проміжком не інтегруємо
H24 = 24 * 3600
H7 = 7 * 24 * 3600

_lock = threading.Lock()        # файл usage_history
_tok_lock = threading.Lock()    # файл usage_tokens
_snap_lock = threading.Lock()
_snap_running = [False]
_last_t = [0.0]


# ---------- файловий каркас ----------
def _append(rec: dict):
    with _lock:
        try:
            lines = HIST_FILE.read_text().splitlines() if HIST_FILE.exists() else []
            lines.append(json.dumps(rec, ensure_ascii=False))
            if len(lines) > MAX_LINES:
                lines = lines[-MAX_LINES:]
            HIST_FILE.write_text("\n".join(lines) + "\n")
        except OSError:
            pass


def _read_jsonl(path):
    try:
        out = []
        for line in path.read_text().splitlines():
            try:
                d = json.loads(line)
                if isinstance(d, dict):
                    out.append(d)
            except (ValueError, TypeError):
                continue
        return out
    except OSError:
        return []


def _parse_ts(v):
    """ISO-рядок або число -> epoch секунд; інакше None."""
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


# ---------- збір снапшотів ----------
def _measure_power():
    """Середній power.draw (Вт) з 3 замірів через 2 с; None якщо nvidia-smi недоступний."""
    vals = []
    for i in range(3):
        if i:
            time.sleep(2)
        out = run_cmd(["nvidia-smi", "--query-gpu=power.draw",
                       "--format=csv,noheader,nounits"], timeout=10)
        for line in (out or "").splitlines():
            s = line.strip().split(",")[0].replace(",", ".").replace("[", " ").strip()
            try:
                vals.append(float(s))
            except ValueError:
                continue
    return sum(vals) / len(vals) if vals else None


def _snapshot():
    pw = _measure_power()
    u, _mu, _mt = gpu_info()
    ps = ollama_api("/api/ps") or {}
    models = [{"model": m.get("name", ""), "size_vram": m.get("size_vram", 0)}
              for m in ps.get("models", []) if isinstance(m, dict)]
    rec = {"t": int(time.time()),
           "gpu_power_w": round(pw, 1) if pw is not None else None,
           "gpu_util": u, "models_loaded": models}
    _append(rec)
    _last_t[0] = rec["t"]


def _loop():
    while True:
        try:
            _snapshot()
        except Exception:
            pass
        time.sleep(SNAP_INTERVAL)


def _start_thread():
    threading.Thread(target=_loop, daemon=True, name="lh-usage").start()


def _maybe_snapshot():
    """Снапшот при відкритті сторінки, не частіше ніж раз на 5 хв; не блокує запит."""
    with _snap_lock:
        if _snap_running[0] or time.time() - _last_t[0] < SNAP_MIN_GAP:
            return
        _snap_running[0] = True

    def _run():
        try:
            _snapshot()
        except Exception:
            pass
        finally:
            _snap_running[0] = False

    threading.Thread(target=_run, daemon=True, name="lh-usage-once").start()


_start_thread()


# ---------- токени (викликається з інших модулів) ----------
def record_usage(model, prompt_t, eval_t):
    """Запис використання токенів: DATA/usage_tokens.jsonl {t, model, pt, et}.

    t — UTC ISO. Безпечна для виклику з будь-якого місця (напр. app_apigw, app_swap).
    """
    try:
        rec = {"t": datetime.utcnow().isoformat(timespec="seconds") + "Z",
               "model": model or "-", "pt": int(prompt_t or 0), "et": int(eval_t or 0)}
        with _tok_lock:
            lines = TOKENS_FILE.read_text().splitlines() if TOKENS_FILE.exists() else []
            lines.append(json.dumps(rec, ensure_ascii=False))
            if len(lines) > MAX_LINES:
                lines = lines[-MAX_LINES:]
            TOKENS_FILE.write_text("\n".join(lines) + "\n")
    except (OSError, TypeError, ValueError):
        pass


def _token_stats(now):
    """Токени за 24 год/7 днів: total, per-model; None якщо даних ще немає."""
    recs = _read_jsonl(TOKENS_FILE)
    if not recs:
        return None
    tot = {"pt": 0, "et": 0, "n": 0}
    per = {}
    for r in recs:
        t = _parse_ts(r.get("t"))
        if t is None or now - t > H7:
            continue
        age24 = now - t <= H24
        pt = r.get("pt") if isinstance(r.get("pt"), (int, float)) else 0
        et = r.get("et") if isinstance(r.get("et"), (int, float)) else 0
        m = str(r.get("model") or "-")
        a = per.setdefault(m, {"pt": 0, "et": 0, "n": 0, "pt24": 0, "et24": 0})
        if age24:
            tot["pt"] += int(pt); tot["et"] += int(et); tot["n"] += 1
            a["pt24"] += int(pt); a["et24"] += int(et)
        a["pt"] += int(pt); a["et"] += int(et); a["n"] += 1
    return {"total": tot, "per": per, "any": any(a["n"] for a in per.values())}


# ---------- агрегація логів ----------
def _apigw_stats(now):
    tot24 = ok24 = ok7 = 0
    per_model_7 = {}
    keys_24 = {}
    for r in _read_jsonl(APIGW_LOG):
        t = _parse_ts(r.get("t"))
        if t is None:
            continue
        age = now - t
        if age > H7:
            continue
        ok = bool(r.get("ok"))
        model = str(r.get("model") or "-")
        if ok:
            ok7 += 1
            per_model_7[model] = per_model_7.get(model, 0) + 1
        if age <= H24:
            tot24 += 1
            if ok:
                ok24 += 1
            k = str(r.get("key_prefix") or "-")
            a = keys_24.setdefault(k, {"n": 0, "err": 0})
            a["n"] += 1
            if not ok:
                a["err"] += 1
    return {"tot24": tot24, "ok24": ok24, "ok7": ok7, "per_model_7": per_model_7,
            "keys_24": keys_24}


def _swap_stats(now):
    loads = unloads = 0
    per = {}
    for r in _read_jsonl(SWAP_LOG):
        t = _parse_ts(r.get("t"))
        if t is None or now - t > H7:
            continue
        act = str(r.get("action") or "")
        if act not in ("load", "unload"):
            continue
        if act == "load":
            loads += 1
        else:
            unloads += 1
        a = per.setdefault(str(r.get("model") or "-"), {"load": 0, "unload": 0})
        a[act] += 1
    return {"load": loads, "unload": unloads, "per": per}


# ---------- енергія ----------
def _energy(hist, now, window):
    """Трапецієвидна інтеграція power.draw -> (kwh, avg_w, n_pts).

    Проміжки між точками більші за MAX_GAP не враховуються (сервер/збір міг бути офлайн).
    """
    pts = sorted((r["t"], float(r["gpu_power_w"])) for r in hist
                 if isinstance(r.get("t"), (int, float)) and now - r["t"] <= window
                 and isinstance(r.get("gpu_power_w"), (int, float))
                 and 0 <= r["gpu_power_w"] < 100000)
    kwh = 0.0
    for (t0, p0), (t1, p1) in zip(pts, pts[1:]):
        dt = t1 - t0
        if dt <= 0 or dt > MAX_GAP:
            continue
        kwh += (p0 + p1) / 2 * dt / 3.6e6  # Вт·с -> кВт·год
    avg_w = sum(p for _, p in pts) / len(pts) if pts else None
    return kwh, avg_w, len(pts)


def _load_price():
    try:
        s = json.loads(SETTINGS_FILE.read_text())
        return float(s.get("price_uah") or 0)
    except Exception:
        return 0.0


def _save_price(price: float):
    try:
        SETTINGS_FILE.write_text(json.dumps({"price_uah": price}))
        return True
    except OSError:
        return False


# ---------- спарклайн потужності ----------
def _power_sparkline(recs) -> str:
    pts = [(r["t"], r["gpu_power_w"]) for r in recs
           if isinstance(r.get("t"), (int, float))
           and isinstance(r.get("gpu_power_w"), (int, float))
           and 0 <= r["gpu_power_w"] < 100000]
    if len(pts) < 2:
        return ("<p class='mut'>Поки недостатньо даних — снапшот робиться кожні 15 хв "
                "(і при відкритті цієї сторінки, максимум раз на 5 хв).</p>")
    W, H, PAD = 720, 150, 10
    t0, t1 = pts[0][0], pts[-1][0]
    span = max(t1 - t0, 1)
    vmax = max(50, max(p for _, p in pts) * 1.1)

    def xy(t, v):
        x = PAD + (t - t0) / span * (W - 2 * PAD)
        y = H - PAD - min(1.0, v / vmax) * (H - 2 * PAD)
        return x, y

    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(t, v) for t, v in pts))
    last_x, last_y = xy(*pts[-1])
    t0_hm = datetime.fromtimestamp(t0).strftime("%H:%M")
    t1_hm = datetime.fromtimestamp(t1).strftime("%d.%m %H:%M")
    avg = sum(p for _, p in pts) / len(pts)
    mx = max(p for _, p in pts)
    ylab = f"{vmax:.0f} Вт"
    return f"""
<svg viewBox='0 0 {W} {H}' style='width:100%;max-width:{W}px;height:auto;display:block' role='img'
     aria-label='Потужність GPU за 24 години'>
  <rect x='0' y='0' width='{W}' height='{H}' rx='10' fill='#12151c'/>
  <line x1='{PAD}' y1='{H - PAD}' x2='{W - PAD}' y2='{H - PAD}' stroke='#262c38'/>
  <line x1='{PAD}' y1='{PAD}' x2='{PAD}' y2='{H - PAD}' stroke='#262c38'/>
  <line x1='{PAD}' y1='{PAD}' x2='{W - PAD}' y2='{PAD}' stroke='#1c222d' stroke-dasharray='4 4'/>
  <polyline points='{poly}' fill='none' stroke='#e3b341' stroke-width='2'
            stroke-linejoin='round' stroke-linecap='round'/>
  <circle cx='{last_x:.1f}' cy='{last_y:.1f}' r='3.5' fill='#e3b341'/>
  <text x='{PAD + 4}' y='{PAD + 12}' fill='#8b94a6' font-size='11'>{e(ylab)}</text>
  <text x='{PAD + 4}' y='{H - PAD - 4}' fill='#8b94a6' font-size='11'>0 Вт</text>
  <text x='{PAD + 4}' y='{H - 2}' fill='#8b94a6' font-size='11'>{t0_hm}</text>
  <text x='{W - PAD - 110}' y='{H - 2}' fill='#8b94a6' font-size='11'>{t1_hm}</text>
  <text x='{W - PAD}' y='{PAD + 12}' fill='#8b94a6' font-size='11' text-anchor='end'>сер {avg:.0f} Вт · макс {mx:.0f} Вт</text>
</svg>"""


def _bar_rows(counts: dict, fmt_val=str):
    """Рядки .bar для топ-моделей та інших лічильників."""
    if not counts:
        return "<p class='mut'>Даних ще немає.</p>"
    mx = max(counts.values()) or 1
    rows = ""
    for name, v in sorted(counts.items(), key=lambda kv: -kv[1]):
        pct = round(v / mx * 100)
        rows += (f"<div class='kv'><span><b>{e(name)}</b> <span class='mut'>({fmt_val(v)})</span></span>"
                 f"<div class='bar' style='flex:1;max-width:340px;margin:8px 0 0'><i style='width:{pct}%'></i></div></div>")
    return f"<div class='card'>{rows}</div>"


# ---------- сторінка ----------
@router.get("/usage", response_class=HTMLResponse)
def usage_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    _maybe_snapshot()

    now = time.time()
    hist = [r for r in _read_jsonl(HIST_FILE)
            if isinstance(r.get("t"), (int, float)) and now - r["t"] <= H7]
    hist24 = [r for r in hist if now - r["t"] <= H24]

    gw = _apigw_stats(now)
    sw = _swap_stats(now)
    tok = _token_stats(now)
    kwh24, avg_w, n_pts24 = _energy(hist24, now, H24)
    kwh7, _avg7, _n7 = _energy(hist, now, H7)
    price = _load_price()

    q = req.url.query
    if "ok=1" in q:
        note = "<div class='top-note ok'>Ціну електроенергії збережено.</div>"
    elif "err=1" in q:
        note = "<div class='top-note err'>Некоректне значення ціни — введіть число.</div>"
    else:
        note = ""

    # .stat картки
    tok_card = ""
    if tok and tok["any"]:
        tok_n = f"{tok['total']['pt'] + tok['total']['et']:,}".replace(",", "\u2009")
        tok_card = (f"<div class='card stat'><div class='v'>{tok_n}</div>"
                    "<div class='l'>Токенів за 24 год (prompt+eval)</div></div>")
    avg_w_txt = "—" if avg_w is None else f"{avg_w:.0f} Вт"
    cards = f"""
<div class='row'>
<div class='card stat'><div class='v'>{gw['tot24']}</div>
<div class='l'>Запитів за 24 год (успішних {gw['ok24']})</div></div>
{tok_card}
<div class='card stat'><div class='v'>{kwh24:.2f}</div><div class='l'>кВт·год GPU за 24 год</div></div>
<div class='card stat'><div class='v'>{avg_w_txt}</div>
<div class='l'>Середня потужність GPU за 24 год</div></div>
</div>"""

    # енергія + вартість
    cost24 = kwh24 * price if price > 0 else None
    cost7 = kwh7 * price if price > 0 else None
    e_rows = (f"<div class='kv'><span>кВт·год за 24 год</span><b>{kwh24:.2f}</b></div>"
              f"<div class='kv'><span>кВт·год за 7 днів</span><b>{kwh7:.2f}</b></div>")
    if cost24 is not None:
        e_rows += (f"<div class='kv'><span>≈ вартість за 24 год</span><b>{cost24:.2f} ₴</b></div>"
                   f"<div class='kv'><span>≈ вартість за 7 днів</span><b>{cost7:.2f} ₴</b></div>")
    else:
        e_rows += ("<div class='kv'><span class='mut'>Вартість</span>"
                   "<span class='mut'>вкажіть ціну кВт·год у формі нижче</span></div>")
    if n_pts24 < 2:
        e_rows += ("<div class='kv'><span class='mut'>Точність</span>"
                   "<span class='mut'>поки замало точок — оцінка приблизна</span></div>")

    # топ моделей за 7 днів (успішні запити)
    top7 = _bar_rows(dict(sorted(gw["per_model_7"].items(), key=lambda kv: -kv[1])[:10]),
                     lambda v: f"{v} запитів")

    # активність ключів за 24 год
    krows = ""
    for k in sorted(gw["keys_24"], key=lambda x: -gw["keys_24"][x]["n"]):
        a = gw["keys_24"][k]
        err_cell = f"<span class='err'>{a['err']}</span>" if a["err"] else ""
        ok_pct = 100 - round(a["err"] / a["n"] * 100) if a["n"] else 0
        krows += (f"<tr><td><b>{e(k)}</b></td><td>{a['n']}</td>"
                  f"<td>{err_cell}</td>"
                  f"<td class='mut'>{ok_pct}% ок</td></tr>")
    if not krows:
        krows = "<tr><td colspan='4' class='mut'>За 24 год запитів через API-шлюз не було</td></tr>"

    # swap-події за 7 днів
    srows = ""
    for m, a in sorted(sw["per"].items(), key=lambda kv: -(kv[1]["load"] + kv[1]["unload"])):
        srows += (f"<tr><td><b>{e(m)}</b></td><td>{a['load']}</td><td>{a['unload']}</td>"
                  f"<td>{a['load'] + a['unload']}</td></tr>")
    if not srows:
        srows = "<tr><td colspan='4' class='mut'>За 7 днів swap-подій не було</td></tr>"

    # токени по моделях
    if tok and tok["any"]:
        trows = ""
        for m, a in sorted(tok["per"].items(), key=lambda kv: -(kv[1]["pt"] + kv[1]["et"])):
            trows += (f"<tr><td><b>{e(m)}</b></td>"
                      f"<td>{a['pt24']:,}</td><td>{a['et24']:,}</td>"
                      f"<td class='mut'>{a['pt'] + a['et']:,}</td></tr>".replace(",", "\u2009"))
        tsec = (f"<h2>Токени</h2><div class='card'><table><tr><th>Модель</th>"
                f"<th>prompt за 24 год</th><th>eval за 24 год</th><th>Всього за 7 днів</th>"
                f"</tr>{trows}</table></div>")
    else:
        tsec = ("<h2>Токени</h2><div class='card'><p class='mut'>Облік токенів поки неактивний — "
                "полів токенів у apigw_log немає. Після підключення record_usage(model, prompt_t, eval_t) "
                "в app_apigw / app_swap сюди з'явиться статистика (prompt/eval токени по моделях).</p></div>")

    body = (head("Використання", "Запити API-шлюзу, токени, енергія GPU — снапшот кожні 15 хв та при відкритті сторінки (раз на 5 хв)")
            + note + cards
            + f"<h2>Потужність GPU за 24 години</h2><div class='card'>{_power_sparkline(hist24)}</div>"
            + f"<h2>Енергія та вартість</h2><div class='card'>{e_rows}</div>"
            + "<h2>Топ моделей за 7 днів (успішні запити)</h2>" + top7
            + f"<h2>Активність ключів API-шлюзу за 24 години</h2><div class='card'><table>"
              f"<tr><th>Префікс ключа</th><th>Запитів</th><th>Помилок</th><th>Успішність</th></tr>{krows}</table></div>"
            + f"<h2>Swap-події за 7 днів</h2><div class='card'><table>"
              f"<tr><th>Модель</th><th>Завантажень (load)</th><th>Вивантажень (unload)</th><th>Всього</th></tr>{srows}</table></div>"
            + tsec
            + "<h2>Ціна електроенергії</h2><div class='card'>"
              "<form method='post' action='/usage/price' style='display:flex;gap:8px;align-items:center;flex-wrap:wrap'>"
              f"<input name='price' style='width:130px' value='{price if price > 0 else ''}' placeholder='{e('напр. 6.50')}'>"
              "<span class='mut'>грн за кВт·год</span>"
              "<button>Зберегти</button></form>"
              "<p class='mut' style='margin-bottom:0'>Використовується для приблизного перерахунку кВт·год у гривні.</p></div>")
    return page("Використання", body, "/usage")


@router.post("/usage/price")
async def usage_price(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    try:
        form = await req.form()
        price = float(str(form.get("price", "")).replace(",", ".").strip())
        if not (0 <= price < 1000):
            raise ValueError
    except (ValueError, TypeError):
        audit("usage_price", "некоректне значення")
        return RedirectResponse("/usage?err=1", 303)
    _save_price(round(price, 2))
    audit("usage_price", f"price={price:.2f}")
    return RedirectResponse("/usage?ok=1", 303)
