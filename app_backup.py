#!/usr/bin/env python3
"""LocalHub v2 — резервні копії: tar.gz ~/localhub/data на диск даних, restore, cron."""
import json, os, re, shutil, subprocess, tarfile, tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from common import (DATA, HOME, IS_LINUX, IS_WINDOWS, audit, e, fmt_size, head,
                    page, session_ok, set_ip)

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

PRIMARY = Path("/media/user/DATA_HUB/localhub_backups")
FALLBACK = HOME / "localhub_backups"
NAME_RE = re.compile(r"^localhub-[0-9-]+\.tar\.gz$")
CRON_MARKER = "# localhub-backup"
CRON_CMD = ("~/localhub/venv/bin/python "
            "~/localhub/backup_worker.py # localhub-backup")
RESTORE_SKIP = {"auth.json", "audit.jsonl", "INITIAL_PASSWORD.txt"}

SETTINGS_FILE = DATA / "backup_settings.json"
SCHEDULES = {
    "hourly":  ("0 * * * *",     "Щогодини (на початку години)"),
    "daily":   ("30 4 * * *",    "Щодня о 04:30"),
    "twice":   ("30 4,16 * * *", "Двічі на день (04:30 і 16:30)"),
    "weekly":  ("30 4 * * 0",    "Щонеділі о 04:30"),
    "monthly": ("30 4 1 * *",    "Щомісяця, 1-го числа о 04:30"),
}
DEFAULT_SCHEDULE = "daily"
DEFAULT_KEEP = 14
DEFAULT_DEST = "/media/user/DATA_HUB/localhub_backups"
DEST_RE = re.compile(r"^[/\w .-]+$")
# Windows-шляхи виду C:\backups або D:/localhub_backups — приймаються лише не на Linux
WIN_DEST_RE = re.compile(r"^[A-Za-z]:[\\/][\w .\\/-]{0,200}$")


def _dest_ok(dest: str) -> bool:
    """Шлях призначення: unix-правило скрізь, Windows-диски (літера + двокрапка) — тільки не на Linux."""
    return bool(DEST_RE.match(dest)) or (not IS_LINUX and bool(WIN_DEST_RE.match(dest)))


def _tar_bin():
    """Який tar використовувати: на Windows — лише вбудований tar.exe із System32
    (bsdtar розуміє літери дисків; GNU/MSYS tar з PATH трактує 'C:шлях' як host:path),
    на Linux/macOS — tar із PATH. None -> фолбек make_archive."""
    if IS_WINDOWS:
        sys_tar = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
        return str(sys_tar) if sys_tar.is_file() else None
    return shutil.which("tar")

WORKER_SRC = r'''#!/usr/bin/env python3
"""LocalHub — автономний бекап-воркер (cron): tar data/ + чистка за keep днів."""
import json, os, re, shutil, subprocess, time
from datetime import datetime
from pathlib import Path

HOME = Path.home()
DATA = HOME / "localhub" / "data"
SETTINGS = DATA / "backup_settings.json"
DEFAULT_DEST = "/media/user/DATA_HUB/localhub_backups"
DEFAULT_KEEP = 14
DEST_RE = re.compile(r"^[/\w .-]+$")


def load_settings():
    s = {}
    try:
        s = json.loads(SETTINGS.read_text())
    except Exception:
        pass
    if not isinstance(s, dict):
        s = {}
    keep = s.get("keep", DEFAULT_KEEP)
    if not isinstance(keep, int) or isinstance(keep, bool) or not 5 <= keep <= 90:
        keep = DEFAULT_KEEP
    dest = s.get("dest", DEFAULT_DEST)
    if not isinstance(dest, str) or not DEST_RE.match(dest):
        dest = DEFAULT_DEST
    return keep, dest


def backup_dir(dest):
    try:
        d = Path(dest)
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".lh_write_test"
        probe.write_text("ok")
        probe.unlink()
        return d
    except OSError:
        fallback = HOME / "localhub_backups"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def _tar_bin():
    """tar: на Windows — лише вбудований tar.exe із System32 (bsdtar), інакше з PATH."""
    if os.name == "nt":
        p = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
        return str(p) if p.is_file() else None
    return shutil.which("tar")


def main():
    keep, dest = load_settings()
    d = backup_dir(dest)
    name = "localhub-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".tar.gz"
    out = d / name
    ok, err = False, ""
    tar = _tar_bin()
    if tar:
        r = subprocess.run([tar, "-czf", str(out), "-C", str(HOME), "localhub/data"],
                           capture_output=True, text=True, timeout=900)
        ok = r.returncode == 0 and out.is_file() and out.stat().st_size > 0
        err = (r.stderr or "").strip()[:300]
    else:
        # tar відсутній (напр., Windows без tar.exe) — фолбек make_archive (gztar = tar.gz)
        try:
            shutil.make_archive(str(out)[:-7], "gztar",
                                root_dir=str(HOME), base_dir="localhub/data")
            ok = out.is_file() and out.stat().st_size > 0
        except Exception as ex:
            err = str(ex)[:300]
    if not ok:
        try:
            out.unlink(missing_ok=True)
        except OSError:
            pass
        print("backup_worker: tar failed:", err or "unknown error")
        return
    print("backup_worker: ok ->", out)
    cutoff = time.time() - keep * 86400
    for folder in (d, HOME / "localhub_backups"):
        if not folder.is_dir():
            continue
        for f in folder.glob("localhub-*.tar.gz"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    print("backup_worker: pruned", f)
            except OSError:
                pass


if __name__ == "__main__":
    main()
'''

