#!/usr/bin/env python3
"""LocalHub v2 — оновлення панелі з GitHub Releases.

Секції:
  • поточна версія панелі (PANEL_VERSION з common, реекспорт app_update.APP_VERSION);
  • налаштування у DATA/release_settings.json: repo (user/name), канал, автооновлення
    (auto: on/off, auto_window: '03:30-05:30', auto_interval: годин між перевірками);
  • фонова перевірка (тред-демон, старт разом із першим відкриттям сторінки
    панел-оновлень): раз на auto_interval годин тягне GitHub API
    api.github.com/repos/{repo}/releases/latest і оновлює DATA/release_check.json;
  • статус-бар (common.page) читає release_check.json і, якщо є новіший реліз,
    показує маленький попап «Оновити / Пізніше» (Пізніше — на 24 год через localStorage);
  • автооновлення: якщо auto=on і зараз у нічному вікні — скачує archive {tag}.tar.gz,
    розпаковує, копіює *.py у ~/localhub/ (data/ і venv/ не чіпаються) і, якщо й надалі
    нічого не зайнято (pull/bench/датасети, інференс Ollama), перезапускає процес (execv);
  • кнопка «Перевірити» -> POST /updates/panel/check; «Оновити» -> POST /updates/panel/apply;
    «Рестарт» -> POST /updates/panel/restart.

Все graceful: без мережі — повідомлення, жодних небезпечних дій поза вікном.
"""
import importlib, json, os, re, shutil, sys, tarfile, tempfile, threading, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from common import (DATA, audit, e, head, ollama_api, page, session_ok, set_ip)

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

try:
    from app_update import APP_VERSION
except Exception:      # pragma: no cover — app_update відсутній/зламаний
    APP_VERSION = "dev"

SETTINGS_FILE = DATA / "release_settings.json"
STATE_FILE = DATA / "release_check.json"
APP_DIR = Path.home() / "localhub"
DEFAULT_REPO = "Xydik1otto/localhub"
REPO_RE = re.compile(r"^[\w.\-]+/[\w.\-]+$")
TAG_RE = re.compile(r"^[\w.\-]+$")
WIN_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})$")
SKIP_DIRS = {"data", "venv", ".venv", "venv-old", "__pycache__", ".git", "node_modules"}
UA = "LocalHub-panel"

# мітка NAV: реєструємо переклад у власному модулі, щоб не чіпати common.py / i18n.py
try:
    import i18n as _i18n_mod
    _i18n_mod.T.setdefault("/updates/panel", {
        "uk": "Оновлення панелі", "en": "Panel updates", "zh": "面板更新",
        "hi": "पैनल अपडेट", "es": "Actualiz. del panel", "fr": "MàJ du panneau",
        "ar": "تحديث اللوحة", "pt": "Atualiz. do painel", "de": "Panel-Updates",
        "ja": "パネル更新"})
except Exception:
    pass


# ---------- settings / state ----------
def _load_settings() -> dict:
    d = {"repo": DEFAULT_REPO, "channel": "stable", "auto": "off",
         "auto_window": "03:30-05:30", "auto_interval": 6}
    try:
        raw = json.loads(SETTINGS_FILE.read_text())
        if isinstance(raw, dict):
            d.update({k: raw.get(k, d[k]) for k in d})
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return d


def _save_settings(d: dict):
    try:
        SETTINGS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    except OSError:
        pass


def _load_state() -> dict:
    try:
        d = json.loads(STATE_FILE.read_text())
        if isinstance(d, dict):
            return d
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return {}


def _save_state(d: dict):
    try:
        STATE_FILE.write_text(json.dumps(d, ensure_ascii=False))
    except OSError:
        pass


# ---------- GitHub ----------
def _fetch_release(repo: str) -> dict:
    """Останній реліз з GitHub API (UA header, timeout 10) або {'err': …}."""
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = _Req(url, headers={"User-Agent": UA,
                             "Accept": "application/vnd.github+json"})
    try:
        with _urlopen(req, timeout=10) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as ex:
        return {"err": str(ex)[:200]}
    return {"tag_name": str(d.get("tag_name", "")).strip(),
            "name": str(d.get("name", "")).strip(),
            "published_at": str(d.get("published_at", "")).strip(),
            "body": str(d.get("body", ""))}


