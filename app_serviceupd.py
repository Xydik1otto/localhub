#!/usr/bin/env python3
"""LocalHub v2 — безпечні оновлення сервісів: снапшот compose/.env, відкат, check-all."""
import json, re, shutil, subprocess, threading, time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DATA, audit, e, head, page, session_ok, set_ip
from app_installer import (INFRA_DIR, INSTALLS_DIR, INDEX_FILE, NAME_RE,
                           _load_index, validate_compose)

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

VERSIONS_FILE = DATA / "service_versions.json"
SNAPSHOTS_DIR = DATA / "service_snapshots"
DOCKER_TIMEOUT = 300

STATUS_BADGE = {"running": "ok", "stopped": "warn"}
STATUS_TXT = {"running": "running", "stopped": "stopped"}


# ---------- versions.json ----------
def _load_versions():
    try:
        d = json.loads(VERSIONS_FILE.read_text())
    except Exception:
        d = {}
    return d if isinstance(d, dict) else {}


def _save_versions(d):
    VERSIONS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1))


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- docker helpers ----------
def _dc(slug, compose, *args, timeout=DOCKER_TIMEOUT):
    """docker compose -p <slug> -f <compose> args -> (ok, output)."""
    try:
        p = subprocess.run(["docker", "compose", "-p", slug, "-f", str(compose), *args],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"timeout {timeout}с"
    except FileNotFoundError:
        return False, "docker недоступний"
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    return p.returncode == 0, (out or f"код вихода {p.returncode}")


def _docker(*args, timeout=30):
    try:
        p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
        return p.stdout.strip() if p.returncode == 0 else ""
    except Exception:
        return ""


def _first_container(slug):
    out = _docker("ps", "-q", "--filter", f"label=com.docker.compose.project={slug}")
    return out.splitlines()[0].strip() if out else ""


def _current_image(slug):
    cid = _first_container(slug)
    if not cid:
        return ""
    return _docker("inspect", "--format", "{{.Config.Image}}", cid, timeout=15)


def _running_ok(slug):
    """Усі контейнери проєкту running і їх більше нуля."""
    out = _docker("ps", "-a", "--filter", f"label=com.docker.compose.project={slug}",
                  "--format", "{{.State}}", timeout=20)
    states = [l.strip() for l in out.splitlines() if l.strip()]
    return bool(states) and all(s == "running" for s in states)


def _service_status(slug):
    if _first_container(slug):
        return "running"
    if _docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={slug}", timeout=20):
        return "stopped"
    return ""


# ---------- compose / снапшоти ----------
def _compose_path(rec):
    p = rec.get("compose_path") or ""
    if p and Path(p).is_file():
        return Path(p)
    for cand in (INFRA_DIR / rec["name"] / "compose.yaml", INSTALLS_DIR / rec["name"] / "compose.yaml"):
        if cand.is_file():
            return cand
    return None


def _make_snapshot(slug, compose, image_tag):
    """Копію compose.yaml + .env (+ image.txt) у DATA/service_snapshots/<slug>/<ts>/. -> Path | None"""
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    d = SNAPSHOTS_DIR / slug / ts
    try:
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy2(compose, d / "compose.yaml")
        env = compose.parent / ".env"
        if env.is_file():
            shutil.copy2(env, d / ".env")
        (d / "image.txt").write_text(image_tag or "")
        (d / "meta.json").write_text(json.dumps(
            {"slug": slug, "ts": ts, "image": image_tag or "",
             "compose": str(compose), "date": _now_iso()}, ensure_ascii=False, indent=1))
    except OSError as ex:
        audit("service_snapshot_fail", f"{slug}: {ex}")
        return None
    return d


def _latest_snapshot(slug):
    snaps = sorted((p for p in (SNAPSHOTS_DIR / slug).glob("*") if p.is_dir()), reverse=True)
    return snaps[0] if snaps else None


def _restore_snapshot(slug, snap):
    """Повернути compose.yaml/.env з снапшота в робочу папку (infra + installs)."""
    src = snap / "compose.yaml"
    if not src.is_file():
        return False, f"у снапшоті {snap.name} немає compose.yaml"
    try:
        for base in (INFRA_DIR / slug, INSTALLS_DIR / slug):
            base.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, base / "compose.yaml")
            env = snap / ".env"
            if env.is_file():
                shutil.copy2(env, base / ".env")
    except OSError as ex:
        return False, str(ex)[:200]
    return True, str(snap)


