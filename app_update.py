#!/usr/bin/env python3
"""LocalHub v2 — перевірка оновлень (passive, без автокачання: канал вузький ~0.3 МБ/с).

Секції:
  а) Моделі — стан кожної встановленої моделі проти реєстру ollama.com
     (curl https://ollama.com/<base>/tags, на Windows — резерв через urllib,
     максимум 15 моделей за один чек,
     результати кешуються в DATA/update_check.json з TTL 6 год);
  б) Панель і система — версія Ollama, версія панелі, ОС, apt-оновлення.

Оновлення НІКОЛИ не качаються автоматично — лише кнопка «Оновити модель»
запускає pull (реюз pull_jobs з app_models).
"""
import json, platform as _platform, re, threading, time, uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from common import (DATA, IS_LINUX, IS_WINDOWS, OLLAMA, PANEL_VERSION, audit, e,
                    fmt_size, head, ollama_api, page, run_cmd, session_ok, set_ip)

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

APP_VERSION = PANEL_VERSION  # версія панелі — з common.py (єдине джерело)
UPDATE_FILE = DATA / "update_check.json"
CACHE_TTL = 6 * 3600          # 6 годин
MAX_MODELS_CHECK = 15         # ліміт моделей за один чек (щоб не довго)
MAX_TAGS = 60                 # стеля на модель у кеші
MAX_PULL_BTNS = 4             # скільки new-тегів показуємо кнопками
TAG_RE = re.compile(r"^[\w.+\-]+$")
NAME_RE = re.compile(r"^[\w./\-]+$")

# мітка NAV: page() рендерить label через i18n.tr(href) — реєструємо переклад
# тут, у власному модулі, щоб не чіпати спільні common.py / i18n.py
try:
    import i18n as _i18n_mod
    _i18n_mod.T.setdefault("/updates", {
        "uk": "Оновлення", "en": "Updates", "zh": "更新", "hi": "अपडेट",
        "es": "Actualizaciones", "fr": "Mises à jour", "ar": "التحديثات",
        "pt": "Atualizações", "de": "Updates", "ja": "アップデート"})
except Exception:
    pass

# ---------- pull: реюз pull_jobs з app_models (fallback — компактна копія) ----------
try:
    from app_models import pull_jobs, _pull_worker
except Exception:  # pragma: no cover — app_models відсутній/зламаний
    pull_jobs = {}

    def _pull_worker(job_id, name):
        job = pull_jobs[job_id]
        body = json.dumps({"model": name, "stream": True}).encode()
        req = _Req(OLLAMA + "/api/pull", data=body, method="POST",
                   headers={"Content-Type": "application/json"})
        try:
            with _urlopen(req, timeout=600) as resp:
                for raw in resp:
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    if ev.get("error"):
                        job["status"], job["err"] = "error", str(ev["error"])
                        return
                    st = str(ev.get("status", ""))
                    if ev.get("total"):
                        job["total"] = int(ev["total"])
                        job["done"] = int(ev.get("completed", job["done"]) or 0)
                    job["status"] = st
                    if st == "success":
                        job["status"], job["done"], job["total"] = "done", job["total"], job["total"]
                        return
            job["status"], job["err"] = "error", "з'єднання обірвалось"
        except Exception as ex:
            job["status"], job["err"] = "error", str(ex)[:300]

# ---------- кеш результатів перевірки ----------
def _load_cache() -> dict:
    try:
        d = json.loads(UPDATE_FILE.read_text())
        if isinstance(d, dict) and isinstance(d.get("results"), dict):
            return d
    except Exception:
        pass
    return {}

def _save_cache(d: dict):
    try:
        UPDATE_FILE.write_text(json.dumps(d, ensure_ascii=False))
    except OSError:
        pass

def _sorted_models(tags_raw: list) -> list:
    """Всі встановлені моделі, найновіші (за датою modified_at) першими."""
    return sorted(tags_raw, key=lambda m: str(m.get("modified_at", "")), reverse=True)

# ---------- фонова перевірка реєстру ----------
_check = {"running": False, "done": 0, "total": 0}
_check_lock = threading.Lock()

def _parse_tags(page_html: str, base: str):
    """Теги моделі з HTML-сторінки реєстру (спільний парсинг для curl і urllib)."""
    found = set(re.findall(r"\b" + re.escape(base) + r":([A-Za-z0-9._+\-]+)", page_html))
    return sorted(t for t in found if TAG_RE.match(t))[:MAX_TAGS]

def _fetch_registry_tags(base: str):
    """Список тегів з https://ollama.com/<base>/tags (curl, ≤10 с; на Windows
    повтор через urllib, якщо curl недоступний) або None."""
    url = "https://ollama.com/library/" + base + "/tags"
    out = run_cmd(["curl", "-sL", "--max-time", "10", url], timeout=15)
    if out:
        return _parse_tags(out, base)
    if IS_WINDOWS:
        # curl на Windows буває відсутній або блокований — повторна спроба через urllib
        try:
            req = _Req(url, headers={"User-Agent": "LocalHub-panel"})
            with _urlopen(req, timeout=10) as resp:
                return _parse_tags(resp.read().decode("utf-8", "replace"), base)
        except Exception:
            return None
    return None