def _vparts(v: str) -> list:
    """'v0.2.1' -> [0, 2, 1] — числові частини, нестабільні парти = 0."""
    v = str(v).strip().lstrip("vV")
    parts = []
    for p in v.split("."):
        m = re.match(r"\d+", p)
        parts.append(int(m.group(0)) if m else 0)
    return parts or [0]


def _is_newer(tag: str) -> bool:
    return _vparts(tag) > _vparts(APP_VERSION)


def _apply_tag(repo: str, tag: str):
    """Скачати archive {tag}.tar.gz, розпакувати, скопіювати *.py у ~/localhub/."""
    tmp = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    work = tmp / f"lh_release_{int(time.time())}"
    src = work / "src"
    tgz = work / "release.tar.gz"
    work.mkdir(parents=True, exist_ok=True)
    try:
        url = f"https://github.com/{repo}/archive/{tag}.tar.gz"
        req = _Req(url, headers={"User-Agent": UA})
        with _urlopen(req, timeout=120) as r, tgz.open("wb") as f:
            shutil.copyfileobj(r, f)
        with tarfile.open(tgz, "r:gz") as tf:
            try:
                tf.extractall(src, filter="data")
            except TypeError:            # старий Python без filter=
                tf.extractall(src)
        # GitHub-архів містить один корінь localhub-{tag}: якщо всередині рівно
        # одна папка і main.py у корені архіву немає — копіюємо з цієї папки.
        top = [p for p in src.iterdir() if p.is_dir()]
        if len(top) == 1 and not (src / "main.py").exists():
            src = top[0]
        n = 0
        for py in src.rglob("*.py"):
            rel = py.relative_to(src)
            if any(part in SKIP_DIRS for part in rel.parts[:-1]):
                continue
            dest = APP_DIR / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(py, dest)
            n += 1
        # шрифти інтерфейсу (*.woff2): *.py-цикл їх не переносить
        fdir = APP_DIR / "fonts"
        for w2 in src.glob("fonts/*.woff2"):
            fdir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(w2, fdir / w2.name)
            n += 1
        return n, ""
    except Exception as ex:
        return 0, str(ex)[:300]
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------- автооновлення: вікно / зайнятість / фон ----------
def _win_ok(spec: str) -> bool:
    """Перевірка формату вікна '03:30-05:30' (без прив'язки до поточного часу)."""
    m = WIN_RE.match((spec or "").strip())
    if not m:
        return False
    h1, m1, h2, m2 = map(int, m.groups())
    return h1 < 24 and h2 < 24 and m1 < 60 and m2 < 60


def _in_window(spec: str) -> bool:
    """Чи поточний час усередині вікна (підтримує перехід через північ)."""
    m = WIN_RE.match((spec or "").strip())
    if not m:
        return False
    h1, m1, h2, m2 = map(int, m.groups())
    a, b = h1 * 60 + m1, h2 * 60 + m2
    now = datetime.now().hour * 60 + datetime.now().minute
    return a <= now < b if a <= b else (now >= a or now < b)


def _busy() -> bool:
    """Чи панель/сервер зараз чимось зайняті: фонові job-и або інференс Ollama."""
    idle = {"done", "error", "cancelled", "cancel", "canceled", "failed",
            "завершено", "помилка"}
    for modname, attr in (("app_models", "pull_jobs"), ("app_bench", "BENCH_JOBS"),
                          ("app_datasets", "ds_jobs")):
        try:
            d = getattr(importlib.import_module(modname), attr, {})
            for j in d.values():
                if isinstance(j, dict) and str(j.get("status", "")).lower() not in idle:
                    return True
        except Exception:
            pass
    try:
        req = _Req(f"{ollama_api}/api/ps", headers={"User-Agent": UA})
        with _urlopen(req, timeout=3) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
            if d.get("models"):
                return True
    except Exception:
        pass
    return False


_BG_STARTED = False
_BG_LOCK = threading.Lock()


