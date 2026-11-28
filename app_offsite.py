#!/usr/bin/env python3
"""LocalHub v2 — оффсайт-бекапи (3-2-1): rclone sync локального бекапу на S3/WebDAV/SFTP/local_dir.

Дані: DATA/offsite_targets.json, DATA/offsite_settings.json, лог: DATA/offsite_log.jsonl (cap 3000).
rclone remotes створюються в SSH (rclone config create — готові команди на сторінці).
Расписание: daemon-thread щогодини перевіряє schedule_hours.
"""
import json, re, secrets, shutil, subprocess, threading, time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DATA, IS_LINUX, audit, e, fmt_size, head, page, run_cmd, session_ok, set_ip
from app_backup import _backup_dir

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

TARGETS_FILE = DATA / "offsite_targets.json"
SETTINGS_FILE = DATA / "offsite_settings.json"
LOG_FILE = DATA / "offsite_log.jsonl"
LOG_CAP = 3000
TYPES = ("s3", "webdav", "sftp", "local_dir")
DEFAULT_HOURS = 24
DEFAULT_RETAIN = 3
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
PATH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@ +-]{0,200}$")
LOCAL_RE = re.compile(r"^/[\w .:/@+-]{1,200}$")
# Windows-локальні шляхи виду D:\backup — приймаються лише не на Linux
WIN_LOCAL_RE = re.compile(r"^[A-Za-z]:[\\/][\w .:\\/@+-]{0,200}$")
_lock = threading.Lock()
_running = set()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- зберігання ----------
def _load_settings() -> dict:
    try:
        s = json.loads(SETTINGS_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        s = {}
    if not isinstance(s, dict):
        s = {}
    try:
        hours = int(s.get("schedule_hours", DEFAULT_HOURS))
    except (TypeError, ValueError):
        hours = DEFAULT_HOURS
    if not 0 <= hours <= 720:
        hours = DEFAULT_HOURS
    try:
        retain = int(s.get("retain_versions", DEFAULT_RETAIN))
    except (TypeError, ValueError):
        retain = DEFAULT_RETAIN
    if not 0 <= retain <= 10:
        retain = DEFAULT_RETAIN
    return {"schedule_hours": hours, "retain_versions": retain}


def _save_settings(s: dict) -> bool:
    try:
        SETTINGS_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=1))
        return True
    except OSError:
        return False