def _check_worker(pairs: list, local_names: set):
    results: dict = {}
    for i, (_, base) in enumerate(pairs):
        with _check_lock:
            _check["done"] = i
        tags = _fetch_registry_tags(base)
        if tags is None:
            results[base] = {"tags": [], "new": [], "err": 1}
        else:
            results[base] = {"tags": tags,
                             "new": [t for t in tags if f"{base}:{t}" not in local_names]}
    cache = _load_cache()
    cache["t"] = time.time()
    merged = dict(cache.get("results", {}))
    merged.update(results)
    cache["results"] = merged
    _save_cache(cache)
    with _check_lock:
        _check["running"] = False
        _check["done"] = len(pairs)

# ---------- сторінка ----------
def _models_rows(models: list, results: dict) -> str:
    rows = ""
    for i, m in enumerate(models):
        name = m.get("name", "?")
        base = name.split(":")[0] or name
        det = m.get("details") or {}
        mod = str(m.get("modified_at", "")).replace("T", " ")[:16]
        limited = " <span class='mut'>(поза лімітом чека)</span>" if i >= MAX_MODELS_CHECK else ""
        r = results.get(base)
        if r is None:
            badge = "<span class='badge'>не перевірено</span>"
        elif r.get("err"):
            badge = "<span class='badge'>реєстр недоступний</span>"
        elif not r.get("tags"):
            badge = "<span class='badge'>немає в реєстрі</span>"
        elif r.get("new"):
            btns = " ".join(
                f"<form class='inline' method='post' action='/updates/pull'>"
                f"<input type='hidden' name='model' value='{e(base)}'>"
                f"<input type='hidden' name='tag' value='{e(t)}'>"
                f"<button class='gray' data-tip='ollama pull {e(base)}:{e(t)} "
                f"(канал вузький — завантаження йде у фоні)'>{e(t)}</button></form>"
                for t in r["new"][:MAX_PULL_BTNS])
            extra = (f" <span class='mut'>…та ще {len(r['new']) - MAX_PULL_BTNS}</span>"
                     if len(r["new"]) > MAX_PULL_BTNS else "")
            tlist = ", ".join(r.get("tags", [])[:8]) + ("…" if len(r.get("tags", [])) > 8 else "")
            badge = ("<span class='badge warn'>нова версія</span><br>"
                     f"<span class='mut' style='font-size:12px'>теги в реєстрі: {e(tlist)}</span>"
                     f"<br>{btns}{extra}")
        else:
            badge = ("<span class='badge ok'>актуальна</span><br>"
                     f"<span class='mut' style='font-size:12px'>тегів у реєстрі: "
                     f"{len(r.get('tags', []))}</span>")
        rows += (f"<tr><td><b>{e(name)}</b><br><span class='mut'>"
                 f"{e(det.get('family', '—'))} · {e(det.get('parameter_size', '—'))} · "
                 f"{e(mod)}{limited}</span></td>"
                 f"<td>{fmt_size(m.get('size', 0))}</td><td>{badge}</td></tr>")
    if not rows:
        rows = "<tr><td colspan='3' class='mut'>Моделей немає.</td></tr>"
    return rows

def _sys_stats() -> str:
    oll_v = (run_cmd(["ollama", "--version"]).strip().splitlines() or [""])[0]
    oll_v = oll_v.replace("ollama version is", "").strip() or "—"
    if IS_LINUX:
        try:
            pretty = next(l.split("=", 1)[1].strip('"') for l in
                          Path("/etc/os-release").read_text().splitlines()
                          if l.startswith("PRETTY_NAME="))
        except Exception:
            pretty = "—"
    else:
        # поза Linux /etc/os-release немає — ім'я ОС зі стандартного platform
        pretty = " ".join(x for x in (_platform.system(), _platform.release()) if x) or "—"
    if IS_LINUX:
        # grep -c повертає код 1 при нульовій кількості — "|| true" зберігає вивід "0"
        apt_out = run_cmd(["bash", "-c",
                           "apt list --upgradable 2>/dev/null | grep -c upgradable || true"]).strip()
        apt_n = apt_out if apt_out.isdigit() else "—"
    else:
        apt_n = "—"  # apt є лише в Linux — на інших ОС показуємо прочерк
    return "<div class='row'>" + "".join([
        f"<div class='card stat'><div class='v'>{e(oll_v)}</div>"
        f"<div class='l'>Версія Ollama</div></div>",
        f"<div class='card stat'><div class='v'>{APP_VERSION}</div>"
        f"<div class='l'>Версія панелі LocalHub</div></div>",
        f"<div class='card stat'><div class='v' style='font-size:16px'>{e(pretty)}</div>"
        f"<div class='l'>ОС</div></div>",
        f"<div class='card stat'><div class='v'>{e(apt_n)}</div>"
        f"<div class='l'>apt-пакетів до оновлення</div></div>",
    ]) + "</div>"