WORKER_FILE = HOME / "localhub" / "backup_worker.py"


def _ensure_worker():
    """Створюємо/оновлюємо backup_worker.py: читає backup_settings.json (keep, dest)."""
    try:
        if not WORKER_FILE.exists() or "backup_settings.json" not in WORKER_FILE.read_text():
            WORKER_FILE.parent.mkdir(parents=True, exist_ok=True)
            WORKER_FILE.write_text(WORKER_SRC)
    except OSError:
        pass


if IS_LINUX:          # backup_worker.py потрібен лише для cron на Linux-сервері
    _ensure_worker()


# ---------- helpers ----------
def _backup_dir() -> Path:
    """Диск даних (Linux), якщо доступний для запису, інакше ~/localhub_backups/."""
    if IS_LINUX:
        try:
            PRIMARY.mkdir(parents=True, exist_ok=True)
            probe = PRIMARY / ".lh_write_test"
            probe.write_text("ok")
            probe.unlink()
            return PRIMARY
        except OSError:
            pass
    FALLBACK.mkdir(parents=True, exist_ok=True)
    return FALLBACK


def _make_backup():
    d = _backup_dir()
    name = "localhub-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".tar.gz"
    dest = d / name
    ok, err = False, ""
    try:
        tar = _tar_bin()
        if tar:
            # tar є (Linux завжди, Windows 10+ має tar.exe у System32)
            r = subprocess.run([tar, "-czf", str(dest), "-C", str(HOME), "localhub/data"],
                               capture_output=True, text=True, timeout=900)
            ok = r.returncode == 0 and dest.is_file() and dest.stat().st_size > 0
            err = ((r.stderr or "").strip() or "tar failed")[:120]
        elif IS_WINDOWS:
            # фолбек без tar: make_archive з форматом gztar (це той самий tar.gz)
            shutil.make_archive(str(dest)[:-7], "gztar",
                                root_dir=HOME, base_dir="localhub/data")
            ok = dest.is_file() and dest.stat().st_size > 0
            err = "make_archive failed"
        else:
            err = "tar не знайдено"
    except Exception as ex:
        ok, err = False, str(ex)[:120]
    if not ok:
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            pass
        return False, err
    return True, name


def _list_backups():
    """Існуючі бекапи з обох місць: [(name, size, mtime, dir_label)]."""
    items = {}
    for d in (PRIMARY, FALLBACK):
        if not d.is_dir():
            continue
        for f in d.glob("localhub-*.tar.gz"):
            try:
                st = f.stat()
            except OSError:
                continue
            prev = items.get(f.name)
            if prev is None or st.st_mtime > prev[2]:
                items[f.name] = (f.name, st.st_size, st.st_mtime, str(d))
    return sorted(items.values(), key=lambda x: -x[2])


def _find_backup(name: str):
    for d in (PRIMARY, FALLBACK):
        p = d / name
        if p.is_file():
            return p
    return None