def _all_images_digests():
    out = _docker("images", "--digests", "--format", "{{.Repository}}:{{.Tag}} {{.Digest}}", timeout=60)
    return {l.strip() for l in out.splitlines() if l.strip()}


# ---------- оновлення ----------
def _do_update(slug, note=""):
    idx = {x.get("name"): x for x in _load_index()}
    rec = idx.get(slug)
    if not rec:
        return False, "Сервіс не знайдено в індексі встановлень."
    compose = _compose_path(rec)
    if compose is None:
        return False, "compose.yaml для сервісу не знайдено."

    versions = _load_versions()
    vrec = versions.get(slug) or {}
    old_image = _current_image(slug) or (vrec.get("image_tag") or "")

    # 1) поточний образ у history
    entry = {"date": _now_iso(), "tag": old_image,
             "note": (note or "").strip()[:200]}
    vrec.setdefault("history", []).append(entry)

    # 2) снапшот compose + env
    snap = _make_snapshot(slug, compose, old_image)
    if snap is None:
        versions[slug] = vrec
        _save_versions(versions)
        return False, "Не вдалося створити снапшот — оновлення скасовано."

    log = [f"[{_now_iso()}] снапшот: {snap}",
           f"[{_now_iso()}] попередній образ: {old_image or '(невідомо)'}",
           f"[{_now_iso()}] $ docker compose -p {slug} pull"]
    ok, out = _dc(slug, compose, "pull")
    log.append(out[-1500:])
    if not ok:
        log.append("pull не вдався — оновлення перервано, зміни не застосовано.")
        versions[slug] = vrec
        _save_versions(versions)
        audit("service_update_fail", f"{slug}: pull fail")
        return False, "\n".join(log)

    log.append(f"[{_now_iso()}] $ docker compose -p {slug} up -d")
    ok, out = _dc(slug, compose, "up", "-d")
    log.append(out[-1500:])
    time.sleep(5)
    if not _running_ok(slug):
        # АВТОВІДКАТ
        log.append(f"[{_now_iso()}] контейнер(и) не running після up — АВТОВІДКАТ")
        _dc(slug, compose, "down")
        rok, rmsg = _restore_snapshot(slug, snap)
        if rok:
            ok2, out2 = _dc(slug, snap / "compose.yaml", "up", "-d")
            log.append(f"[{_now_iso()}] відкат: compose відновлено з {rmsg}")
            log.append(out2[-800:])
        else:
            log.append(f"[{_now_iso()}] помилка відкату: {rmsg}")
        versions[slug] = vrec
        _save_versions(versions)
        audit("service_rollback", f"{slug}: авто-відкат після невдалого оновлення")
        return False, "\n".join(log) + "\nОновлення не вдалося, відкат виконано."

    new_image = _current_image(slug) or old_image
    vrec["image_tag"] = new_image
    vrec["updated_at"] = _now_iso()
    versions[slug] = vrec
    _save_versions(versions)
    audit("service_update", f"{slug}: {old_image or '?'} -> {new_image}")
    log.append(f"[{_now_iso()}] оновлено: {old_image or '?'} -> {new_image}")
    return True, "\n".join(log)


def _do_rollback(slug):
    idx = {x.get("name"): x for x in _load_index()}
    if slug not in idx:
        return False, "Сервіс не знайдено в індексі встановлень."
    snap = _latest_snapshot(slug)
    if snap is None:
        return False, "Снапшотів для цього сервісу немає — відкат неможливий."
    versions = _load_versions()
    vrec = versions.get(slug) or {}
    hist = vrec.get("history") or []
    prev_tag = (hist[-1].get("tag") if hist else "") or ""
    try:
        prev_tag = (snap / "image.txt").read_text().strip() or prev_tag
    except OSError:
        pass

    log = [f"[{_now_iso()}] відкат «{slug}» до образу {prev_tag or '(невідомо)'} зі снапшота {snap.name}"]
    if not (snap / "compose.yaml").is_file():
        return False, "У снапшоті немає compose.yaml — відкат неможливий."
    _dc(slug, _compose_path(idx[slug]) or (snap / "compose.yaml"), "down")
    rok, rmsg = _restore_snapshot(slug, snap)
    if not rok:
        return False, f"Не вдалося відновити файли: {rmsg}"
    log.append(f"файли відновлено з {rmsg}")
    ok, out = _dc(slug, snap / "compose.yaml", "up", "-d")
    log.append(out[-1200:])
    time.sleep(5)
    state = "running" if _running_ok(slug) else "NOT running"
    log.append(f"стан після відкату: {state}")

    entry = {"date": _now_iso(), "tag": prev_tag, "note": "відкат"}
    vrec.setdefault("history", []).append(entry)
    vrec["image_tag"] = prev_tag
    vrec["updated_at"] = _now_iso()
    versions[slug] = vrec
    _save_versions(versions)
    audit("service_rollback" if ok else "service_rollback_fail",
          f"{slug}: до {prev_tag or '?'} ({state})")
    return ok, "\n".join(log)


