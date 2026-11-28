#!/usr/bin/env python3
"""LocalHub v2 — здоров'я дисків (Scrutiny-style) без root: sysfs + best-effort smartctl."""
import json, os, re, subprocess, threading, time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import common                       # IS_LINUX/_psutil/PLATFORM_NAME — крос-платформені прапори
from common import DATA, audit, e, head, page, run_cmd, session_ok, set_ip

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

HIST_FILE = DATA / "smart_history.jsonl"
MAX_LINES = 3000
INTERVAL_S = 900          # фон: раз на 15 хв
WINDOW_S = 24 * 3600

_lock = threading.Lock()
_started = [False]
_last_audit = [0.0]


# ---------- збір даних ----------
def _read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def _glob(pattern):
    """Глоб під /sys: 'class/block/*' тощо (відносно /sys)."""
    return sorted(str(p) for p in Path("/sys").glob(pattern))


def _hwmon_for(dev_real: str):
    """hwmon-каталог, прив'язаний до диска (drivetemp для sdX, nvme-ctl для nvmeXnY)."""
    for h in _glob("class/hwmon/hwmon*"):
        link = h + "/device"
        hreal = os.path.realpath(link) if os.path.exists(link) else ""
        if hreal and (hreal in dev_real or dev_real in hreal):
            t1 = _read(f"{h}/temp1_input")
            if t1:
                try:
                    return int(t1) / 1000.0
                except ValueError:
                    pass
    return None


def _smartctl(args):
    """run_cmd-подібно, але tolerant до кодів виходу smartctl (2 = permission denied)."""
    try:
        r = subprocess.run(["smartctl"] + args, capture_output=True, text=True,
                           timeout=15, stderr=subprocess.DEVNULL)
        return r.stdout or ""
    except Exception:
        return ""


_REALLOC_RE = re.compile(r"^\s*5\s+Reallocated_Sector_Ct\s+\S+\s+(\d+)", re.M)
_PENDING_RE = re.compile(r"^\s*197\s+Current_Pending_Sector\s+\S+\s+(\d+)", re.M)
_TEMP_RE = re.compile(r"Temperature[^\d\n]*(\d+)", re.I)
_PCT_RE = re.compile(r"Percentage Used:\s*(\d+)", re.I)
_POH_RE = re.compile(r"Power On Hours[^\d\n]*([\d,.\s]+?)\s*$", re.M)
_HEALTH_RE = re.compile(r"overall-health self-assessment test result:\s*(\S+)")


def _parse_smart(out: str):
    d = {}
    m = _HEALTH_RE.search(out)
    if m:
        d["health"] = "PASSED" if "PASSED" in m.group(1).upper() else (
            "FAILED" if "FAIL" in m.group(1).upper() else m.group(1))
    m = _REALLOC_RE.search(out)
    if m: d["reallocated"] = int(m.group(1))
    m = _PENDING_RE.search(out)
    if m: d["pending"] = int(m.group(1))
    m = _PCT_RE.search(out)
    if m: d["wear"] = int(m.group(1))
    m = _POH_RE.search(out)
    if m:
        try: d["poh"] = int(m.group(1).replace(",", "").replace(".", "").replace(" ", ""))
        except ValueError: pass
    m = _TEMP_RE.search(out)
    if m: d["temp"] = int(m.group(1))
    m = re.search(r"Critical Warning:\s*0x([0-9a-fA-F]+)", out)
    if m and int(m.group(1), 16): d["critical"] = int(m.group(1), 16)
    return d


def _scan_psutil():
    """Універсальний шлях (не Linux): psutil.disk_partitions + disk_usage — розділи та заповненість."""
    disks = []
    for p in common._psutil.disk_partitions(all=False):
        try:
            u = common._psutil.disk_usage(p.mountpoint)
        except Exception:
            continue                 # недоступний розділ (порожній CD-ROM тощо) — пропускаємо
        disks.append({
            "dev": (p.device or p.mountpoint).rstrip("\\/") or p.mountpoint,
            "model": "",
            "serial": "",
            "size": u.total,
            "rota": None,            # тип носія (HDD/SSD) через psutil невідомий
            "temp": None,
            "smart": {},
            "smart_raw": "",
            "mount": p.mountpoint,
            "fstype": p.fstype or "",
            "used": u.used,
        })
    return disks


