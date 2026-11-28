#!/usr/bin/env python3
"""LocalHub v2 — живий редактор compose для встановлених сервісів (Dockge-style).

Сторінки: /composer (список стеків), /composer/edit (редактор + .env + бекапи),
/composer/logs. Дії: save (бекап -> запис -> docker compose config), validate
(без запису), apply (up -d + перевірка через 5 с), restart, restore
(бекап поточного -> запис бекапу -> validate -> apply).
"""
import re, shutil, subprocess, time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DATA, audit, e, head, page, session_ok, set_ip
from app_installer import (INFRA_DIR, INSTALLS_DIR, MAX_UPLOAD, NAME_RE,
                           _load_index, validate_compose)

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

BACKUPS_DIR = DATA / "compose_backups"
TS_RE = re.compile(r"^\d{8}-\d{6}(?:-\d+)?$")
APPLY_TIMEOUT = 300
STATUS_BADGE = {"running": "ok", "partial": "warn", "stopped": "bad"}
STATUS_TXT = {"running": "працює", "partial": "частково", "stopped": "зупинено"}


# ---------- guard / час ----------
def _guard(req):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    return None


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- docker helpers ----------
def _dc(slug, compose, *args, timeout=APPLY_TIMEOUT):
    """docker compose -p <slug> -f <compose> args -> (ok, output)."""
    try:
        p = subprocess.run(["docker", "compose", "-p", slug, "-f", str(compose), *args],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"перевищено таймаут {timeout} с"
    except FileNotFoundError:
        return False, "docker недоступний"
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    return p.returncode == 0, (out or f"код виходу {p.returncode}")


def _docker(*args, timeout=30):
    try:
        p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
        return p.stdout.strip() if p.returncode == 0 else ""
    except Exception:
        return ""


def _states(slug):
    out = _docker("ps", "-a", "--filter", f"label=com.docker.compose.project={slug}",
                  "--format", "{{.State}}", timeout=20)
    return [l.strip() for l in out.splitlines() if l.strip()]


def _status(slug):
    st = _states(slug)
    if not st:
        return ""
    if all(s == "running" for s in st):
        return "running"
    if all(s != "running" for s in st):
        return "stopped"
    return "partial"


def _running_ok(slug):
    st = _states(slug)
    return bool(st) and all(s == "running" for s in st)


def _check_config(compose):
    """docker compose -f <file> config --quiet -> (ok, message)."""
    try:
        p = subprocess.run(["docker", "compose", "-f", str(compose), "config", "--quiet"],
                           capture_output=True, text=True, timeout=60, cwd=str(compose.parent))
    except subprocess.TimeoutExpired:
        return False, "перевищено таймаут 60 с"
    except FileNotFoundError:
        return False, "docker недоступний"
    if p.returncode == 0:
        return True, "docker compose config --quiet: OK"
    return False, (((p.stderr or "") + (p.stdout or "")).strip()
                   or f"код виходу {p.returncode}")


# ---------- шляхи / стеки ----------
def _compose_path(rec):
    p = rec.get("compose_path") or ""
    if p and Path(p).is_file():
        return Path(p)
    name = rec.get("name") or ""
    for cand in (INFRA_DIR / name / "compose.yaml", INSTALLS_DIR / name / "compose.yaml"):
        if cand.is_file():
            return cand
    return None


def _allowed(compose):
    """Шлях compose має бути під INFRA_DIR або INSTALLS_DIR."""
    try:
        rp = Path(compose).resolve()
    except OSError:
        return False
    for base in (INFRA_DIR, INSTALLS_DIR):
        try:
            rp.relative_to(Path(base).resolve())
            return True
        except ValueError:
            continue
    return False


def _get(slug):
    """-> (rec, compose_path) або (None, текст помилки)."""
    safe = (slug or "").strip()
    if not NAME_RE.match(safe):
        return None, "Некоректна назва стеку."
    rec = next((x for x in _load_index() if x.get("name") == safe), None)
    if not rec:
        return None, f"Стек «{safe}» не знайдено в індексі встановлень."
    compose = _compose_path(rec)
    if compose is None:
        return None, f"compose-файл для «{safe}» не знайдено."
    if not _allowed(compose):
        return None, "Шлях compose поза дозволеними каталогами (infra/installs) — відмовлено."
    return rec, compose


# ---------- бекапи / .env ----------
def _backup(slug, compose):
    """Копія поточного compose у DATA/compose_backups/<slug>/<ts>.yml -> Path | None."""
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    try:
        d = BACKUPS_DIR / slug
        d.mkdir(parents=True, exist_ok=True)
        dst = d / f"{ts}.yml"
        n = 0
        while dst.exists():  # дві дії в межах однієї секунди — не перезаписуємо бекап
            n += 1
            dst = d / f"{ts}-{n}.yml"
        shutil.copy2(compose, dst)
        return dst
    except OSError as ex:
        audit("compose_backup_fail", f"{slug}: {ex}")
        return None


def _backups(slug, limit=20):
    d = BACKUPS_DIR / slug
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.yml"), reverse=True)[:limit]:
        try:
            out.append((p, p.stat().st_size))
        except OSError:
            continue
    return out


def _env_masked(compose):
    """Вміст .env поруч із compose; значення масковано (перші 2 символи)."""
    env = compose.parent / ".env"
    if not env.is_file():
        return ""
    lines = []
    for ln in env.read_text(errors="replace").splitlines():
        if ln.strip() and not ln.lstrip().startswith("#") and "=" in ln:
            k, v = ln.split("=", 1)
            val = v.strip().strip("'\"")
            lines.append(f"{k.strip()}={val[:2]}******" if val else f"{k.strip()}=")
        else:
            lines.append(ln)
    return "\n".join(lines)


# ---------- UI ----------
def _back():
    return ("<p style='margin:0 0 12px'><a href='/composer' style='display:inline-block;padding:8px 14px;"
            "border:1px solid #333b4c;border-radius:9px;background:#232a37;color:#c6cdd9'>"
            "← До списку стеків</a></p>")


def _apply_form(slug, label="Застосувати", cls=""):
    return (f"<form class='inline' method='post' action='/composer/apply'>"
            f"<input type='hidden' name='slug' value='{e(slug)}'>"
            f"<button class='{cls}' data-tip='docker compose -p {e(slug)} up -d "
            f"(таймаут 300 с), перевірка стану через 5 с'>{e(label)}</button></form>")


def _logs_form(slug):
    return (f"<form class='inline' method='get' action='/composer/logs'>"
            f"<input type='hidden' name='slug' value='{e(slug)}'>"
            f"<button class='gray'>Логи</button></form>")


def _restore_form(slug, ts, name, cls="gray"):
    return (f"<form class='inline' method='post' action='/composer/restore'>"
            f"<input type='hidden' name='slug' value='{e(slug)}'>"
            f"<input type='hidden' name='ts' value='{e(ts)}'>"
            f"<button class='{cls}' onclick=\"return confirm('Відновити з {e(name)}? "
            f"Поточний файл буде збережено як новий бекап, потім валідація і apply.')\">"
            f"Відновити</button></form>")


def _list_page(note=""):
    rows = ""
    for rec in _load_index():
        slug = rec.get("name") or ""
        if not slug:
            continue
        compose = _compose_path(rec)
        status = _status(slug) if compose else ""
        badge = STATUS_BADGE.get(status, "")
        txt = STATUS_TXT.get(status, "—")
        path = str(compose) if compose else (rec.get("compose_path") or "—")
        if compose:
            acts = (f"<form class='inline' method='get' action='/composer/edit'>"
                    f"<input type='hidden' name='slug' value='{e(slug)}'>"
                    f"<button class='gray'>Редагувати</button></form> "
                    + _apply_form(slug)
                    + " " + _logs_form(slug) + " "
                    + (f"<form class='inline' method='post' action='/composer/restart'>"
                       f"<input type='hidden' name='slug' value='{e(slug)}'>"
                       f"<button class='gray' onclick=\"return confirm("
                       f"'Перезапустити «{e(slug)}»?')\">Перезапустити</button></form>"))
        else:
            acts = "<span class='mut'>compose не знайдено</span>"
        rows += (f"<tr><td><b>{e(slug)}</b></td>"
                 f"<td class='mut' style='font-size:12px'>{e(path)}</td>"
                 f"<td><span class='badge {badge}'>{e(txt)}</span></td>"
                 f"<td>{acts}</td></tr>")
    if not rows:
        rows = ("<tr><td colspan='4' class='mut'>Індекс встановлень порожній — "
                "встановіть сервіси в розділі «Встановлення».</td></tr>")
    body = (head("Compose-редактор", "Живий редактор docker-compose для встановлених стеків (Dockge-style)")
            + (f"<div class='top-note'>{note}</div>" if note else "")
            + "<h2>Стеки</h2><div class='card' style='overflow-x:auto'><table>"
              "<tr><th>Назва</th><th>Compose</th><th>Статус</th><th>Дії</th></tr>"
              + rows + "</table></div>"
            + "<p class='mut' style='font-size:12px'>Статус — за docker ps з label "
              "com.docker.compose.project=&lt;назва&gt;. Перед кожним записом створюється бекап "
              "у localhub/data/compose_backups/&lt;стек&gt;/&lt;timestamp&gt;.yml.</p>")
    return page("Compose-редактор", body, active="/composer")


def _edit_page(slug, compose, note=""):
    try:
        text = compose.read_text(errors="replace")
    except OSError as ex:
        body = (_back() + head(f"Compose: {e(slug)}", e(compose))
                + f"<p class='err'>Не вдалося прочитати compose: {e(str(ex)[:200])}</p>")
        return page("Compose-редактор", body, active="/composer")

    save_form = (f"<form method='post' action='/composer/save'>"
                 f"<input type='hidden' name='slug' value='{e(slug)}'>"
                 f"<textarea name='content' spellcheck='false' style='font-family:ui-monospace,"
                 f"Consolas,monospace;font-size:13px;line-height:1.45;min-height:420px;"
                 f"white-space:pre'>{e(text)}</textarea>"
                 f"<div class='row' style='margin-top:10px'>"
                 f"<button>Зберегти</button>"
                 f"<button type='submit' class='gray' formaction='/composer/validate' "
                 f"data-tip='Перевірка без запису: YAML + docker compose config'>Перевірити</button>"
                 f"</div></form>")

    restart_form = (f"<form class='inline' method='post' action='/composer/restart'>"
                    f"<input type='hidden' name='slug' value='{e(slug)}'>"
                    f"<button class='gray' onclick=\"return confirm("
                    f"'Перезапустити «{e(slug)}»?')\">Перезапустити</button></form>")

    brows = ""
    blist = _backups(slug)
    for p, size in blist:
        brows += (f"<tr><td><code>{e(p.name)}</code></td><td class='mut'>{size // 1024} КБ</td>"
                  f"<td>{_restore_form(slug, p.stem, p.name)}</td></tr>")
    btable = (f"<table><tr><th>Бекап</th><th>Розмір</th><th></th></tr>{brows}</table>"
              if brows else "<p class='mut'>Бекапів ще немає — зʼявляться після першого збереження.</p>")

    env_text = _env_masked(compose)
    env_html = (f"<h2>.env <span class='mut' style='font-size:12px'>read-only, "
                f"значення масковано (перші 2 символи)</span></h2>"
                f"<div class='card'><pre>{e(env_text)}</pre></div>" if env_text else "")

    body = (_back() + head(f"Compose: {e(slug)}", e(compose))
            + (f"<div class='top-note'>{note}</div>" if note else "")
            + f"<h2>Редактор docker-compose</h2><div class='card'>{save_form}</div>"
            + f"<h2>Дії зі стеком</h2><div class='card'>"
              + _apply_form(slug) + " " + _logs_form(slug) + " " + restart_form
              + "</div>"
            + env_html
            + f"<h2>Історія бекапів <span class='mut' style='font-size:12px'>({len(blist)})</span></h2>"
              f"<div class='card'>{btable}</div>")
    return page("Compose-редактор", body, active="/composer")


# ---------- маршрути: сторінки ----------
@router.get("/composer", response_class=HTMLResponse)
def composer_page(req: Request):
    g = _guard(req)
    if g:
        return g
    return _list_page()


@router.get("/composer/edit", response_class=HTMLResponse)
def composer_edit(req: Request, slug: str = ""):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    return _edit_page(rec["name"], _compose_path(rec))


@router.get("/composer/logs", response_class=HTMLResponse)
def composer_logs(req: Request, slug: str = ""):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    slug = rec["name"]
    compose = _compose_path(rec)
    ok, out = _dc(slug, compose, "logs", "--tail", "100", timeout=60)
    refresh = (f"<form class='inline' method='get' action='/composer/logs'>"
               f"<input type='hidden' name='slug' value='{e(slug)}'>"
               f"<button class='gray'>Оновити</button></form>")
    audit("compose_logs", slug)
    body = (_back() + head(f"Логи: {e(slug)}", "docker compose logs --tail=100")
            + refresh
            + f"<div class='card'><pre style='max-height:65vh;overflow:auto'>{e(out)}</pre></div>")
    return page("Логи compose", body, active="/composer")


# ---------- маршрути: дії ----------
@router.post("/composer/save")
def composer_save(req: Request, slug: str = Form(""), content: str = Form("")):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    slug = rec["name"]
    compose = _compose_path(rec)
    if len(content.encode("utf-8", errors="replace")) > MAX_UPLOAD:
        audit("compose_save_reject", f"{slug}: >{MAX_UPLOAD // 2**20} МБ")
        return _edit_page(slug, compose,
                          f"<span class='err'>Файл більший за {MAX_UPLOAD // 2**20} МБ "
                          f"— збереження відхилено.</span>")
    bak = _backup(slug, compose)  # бекап ЗАВЖДИ перед записом
    if bak is None:
        return _edit_page(slug, compose,
                          "<span class='err'>Не вдалося створити бекап — збереження відхилено "
                          "(бекап обовʼязковий перед кожним записом).</span>")
    try:
        compose.write_text(content)
    except OSError as ex:
        audit("compose_save_fail", f"{slug}: {ex}")
        return _edit_page(slug, compose,
                          f"<span class='err'>Помилка запису файлу: {e(str(ex)[:200])}</span>")
    ok, msg = _check_config(compose)
    if ok:
        audit("compose_save", f"{slug}: збережено, валідація ок, бекап {bak.name}")
        note = (f"<span class='ok'>Збережено. Валідація: {e(msg)}.</span> Застосувати зараз? "
                + _apply_form(slug, label="Застосувати зараз"))
    else:
        audit("compose_save", f"{slug}: збережено з помилками валідації, бекап {bak.name}")
        note = (f"<span class='err'><b>Файл записано, але валідація не пройшла.</b> "
                f"Виправте помилки ітеративно або відновіть бекап.</span><br>"
                + _restore_form(slug, bak.stem, bak.name, cls="danger")
                + f"<pre>{e(msg)}</pre>")
    return _edit_page(slug, compose, note)


@router.post("/composer/validate")
def composer_validate(req: Request, slug: str = Form(""), content: str = Form("")):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    slug = rec["name"]
    compose = _compose_path(rec)
    parts = []
    ok_yaml, msg_yaml = validate_compose(content)
    if ok_yaml:
        extra = f" <span class='mut'>{e(msg_yaml)}</span>" if msg_yaml else ""
        parts.append(f"<span class='ok'>YAML/структура: ок.{extra}</span>")
    else:
        parts.append(f"<span class='err'>YAML/структура: {e(msg_yaml)}</span>")
    tmp = compose.parent / f".{slug}.lh_validate.yml"
    ok_cfg, msg_cfg = False, "не виконано"
    try:
        tmp.write_text(content)
        ok_cfg, msg_cfg = _check_config(tmp)
    except OSError as ex:
        msg_cfg = f"не вдалося записати тимчасовий файл: {ex}"
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    if ok_cfg:
        parts.append("<span class='ok'>docker compose config: ок.</span>")
    else:
        parts.append(f"<span class='err'>docker compose config:</span><pre>{e(msg_cfg)}</pre>")
    audit("compose_validate", f"{slug}: {'ok' if ok_yaml and ok_cfg else 'fail'}")
    note = "<b>Перевірка (без запису):</b><br>" + "<br>".join(parts)
    return _edit_page(slug, compose, note)


@router.post("/composer/apply")
def composer_apply(req: Request, slug: str = Form("")):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    slug = rec["name"]
    compose = _compose_path(rec)
    log = [f"[{_now()}] $ docker compose -p {slug} -f {compose} up -d (таймаут 300 с)"]
    ok, out = _dc(slug, compose, "up", "-d", timeout=APPLY_TIMEOUT)
    log.append(out[-2500:])
    time.sleep(5)
    running = _running_ok(slug)
    log.append(f"[{_now()}] перевірка через 5 с: "
               + ("усі контейнери running" if running else "контейнери НЕ running"))
    audit("compose_apply",
          f"{slug}: {'ок' if ok and running else ('запущено, але не running' if ok else 'помилка')}")
    if running:
        cls, verdict = "ok", "Застосовано: усі контейнери running."
    elif ok:
        cls, verdict = "err", ("Команда завершилась, але контейнери НЕ running. Авто-відкат "
                               "НЕ виконується (його робить розділ «Безпечні оновлення») — "
                               "дивіться «Логи» або виправте compose.")
    else:
        cls, verdict = "err", ("docker compose up -d завершився з помилкою. Авто-відкат "
                               "НЕ виконується — дивіться вивід нижче.")
    note = (f"<b>Застосування «{e(slug)}»:</b> <span class='{cls}'>{verdict}</span>"
            f"<pre>{e(chr(10).join(log))[-4000:]}</pre>")
    return _edit_page(slug, compose, note)


@router.post("/composer/restart")
def composer_restart(req: Request, slug: str = Form("")):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    slug = rec["name"]
    compose = _compose_path(rec)
    ok, out = _dc(slug, compose, "restart", timeout=180)
    audit("compose_restart", f"{slug}: {'ok' if ok else 'fail'}")
    cls = "ok" if ok else "err"
    note = (f"<b>Перезапуск «{e(slug)}»:</b> <span class='{cls}'>"
            f"{'виконано.' if ok else 'помилка.'}</span><pre>{e(out)[-3000:]}</pre>")
    return _edit_page(slug, compose, note)


@router.post("/composer/restore")
def composer_restore(req: Request, slug: str = Form(""), ts: str = Form("")):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    slug = rec["name"]
    compose = _compose_path(rec)
    ts = ts.strip()
    if not TS_RE.match(ts):
        audit("compose_restore_reject", f"{slug}: {ts[:40]}")
        return _edit_page(slug, compose, "<span class='err'>Некоректна мітка часу бекапу.</span>")
    src = BACKUPS_DIR / slug / f"{ts}.yml"
    if not src.is_file():
        return _edit_page(slug, compose, f"<span class='err'>Бекап {e(ts)}.yml не знайдено.</span>")
    log = [f"[{_now()}] відновлення «{slug}» з бекапу {src.name}"]
    bak = _backup(slug, compose)  # бекап поточного перед відновленням
    log.append(f"поточний стан збережено: {bak.name if bak else 'НЕ вдалося'}")
    try:
        shutil.copy2(src, compose)
        log.append(f"записано: {compose}")
    except OSError as ex:
        audit("compose_restore_fail", f"{slug}: {ex}")
        return _edit_page(slug, compose,
                          f"<span class='err'>Помилка відновлення: {e(str(ex)[:200])}</span>")
    ok, msg = _check_config(compose)
    log.append(f"валідація: {msg}")
    if ok:
        aok, out = _dc(slug, compose, "up", "-d", timeout=APPLY_TIMEOUT)
        log.append(f"apply: {out[-1500:]}")
        time.sleep(5)
        running = _running_ok(slug)
        log.append("стан через 5 с: " + ("running" if running else "НЕ running"))
        verdict = ("<span class='ok'>Відновлено та застосовано.</span>" if running else
                   "<span class='err'>Відновлено, apply виконано, але контейнери НЕ running.</span>")
        audit("compose_restore", f"{slug}: з {src.name}, running={running}")
    else:
        verdict = "<span class='err'>Відновлено, але валідація не пройшла (apply не виконано).</span>"
        audit("compose_restore", f"{slug}: з {src.name}, валідація fail")
    note = (f"<b>Відновлення «{e(slug)}»:</b> {verdict}"
            f"<pre>{e(chr(10).join(log))[-4000:]}</pre>")
    return _edit_page(slug, compose, note)