def _do_check_all():
    idx = [x for x in _load_index()]
    if not idx:
        return "Сервісів в індексі встановлень немає."
    lines = []
    updated_total = 0
    for rec in idx:
        slug = rec.get("name") or ""
        compose = _compose_path(rec)
        if not compose or not compose.is_file():
            lines.append(f"{slug}: compose не знайдено — пропущено")
            continue
        before = _all_images_digests()
        ok, out = _dc(slug, compose, "pull", "--quiet")
        after = _all_images_digests()
        if not ok:
            lines.append(f"{slug}: pull не вдався ({out[-120:]})")
            continue
        fresh = len(after - before)
        updated_total += fresh
        if fresh:
            lines.append(f"{slug}: pull виконано, {fresh} образ(ів) оновлено на диску — "
                         "перезапусти зміни через «Оновити»")
        else:
            lines.append(f"{slug}: pull виконано, нових образів немає")
    audit("service_check_all", f"{len(idx)} сервісів, {updated_total} нових образів")
    return ("<b>Перевірка оновлень:</b> pull виконано для всіх сервісів, "
            f"нових образів: {updated_total}. Перезапусти зміни через «Оновити».<pre>"
            + e("\n".join(lines)) + "</pre>")


# ---------- фоновий авточек ----------
CHECK_INTERVAL = 45 * 60         # тик раз на 45 хв — щоб нічне вікно не промахнулось
AUTO_KEY = "_auto"               # метадані автозапуску — у вкладеному ключі, окремо від slug-ів

_BG_STARTED = False
_BG_LOCK = threading.Lock()


def _start_bg():
    """Запуск демона автоперевірки оновлень (один раз на процес)."""
    global _BG_STARTED
    with _BG_LOCK:
        if _BG_STARTED:
            return
        _BG_STARTED = True
    threading.Thread(target=_bg_loop, daemon=True).start()


def _bg_loop():
    while True:
        try:
            _auto_tick()
        except Exception as ex:   # тик мусить пережити будь-який збій
            try:
                audit("serviceupd_auto_err", repr(ex)[:200])
            except Exception:
                pass
        time.sleep(CHECK_INTERVAL)