def scan_disks():
    """Список дисків: Linux — sysfs + smartctl (як зараз); інші платформи — psutil (якщо є)."""
    if not common.IS_LINUX:
        # Не Linux: sysfs/smartctl недоступні — універсальний шлях через psutil.
        # Linux-гілка нижче лишається без змін (на сервері працює як працювало).
        if common._psutil is None:
            return []
        try:
            return _scan_psutil()
        except Exception:
            return []
    disks = []
    for b in _glob("class/block/*"):
        dev = os.path.basename(b)
        if not re.match(r"^(sd[a-z]+|nvme\d+n\d+|mmcblk\d+)$", dev):
            continue
        dev_real = os.path.realpath(b)
        d = {
            "dev": dev,
            "model": _read(f"{dev_real}/device/model").strip() or _read(f"{dev_real}/model").strip(),
            "serial": _read(f"{dev_real}/device/serial").strip() or _read(f"{dev_real}/serial").strip(),
            "size": int(_read(f"{dev_real}/size") or 0) * 512,
            "rota": _read(f"{dev_real}/queue/rotational") == "1",
            "temp": _hwmon_for(dev_real),
        }
        out = _smartctl(["-a", "/dev/" + dev])
        if out and "Permission denied" not in out:
            d["smart"] = _parse_smart(out)
            d["smart_raw"] = out
            if d.get("temp") is None and d["smart"].get("temp") is not None:
                d["temp"] = d["smart"]["temp"]
        else:
            d["smart"], d["smart_raw"] = {}, ""
        disks.append(d)
    return disks


# ---------- історія ----------
def _append(rec):
    with _lock:
        try:
            lines = HIST_FILE.read_text().splitlines() if HIST_FILE.exists() else []
            lines.append(json.dumps(rec, ensure_ascii=False))
            if len(lines) > MAX_LINES:
                lines = lines[-MAX_LINES:]
            HIST_FILE.write_text("\n".join(lines) + "\n")
        except OSError:
            pass


def snapshot():
    rec = {"t": int(time.time()), "disks": {}}
    try:
        for d in scan_disks():
            if d.get("temp") is not None:
                rec["disks"][d["dev"]] = round(d["temp"], 1)
    except Exception:
        pass
    _append(rec)
    return rec


def _loop():
    while True:
        try:
            snapshot()
        except Exception:
            pass
        time.sleep(INTERVAL_S)


def _start_thread():
    if _started[0]:
        return
    _started[0] = True
    threading.Thread(target=_loop, daemon=True, name="lh-smart").start()


_start_thread()


def _read_history():
    try:
        out = []
        for line in HIST_FILE.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except (ValueError, TypeError):
                continue
        return out
    except OSError:
        return []