def _start_bg():
    """Запуск демона перевірки (один раз на процес)."""
    global _BG_STARTED
    with _BG_LOCK:
        if _BG_STARTED:
            return
        _BG_STARTED = True
    threading.Thread(target=_bg_loop, daemon=True).start()


def _bg_loop():
    while True:
        time.sleep(900)               # 15 хв між тиками
        try:
            _bg_tick()
        except Exception:
            pass


def _bg_tick():
    st = _load_settings()
    repo = st.get("repo", "")
    if not REPO_RE.match(repo):
        return
    last = _load_state()
    interval_h = max(1, int(st.get("auto_interval", 6) or 6))
    if time.time() - float(last.get("ts", 0) or 0) < interval_h * 3600:
        return                        # ще не час наступної перевірки
    rel = _fetch_release(repo)
    if rel.get("err"):
        last["err"] = rel["err"]
        _save_state(last)
        return
    tag = rel.get("tag_name", "")
    newer = _is_newer(tag) if tag else False
    last = {"repo": repo, "tag_name": tag, "name": rel.get("name", ""),
            "published_at": rel.get("published_at", ""), "body": rel.get("body", ""),
            "newer": newer, "ts": int(time.time()),
            "checked": datetime.now(timezone.utc).strftime("%d.%m %H:%M UTC")}
    _save_state(last)
    audit("release_autock", f"{repo} -> {tag} ({'новіша' if newer else 'актуальна'})")
    if not newer or st.get("auto") != "on":
        return
    if not _in_window(st.get("auto_window", "")):
        return
    if _busy():
        audit("release_auto_skip", "зайнято — переношу на наступний тик")
        return
    n, err = _apply_tag(repo, tag)
    if err:
        audit("release_auto_fail", f"{tag}: {err[:120]}")
        return
    audit("release_auto_applied", f"{tag}: {n} файлів, готую рестарт")
    time.sleep(5)
    if not _busy():
        os.execv(sys.executable, [sys.executable] + sys.argv)  # noqa: S606 — навмисний рестарт