def _load_targets() -> list:
    try:
        d = json.loads(TARGETS_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        d = {}
    targets = d.get("targets")
    if not isinstance(targets, list):
        targets = []
    for t in targets:
        if not isinstance(t, dict):
            continue
        t.setdefault("id", secrets.token_hex(4))
        t.setdefault("name", "")
        t.setdefault("type", "local_dir")
        t.setdefault("remote_path", "")
        t.setdefault("enabled", False)
        t.setdefault("last_run", 0)
        t.setdefault("last_status", "never")
        t.setdefault("last_files", 0)
        t.setdefault("last_bytes", 0)
    return [t for t in targets if isinstance(t, dict)]


def _save_targets(lst: list) -> bool:
    try:
        TARGETS_FILE.write_text(json.dumps({"targets": lst}, ensure_ascii=False, indent=1))
        return True
    except OSError:
        return False


def _read_log() -> list:
    entries = []
    try:
        for ln in LOG_FILE.read_text().splitlines():
            try:
                entries.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
    except OSError:
        pass
    return entries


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


# ---------- rclone ----------
def rclone_version() -> str:
    if not shutil.which("rclone"):
        return ""
    out = run_cmd(["rclone", "version"], 10)
    return out.splitlines()[0].strip() if out else ""


def _rclone_ok() -> bool:
    return bool(shutil.which("rclone"))


def _test_conn(t: dict):
    """rclone lsl <remote:path> --max-depth 1 -> (ok, err)."""
    if not _rclone_ok():
        # гейт: без інструменту сторінка/дія показують повідомлення, а не падають
        return False, "інструмент не знайдено на сервері (rclone)"
    rp = str(t.get("remote_path", "")).strip().rstrip("/")
    try:
        r = subprocess.run(["rclone", "lsl", rp, "--max-depth", "1"],
                           capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return False, "timeout 30 c"
    except Exception as ex:
        return False, str(ex)[:200]
    if r.returncode != 0:
        return False, ((r.stderr or "").strip() or f"rc={r.returncode}")[:200]
    return True, ""


def _rclone_size(dst: str):
    """rclone size --json -> (count, bytes)."""
    try:
        r = subprocess.run(["rclone", "size", dst, "--json"],
                           capture_output=True, text=True, timeout=120)
        d = json.loads(r.stdout or "{}")
        return int(d.get("count", 0)), int(d.get("bytes", 0))
    except Exception:
        return 0, 0


def _run_target(t: dict, manual: bool):
    """rclone sync локальний_бекап -> remote:path [--backup-dir remote:_versions/<ts>]."""
    if t["id"] in _running:
        return False, "уже виконується", 0, 0
    _running.add(t["id"])
    try:
        if not _rclone_ok():
            ok, err, n, b = False, "інструмент не знайдено на сервері (rclone)", 0, 0
        else:
            src = str(_backup_dir())
            rp = str(t.get("remote_path", "")).strip().rstrip("/")
            if not rp:
                ok, err, n, b = False, "порожній remote_path", 0, 0
            else:
                s = _load_settings()
                cmd = ["rclone", "sync", src, rp]
                if s["retain_versions"] > 0:
                    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
                    cmd += ["--backup-dir", f"{rp}/_versions/{ts}"]
                try:
                    r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
                    if r.returncode != 0:
                        ok, err = False, ((r.stderr or "").strip() or f"rc={r.returncode}")[:300]
                    else:
                        ok, err = True, ""
                    n, b = _rclone_size(rp)
                except subprocess.TimeoutExpired:
                    ok, err, n, b = False, "timeout 3600 c", 0, 0
                except Exception as ex:
                    ok, err, n, b = False, str(ex)[:300], 0, 0
        with _lock:
            targets = _load_targets()
            for x in targets:
                if x["id"] == t["id"]:
                    x["last_run"] = time.time()
                    x["last_status"] = "ok" if ok else "fail"
                    x["last_files"] = n
                    x["last_bytes"] = b
            _save_targets(targets)
        _log({"t": _now(), "target": t["name"] or t["id"], "ok": ok,
              "files": n, "bytes": b, "err": err})
        audit("offsite_run" if manual else "offsite_schedule_run",
              f"{t['name'] or t['id']}: {'ok' if ok else 'fail: ' + err[:80]}")
        return ok, err, n, b
    finally:
        _running.discard(t["id"])


# ---------- расписание (daemon-thread) ----------
def _check_schedule():
    s = _load_settings()
    if s["schedule_hours"] <= 0 or not _rclone_ok():
        return
    now = time.time()
    for t in _load_targets():
        if not t.get("enabled"):
            continue
        if now - (t.get("last_run") or 0) >= s["schedule_hours"] * 3600:
            _run_target(t, manual=False)


def _scheduler_loop():
    while True:
        time.sleep(3600)
        try:
            _check_schedule()
        except Exception:
            pass


if not globals().get("_sched_started"):
    _sched_started = True
    try:
        threading.Thread(target=_scheduler_loop, daemon=True, name="lh-offsite").start()
    except Exception:
        pass


# ---------- сторінка ----------
def _badge(status: str) -> str:
    if status == "ok":
        return "<span class='badge ok'>ok</span>"
    if status == "fail":
        return "<span class='badge bad'>fail</span>"
    return "<span class='badge'>never</span>"


def _ts_fmt(ts) -> str:
    if not ts:
        return "—"
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError, OSError, OverflowError):
        return "—"


def _fmt_when_left(iso: str) -> str:
    try:
        t = datetime.fromisoformat(iso).timestamp()
        return _ts_fmt(t)
    except Exception:
        return "—"


RCLONE_CMDS = {
    "s3": ("rclone config create mys3 s3 provider=AWS access_key_id=ВАШ_КЛЮЧ \\\n"
           "  secret_access_key=ВАШ_СЕКРЕТ endpoint=https://s3.<регіон>.amazonaws.com",
           "Замініть mys3 на своє ім'я remote. Для Wasabi / Backblaze B2 (S3-сумісних) / Minio "
           "вкажіть їхній endpoint і region за потреби. Потім у формі нижче: тип s3, "
           "ім'я remote і шлях виду <code>mys3:bucket/localhub</code>."),
    "webdav": ("rclone obscure 'ВАШ_ПАРОЛЬ'   # спочатку — дає рядок для pass\n\n"
               "rclone config create mydav webdav url=https://example.com/remote.php/dav/files/КОРИСТУВАЧ \\\n"
               "  vendor=other user=КОРИСТУВАЧ pass=РЯДОК_ВІД_OBSCURE",
               "pass має бути «захищений» через rclone obscure — у відкритому вигляді config не приймає. "
               "У формі нижче: тип webdav, шлях виду <code>mydav:localhub</code> (шлях на сервері WebDAV)."),
    "sftp": ("rclone config create mysftp sftp host=NAS.local user=user port=22 \\\n"
             "  key_file=~/.ssh/id_ed25519",
             "Краще через SSH-ключ (він уже є на цьому сервері — сторінка «SSH-ключі»). "
             "Замість key_file можна pass=$(rclone obscure 'пароль'). "
             "У формі нижче: тип sftp, шлях виду <code>mysftp:/mnt/backup/localhub</code>."),
    "local_dir": ("",
                  "Команда не потрібна: вкажіть локальний шлях у формі нижче "
                  "(наприклад /mnt/usb/backup — диск має бути змонтований і записуваний)."),
}


def _targets_table(targets: list, s: dict) -> str:
    rows = ""
    for t in targets:
        st = t.get("last_status", "never")
        rows += (
            f"<tr><td><b>{e(t.get('name') or t['id'])}</b><br>"
            f"<span class='mut' style='font-size:11.5px'>{e(t['type'])}</span></td>"
            f"<td class='mut' style='font-size:12px'>{e(t.get('remote_path', ''))}</td>"
            f"<td>{_badge(st)}<br><span class='mut' style='font-size:11.5px'>{_ts_fmt(t.get('last_run'))}</span></td>"
            f"<td>{fmt_size(t.get('last_bytes') or 0)}<br>"
            f"<span class='mut' style='font-size:11.5px'>{t.get('last_files') or 0} файлів</span></td>"
            f"<td><form class='inline' method='post' action='/offsite/run'>"
            f"<input type='hidden' name='id' value='{e(t['id'])}'>"
            f"<button {'disabled' if not t.get('enabled') else ''}>Бекап</button></form> "
            f"<form class='inline' method='post' action='/offsite/test'>"
            f"<input type='hidden' name='id' value='{e(t['id'])}'>"
            f"<button class='gray'>Зв'язок</button></form> "
            f"<form class='inline' method='post' action='/offsite/toggle'>"
            f"<input type='hidden' name='id' value='{e(t['id'])}'>"
            f"<button class='gray'>{'Вимкнути' if t.get('enabled') else 'Увімкнути'}</button></form> "
            f"<form class='inline' method='post' action='/offsite/del'>"
            f"<input type='hidden' name='id' value='{e(t['id'])}'>"
            f"<button class='danger' data-tip='Видалити ціль (дані на remote не чіпаються)'>Видалити</button></form></td></tr>")
    if not rows:
        rows = ("<tr><td colspan='5' class='mut'>Цілей ще немає — додайте першу нижче "
                "(команда rclone config create — в SSH).</td></tr>")
    sched = (f"кожні {s['schedule_hours']} год" if s["schedule_hours"] > 0
             else "вимкнено (0 год)")
    return (f"<table><tr><th>Ціль</th><th>Remote:шлях</th><th>Статус / останній бекап</th>"
            f"<th>Розмір</th><th></th></tr>{rows}</table>"
            f"<div class='top-note'>Расписание: <b>{e(sched)}</b> · retain: <b>{s['retain_versions']} версій</b> "
            f"(_versions/&lt;timestamp&gt; на remote, старі файли не видаляються).</div>")


def _stats_tables(entries: list) -> str:
    recent = list(reversed(entries[-15:]))
    rows = ""
    for x in recent:
        rows += (f"<tr><td>{e(_fmt_when_left(x.get('t', '')))}</td>"
                 f"<td>{e(str(x.get('target', '')))}</td>"
                 f"<td>{'<span class=\'ok\'>ok</span>' if x.get('ok') else '<span class=\'err\'>fail</span>'}"
                 f"{(' — ' + e(str(x.get('err', ''))[:120])) if x.get('err') and not x.get('ok') else ''}</td>"
                 f"<td>{x.get('files', 0)}</td><td>{fmt_size(x.get('bytes', 0) or 0)}</td></tr>")
    if not rows:
        rows = "<tr><td colspan='5' class='mut'>Запусків ще не було.</td></tr>"
    cutoff = time.time() - 30 * 86400
    total = 0
    for x in entries:
        if not x.get("ok"):
            continue
        try:
            if datetime.fromisoformat(x.get("t", "")).timestamp() >= cutoff:
                total += int(x.get("bytes", 0) or 0)
        except (TypeError, ValueError):
            continue
    return (f"<table><tr><th>Час</th><th>Ціль</th><th>Результат</th><th>Файлів</th>"
            f"<th>Об'єм</th></tr>{rows}</table>"
            f"<div class='top-note'>Сумарний об'єм успішних запусків за 30 днів: <b>{fmt_size(total)}</b>.</div>")


@router.get("/offsite", response_class=HTMLResponse)
def offsite_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    s = _load_settings()
    targets = _load_targets()
    entries = _read_log()
    ver = rclone_version()
    q = req.url.query
    note = ""
    if "ok=1" in q:
        note = "<div class='top-note ok'>Бекап надіслано на оффсайт-ціль(і).</div>"
    elif "err=run" in q:
        note = "<p class='err'>Помилка запуску: rclone відсутній або ціль неактивна.</p>"
    elif "test_ok" in q:
        note = "<div class='top-note ok'>Зв'язок є — remote доступний.</div>"
    elif "test_fail" in q:
        note = "<p class='err'>Зв'язку немає — перевірте rclone config і шлях (деталі в аудит-журналі).</p>"
    elif "add=1" in q:
        note = "<div class='top-note ok'>Ціль додано.</div>"
    elif "set=1" in q:
        note = "<div class='top-note ok'>Налаштування збережено.</div>"
    elif "err=val" in q:
        note = ("<p class='err'>Некоректні дані: ім'я — латиница/цифри/дефіск; для s3/webdav/sftp шлях "
                "має бути виду «remote:шлях»; для local_dir — абсолютний локальний шлях.</p>")
    elif "err=nf" in q:
        note = "<p class='err'>Ціль не знайдено.</p>"

    if not ver:
        install_hint = ("sudo apt install rclone\n"
                        "# або новіша версія:\n"
                        "curl https://rclone.org/install.sh | sudo bash"
                        if IS_LINUX else
                        "# Завантаж rclone для своєї ОС:\nhttps://rclone.org/install/  -> додати у PATH")
        top = ("<div class='top-note' style='border-color:#7e2b2b;background:#241417'>"
               "<b>Інструмент не знайдено на сервері (rclone)</b> — оффсайт-бекапи не працюватимуть. "
               "Локальний бекап (сторінка «Резервні копії») лежить на тому ж сервері: якщо диск помре, "
               "загинуть і дані, і їхні копії. Третя копія на віддаленому сховищі (3-2-1) рятує саме від цього.<br>"
               f"<pre>{e(install_hint)}</pre></div>")
    else:
        top = (f"<div class='top-note'>rclone: <span class='ok'>{e(ver)}</span> — "
               f"локальні tar.gz з «Резервних копій» синхронізуються на віддалені сховища.</div>")

    en = [t for t in targets if t.get("enabled")]
    last_any = max((t.get("last_run") or 0) for t in targets) if targets else 0
    cards = (
        f"<div class='row'>"
        f"<div class='card stat'><div class='v'>{len(en)}/{len(targets)}</div><div class='l'>Цілей увімкнено</div></div>"
        f"<div class='card stat'><div class='v'>{_ts_fmt(last_any)}</div><div class='l'>Останній оффсайт-бекап</div></div>"
        f"<div class='card stat'><div class='v'>{s['schedule_hours']} год</div><div class='l'>Інтервал (0 = вимк)</div></div>"
        f"<div class='card stat'><div class='v'>{s['retain_versions']}</div><div class='l'>Версій на remote</div></div></div>")

    cmd_blocks = ""
    for i, (tp, (cmd, hint)) in enumerate(RCLONE_CMDS.items()):
        cmd_blocks += (f"<div id='cmd_{tp}' style='display:{'block' if i == 0 else 'none'}'>"
                       f"{('<pre>' + e(cmd) + '</pre>') if cmd else ''}"
                       f"<p class='mut' style='font-size:12.5px'>{hint}</p></div>")

    body = (head("Оффсайт-бекапи", "3-2-1: синхронізація локальних бекапів на віддалені сховища через rclone")
            + note + top + cards
            + "<h2>Цілі</h2><div class='card'>" + _targets_table(targets, s)
            + "<br><form class='inline' method='post' action='/offsite/run'>"
              "<button>Бекап зараз (усі увімкнені)</button></form></div>"
            + "<h2>Додати ціль</h2><div class='card'>"
              "<p class='mut'>rclone config — інтерактивний, тому remotes додаються в SSH: "
              "виберіть тип — панель дасть готову команду для копіювання; потім заповніть форму.</p>"
              "<form method='post' action='/offsite/add'>"
              "<div class='kv'><span>Тип</span><select name='type' id='t_type' onchange='selType()' style='min-width:220px'>"
              + "".join(f"<option value='{tp}'>{lbl}</option>" for tp, lbl in
                        (("s3", "S3"), ("webdav", "WebDAV"), ("sftp", "SFTP"),
                         ("local_dir", "Локальний каталог")))
              + "</select></div>"
              "<div class='kv'><span>Назва цілі (латиницею)</span>"
              "<input name='name' placeholder='напр. mys3-localhub' style='width:280px'></div>"
              "<div class='kv'><span>Remote:шлях або локальний шлях</span>"
              "<input name='remote_path' placeholder='mys3:bucket/localhub або /mnt/usb/backup' style='width:380px'></div>"
              "<div class='kv'><span>Увімкнено</span><input type='checkbox' name='enabled' value='on' checked></div><br>"
              "<button>Додати ціль</button></form>"
              "<h2 style='margin-top:18px'>Команди для SSH</h2>" + cmd_blocks + "</div>"
            + "<h2>Налаштування</h2><div class='card'>"
              "<form method='post' action='/offsite/settings'>"
              "<div class='kv'><span>Інтервал расписання, годин (0 = вимкнути)</span>"
              f"<input name='schedule_hours' type='number' min='0' max='720' value='{s['schedule_hours']}' style='width:120px'></div>"
              "<div class='kv'><span data-tip='Старі файли після sync переносяться у _versions/&lt;timestamp&gt; на remote — history без delete'>"
              "Скільки версій тримати на remote (0 = лише остання)</span>"
              f"<input name='retain_versions' type='number' min='0' max='10' value='{s['retain_versions']}' style='width:120px'></div><br>"
              "<button>Зберегти налаштування</button></form></div>"
            + "<h2>Останні запуски</h2><div class='card'>" + _stats_tables(entries) + "</div>"
            + "<h2>Правило 3-2-1</h2><div class='card'>"
              "<b>3</b> копії даних · <b>2</b> різні носії · <b>1</b> — за межами приміщення. "
              "Локальний бекап на диску даних — це копії №2; оффсайт через rclone — копія №3, "
              "яка переживає пожежу/кражу/зіпсуття обох дисків. "
              "<span class='mut'>Радимо мінімум дві різні оффсайт-цілі (наприклад S3 + SFTP у родичів).</span></div>")
    return page("Оффсайт-бекапи", body, "/offsite")


# ---------- дії ----------
def _find_target(tid: str):
    for t in _load_targets():
        if t.get("id") == tid:
            return t
    return None


@router.post("/offsite/add")
def offsite_add(req: Request, name: str = Form(""), ttype: str = Form(""),
                remote_path: str = Form(""), enabled: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    name = name.strip()
    rp = remote_path.strip()
    tp = ttype.strip()
    ok = False
    if tp in TYPES and NAME_RE.match(name):
        if tp == "local_dir":
            ok = bool(LOCAL_RE.match(rp)) or (not IS_LINUX and bool(WIN_LOCAL_RE.match(rp)))
        else:
            ok = bool(PATH_RE.match(rp)) and ":" in rp.split("/")[0]
    if not ok:
        audit("offsite_add_reject", f"{tp}: {name[:40]} / {rp[:60]}")
        return RedirectResponse("/offsite?err=val", 303)
    with _lock:
        targets = _load_targets()
        targets.append({"id": secrets.token_hex(4), "name": name, "type": tp,
                        "remote_path": rp, "enabled": enabled == "on",
                        "last_run": 0, "last_status": "never",
                        "last_files": 0, "last_bytes": 0})
        _save_targets(targets)
    audit("offsite_add", f"{tp}: {name} -> {rp[:80]}")
    return RedirectResponse("/offsite?add=1", 303)


@router.post("/offsite/toggle")
def offsite_toggle(req: Request, tid: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    with _lock:
        targets = _load_targets()
        found = False
        for t in targets:
            if t["id"] == tid:
                t["enabled"] = not t.get("enabled")
                found = True
        _save_targets(targets)
    if not found:
        return RedirectResponse("/offsite?err=nf", 303)
    audit("offsite_toggle", tid)
    return RedirectResponse("/offsite", 303)


@router.post("/offsite/del")
def offsite_del(req: Request, tid: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    with _lock:
        targets = _load_targets()
        rest = [t for t in targets if t["id"] != tid]
        _save_targets(rest)
    audit("offsite_del", tid if len(rest) < len(targets) else f"{tid}: не знайдено")
    return RedirectResponse("/offsite", 303)


@router.post("/offsite/test")
def offsite_test(req: Request, tid: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    t = _find_target(tid)
    if t is None:
        audit("offsite_test_reject", tid)
        return RedirectResponse("/offsite?err=nf", 303)
    ok, err = _test_conn(t)
    audit("offsite_test", f"{t['name'] or tid}: {'ok' if ok else 'fail: ' + err[:80]}")
    return RedirectResponse(f"/offsite?{'test_ok' if ok else 'test_fail'}", 303)


@router.post("/offsite/run")
def offsite_run(req: Request, tid: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _rclone_ok():
        audit("offsite_run_reject", "rclone відсутній")
        return RedirectResponse("/offsite?err=run", 303)
    if tid:
        t = _find_target(tid)
        if t is None or not t.get("enabled"):
            audit("offsite_run_reject", tid)
            return RedirectResponse("/offsite?err=run", 303)
        _run_target(t, manual=True)
        return RedirectResponse("/offsite?ok=1", 303)
    ran = False
    for t in _load_targets():
        if t.get("enabled"):
            _run_target(t, manual=True)
            ran = True
    audit("offsite_run", "усі цілі" if ran else "немає увімкнених цілей")
    return RedirectResponse(f"/offsite?{'ok=1' if ran else 'err=run'}", 303)


@router.post("/offsite/settings")
def offsite_settings(req: Request, schedule_hours: str = Form(""),
                     retain_versions: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    try:
        hours = int(str(schedule_hours).strip())
    except (TypeError, ValueError):
        hours = -1
    try:
        retain = int(str(retain_versions).strip())
    except (TypeError, ValueError):
        retain = -1
    if not 0 <= hours <= 720 or not 0 <= retain <= 10:
        audit("offsite_settings_reject", f"hours={schedule_hours[:10]}, retain={retain_versions[:10]}")
        return RedirectResponse("/offsite?err=val", 303)
    s = _load_settings()
    s["schedule_hours"], s["retain_versions"] = hours, retain
    ok = _save_settings(s)
    audit("offsite_settings", f"hours={hours}, retain={retain}" + ("" if ok else " (fail)"))
    return RedirectResponse(f"/offsite?{'set=1' if ok else 'err=val'}", 303)
