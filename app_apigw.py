#!/usr/bin/env python3
"""LocalHub v2 — API-шлюз для Ollama: API-ключі, квоти (запитів/хв),
проксі на 127.0.0.1:11434 (OpenAI-сумісний), лог запитів; сторінка /apigw.

Шлюз — окремий FastAPI-міні-апп в daemon-thread з uvicorn на 127.0.0.1:11435
(назовні не стирчить; при потребі можна опублікувати через caddy).
"""
import hmac, json, secrets, threading, time
from datetime import datetime, timedelta, timezone
from urllib.request import Request as _Req, urlopen as _urlopen

import uvicorn
from fastapi import APIRouter, FastAPI, Form, Request
from fastapi.responses import (HTMLResponse, JSONResponse, RedirectResponse,
                               Response, StreamingResponse)

from common import DATA, HOST_IP, OLLAMA, audit, e, head, ollama_api, page, session_ok, set_ip, tcp_up

router = APIRouter()

KEYS_FILE = DATA / "api_keys.json"
LOG_FILE = DATA / "apigw_log.jsonl"
GW_HOST, GW_PORT = "127.0.0.1", 11435
LOG_MAX = 10000
PROXY_PATHS = ("/v1/chat/completions", "/v1/completions", "/api/generate", "/api/chat")


def load_keys() -> dict:
    try:
        d = json.loads(KEYS_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        d = {}
    d.setdefault("enabled", False)
    keys = d.get("keys")
    if not isinstance(keys, list):
        keys = []
    for k in keys:
        k.setdefault("id", secrets.token_hex(4))
        k.setdefault("name", "")
        k.setdefault("key", "")
        k.setdefault("key_prefix", k.get("key", "")[:8])
        k.setdefault("created", "")
        k.setdefault("allowed_models", [])
        if not isinstance(k.get("allowed_models"), list):
            k["allowed_models"] = []
        k.setdefault("rpm_limit", 0)
        k.setdefault("enabled", True)
        k.setdefault("last_used", "")
        k.setdefault("usage_count", 0)
    d["keys"] = keys
    return d


def save_keys(d: dict):
    KEYS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1))


# ---------- лог запитів (jsonl, максимум LOG_MAX рядків) ----------
_log_lock = threading.Lock()
_log_count = [-1]


def _log_lines() -> int:
    if _log_count[0] < 0:
        try:
            _log_count[0] = sum(1 for _ in LOG_FILE.open("r", errors="replace"))
        except OSError:
            _log_count[0] = 0
    return _log_count[0]


def apigw_log(key_prefix: str, model: str, ok: bool, status: int):
    rec = {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "key_prefix": key_prefix, "model": model or "-", "ok": bool(ok), "status": status}
    with _log_lock:
        try:
            with LOG_FILE.open("a") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            _log_count[0] += 1
            if _log_count[0] > LOG_MAX:
                lines = LOG_FILE.read_text(errors="replace").splitlines()[-LOG_MAX:]
                LOG_FILE.write_text("".join(ln + "\n" for ln in lines))
                _log_count[0] = len(lines)
        except OSError:
            pass


def read_log() -> list:
    try:
        out = []
        for ln in LOG_FILE.read_text(errors="replace").splitlines():
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
        return out
    except OSError:
        return []


# ---------- rate limit (in-memory, хвилинні вікна) ----------
_rl_lock = threading.Lock()
_rl = {}  # key_id -> {"win": minute_ts, "n": count}


