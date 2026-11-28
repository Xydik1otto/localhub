#!/usr/bin/env python3
"""LocalHub v2 — swap-маршрутизатор моделей за VRAM (llama-swap-style).

Автоматично вивантажує найменш нещодавно використані Ollama-моделі, коли
вільної VRAM не вистачає для цільової, і завантажує цільову. Журнал подій у
DATA/swap_log.jsonl. Опційний OpenAI-сумісний проксі на порті 11436, який
перед кожним запитом гарантує, що модель у пам'яті.
"""
import json, re, threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, FastAPI, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse

from common import (DATA, HOST_IP, OLLAMA, audit, e, fmt_size, gpu_info, head,
                    ollama_api, page, session_ok, set_ip, tcp_up)

router = APIRouter()

NAME_RE = re.compile(r"^[\w./:-]+$")
SWAP_FILE = DATA / "swap_settings.json"
SWAP_LOG = DATA / "swap_log.jsonl"
PROXY_PORT = 11436
DEFAULTS = {"enabled": False, "pinned": [], "reserve_mb": 2000,
            "max_loaded": 2, "proxy": False}

_swap_lock = threading.Lock()   # ensure_model_loaded може кликатися з кількох потоків проксі
_proxy_thread = None
_px_app = None


# ---------- налаштування ----------
def load_settings():
    s = dict(DEFAULTS)
    try:
        if SWAP_FILE.exists():
            s.update(json.loads(SWAP_FILE.read_text()))
    except Exception:
        pass
    s["pinned"] = [p for p in s.get("pinned", []) if isinstance(p, str) and p]
    s["reserve_mb"] = max(0, int(s.get("reserve_mb") or 0))
    s["max_loaded"] = max(1, int(s.get("max_loaded") or 2))
    return s


def save_settings(s):
    SWAP_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=1))