# ---------- налаштування ----------
def _load_settings() -> dict:
    """backup_settings.json з валідацією та дефолтами: enabled, schedule, keep, dest."""
    s = {}
    try:
        s = json.loads(SETTINGS_FILE.read_text())
    except Exception:
        s = {}
    if not isinstance(s, dict):
        s = {}
    schedule = s.get("schedule", DEFAULT_SCHEDULE)
    if schedule not in SCHEDULES:
        schedule = DEFAULT_SCHEDULE
    keep = s.get("keep", DEFAULT_KEEP)
    if not isinstance(keep, int) or isinstance(keep, bool) or not 5 <= keep <= 90:
        keep = DEFAULT_KEEP
    dest = s.get("dest", DEFAULT_DEST)
    if not isinstance(dest, str) or not _dest_ok(dest):
        dest = DEFAULT_DEST
    return {"enabled": bool(s.get("enabled", False)), "schedule": schedule,
            "keep": keep, "dest": dest}


def _save_settings(s: dict) -> bool:
    try:
        SETTINGS_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=1))
        return True
    except OSError:
        return False


def _cron_line(schedule: str) -> str:
    expr = SCHEDULES.get(schedule, SCHEDULES[DEFAULT_SCHEDULE])[0]
    return f"{expr} {CRON_CMD}"


# ---------- cron ----------
def _crontab_read() -> str:
    r = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10)
    return r.stdout if r.returncode == 0 else ""


def _crontab_write(text: str) -> bool:
    r = subprocess.run(["crontab", "-"], input=text, text=True,
                       capture_output=True, timeout=10)
    return r.returncode == 0


def cron_enabled() -> bool:
    try:
        return CRON_MARKER in _crontab_read()
    except Exception:
        return False


def cron_set(enabled: bool, schedule: str = DEFAULT_SCHEDULE) -> bool:
    """Перезаписуємо cron-рядок (grep -v localhub-backup) з вибраним розкладом."""
    try:
        lines = [l for l in _crontab_read().splitlines() if CRON_MARKER not in l]
        if enabled:
            lines.append(_cron_line(schedule))
        return _crontab_write("\n".join(lines) + ("\n" if lines else ""))
    except Exception:
        return False