def _rate_ok(key_id: str, rpm_limit: int) -> bool:
    if rpm_limit <= 0:
        return True
    win = int(time.time() // 60)
    with _rl_lock:
        st = _rl.get(key_id)
        if not st or st["win"] != win:
            st = {"win": win, "n": 0}
            _rl[key_id] = st
            if len(_rl) > 500:  # прибирання старих вікон
                _rl = {k: v for k, v in _rl.items() if v["win"] >= win - 2}
        if st["n"] >= rpm_limit:
            return False
        st["n"] += 1
        return True


# ---------- міні-апп шлюзу ----------
gw = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def _bearer(req: Request) -> str:
    tok = req.headers.get("x-api-key", "").strip()
    if not tok:
        auth = req.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            tok = auth[7:].strip()
    return tok


def _find_key(tok: str):
    cfg = load_keys()
    if not cfg.get("enabled"):
        return None, cfg
    for k in cfg["keys"]:
        if k.get("enabled") and k.get("key") and hmac.compare_digest(k["key"], tok):
            return k, cfg
    return None, cfg


def _touch_key(k: dict, cfg: dict):
    k["usage_count"] = int(k.get("usage_count", 0)) + 1
    k["last_used"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        save_keys(cfg)
    except OSError:
        pass


def _unauth():
    return JSONResponse({"error": "Invalid API key"}, status_code=401)


def _model_allowed(k: dict, model: str) -> bool:
    allowed = k.get("allowed_models") or []
    return not allowed or model in allowed


def _proxy(req: Request, path: str, body: bytes, stream: bool):
    headers = {"Content-Type": req.headers.get("content-type", "application/json")}
    if req.headers.get("accept"):
        headers["Accept"] = req.headers["accept"]
    r = _Req(OLLAMA + path, data=body if body else None, method=req.method, headers=headers)
    resp = _urlopen(r, timeout=600)
    ctype = resp.headers.get("Content-Type", "application/json")
    if stream:
        def gen():
            try:
                while True:
                    chunk = resp.read(4096)
                    if not chunk:
                        break
                    yield chunk
            finally:
                resp.close()
        return StreamingResponse(gen(), status_code=resp.status, media_type=ctype)
    data = resp.read()
    resp.close()
    return Response(content=data, status_code=resp.status, media_type=ctype)


def _mk_post(path):
    async def handler(req: Request):
        body = await req.body()
        return _handle_sync(req, path, body)
    return handler


def _handle_sync(req: Request, path: str, body: bytes):
    model = ""
    try:
        model = (json.loads(body.decode("utf-8", "replace")) or {}).get("model", "") if body else ""
    except Exception:
        pass
    tok = _bearer(req)
    k, cfg = _find_key(tok) if tok else (None, load_keys())
    prefix = (k or {}).get("key_prefix", tok[:8] if tok else "-")
    if not k:
        apigw_log(prefix, model, False, 401)
        return _unauth()
    if model and not _model_allowed(k, model):
        apigw_log(prefix, model, False, 403)
        return JSONResponse({"error": "Model not allowed for this key"}, status_code=403)
    if not _rate_ok(k["id"], int(k.get("rpm_limit", 0) or 0)):
        apigw_log(prefix, model, False, 429)
        return JSONResponse({"error": "Rate limit exceeded (requests per minute)"}, status_code=429)
    _touch_key(k, cfg)
    stream = False
    try:
        stream = bool((json.loads(body.decode("utf-8", "replace")) or {}).get("stream")) if body else False
    except Exception:
        pass
    try:
        resp = _proxy(req, path, body, stream)
    except Exception as ex:
        apigw_log(prefix, model, False, 502)
        return JSONResponse({"error": f"Upstream error: {ex}"}, status_code=502)
    apigw_log(prefix, model, resp.status_code < 400, resp.status_code)
    try:  # токени: тільки з нестрімових відповідей Ollama (фінальний JSON)
        if not stream and resp.status_code < 400:
            _d = json.loads(resp.body.decode("utf-8", "replace"))
            from app_usage import record_usage
            record_usage(model, int(_d.get("prompt_eval_count", 0)),
                         int(_d.get("eval_count", 0)))
    except Exception:
        pass
    return resp


for _p in PROXY_PATHS:
    gw.post(_p)(_mk_post(_p))


@gw.get("/v1/models")
def gw_models(req: Request):
    tok = _bearer(req)
    k, cfg = _find_key(tok) if tok else (None, load_keys())
    prefix = (k or {}).get("key_prefix", tok[:8] if tok else "-")
    if not k:
        apigw_log(prefix, "", False, 401)
        return _unauth()
    _touch_key(k, cfg)
    try:
        resp = _proxy(req, "/v1/models", b"", False)
    except Exception as ex:
        apigw_log(prefix, "", False, 502)
        return JSONResponse({"error": f"Upstream error: {ex}"}, status_code=502)
    apigw_log(prefix, "", resp.status_code < 400, resp.status_code)
    return resp


# ---------- запуск/зупинка шлюзу ----------
_gw_state = {"server": None, "thread": None}
_gw_lock = threading.Lock()


def gw_running() -> bool:
    s = _gw_state["server"]
    return s is not None and not getattr(s, "should_exit", False)


def gw_start():
    with _gw_lock:
        if gw_running():
            return
        cfg = uvicorn.Config(gw, host=GW_HOST, port=GW_PORT, log_level="warning")
        server = uvicorn.Server(cfg)
        t = threading.Thread(target=server.run, daemon=True,
                             name="apigw-uvicorn")
        _gw_state["server"] = server
        _gw_state["thread"] = t
        t.start()


def gw_stop():
    with _gw_lock:
        s = _gw_state["server"]
        if s is not None:
            s.should_exit = True
        _gw_state["server"] = None
        _gw_state["thread"] = None


def ensure_gw():
    cfg = load_keys()
    if cfg.get("enabled") and not gw_running():
        gw_start()
    elif not cfg.get("enabled") and gw_running():
        gw_stop()


# ============================== сторінка /apigw ==============================
def _key_by_id(cfg: dict, kid: str):
    for k in cfg["keys"]:
        if k.get("id") == kid:
            return k
    return None


def _note(html_in: str) -> str:
    return f"<div class='top-note'>{html_in}</div>"


def _stats_24h():
    """(per-key[(prefix, ok, fail)], top_models[(model, n)]) за 24 год."""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    per_key, models = {}, {}
    for rec in read_log():
        t = str(rec.get("t", ""))
        if t < cutoff:
            continue
        p = str(rec.get("key_prefix", "-"))
        d = per_key.setdefault(p, {"ok": 0, "fail": 0})
        d["ok" if rec.get("ok") else "fail"] += 1
        m = str(rec.get("model", "-"))
        if m and m != "-":
            models[m] = models.get(m, 0) + 1
    keys = sorted(per_key.items(), key=lambda kv: -(kv[1]["ok"] + kv[1]["fail"]))
    top = sorted(models.items(), key=lambda kv: -kv[1])[:10]
    return keys, top


@router.get("/apigw", response_class=HTMLResponse)
def apigw_page(req: Request, new: str = "", show: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ensure_gw()
    cfg = load_keys()
    running = tcp_up(GW_PORT, host=GW_HOST)
    note = ""
    if new:
        k = _key_by_id(cfg, new)
        if k:
            note += _note(
                f"<span class='ok'>✓</span> Ключ <b>{e(k.get('name') or '—')}</b> створено. "
                f"Повний ключ (запиши зараз — більше не покажемо):<br>"
                f"<code style='font-size:15px;user-select:all'>{e(k['key'])}</code> "
                f"<span class='mut'>⚠ Зберігай його в безпечному місці.</span>")
    if show:
        k = _key_by_id(cfg, show)
        if k:
            note += _note(
                f"Повний ключ <b>{e(k.get('name') or '—')}</b> "
                f"<span class='mut'>(не закривай вікно з третіми особами; передавай лише довіреним):</span><br>"
                f"<code style='font-size:15px;user-select:all'>{e(k['key'])}</code>")

    st_badge = (f"<span class='badge ok'>працює на {GW_PORT}</span>" if running
                else "<span class='badge bad'>зупинено</span>")
    en_badge = (f"<span class='badge ok'>увімкнено</span>" if cfg.get("enabled")
                else "<span class='badge'>вимкнено</span>")
    toggle_btn = ("⏸ Вимкнути шлюз" if cfg.get("enabled") else "▶ Увімкнути шлюз")

    rows = ""
    for k in cfg["keys"]:
        allowed = ", ".join(k.get("allowed_models") or []) or "всі моделі"
        rpm = k.get("rpm_limit", 0) or 0
        rows += (
            f"<tr><td><b>{e(k.get('name') or '—')}</b></td>"
            f"<td><code>{e(k.get('key_prefix', ''))}…</code></td>"
            f"<td class='mut'>{e((k.get('created') or '')[:16].replace('T', ' '))}</td>"
            f"<td>{'без ліміту' if not rpm else str(rpm) + ' /хв'}</td>"
            f"<td class='mut'>{e(allowed)}</td>"
            f"<td>{e(k.get('usage_count', 0))}</td>"
            f"<td class='mut'>{e((k.get('last_used') or '—')[:16].replace('T', ' '))}</td>"
            f"<td><span class='badge {'ok' if k.get('enabled') else ''}'>"
            f"{'активний' if k.get('enabled') else 'вимкнений'}</span></td>"
            f"<td>"
            f"<form class='inline' method='post' action='/apigw/key/show' "
            f"onsubmit=\"return confirm('Показати повний ключ? Не передавай його стороннім.')\">"
            f"<input type='hidden' name='id' value='{e(k['id'])}'><button class='gray'>👁 Ключ</button></form> "
            f"<form class='inline' method='post' action='/apigw/key/toggle'>"
            f"<input type='hidden' name='id' value='{e(k['id'])}'><button class='gray'>"
            f"{'⏸' if k.get('enabled') else '▶'}</button></form> "
            f"<form class='inline' method='post' action='/apigw/key/delete' "
            f"onsubmit=\"return confirm('Видалити ключ? Клієнти з ним отримають 401.')\">"
            f"<input type='hidden' name='id' value='{e(k['id'])}'><button class='danger'>✕</button></form>"
            f"</td></tr>")
    if not rows:
        rows = "<tr><td colspan='9' class='mut'>Ключів ще немає — створи перший нижче.</td></tr>"

    tags = ollama_api("/api/tags") or {}
    opts = "".join(f"<option value='{e(m.get('name', ''))}'>{e(m.get('name', ''))}</option>"
                   for m in tags.get("models", []))
    models_select = (f"<select name='models' multiple size='6' style='min-width:240px'>{opts}</select>"
                     if opts else "<span class='mut'>Ollama недоступна — список моделей порожній "
                                  "(порожній вибір = всі моделі)</span>")

    per_key, top_models = _stats_24h()
    names = {k.get("key_prefix", ""): k.get("name") or k.get("key_prefix", "") for k in cfg["keys"]}
    stat_rows = "".join(
        f"<tr><td><code>{e(p)}…</code> {e(names.get(p, p))}</td>"
        f"<td><span class='ok'>{d['ok']}</span> / <span class='err'>{d['fail']}</span></td></tr>"
        for p, d in per_key) or "<tr><td colspan='2' class='mut'>Немає запитів за 24 год.</td></tr>"
    model_rows = "".join(f"<div class='kv'><span>{e(m)}</span><span>{n}</span></div>"
                         for m, n in top_models) or "<span class='mut'>Немає даних.</span>"

    example = (f"curl http://{HOST_IP}:{GW_PORT}/v1/chat/completions \\\n"
               f"  -H \"Authorization: Bearer lh-…\" \\\n"
               f"  -H \"Content-Type: application/json\" \\\n"
               f"  -d '{{\"model\": \"llama3\", \"messages\": [{{\"role\": \"user\", \"content\": \"Привіт\"}}]}}'")
    usage = (
        "<h2>Як використати</h2><div class='card'>"
        "<p>Шлюз на <code>127.0.0.1:11435</code> — доступ з LAN через "
        f"<code>http://{e(HOST_IP)}:{GW_PORT}</code> (опційно опублікуй через caddy з TLS).</p>"
        f"<pre>{e(example)}</pre>"
        "<p class='mut'>Альтернативний заголовок: <code>X-API-Key: lh-…</code>. "
        "Ендпоінти <code>/v1/chat/completions</code>, <code>/v1/completions</code>, <code>/v1/models</code> — "
        "OpenAI-сумісні: підійдуть IDE-розширення (Continue, Cline, openai-cli) — base URL "
        f"<code>http://{e(HOST_IP)}:{GW_PORT}/v1</code>, API key — твій ключ. "
        "Також проксіюються нативні <code>/api/generate</code> та <code>/api/chat</code>.</p></div>")

    body = f"""
{head('API-шлюз', 'Ключі доступу до Ollama з квотами: видай ключ, обмеж моделі та rate, дивись використання.')}
{note}
<h2>Стан шлюзу</h2>
<div class='card'>
<div class='kv'><span>Слухає</span><span>{st_badge} <span class='mut'>· {GW_HOST}:{GW_PORT}</span></span></div>
<div class='kv'><span>Глобальний перемикач</span><span>{en_badge}</span></div>
<form method='post' action='/apigw/toggle' style='margin-top:10px'>
<button class='gray'>{toggle_btn}</button>
<span class='mut' style='margin-left:12px'>Шлюз слухає порт лише коли увімкнений; клієнти використовують Bearer-ключі.</span>
</form></div>
<h2>Ключі <span class='mut' data-tip='Повний ключ зберігається на сервері; у таблиці — лише префікс. Показ повного — за confirm.'>ⓘ</span></h2>
<div class='card' style='overflow-x:auto'>
<table><tr><th>Назва</th><th>Префікс</th><th>Створено</th><th>Ліміт</th><th>Дозволені моделі</th>
<th>Використань</th><th>Останнє</th><th>Стан</th><th>Дії</th></tr>{rows}</table></div>
<h2>Створити ключ</h2>
<div class='card'>
<form method='post' action='/apigw/key/add'>
<div class='row'>
<input name='name' placeholder='Назва (напр. Ноутбук, IDE)' style='flex:1;min-width:180px'>
<input name='rpm_limit' type='number' min='0' value='0' placeholder='Запитів/хв (0 = без ліміту)' style='flex:1;min-width:180px'>
</div>
<div style='margin-top:10px'>{models_select}
<span class='mut' style='margin-left:10px'>Ctrl/Shift — вибір кількох; нічого не вибрано = всі моделі.</span></div>
<br><button>Створити ключ</button>
</form></div>
<h2>Використання за 24 год</h2>
<div class='row'>
<div class='card stat'><table><tr><th>Ключ</th><th>OK / помилки</th></tr>{stat_rows}</table></div>
<div class='card stat'><h2 style='margin-top:0'>Топ моделей</h2>{model_rows}</div>
</div>
{usage}"""
    return page("API-шлюз", body, active="/apigw")


@router.post("/apigw/toggle")
def apigw_toggle(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_keys()
    cfg["enabled"] = not cfg.get("enabled")
    save_keys(cfg)
    ensure_gw()
    audit("apigw_toggle", f"enabled={cfg['enabled']}")
    return RedirectResponse("/apigw", 303)


@router.post("/apigw/key/add")
def apigw_key_add(req: Request, name: str = Form(""), rpm_limit: int = Form(0),
                   models: list[str] = Form([])):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_keys()
    key = "lh-" + secrets.token_urlsafe(24)
    rec = {"id": secrets.token_hex(4), "name": (name.strip() or "Ключ")[:40], "key": key,
           "key_prefix": key[:8], "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "allowed_models": [m for m in models if m][:40], "rpm_limit": max(0, int(rpm_limit or 0)),
           "enabled": True, "last_used": "", "usage_count": 0}
    cfg["keys"].append(rec)
    save_keys(cfg)
    audit("apigw_key_add", f"{rec['name']} prefix:{rec['key_prefix']} rpm:{rec['rpm_limit']} "
                           f"models:{len(rec['allowed_models'])}")
    return RedirectResponse(f"/apigw?new={rec['id']}", 303)


@router.post("/apigw/key/show")
def apigw_key_show(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_keys()
    k = _key_by_id(cfg, id)
    if not k:
        return RedirectResponse("/apigw", 303)
    audit("apigw_key_show", f"{k.get('name', '')[:30]} prefix:{k.get('key_prefix', '')}")
    return RedirectResponse(f"/apigw?show={k['id']}", 303)


@router.post("/apigw/key/toggle")
def apigw_key_toggle(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_keys()
    k = _key_by_id(cfg, id)
    if not k:
        return RedirectResponse("/apigw", 303)
    k["enabled"] = not k.get("enabled", True)
    save_keys(cfg)
    audit("apigw_key_toggle", f"{k.get('name', '')[:30]} -> {k['enabled']}")
    return RedirectResponse("/apigw", 303)


@router.post("/apigw/key/delete")
def apigw_key_delete(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_keys()
    k = _key_by_id(cfg, id)
    if not k:
        return RedirectResponse("/apigw", 303)
    cfg["keys"] = [x for x in cfg["keys"] if x.get("id") != id]
    save_keys(cfg)
    audit("apigw_key_delete", f"{k.get('name', '')[:30]} prefix:{k.get('key_prefix', '')}")
    return RedirectResponse("/apigw", 303)


# при імпорті: якщо шлюз був увімкнений — підняти його знову
try:
    if load_keys().get("enabled"):
        gw_start()
except Exception:
    pass