CHECK_JS = """
let sawRunning=false;
async function pollCheck(){
  try{
    const d=await (await fetch('/updates/check/status')).json();
    const b=document.getElementById('checknote');
    if(d.running){sawRunning=true;
      b.innerHTML='Перевіряю оновлення… '+d.done+'/'+d.total+' (кожна модель — до 10 с)';
      setTimeout(pollCheck,1500);}
    else if(sawRunning){
      b.innerHTML='Перевірку оновлень завершено ('+d.total+' моделей). Оновлюю сторінку…';
      setTimeout(()=>location.reload(),1200);}
  }catch(e){setTimeout(pollCheck,3000);}
}
pollCheck();
"""

@router.get("/updates", response_class=HTMLResponse)
def updates_page(req: Request, pull: str = "", err: str = ""):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    tags_raw = (ollama_api("/api/tags") or {}).get("models", [])
    models = _sorted_models(tags_raw)

    cache = _load_cache()
    fresh = cache.get("t", 0) > time.time() - CACHE_TTL
    results = cache.get("results", {}) if fresh else {}
    if fresh:
        age = int(time.time() - cache.get("t", 0))
        age_html = ("перевірено щойно" if age < 60
                    else f"перевірено {age // 3600} год {age % 3600 // 60} хв тому")
    elif cache:
        age_html = "остання перевірка застаріла (>6 год)"
    else:
        age_html = "ще не перевірено"

    note = ""
    if pull:
        note += (f"<div class='top-note'>Запущено завантаження "
                 f"<b>{e(pull[:80])}</b> — прогрес у розділі «Моделі».</div>")
    if err == "name":
        note += "<div class='top-note'><span class='err'>Некоректне ім'я моделі або тегу.</span></div>"

    with _check_lock:
        running = _check["running"]
    check_btn = (f"<form class='inline' method='post' action='/updates/check'>"
                 f"<button{' disabled' if running else ''}>Перевірити оновлення</button></form>"
                 f"<span id='checknote' class='mut' style='margin-left:10px'></span>"
                 f"<span class='mut' style='margin-left:10px'>{age_html}</span>")

    body = (head("Оновлення", "Пасивна перевірка нових версій моделей, панелі та системи")
            + "<div class='top-note'>Оновлення не качаються автоматично — канал вузький "
              "(~0.3 МБ/с). Панель лише повідомляє про наявність нових версій; "
              "завантаження — тільки вручну, кнопкою.</div>"
            + note
            + f"<h2>Моделі <span class='mut' style='font-size:12px'>({len(models)}, "
              f"чек — до {MAX_MODELS_CHECK} найновіших)</span></h2>"
            + "<div class='card'>" + check_btn + "</div>"
            + "<div class='card'><table><tr><th>Модель</th><th>Розмір</th>"
              "<th>Стан у реєстрі ollama.com</th></tr>"
              + _models_rows(models, results) + "</table></div>"
            + "<h2>Панель і система</h2>" + _sys_stats()
            + f"<script>{CHECK_JS}</script>")
    return page("Оновлення", body, "/updates")

@router.get("/updates/check/status")
def updates_check_status(req: Request):
    if not session_ok(req):
        return JSONResponse({"running": False, "done": 0, "total": 0}, status_code=401)
    with _check_lock:
        return JSONResponse({"running": _check["running"], "done": _check["done"],
                             "total": _check["total"]})

@router.post("/updates/check")
def updates_check(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    with _check_lock:
        if _check["running"]:
            return RedirectResponse("/updates", 303)
        _check["running"] = True
        _check["done"] = 0
    tags_raw = (ollama_api("/api/tags") or {}).get("models", [])
    pairs = [(m.get("name", ""), (m.get("name", "").split(":")[0] or m.get("name", "")))
             for m in _sorted_models(tags_raw)[:MAX_MODELS_CHECK]]
    local_names = {m.get("name", "") for m in tags_raw}
    with _check_lock:
        _check["total"] = len(pairs)
    if not pairs:
        with _check_lock:
            _check["running"] = False
        audit("update_check", "моделей немає")
        return RedirectResponse("/updates", 303)
    threading.Thread(target=_check_worker, args=(pairs, local_names), daemon=True).start()
    audit("update_check", f"{len(pairs)} моделей (max {MAX_MODELS_CHECK})")
    return RedirectResponse("/updates", 303)

@router.post("/updates/pull")
def updates_pull(req: Request, model: str = Form(""), tag: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    model, tag = model.strip(), tag.strip()
    if not NAME_RE.match(model) or not TAG_RE.match(tag):
        audit("update_pull_reject", f"{model[:60]}:{tag[:40]}")
        return RedirectResponse("/updates?err=name", 303)
    name = f"{model}:{tag}"
    job_id = uuid.uuid4().hex[:12]
    pull_jobs[job_id] = {"name": name, "status": "запуск…", "done": 0,
                         "total": 0, "err": "", "t0": time.time()}
    threading.Thread(target=_pull_worker, args=(job_id, name), daemon=True).start()
    audit("update_pull", name)
    return RedirectResponse("/updates?pull=" + quote(name), 303)