# ---------- сторінка ----------
@router.get("/backup", response_class=HTMLResponse)
def backup_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    s = _load_settings()
    sched_desc = SCHEDULES[s["schedule"]][1]
    q = req.url.query
    note = ""
    if "ok=1" in q:
        note = "<div class='top-note ok'>Бекап створено.</div>"
    elif "cron=on" in q:
        note = (f"<div class='top-note ok'>Автобекап додано в crontab ({e(sched_desc.lower())}).</div>")
    elif "cron=off" in q:
        note = "<div class='top-note ok'>Автобекап прибрано з crontab.</div>"
    elif "set=1" in q:
        note = "<div class='top-note ok'>Налаштування автобекапу збережено.</div>"
    elif "restored=1" in q:
        note = ("<div class='top-note'><b>Відновлення виконано:</b> файли даних перезаписані з архіву "
                "(крім auth.json і audit.jsonl — пароль і журнал лишаються поточні). "
                "<span style='color:var(--warn)'>Для повного застосування потрібен рестарт панелі.</span></div>")
    elif "err=cron" in q:
        note = "<p class='err'>Не вдалося змінити crontab.</p>"
    elif "err=set" in q:
        note = ("<p class='err'>Некоректні налаштування: розклад має бути зі списку, "
                "кількість копій — ціле число 5–90, шлях — без спецсимволів.</p>")
    elif "err=name" in q:
        note = "<p class='err'>Некоректне ім'я файлу.</p>"
    elif "err=nf" in q:
        note = "<p class='err'>Файл не знайдено.</p>"
    elif "err=restore" in q:
        note = "<p class='err'>Помилка відновлення: архів пошкоджений або недоступний.</p>"

    rows = ""
    for name, size, mtime, loc in _list_backups():
        when = datetime.fromtimestamp(mtime).strftime("%d.%m.%Y %H:%M")
        rows += (f"<tr><td><code>{e(name)}</code><br><span class='mut' style='font-size:11.5px'>{e(loc)}</span></td>"
                 f"<td>{fmt_size(size)}</td><td>{when}</td>"
                 f"<td><form class='inline' method='post' action='/backup/restore'>"
                 f"<input type='hidden' name='filename' value='{e(name)}'>"
                 f"<button class='gray' data-tip='Розпакувати в ~/localhub/data/ (крім auth.json і audit.jsonl)'>"
                 f"Відновити</button></form> "
                 f"<a href='/backup/download?name={e(name)}'><button class='gray'>Завантажити</button></a></td></tr>")
    if not rows:
        rows = "<tr><td colspan='4' class='mut'>Бекапів ще немає — створіть перший.</td></tr>"

    cron_on = cron_enabled() if IS_LINUX else False
    cron_expr = SCHEDULES[s["schedule"]][0]
    cron_state = (f"<span class='badge ok'>увімкнено ({e(sched_desc.lower())}, "
                  f"cron: <code>{e(cron_expr)}</code>)</span>" if cron_on
                  else "<span class='badge'>вимкнено</span>")
    cron_btn = ("<button class='gray'>Вимкнути автобекап</button>"
                if cron_on else "<button>Увімкнути автобекап</button>")

    body = (head("Резервні копії", "Бекап ~/localhub/data/ у tar.gz на диск даних; відновлення без перезапису пароля і журналу")
            + note
            + f"<h2>Існуючі бекапи</h2>"
              f"<div class='card'><table><tr><th>Файл / розташування</th><th>Розмір</th>"
              f"<th>Дата</th><th></th></tr>{rows}</table></div>"
            + "<h2>Створити бекап зараз</h2><div class='card'>"
              "<form method='post' action='/backup/create'><button>Створити бекап зараз</button> "
              "<span class='mut'>архівує ~/localhub/data/ (моделі-датасети, сервіси, каталог, налаштування)</span></form></div>"
            + (f"<h2>Автоматизація (cron)</h2><div class='card'>"
               f"<div class='kv'><span>Автобекап: {e(sched_desc)} (backup_worker.py + чистка старше {s['keep']} днів)</span>"
               f"{cron_state}</div><br>"
               f"<form method='post' action='/backup/cron'>"
               f"<input type='hidden' name='enabled' value='{'off' if cron_on else 'on'}'>{cron_btn}</form></div>"
               if IS_LINUX else
               "<h2>Автоматизація (cron)</h2><div class='card'>"
               "<div class='kv'><span>Автобекап за розкладом</span>"
               "<span class='badge'>недоступно на цій платформі</span></div>"
               "<p class='mut'>Планувальник cron є лише на Linux; на цій платформі автозапуск "
               "налаштовується засобами ОС (Планувальник завдань / launchd), який періодично "
               "запускає backup_worker.py зі скрипту панелі.</p></div>")
            + "<h2>Налаштування автоматизації</h2><div class='card'>"
              "<form method='post' action='/backup/settings'>"
              "<div class='kv'><span>Розклад автобекапу</span>"
              "<select name='schedule' style='min-width:280px'>"
              + "".join(f"<option value='{k}'{' selected' if k == s['schedule'] else ''}>{e(v[1])}</option>"
                        for k, v in SCHEDULES.items())
              + "</select></div>"
              "<div class='kv'><span>Скільки копій зберігати (5–90)</span>"
              f"<input name='keep' type='number' min='5' max='90' value='{s['keep']}' style='width:120px'></div>"
              "<div class='kv'><span>Шлях для бекапів</span>"
              f"<input name='dest' value='{e(s['dest'])}' style='width:360px'></div><br>"
              "<button>Зберегти налаштування</button> "
              "<span class='mut'>якщо автобекап увімкнений — crontab перезаписується з новим розкладом</span></form></div>"
            + "<h2>Рекомендовані налаштування</h2><div class='card'>"
              "<b>Для домашнього сервера:</b> щодня о 04:30, зберігати 14 копій "
              f"на диску даних (<code>{e(DEFAULT_DEST)}</code>).<br>"
              "<span class='mut'>Нічний бекап не заважає роботі сервера, а 14 копій — це двотижнева "
              "історія: можна відкотити дані на будь-який день останніх двох тижнів.</span><br><br>"
              "<form method='post' action='/backup/settings'>"
              f"<input type='hidden' name='schedule' value='{DEFAULT_SCHEDULE}'>"
              f"<input type='hidden' name='keep' value='{DEFAULT_KEEP}'>"
              f"<input type='hidden' name='dest' value='{e(DEFAULT_DEST)}'>"
              "<button class='gray'>Застосувати рекомендоване</button></form></div>")
    return page("Резервні копії", body, "/backup")