# ---------- сторінка ----------
@router.get("/updates/panel", response_class=HTMLResponse)
def panel(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    _start_bg()
    st = _load_settings()
    last = _load_state()
    q = req.url.query

    note = ""
    if "applied" in q:
        note += ("<div class='top-note ok'><b>Оновлення скопійовано — "
                 "потрібен рестарт панелі.</b></div>")
    if "autosaved" in q:
        note += ("<div class='top-note ok'><b>Налаштування автооновлення "
                 "збережено.</b></div>")
    if "err=norepo" in q:
        note += ("<div class='top-note'><span class='err'>Вкажи репозиторій "
                 "user/name (наприклад <code>myuser/localhub</code>).</span></div>")
    elif "err=net" in q:
        note += ("<div class='top-note'><span class='err'>GitHub недоступний або "
                 f"репозиторій не знайдено: {e(last.get('err', ''))}</span></div>")
    elif "err=apply" in q:
        note += ("<div class='top-note'><span class='err'>Помилка оновлення: "
                 f"{e(last.get('err', ''))}</span></div>")
    elif "err=window" in q:
        note += ("<div class='top-note'><span class='err'>Формат вікна: "
                 "<code>03:30-05:30</code>.</span></div>")

    auto_badge = ("<span class='badge ok'>увімкнено</span>" if st["auto"] == "on"
                  else "<span class='badge'>вимкнено</span>")
    info = "<div class='card'>" + "".join([
        f"<div class='kv'><span>Поточна версія панелі</span><b>{e(APP_VERSION)}</b></div>",
        f"<div class='kv'><span>Репозиторій</span>"
        f"<span><code>{e(st['repo'])}</code></span></div>",
        f"<div class='kv'><span>Канал</span><span class='badge'>{e(st['channel'])}</span></div>",
        f"<div class='kv'><span>Автооновлення</span><span>{auto_badge} "
        f"<span class='mut'>{e(st['auto_window'])} · раз на "
        f"{e(str(st['auto_interval']))} год</span></span></div>",
    ]) + "</div>"

    form = f"""
<div class='card'><form method='post' action='/updates/panel/check'>
<div class='row'>
<input name='repo' placeholder='user/name (наприклад myuser/localhub)'
       value='{e(st["repo"])}' maxlength='80' style='flex:1;min-width:220px'>
<button>Перевірити оновлення</button>
</div></form></div>"""

    auto_form = f"""
<div class='card'><form method='post' action='/updates/panel/auto'>
<div class='row'>
<select name='auto' style='min-width:130px'>
<option value='off'{' selected' if st['auto'] != 'on' else ''}>Вимкнено</option>
<option value='on'{' selected' if st['auto'] == 'on' else ''}>Увімкнено</option>
</select>
<input name='auto_window' placeholder='03:30-05:30' value='{e(st["auto_window"])}'
       maxlength='16' style='min-width:150px' data-tip='Нічне вікно: з та до (HH:MM)'>
<input name='auto_interval' type='number' min='1' max='48' value='{e(str(st["auto_interval"]))}'
       style='min-width:90px' data-tip='Інтервал фонової перевірки, годин'>
<button>Зберегти</button>
</div>
<p class='mut' style='margin:8px 0 0'>У вікні панель сама встановить новий реліз і
перезапуститься — але тільки якщо ніщо не зайняте: активні pull/бенчмарки/датасети
або інференс Ollama. Поза вікном — лише перевірка і попап у статус-барі.</p>
</form></div>"""

    result = ""
    if last and last.get("tag_name"):
        newer = bool(last.get("newer"))
        badge = ("<span class='badge warn'>Доступне оновлення</span>" if newer
                 else "<span class='badge ok'>актуальна версія</span>")
        when = last.get("checked", "")
        pub = last.get("published_at", "").replace("T", " ")[:16] or "—"
        apply_btn = ""
        if newer:
            tag_h = e(last["tag_name"])
            apply_btn = (f"<form class='inline' method='post' action='/updates/panel/apply'>"
                         f"<input type='hidden' name='tag' value='{tag_h}'>"
                         f"<button data-tip='Скачає {tag_h} і скопіює "
                         f"*.py у ~/localhub/ (data/ і venv/ не чіпає)'>Оновити</button></form>")
        result = (f"<h2>Останній реліз <span class='mut' style='font-size:12px'>"
                  f"перевірено {e(when)}</span></h2>"
                  "<div class='card'>"
                  f"<div class='kv'><span>Версія (tag)</span><b>{e(last['tag_name'])}</b></div>"
                  f"<div class='kv'><span>Назва</span><span>{e(last.get('name') or '—')}</span></div>"
                  f"<div class='kv'><span>Опубліковано</span><span class='mut'>{e(pub)}</span></div>"
                  f"<div class='kv'><span>Стан</span><span>{badge} {apply_btn}</span></div>"
                  f"<p class='mut' style='margin:8px 0 2px'>Release notes:</p>"
                  f"<pre>{e(last.get('body') or '—')}</pre></div>")

    howto = """
<details><summary class='mut' style='cursor:pointer'>Як створити реліз (git-інструкція)</summary>
<pre># 1. Підніміть версію у common.py (PANEL_VERSION = "0.3")
# 2. Зафіксуйте та поставте тег:
git add -A && git commit -m "release v0.3"
git tag v0.3
git push origin main --tags

# 3. На GitHub: Releases -> Draft new release -> оберіть тег v0.3 -> Publish.
#    (Або CLI: gh release create v0.3 --title "v0.3 (stable)" --notes "…")

# Панель тягне releases/latest звідти і скачує
# https://github.com/user/name/archive/v0.3.tar.gz</pre>
<p class='mut'>У архіві мають бути *.py файли проєкту; <code>data/</code> та
<code>venv/</code> на сервері не перезаписуються.</p></details>"""

    restart = ""
    if "applied" in q:
        restart = ("<h2>Рестарт</h2><div class='card'>"
                   "<form method='post' action='/updates/panel/restart'>"
                   "<button class='danger' data-tip='os.execv: процес панелі "
                   "перезапуститься, сторінка перепідключиться'>Рестартувати панель</button> "
                   "<span class='mut'>Після рестарту оновлена версія стане активною."
                   "</span></form></div>")

    body = (head("Оновлення панелі", "Перевірка та встановлення релізів панелі з GitHub Releases")
            + note + info + "<h2>Перевірка</h2>" + form + result
            + "<h2>Автооновлення</h2>" + auto_form + restart
            + "<h2>Як створити реліз</h2><div class='card'>" + howto + "</div>")
    return page("Оновлення панелі", body, "/updates/panel")


@router.get("/updates/panel/state")
def panel_state(req: Request):
    """JSON для статус-бара/попапа (викликається з кожної сторінки)."""
    if not session_ok(req):
        return JSONResponse({"err": "auth"}, status_code=401)
    _start_bg()
    st = _load_settings()
    last = _load_state()
    tag = last.get("tag_name", "")
    if not TAG_RE.match(tag or ""):
        tag = ""
    return JSONResponse({"version": str(APP_VERSION), "tag": tag,
                         "newer": bool(last.get("newer")) and bool(tag),
                         "checked": last.get("checked", ""),
                         "repo": st.get("repo", ""), "auto": st.get("auto", "off"),
                         "window": st.get("auto_window", "")})


@router.post("/updates/panel/check")
def panel_check(req: Request, repo: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    repo = repo.strip()
    if not repo:
        repo = _load_settings().get("repo", "")
    if not REPO_RE.match(repo):
        audit("release_check_reject", repo[:60] or "(порожньо)")
        return RedirectResponse("/updates/panel?err=norepo", 303)
    st = _load_settings()
    st["repo"] = repo
    _save_settings(st)
    rel = _fetch_release(repo)
    if rel.get("err"):
        _save_state({"err": rel["err"]})
        audit("release_check", f"{repo}: помилка — {rel['err'][:80]}")
        return RedirectResponse("/updates/panel?err=net", 303)
    tag = rel.get("tag_name", "")
    newer = _is_newer(tag) if tag else False
    _save_state({"repo": repo, "tag_name": tag, "name": rel.get("name", ""),
                 "published_at": rel.get("published_at", ""),
                 "body": rel.get("body", ""), "newer": newer, "ts": int(time.time()),
                 "checked": datetime.now(timezone.utc).strftime("%d.%m %H:%M UTC")})
    audit("release_check", f"{repo} -> {tag} ({'новіша' if newer else 'актуальна'})")
    return RedirectResponse("/updates/panel", 303)


@router.post("/updates/panel/auto")
def panel_auto(req: Request, auto: str = Form("off"), auto_window: str = Form(""),
               auto_interval: int = Form(6)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    win = (auto_window or "").strip().replace("–", "-").replace(" ", "")
    iv = min(48, max(1, int(auto_interval or 6)))
    if win and not _win_ok(win):
        audit("release_auto_reject", f"вікно: {win[:20]}")
        return RedirectResponse("/updates/panel?err=window", 303)
    st = _load_settings()
    st["auto"] = "on" if auto == "on" else "off"
    st["auto_window"] = win or st.get("auto_window", "03:30-05:30")
    st["auto_interval"] = iv
    _save_settings(st)
    audit("release_auto_cfg", f"{st['auto']} {st['auto_window']} {iv} год")
    return RedirectResponse("/updates/panel?autosaved=1", 303)


@router.post("/updates/panel/apply")
def panel_apply(req: Request, tag: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    tag = tag.strip()
    repo = _load_settings().get("repo", "")
    if not REPO_RE.match(repo) or not TAG_RE.match(tag):
        audit("release_apply_reject", f"{repo[:40]}@{tag[:40]}")
        return RedirectResponse("/updates/panel?err=norepo", 303)
    n, err = _apply_tag(repo, tag)
    if err:
        _save_state({"err": err})
        audit("release_apply", f"{repo}@{tag}: помилка — {err[:80]}")
        return RedirectResponse("/updates/panel?err=apply", 303)
    audit("release_apply", f"{repo}@{tag}: {n} файлів")
    return RedirectResponse("/updates/panel?applied=1", 303)


@router.post("/updates/panel/restart")
def panel_restart(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    audit("panel_restart")
    os.execv(sys.executable, [sys.executable] + sys.argv)  # noqa: S606 — навмисний рестарт