def _auto_tick():
    """Один тик автоперевірки: вночі (4:00–6:59), раз на добу, за живого docker."""
    if not (4 <= time.localtime().tm_hour <= 6):
        return                        # вдень не смикати
    versions = _load_versions()
    meta = versions.get(AUTO_KEY) or {}
    last = meta.get("last") or versions.get("auto_last") or ""
    if last:
        try:                          # не частіше ніж раз на 20 год
            if (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() < 20 * 3600:
                return
        except (ValueError, TypeError):
            pass
    if not _docker("info", timeout=30):
        audit("serviceupd_autock", "docker недоступний")
        return
    out = _do_check_all()
    audit("serviceupd_auto", out[:120])
    meta["last"] = _now_iso()
    # чистий текст без тегів — для показу на сторінці
    meta["result"] = re.sub(r"<[^>]*>", " ", out)[:400]
    versions[AUTO_KEY] = meta
    _save_versions(versions)


# ---------- сторінка ----------
def _render(note=""):
    idx = _load_index()
    versions = _load_versions()
    rows = ""
    for rec in idx:
        slug = rec.get("name") or ""
        vrec = versions.get(slug) or {}
        image = _current_image(slug) or (vrec.get("image_tag") or "—")
        status = _service_status(slug) or "—"
        badge = STATUS_BADGE.get(status, "")
        updated = (vrec.get("updated_at") or "")[:19].replace("T", " ") or "—"
        hist = vrec.get("history") or []
        hist_tip = " ; ".join(f"{h.get('date', '')[:19]} {h.get('tag', '')}" for h in hist[-3:])
        acts = (f"<form class='inline' method='post' action='/service-updates/update'>"
                f"<input type='hidden' name='slug' value='{e(slug)}'>"
                f"<input name='note' placeholder='нотатка (опційно)' maxlength='200' style='width:170px'>"
                f"<button data-tip='Снапшот + pull + up -d; авто-відкат, якщо контейнер не піднявся'>"
                f"Оновити</button></form> "
                f"<form class='inline' method='post' action='/service-updates/rollback'>"
                f"<input type='hidden' name='slug' value='{e(slug)}'>"
                f"<button class='gray' data-tip='Останній снапшот: compose + образ'>Відкатити</button></form>")
        rows += (f"<tr><td><b>{e(slug)}</b></td>"
                 f"<td style='font-size:12px'><code>{e(image)}</code></td>"
                 f"<td><span class='badge {badge}'>{e(STATUS_TXT.get(status, status))}</span></td>"
                 f"<td class='mut'>{e(updated)}<br>"
                 f"<span style='font-size:11.5px' data-tip='{e('Історія: ' + hist_tip if hist_tip else 'Історії ще немає')}'>"
                 f"записів: {len(hist)}</span></td>"
                 f"<td>{acts}</td></tr>")
    if not rows:
        rows = "<tr><td colspan='5' class='mut'>У індексі встановлень немає сервісів — встановіть їх у розділі «Встановлення».</td></tr>"
    snap_count = len([p for p in SNAPSHOTS_DIR.glob("*/*") if p.is_dir()])
    # останній автозапуск фонової перевірки — показуємо лише коли є сервіси
    auto_line = ""
    if idx:
        _am = versions.get(AUTO_KEY) or {}
        auto_when = ((_am.get("last") or versions.get("auto_last") or "")[:19].replace("T", " ") or "ще не запускався")
        auto_line = ("<p class='mut' style='font-size:12px'>Автоперевірка фоном: раз на 6 год, "
                     f"лише вночі (4:00–6:59) — останній автозапуск: {e(auto_when)}.</p>")
    body = (head("Безпечні оновлення сервісів",
                 "Оновлення docker-сервісів з compose-снапшотом, журналом версій та автоматичним відкатом")
            + (f"<div class='top-note'>{note}</div>" if note else "")
            + "<h2>Встановлені сервіси</h2><div class='card'><table>"
              "<tr><th>Назва</th><th>Поточний образ</th><th>Статус</th>"
              "<th>Останнє оновлення</th><th>Дії</th></tr>"
              + rows + "</table></div>"
            + "<h2>Перевірити оновлення всіх</h2><div class='card'>"
              "<form method='post' action='/service-updates/check-all'>"
              "<button>Перевірити оновлення всіх (pull --quiet)</button> "
              f"<span class='mut'>снапшотів у сховищі: {snap_count}</span></form>"
              + auto_line +
              "<p class='mut' style='font-size:12px'>Порівняння за docker images --digests: "
              "якщо після pull з'явилися нові дайджести — їх буде пораховано; "
              "застосування змін — кнопкою «Оновити» біля сервісу.</p></div>")
    return page("Безпечні оновлення", body, active="/service-updates")


# ---------- маршрути ----------
@router.get("/service-updates", response_class=HTMLResponse)
def service_updates_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    _start_bg()                   # демон автоперевірки — раз на процес
    return _render()


@router.post("/service-updates/update")
def service_updates_update(req: Request, slug: str = Form(""), note: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    safe = slug.strip()
    if not NAME_RE.match(safe):
        audit("service_update_reject", slug[:60])
        return _render("<span class='err'>Некоректна назва сервісу.</span>")
    ok, msg = _do_update(safe, note)
    if ok:
        return _render(f"<b>Оновлення «{e(safe)}» виконано:</b><pre>{e(str(msg)[-4000:])}</pre>")
    return _render(f"<b>Оновлення «{e(safe)}»:</b> "
                   f"<span class='err'>{'Оновлення не вдалося, відкат виконано.' if 'АВТОВІДКАТ' in str(msg) else 'помилка.'}</span>"
                   f"<pre>{e(str(msg)[-4000:])}</pre>")


@router.post("/service-updates/rollback")
def service_updates_rollback(req: Request, slug: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    safe = slug.strip()
    if not NAME_RE.match(safe):
        audit("service_rollback_reject", slug[:60])
        return _render("<span class='err'>Некоректна назва сервісу.</span>")
    ok, msg = _do_rollback(safe)
    cls = "ok" if ok else "err"
    return _render(f"<b>Відкат «{e(safe)}»:</b> <span class='{cls}'>"
                   f"{'виконано.' if ok else 'помилка.'}</span><pre>{e(str(msg)[-4000:])}</pre>")


@router.post("/service-updates/check-all")
def service_updates_check_all(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    return _render(_do_check_all())