@router.post("/backup/create")
def backup_create(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    ok, msg = _make_backup()
    audit("backup_create", msg if ok else f"fail: {msg}")
    return RedirectResponse(f"/backup?{'ok=1' if ok else 'err=restore'}", 303)


@router.post("/backup/restore")
def backup_restore(req: Request, filename: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    name = filename.strip()
    if not NAME_RE.match(name):
        audit("backup_restore_reject", name[:60])
        return RedirectResponse("/backup?err=name", 303)
    src = _find_backup(name)
    if src is None:
        audit("backup_restore_reject", f"{name}: не знайдено")
        return RedirectResponse("/backup?err=nf", 303)
    tmp = Path(tempfile.mkdtemp(prefix="lh_restore_"))
    try:
        try:
            with tarfile.open(src, "r:gz") as tf:
                tf.extractall(tmp, filter="data")
        except (tarfile.TarError, OSError) as ex:
            audit("backup_restore_fail", f"{name}: {ex}")
            return RedirectResponse("/backup?err=restore", 303)
        copied = 0
        for f in tmp.rglob("*"):
            if not f.is_file() or f.name in RESTORE_SKIP:
                continue
            rel = f.relative_to(tmp)
            parts = rel.parts
            if parts[:2] == ("localhub", "data"):
                rel = Path(*parts[2:])
            if not rel.parts:
                continue
            dest = DATA / rel
            if DATA.resolve() not in dest.resolve().parents:
                continue  # traversal-захист
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
            copied += 1
        audit("backup_restore", f"{name}: {copied} файлів")
        return RedirectResponse("/backup?restored=1", 303)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@router.get("/backup/download")
def backup_download(req: Request, name: str = ""):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    name = name.strip()
    if not NAME_RE.match(name):
        audit("backup_download_reject", name[:60])
        return RedirectResponse("/backup?err=name", 303)
    src = _find_backup(name)
    if src is None:
        audit("backup_download_reject", f"{name}: не знайдено")
        return RedirectResponse("/backup?err=nf", 303)
    audit("backup_download", name)
    return FileResponse(src, media_type="application/gzip", filename=name)


@router.post("/backup/settings")
def backup_settings(req: Request, schedule: str = Form(""),
                    keep: str = Form(""), dest: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    schedule = schedule.strip()
    if schedule not in SCHEDULES:
        audit("backup_settings_reject", f"schedule: {schedule[:40]}")
        return RedirectResponse("/backup?err=set", 303)
    try:
        keep_n = int(str(keep).strip())
    except (ValueError, TypeError):
        keep_n = -1
    if not 5 <= keep_n <= 90:
        audit("backup_settings_reject", f"keep: {str(keep)[:20]}")
        return RedirectResponse("/backup?err=set", 303)
    dest = dest.strip()
    if not _dest_ok(dest):
        audit("backup_settings_reject", f"dest: {dest[:60]}")
        return RedirectResponse("/backup?err=set", 303)
    s = _load_settings()
    s["schedule"], s["keep"], s["dest"] = schedule, keep_n, dest
    ok = _save_settings(s)
    cron_ok = True
    s["enabled"] = cron_enabled() if IS_LINUX else False
    if s["enabled"]:
        # перезаписуємо cron-рядок з вибраним розкладом
        cron_ok = cron_set(True, schedule)
        s["enabled"] = cron_ok
        _save_settings(s)
    audit("backup_settings", f"{schedule}, keep={keep_n}, dest={dest}"
          + ("" if ok and cron_ok else " (fail)"))
    return RedirectResponse(f"/backup?{'set=1' if ok and cron_ok else 'err=cron'}", 303)


@router.post("/backup/cron")
def backup_cron(req: Request, enabled: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not IS_LINUX:
        # cron існує лише на Linux — на інших платформах кнопка й не показується
        audit("backup_cron_reject", "cron недоступний на цій платформі")
        return RedirectResponse("/backup?err=cron", 303)
    on = enabled.strip().lower() == "on"
    s = _load_settings()
    ok = cron_set(on, s["schedule"])
    if ok:
        s["enabled"] = on
        _save_settings(s)
    audit("backup_cron", ("on" if on else "off") + ("" if ok else " (fail)"))
    return RedirectResponse(f"/backup?{'cron=on' if ok and on else 'cron=off' if ok else 'err=cron'}", 303)