def log_event(action, model, reason):
    try:
        with SWAP_LOG.open("a") as f:
            f.write(json.dumps({"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "action": action, "model": model, "reason": reason},
                               ensure_ascii=False) + "\n")
    except Exception:
        pass


def read_log(limit=50):
    if not SWAP_LOG.exists():
        return []
    try:
        lines = SWAP_LOG.read_text(errors="replace").strip().splitlines()
    except OSError:
        return []
    out = []
    for line in reversed(lines[-limit:]):
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


# ---------- робота з іменами/розмірами ----------
def _same_model(a, b):
    """Порівняння імен з урахуванням неявного тегу :latest."""
    return a == b or a.split(":")[0] == b.split(":")[0]


def size_of_model(name):
    """Приблизний розмір моделі в МБ з /api/tags (0 — невідомо)."""
    tags = ollama_api("/api/tags") or {}
    for m in tags.get("models", []):
        if _same_model(m.get("name", ""), name):
            return int((m.get("size") or 0) / 2**20)
    return 0


def free_vram_mb():
    u, used, total = gpu_info()
    if total is None or used is None:
        return None
    return total - used


def loaded_models():
    ps = ollama_api("/api/ps") or {}
    return ps.get("models", [])


def is_pinned(name, settings):
    return any(_same_model(p, name) for p in settings.get("pinned", []))


# ---------- ядро swap ----------
def _unload_victim(victim, reason):
    res = ollama_api("/api/generate", "POST", {"model": victim, "keep_alive": 0}, timeout=60)
    ok = res is not None
    log_event("unload", victim, reason + ("" if ok else " (помилка Ollama)"))
    return ok


def _pick_victim(models, target, settings):
    """Найменш нещодавно використана модель: /api/ps віддає expires_at
    (останнє використання + keep_alive), раніший expires_at = давніше використання."""
    cands = [m for m in models
             if not _same_model(m.get("name", ""), target) and not is_pinned(m.get("name", ""), settings)]
    if not cands:
        return None
    def key(m):
        exp = str(m.get("expires_at") or "")
        return (0, exp) if exp else (1, "")
    return sorted(cands, key=key)[0].get("name", "")


def ensure_model_loaded(model):
    """Гарантує, що model у пам'яті: вивантажує LRU-моделі за потреби і завантажує цільову.
    Повертає (ok, message, [дії]). Викликається і з проксі, і з панелі."""
    actions = []
    if not NAME_RE.match(model or ""):
        return False, "некоректне ім'я моделі", actions
    with _swap_lock:
        settings = load_settings()
        if any(_same_model(m.get("name", ""), model) for m in loaded_models()):
            return True, f"{model} уже в памʼяті", actions

        size_mb = size_of_model(model)
        reserve = settings["reserve_mb"]
        max_loaded = settings["max_loaded"]

        # --- фаза вивантаження, поки не звільниться достатньо VRAM ---
        for _ in range(16):  # захист від зациклення
            models = loaded_models()
            others = [m for m in models if not _same_model(m.get("name", ""), model)]
            free = free_vram_mb()
            need = (size_mb + reserve) if size_mb else None
            need_free = bool(need and free is not None and need > free)
            need_slot = len(others) >= max_loaded
            if not need_free and not need_slot:
                break
            if not others:
                break
            victim = _pick_victim(models, model, settings)
            if not victim:
                break  # усі інші — pinned
            if need_free and need is not None and free is not None:
                why = f"звільнення VRAM для {model} (потрібно ~{need} МБ, вільно {free} МБ)"
            else:
                why = f"ліміт max_loaded={max_loaded} перед завантаженням {model}"
            if _unload_victim(victim, why):
                actions.append(f"вивантажено {victim} ({why})")
            else:
                actions.append(f"не вдалося вивантажити {victim} — стоп")
                break
        else:
            actions.append("досягнуто ліміту ітерацій вивантаження")

        # --- перевірка, що тепер місце є ---
        free = free_vram_mb()
        if size_mb and free is not None and size_mb + reserve > free:
            return False, (f"недостатньо VRAM: потрібно ~{size_mb + reserve} МБ, "
                           f"вільно {free} МБ (pinned-моделі не вивантажуються)"), actions

        # --- завантаження цільової (generate з пустим prompt = тільки load) ---
        res = ollama_api("/api/generate", "POST",
                         {"model": model, "keep_alive": "30m", "prompt": ""}, timeout=600)
        if res is None:
            log_event("load", model, "помилка: Ollama не відповіла")
            actions.append("Ollama не відповіла на запит завантаження")
            return False, f"{model}: Ollama не відповіла", actions
        if isinstance(res, dict) and res.get("error"):
            log_event("load", model, f"помилка: {res['error']}")
            actions.append(f"помилка Ollama: {res['error']}")
            return False, f"{model}: {e(str(res['error']))}", actions
        log_event("load", model, "ensure_model_loaded")
        actions.append(f"завантажено {model} (keep_alive 30m)")
        return True, f"{model} завантажено в памʼять", actions


# ---------- OpenAI-сумісний проксі :11436 ----------
def _proxy_iter(req):
    try:
        with _urlopen(req, timeout=1800) as resp:
            while True:
                chunk = resp.read(8192)
                if not chunk:
                    break
                yield chunk
    except Exception as ex:
        yield f"\n[swap-proxy error: {ex}]".encode()


def _proxy_post(path, body, media_type):
    req = _Req(OLLAMA + path, data=body, method="POST",
               headers={"Content-Type": "application/json"})
    return StreamingResponse(_proxy_iter(req), media_type=media_type)


def build_proxy_app():
    px = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    async def _take(model_hint):
        """Загальна логіка take_request: swap (у threadpool) + рішення про проксіювання."""
        settings = load_settings()
        if settings.get("enabled") and model_hint:
            await run_in_threadpool(ensure_model_loaded, model_hint)
        return settings

    @px.post("/api/generate")
    async def px_generate(request: Request):
        body = await request.body()
        model = ""
        try:
            model = (json.loads(body) or {}).get("model", "")
        except Exception:
            pass
        await _take(model)
        mt = "application/x-ndjson"
        try:
            if not (json.loads(body) or {}).get("stream", True):
                mt = "application/json"
        except Exception:
            pass
        return _proxy_post("/api/generate", body, mt)

    @px.post("/v1/chat/completions")
    async def px_chat(request: Request):
        body = await request.body()
        model = ""
        try:
            model = (json.loads(body) or {}).get("model", "")
        except Exception:
            pass
        await _take(model)
        mt = "text/event-stream"
        try:
            if not (json.loads(body) or {}).get("stream", True):
                mt = "application/json"
        except Exception:
            pass
        return _proxy_post("/v1/chat/completions", body, mt)

    @px.get("/v1/models")
    def px_models():
        try:
            with _urlopen(_Req(OLLAMA + "/v1/models"), timeout=15) as resp:
                return Response(content=resp.read(), media_type="application/json")
        except Exception as ex:
            return Response(content=json.dumps({"error": str(ex)}).encode(),
                            media_type="application/json", status_code=502)

    return px


def start_proxy():
    """Запуск uvicorn з міні-апкою на 11436 у daemon-потоці. True, якщо працює."""
    global _proxy_thread, _px_app
    if _proxy_thread is not None and _proxy_thread.is_alive():
        return True, "проксі вже працює"
    try:
        import uvicorn
    except ImportError:
        return False, "uvicorn не встановлено (pip install uvicorn)"
    _px_app = build_proxy_app()
    cfg = uvicorn.Config(_px_app, host="0.0.0.0", port=PROXY_PORT, log_level="warning")
    server = uvicorn.Server(cfg)
    _proxy_thread = threading.Thread(target=server.run, daemon=True, name="lh-swap-proxy")
    _proxy_thread.start()
    return True, "проксі запущено"


# Автозапуск проксі, якщо він був увімкнений в налаштуваннях
try:
    if load_settings().get("proxy"):
        threading.Thread(target=start_proxy, daemon=True).start()
except Exception:
    pass


# ---------- сторінка /swap ----------
def _note(msg, cls="ok"):
    if not msg:
        return ""
    return f"<div class='top-note'><span class='{cls}'>●</span> {msg}</div>"


def _act(action, name, label, cls, tip, extra=""):
    return (f"<form class='inline' method='post' action='/swap/{action}'>"
            f"<input type='hidden' name='model' value='{e(name)}'>{extra}"
            f"<button class='{cls}' data-tip='{tip}'>{label}</button></form>")


@router.get("/swap", response_class=HTMLResponse)
def swap_page(req: Request, msg: str = "", err: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    s = load_settings()
    models = loaded_models()
    pinned = s.get("pinned", [])
    free = free_vram_mb()
    u, used, total = gpu_info()

    # --- поточний стан памʼяті ---
    state = "<div class='card'>"
    state += (f"<div class='kv'><span>Swap-маршрутизатор</span><span>"
              f"<span class='badge {'ok' if s.get('enabled') else ''}'>"
              f"{'увімкнено' if s.get('enabled') else 'вимкнено'}</span></span></div>")
    state += (f"<div class='kv'><span>Вільна VRAM</span><span>"
              f"{fmt_size(free * 2**20) if free is not None else '—'}"
              f"{' · ' + fmt_size(used * 2**20) + ' / ' + fmt_size(total * 2**20) + ' використано' if total is not None else ''}</span></div>")
    state += (f"<div class='kv'><span>Моделей у памʼяті</span><span>{len(models)} / max_loaded {s['max_loaded']}</span></div>")
    state += (f"<div class='kv'><span>Резерв VRAM</span><span>{s['reserve_mb']} МБ</span></div>")
    if models:
        for m in models:
            name = m.get("name", "?")
            vram = m.get("size_vram") or 0
            pin = " <span class='badge warn'>pinned</span>" if is_pinned(name, s) else ""
            state += (f"<div class='kv'><span><b>{e(name)}</b>{pin}</span>"
                      f"<span>VRAM: {fmt_size(vram)}</span></div>")
    else:
        state += "<p class='mut'>Нічого не завантажено в памʼять.</p>"
    state += "</div>"

    # --- налаштування ---
    pinned_val = "\n".join(pinned)
    proxy_on = bool(s.get("proxy"))
    proxy_up = tcp_up(PROXY_PORT, "127.0.0.1")
    proxy_status = ("<span class='badge ok'>працює на :" + str(PROXY_PORT) + "</span>" if proxy_up
                    else "<span class='badge'>зупинено</span>")
    settings_form = f"""
<h2>Налаштування</h2>
<div class='card'>
<form method='post' action='/swap/save'>
<label style='display:block;margin-bottom:8px'><input type='checkbox' name='enabled' value='1'{' checked' if s.get('enabled') else ''} style='width:auto;margin-right:6px'>
Увімкнути автоматичний swap (вивантажувати LRU-моделі, коли VRAM не вистачає)</label>
<label style='display:block;margin-bottom:8px'><input type='checkbox' name='proxy' value='1'{' checked' if proxy_on else ''} style='width:auto;margin-right:6px'>
Тримати проксі на порті {PROXY_PORT} (OpenAI-сумісний, зі swap перед кожним запитом)</label>
<div class='row'>
<span style='flex:1;min-width:220px'><span class='mut' style='font-size:12.5px'>Pinned-моделі (по одному на рядок — не вивантажуються автоматично):</span><br>
<textarea name='pinned' rows='4' placeholder='dagbs/qwen2.5-coder-14b'>{e(pinned_val)}</textarea></span>
<span><span class='mut' style='font-size:12.5px'>Резерв VRAM, МБ:</span><br>
<input name='reserve_mb' type='number' min='0' max='11000' step='100' value='{s["reserve_mb"]}' style='width:150px'
 data-tip='Стільки VRAM лишається вільною для системи/інших задач'></span>
<span><span class='mut' style='font-size:12.5px'>Макс моделей у памʼяті:</span><br>
<input name='max_loaded' type='number' min='1' max='8' value='{s["max_loaded"]}' style='width:150px'
 data-tip='Скільки моделей одночасно може бути в памʼяті'></span>
</div>
<br><button>Зберегти</button>
</form></div>"""

    # --- проксі ---
    proxy_card = f"""
<h2>Проксі-маршрутизатор :{PROXY_PORT}</h2>
<div class='card'>
<div class='kv'><span>Статус</span><span>{proxy_status}</span></div>
<div class='kv'><span>Режим</span><span>{'swap увімкнено — моделі керуються автоматично' if s.get('enabled') else 'swap вимкнено — проксіює напряму'}</span></div>
<form method='post' action='/swap/proxy' style='margin-top:10px'>
<button class='{"danger" if proxy_up else "gray"}'>{'Перезапустити проксі' if proxy_up else 'Запустити проксі'}</button>
</form>
<p class='mut' style='font-size:12.5px;margin-bottom:4px'>Підключення з IDE / клієнтів:</p>
<pre>Базовий URL:  http://{HOST_IP}:{PROXY_PORT}/v1
Open WebUI:   Settings → Connections → Ollama API → http://{HOST_IP}:{PROXY_PORT}
Continue.dev: apiBase "http://{HOST_IP}:{PROXY_PORT}/v1"</pre>
<p class='mut' style='font-size:12px'>Перед кожним запитом проксі викликає ensure_model_loaded:
якщо VRAM не вистачає — найменш нещодавно використані моделі (окрім pinned) вивантажуються,
цільова завантажується. Потім запит прозоро проксіюється на 127.0.0.1:11434.</p>
</div>"""

    # --- список моделей ---
    rows = ""
    for m in (ollama_api("/api/tags") or {}).get("models", []):
        name = m.get("name", "?")
        pin = " <span class='badge warn'>pinned</span>" if is_pinned(name, s) else ""
        loaded = " <span class='badge ok'>в памʼяті</span>" if any(
            _same_model(x.get("name", ""), name) for x in models) else ""
        unload_btn = (_act("unload", name, "Вивільнити", "gray",
                           "Вивільнити модель із памʼяті (не для pinned)")
                      if not is_pinned(name, s)
                      else "<span class='mut' data-tip='Прибери імʼя з pinned у налаштуваннях, щоб вивільняти'>pinned</span>")
        rows += (f"<tr><td><b>{e(name)}</b>{pin}{loaded}</td>"
                 f"<td>{fmt_size(m.get('size', 0))}</td>"
                 f"<td>{_act('load', name, 'Завантажити через swap', 'gray', 'ensure_model_loaded: звільнити VRAM і завантажити цю модель')} "
                 f"{unload_btn}</td></tr>")
    if not rows:
        rows = "<tr><td colspan='3'>Моделей немає — завантаж їх у розділі «Моделі».</td></tr>"

    # --- журнал ---
    log_rows = ""
    for ev in read_log(50):
        cls = "ok" if ev.get("action") == "load" else "err"
        log_rows += (f"<tr><td class='mut'>{e(str(ev.get('t', ''))[:19])}</td>"
                     f"<td><span class='{cls}'>{e(ev.get('action', ''))}</span></td>"
                     f"<td><b>{e(ev.get('model', ''))}</b></td>"
                     f"<td class='mut'>{e(ev.get('reason', ''))}</td></tr>")
    if not log_rows:
        log_rows = "<tr><td colspan='4'>Подій ще не було.</td></tr>"

    # --- симуляція ---
    opts = "".join(f"<option value='{e(m.get('name', ''))}'>{e(m.get('name', ''))}</option>"
                   for m in (ollama_api("/api/tags") or {}).get("models", []))
    sim_card = f"""
<h2>Тест</h2>
<div class='card'>
<form method='post' action='/swap/simulate' style='display:flex;gap:10px;flex-wrap:wrap'>
<select name='model' data-tip='Модель для перевірки логіки swap'>{'<option value=\"\">— оберіть модель —</option>' if not opts else ''}{opts}</select>
<button class='gray'>Симулювати завантаження</button>
</form>
<p class='mut' style='font-size:12px;margin:8px 0 0'>Виконує повну логіку ensure_model_loaded
(перевірка /api/ps → вивантаження LRU → завантаження з пустим prompt, без реального запиту до LLM)
і показує, що саме зроблено. Події пишуться в журнал з причиною «simulate».</p>
</div>"""

    body = f"""
{head('Swap моделей', 'Автоматичне перемикання Ollama-моделей за VRAM (llama-swap-style)')}
{_note(msg)}{_note(err, 'err')}
<h2>Поточний стан</h2>
{state}
{settings_form}
{proxy_card}
<h2>Моделі <span class='mut' style='font-size:12px'>— керування через swap</span></h2>
<div class='card' style='overflow-x:auto'><table>
<tr><th>Модель</th><th>Розмір на диску</th><th>Дії</th></tr>{rows}</table></div>
{sim_card}
<h2>Журнал swap-подій <span class='mut' style='font-size:12px'>(останні 50, DATA/swap_log.jsonl)</span></h2>
<div class='card' style='overflow-x:auto'><table>
<tr><th>Час (UTC)</th><th>Дія</th><th>Модель</th><th>Причина</th></tr>{log_rows}</table></div>"""
    return page("Swap моделей", body, active="/swap")


@router.post("/swap/save")
async def swap_save(req: Request, enabled: str = Form(""), proxy: str = Form(""),
                    pinned: str = Form(""), reserve_mb: int = Form(2000),
                    max_loaded: int = Form(2)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    s = load_settings()
    s["enabled"] = enabled == "1"
    s["proxy"] = proxy == "1"
    s["pinned"] = [ln.strip() for ln in pinned.splitlines() if ln.strip() and NAME_RE.match(ln.strip())]
    s["reserve_mb"] = max(0, min(11000, reserve_mb))
    s["max_loaded"] = max(1, min(8, max_loaded))
    save_settings(s)
    audit("swap_save", f"enabled={s['enabled']} pinned={len(s['pinned'])} "
                       f"reserve={s['reserve_mb']}MB max={s['max_loaded']} proxy={s['proxy']}")
    if s.get("proxy") and not tcp_up(PROXY_PORT, "127.0.0.1"):
        ok, m = start_proxy()
        audit("swap_proxy_start" if ok else "swap_proxy_fail", m)
        if not ok:
            return RedirectResponse(f"/swap?err={quote('Проксі: ' + m)}", 303)
    return RedirectResponse(f"/swap?msg={quote('Налаштування swap збережено')}", 303)


@router.post("/swap/load")
async def swap_load(req: Request, model: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not NAME_RE.match(model):
        return RedirectResponse(f"/swap?err={quote('Некоректне імʼя моделі')}", 303)
    audit("swap_load", model)
    ok, m, _acts = ensure_model_loaded(model)
    if ok:
        audit("swap_load_ok", m)
        return RedirectResponse(f"/swap?msg={quote(m)}", 303)
    audit("swap_load_fail", m)
    return RedirectResponse(f"/swap?err={quote(m)}", 303)


@router.post("/swap/unload")
def swap_unload(req: Request, model: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not NAME_RE.match(model):
        return RedirectResponse(f"/swap?err={quote('Некоректне імʼя моделі')}", 303)
    s = load_settings()
    if is_pinned(model, s):
        audit("swap_unload_reject", f"{model}: pinned")
        return RedirectResponse(f"/swap?err={quote(f'{model} закріплена (pinned) — спершу прибери з налаштувань')}", 303)
    res = ollama_api("/api/generate", "POST", {"model": model, "keep_alive": 0}, timeout=60)
    if res is None:
        return RedirectResponse(f"/swap?err={quote(f'{model}: Ollama не відповіла')}", 303)
    log_event("unload", model, "вручну з панелі")
    audit("swap_unload", model)
    return RedirectResponse(f"/swap?msg={quote(f'{model} вивільнено')}", 303)


@router.post("/swap/simulate")
async def swap_simulate(req: Request, model: str = Form("")):
    """Тест: ensure_model_loaded без реального запиту до LLM (тільки load/unload логіка)."""
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not NAME_RE.match(model):
        return RedirectResponse(f"/swap?err={quote('Некоректне імʼя моделі')}", 303)
    audit("swap_simulate", model)
    ok, m, acts = ensure_model_loaded(model)
    log_event("load" if ok else "unload", model, "simulate: " + (m if ok else m))
    detail = "<br>".join("✓ " + e(a) for a in acts) if acts else "<span class='mut'>дій не знадобилось</span>"
    cls = "ok" if ok else "err"
    note = (f"<b>Симуляція для {e(model)}:</b> <span class='{cls}'>{m}</span>"
            f"<br>{detail}")
    return RedirectResponse(f"/swap?{'msg' if ok else 'err'}={quote(note)}", 303)


@router.post("/swap/proxy")
async def swap_proxy(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ok, m = start_proxy()
    audit("swap_proxy_start" if ok else "swap_proxy_fail", m)
    if ok:
        return RedirectResponse(f"/swap?msg={quote('Проксі на :11436 — ' + m)}", 303)
    return RedirectResponse(f"/swap?err={quote('Проксі: ' + m)}", 303)


# ---- NAV (для common.py): ----
# NAV-рядок:  ("Swap моделей", "/swap", "⇄"),
# _NAV_KEYS:  "/swap": "nav.swap",
