#!/usr/bin/env python3
"""LocalHub v2 — оновлення панелі з GitHub Releases.

Секції:
  • поточна версія панелі (APP_VERSION з app_update, fallback 'dev');
  • поле repo (user/name) у DATA/release_settings.json — за замовчуванням порожнє;
  • кнопка «Перевірити» → POST /updates/panel/check: GitHub API
    api.github.com/repos/{repo}/releases/latest → tag_name/name/published_at/body;
  • порівняння версій числово по частинах (v2.3 vs v2.4);
  • якщо новіша — warn-badge «Доступне оновлення» + кнопка «Оновити» →
    POST /updates/panel/apply: скачати github archive {tag}.tar.gz у $TMPDIR,
    розпакувати (tarfile), скопіювати *.py у ~/localhub/ (data/ і venv/ не чіпаються);
  • «Потрібен рестарт» + POST /updates/panel/restart: os.execv — рестарт процесу.

Все graceful: без repo — підказка, без мережі — повідомлення, жодних авто-дій.
"""
import json, os, re, shutil, sys, tarfile, tempfile, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DATA, audit, e, head, page, run_cmd, session_ok, set_ip

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

try:
    from app_update import APP_VERSION
except Exception:      # pragma: no cover — app_update відсутній/зламаний
    APP_VERSION = "dev"

SETTINGS_FILE = DATA / "release_settings.json"
STATE_FILE = DATA / "release_check.json"
APP_DIR = Path.home() / "localhub"
REPO_RE = re.compile(r"^[\w.\-]+/[\w.\-]+$")
TAG_RE = re.compile(r"^[\w.\-]+$")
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
    d = {"repo": "", "channel": "stable"}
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
    """'v2.3.1' → [2, 3, 1] — числові частини, нестабільні парти = 0."""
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
        return n, ""
    except Exception as ex:
        return 0, str(ex)[:300]
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------- сторінка ----------
@router.get("/updates/panel", response_class=HTMLResponse)
def panel(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    st = _load_settings()
    last = _load_state()
    q = req.url.query

    note = ""
    if "applied" in q:
        note += ("<div class='top-note ok'><b>✓ Оновлення скопійовано — "
                 "потрібен рестарт панелі.</b></div>")
    if "err=norepo" in q:
        note += ("<div class='top-note'><span class='err'>Вкажи репозиторій "
                 "user/name (наприклад <code>myuser/localhub</code>).</span></div>")
    elif "err=net" in q:
        note += ("<div class='top-note'><span class='err'>GitHub недоступний або "
                 f"репозиторій не знайдено: {e(last.get('err', ''))}</span></div>")
    elif "err=apply" in q:
        note += ("<div class='top-note'><span class='err'>Помилка оновлення: "
                 f"{e(last.get('err', ''))}</span></div>")

    info = "<div class='card'>" + "".join([
        f"<div class='kv'><span>Поточна версія панелі</span><b>{e(APP_VERSION)}</b></div>",
        f"<div class='kv'><span>Репозиторій</span>"
        f"<span><code>{e(st['repo'] or '— не задано —')}</code></span></div>",
        f"<div class='kv'><span>Канал</span><span class='badge'>{e(st['channel'])}</span></div>",
    ]) + "</div>"

    form = f"""
<div class='card'><form method='post' action='/updates/panel/check'>
<div class='row'>
<input name='repo' placeholder='user/name (наприклад myuser/localhub)'
       value='{e(st["repo"])}' maxlength='80' style='flex:1;min-width:220px'>
<button>⟳ Перевірити оновлення</button>
</div></form></div>"""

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
<pre># 1. Підніміть версію у app_update.py (APP_VERSION = "2.4")
# 2. Зафіксуйте та поставте тег:
git add -A && git commit -m "release v2.4"
git tag v2.4
git push origin main --tags

# 3. На GitHub: Releases → Draft new release → оберіть тег v2.4 → Publish.
#    (Або CLI: gh release create v2.4 --title "v2.4" --notes "…")

# Панель тягне releases/latest звідти і скачує
# https://github.com/user/name/archive/v2.4.tar.gz</pre>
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
            + note + info + "<h2>Перевірка</h2>" + form + result + restart
            + "<h2>Як створити реліз</h2><div class='card'>" + howto + "</div>")
    return page("Оновлення панелі", body, "/updates/panel")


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
                 "body": rel.get("body", ""), "newer": newer,
                 "checked": datetime.now(timezone.utc).strftime("%d.%m %H:%M UTC")})
    audit("release_check", f"{repo} → {tag} ({'новіша' if newer else 'актуальна'})")
    return RedirectResponse("/updates/panel", 303)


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