# ---------- спарклайн (компактна копія зі app_stats, шкала температур) ----------
def _spark(points, unit="°C"):
    """points = [(t, v)]; SVG за останні 24 год з лініями 45/55 °C."""
    now = time.time()
    pts = [(t, v) for t, v in points if isinstance(v, (int, float)) and t > now - WINDOW_S]
    if len(pts) < 2:
        return ("<p class='mut'>Поки недостатньо даних — снапшот робиться при відкритті сторінки "
                "та кожні 15 хв (24 год ≈ 96 точок).</p>")
    W, H, PAD = 720, 140, 10
    t0, t1 = pts[0][0], pts[-1][0]
    span = max(t1 - t0, 1)
    vals = [v for _, v in pts]
    lo, hi = min(vals), max(vals)
    if hi - lo < 5:
        mid = (hi + lo) / 2
        lo, hi = mid - 5, mid + 5
    lo, hi = min(lo, 44), max(hi, 56)  # щоб пороги 45/55 завжди вміщались

    def xy(t, v):
        x = PAD + (t - t0) / span * (W - 2 * PAD)
        y = H - PAD - (max(lo, min(hi, v)) - lo) / (hi - lo) * (H - 2 * PAD)
        return x, y

    def gy(v):
        return H - PAD - (v - lo) / (hi - lo) * (H - 2 * PAD)

    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(t, v) for t, v in pts))
    last_x, last_y = xy(*pts[-1])
    t0_hm = datetime.fromtimestamp(t0).strftime("%H:%M")
    t1_hm = datetime.fromtimestamp(t1).strftime("%d.%m %H:%M")
    avg = round(sum(vals) / len(vals), 1)
    mx = max(vals)
    guides = "".join(
        f"<line x1='{PAD}' y1='{gy(v):.1f}' x2='{W - PAD}' y2='{gy(v):.1f}' "
        f"stroke='{'#f85149' if v == 55 else '#e3b341'}' stroke-dasharray='3 5' stroke-width='1' opacity='.55'/>"
        f"<text x='{W - PAD - 2}' y='{gy(v) - 3:.1f}' fill='{'#f37' if v == 55 else '#e3b341'}' "
        f"font-size='10' text-anchor='end'>{v}°C</text>"
        for v in (45, 55) if lo <= v <= hi)
    return f"""
<svg viewBox='0 0 {W} {H}' style='width:100%;max-width:{W}px;height:auto;display:block' role='img'
     aria-label='температура за 24 години'>
  <rect x='0' y='0' width='{W}' height='{H}' rx='10' fill='#12151c'/>
  <line x1='{PAD}' y1='{H - PAD}' x2='{W - PAD}' y2='{H - PAD}' stroke='#262c38'/>
  <line x1='{PAD}' y1='{PAD}' x2='{PAD}' y2='{H - PAD}' stroke='#262c38'/>
  {guides}
  <polyline points='{poly}' fill='none' stroke='#5b8cff' stroke-width='2'
            stroke-linejoin='round' stroke-linecap='round'/>
  <circle cx='{last_x:.1f}' cy='{last_y:.1f}' r='3.5' fill='#5b8cff'/>
  <text x='{PAD + 4}' y='{PAD + 12}' fill='#8b94a6' font-size='11'>{hi:.0f}{unit}</text>
  <text x='{PAD + 4}' y='{H - PAD - 4}' fill='#8b94a6' font-size='11'>{lo:.0f}{unit}</text>
  <text x='{PAD + 4}' y='{H - 2}' fill='#8b94a6' font-size='11'>{t0_hm}</text>
  <text x='{W - PAD - 90}' y='{H - 2}' fill='#8b94a6' font-size='11'>{t1_hm}</text>
  <text x='{W - PAD}' y='{PAD + 12}' fill='#8b94a6' font-size='11' text-anchor='end'>сер {avg}{unit} · макс {mx:g}{unit}</text>
</svg>"""


# ---------- форматування ----------
def _fmt_size(b):
    if b >= 2**40:
        return f"{b / 2**40:.2f} ТБ"
    return f"{b / 2**30:.1f} ГБ"


def _badge(temp):
    if temp is None:
        return "<span class='mut'>—</span>"
    cls = "ok" if temp <= 45 else ("warn" if temp <= 55 else "bad")
    return f"<span class='badge {cls}'>{temp:.1f} °C</span>"


def _cnt_badge(label, n):
    if n is None:
        return f"<div class='kv'><span>{label}</span><span class='mut'>невідомо</span></div>"
    cls = "ok" if n == 0 else ("warn" if n <= 100 else "bad")
    return f"<div class='kv'><span>{label}</span><span class='badge {cls}'>{n}</span></div>"


# ---------- сторінка ----------
@router.get("/disks", response_class=HTMLResponse)
def disks_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    now = time.time()
    if now - _last_audit[0] > 60:  # дедуп: не спамити audit при кожному refresh
        _last_audit[0] = now
        audit("smart_view")

    disks = scan_disks()
    if not common.IS_LINUX and not disks:
        # Не-Linux платформа без даних про диски: акуратний блок замість падіння/порожніх карток
        hint = ("<p class='mut'>Можна встановити psutil (<code>pip install psutil</code>) — "
                "тоді панель покаже розділи та заповненість дисків.</p>"
                if common._psutil is None else "")
        body = (head("Здоров'я дисків", "Моніторинг дисків цієї машини")
                + f"<div class='top-note'><b>Диски недоступні на цій платформі</b> "
                  f"({e(common.PLATFORM_NAME)}) — зчитування SMART (sysfs, smartctl) "
                  f"працює лише на Linux."
                + hint + "</div>")
        return page("Диски", body, "/disks")
    snapshot()  # знімок при кожному відкритті сторінки
    hist = [r for r in _read_history() if isinstance(r, dict) and isinstance(r.get("t"), (int, float))]

    # --- top-note: доступ до smartctl ---
    blocked = not any(d.get("smart_raw") for d in disks)
    smart_note = ""
    if blocked and common.IS_LINUX:  # порада про групу disk/smartctl — тільки Linux
        devs = "\n".join(f"sudo smartctl -a /dev/{d['dev']}" for d in disks) or "sudo smartctl -a /dev/sda"
        smart_note = (f"<div class='top-note'><b>Повні SMART-дані без root недоступні</b> "
                      f"(smartctl: Permission denied). Найкращий шлях — додати user у групу disk "
                      f"(<b>один раз</b>, після цього smartctl працює без sudo):"
                      f"<pre>sudo usermod -aG disk user</pre>"
                      f"<span class='mut'>Після цього вийди з системи і зайди знову (або перезавантаж сервер) "
                      f"та перезапусти панель — сторінка покаже health, перерозподілені сектори, "
                      f"наробіток і температуру всіх дисків.</span>"
                      f"<p class='mut' style='margin:8px 0 2px'>Разові перегляди вручну (потрібен sudo):</p>"
                      f"<pre>{e(devs)}</pre></div>")
    # --- попередження по дисках ---
    warns = ""
    warn_cards = ""
    for d in disks:
        s = d.get("smart", {})
        msgs = []
        lvl = "warn"
        if s.get("reallocated", 0) > 0:
            msgs.append(f"<b>{e(d['dev'])}</b>: перерозподілені сектори = {s['reallocated']} — диск уже замінив "
                        "дефектні ділянки резервними; число, що зростає, — ознака деградації поверхні.")
        if s.get("pending", 0) > 0:
            msgs.append(f"<b>{e(d['dev'])}</b>: сектори під очікуванням = {s['pending']} — читання нестабільне, "
                        "диск може невдовзі перерозподілити їх; слідкуй за динамікою.")
        if d.get("temp") is not None and d["temp"] > 55:
            lvl = "bad"
            msgs.append(f"<b>{e(d['dev'])}</b>: температура {d['temp']:.0f} °C — перегрів скорочує ресурс; "
                        "перевір вентиляцію корпусу.")
        if s.get("health") == "FAILED":
            lvl = "bad"
            msgs.append(f"<b>{e(d['dev'])}</b>: SMART-статус FAILED — диск вважає себе несправним, "
                        "негайно зроби резервну копію.")
        if s.get("critical"):
            lvl = "bad"
            msgs.append(f"<b>{e(d['dev'])}</b>: критичні попередження NVMe (0x{s['critical']:x}).")
        if msgs:
            warn_cards += "".join(f"<div class='top-note {lvl}'>{m}</div>" for m in msgs)
    if warn_cards:
        warns = f"<h2>Попередження</h2>" + warn_cards

    # --- картки ---
    cards = ""
    for d in disks:
        s = d.get("smart", {})
        hcls = {"PASSED": "ok", "FAILED": "bad"}.get(s.get("health"), "")
        htxt = s.get("health") or "невідомо"
        rows = (f"<div class='kv'><span>Модель</span><b>{e(d['model'] or '—')}</b></div>"
                f"<div class='kv'><span>Серійник</span>"
                f"<b>{e(d['serial']) if d['serial'] else '<span class=mut>— <i data-tip=\"SATA-серійник читається лише через smartctl (потрібен root)\">немає доступу</i></span>'}</b></div>"
                f"<div class='kv'><span>Розмір</span><b>{_fmt_size(d['size']) if d['size'] else '—'}</b></div>"
                f"<div class='kv'><span>Тип</span><span class='mut'>{'HDD (обертовий)' if d['rota'] else ('SSD/NVMe' if d['rota'] is not None else 'невідомо')}</span></div>"
                f"<div class='kv'><span>Температура</span>{_badge(d.get('temp'))}</div>")
        if d.get("mount"):   # psutil-шлях: точка монтування, ФС і заповненість
            rows += (f"<div class='kv'><span>Точка монтування</span><b>{e(d['mount'])}</b></div>"
                     f"<div class='kv'><span>Файлова система</span>"
                     f"<span class='mut'>{e(d.get('fstype') or '—')}</span></div>"
                     f"<div class='kv'><span>Заповнення</span>"
                     f"<b>{_fmt_size(d.get('used') or 0)} / {_fmt_size(d.get('size') or 0)}</b></div>")
        rows += _cnt_badge("Reallocated-сектори", s.get("reallocated"))
        rows += _cnt_badge("Pending-сектори", s.get("pending"))
        if s.get("wear") is not None:
            rows += f"<div class='kv'><span>Знос (Percentage Used)</span><span class='badge {'ok' if s['wear'] <= 80 else ('warn' if s['wear'] <= 95 else 'bad')}'>{s['wear']}%</span></div>"
        if s.get("poh") is not None:
            rows += f"<div class='kv'><span>Наробіток</span><b>{s['poh']:,} год</b></div>".replace(",", " ")
        if d["rota"] and d.get("temp") is None:
            rows += ("<div class='kv'><span>Температура HDD</span>"
                     "<span class='mut' data-tip='Без root температура SATA-дисків недоступна. Вирішення: "
                     "sudo modprobe drivetemp && echo drivetemp | sudo tee /etc/modules — після цього "
                     "температура з\u2019явиться у hwmon автоматично'>потрібен drivetemp</span></div>")
        details = ""
        if d.get("smart_raw"):
            details = (f"<details style='margin-top:8px'><summary class='mut' style='cursor:pointer'>"
                       f"Повний вивід smartctl -a /dev/{e(d['dev'])}</summary>"
                       f"<pre style='max-height:420px;overflow-y:auto'>{e(d['smart_raw'])}</pre></details>")
        cards += f"<div class='card stat'><div class='kv' style='border:none'><b>{e(d['dev'])}</b>" \
                 f"<span class='badge {hcls}'>{htxt}</span></div>{rows}{details}</div>"

    # --- спарклайни по кожному диску ---
    sparks = ""
    for d in disks:
        pts = [(r["t"], (r.get("disks") or {}).get(d["dev"]))
               for r in hist if isinstance(r.get("disks"), dict)]
        pts = [(t, v) for t, v in pts if v is not None]
        sparks += f"<h2>Температура {e(d['dev'])} — 24 год</h2><div class='card'>{_spark(pts)}</div>"

    upd = "<form method='get' action='/disks' style='margin:12px 0 0'><button>Оновити дані</button></form>"
    body = (head("Здоров'я дисків", "SMART-моніторинг без root: sysfs + smartctl (якщо доступний), "
                 "історія температур 24 год")
            + smart_note + upd + warns
            + f"<h2>Диски ({len(disks)})</h2><div class='grid'>{cards or '<p class=mut>Дисків не знайдено</p>'}</div>"
            + sparks)
    return page("Диски", body, "/disks")
