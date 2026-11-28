#!/usr/bin/env python3
"""LocalHub v2 — повноцінний чат з локальними LLM (Ollama): NDJSON-стрімінг,
пресети системних промптів, історія розмов у JSON, бічна панель розмов."""
import json, threading, uuid
from datetime import datetime, timezone
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import (HTMLResponse, JSONResponse, RedirectResponse,
                               StreamingResponse)

from common import DATA, OLLAMA, audit, e, head, ollama_api, page, session_ok, set_ip

router = APIRouter()

PRESETS_FILE = DATA / "chat_presets.json"
HISTORY_FILE = DATA / "chat_history.json"
HISTORY_LIMIT = 200          # ліміт збережених розмов (найстаріші видаляються)
MAX_MSGS = 120               # ліміт повідомлень в одному запиті/розмові
MAX_CONTENT = 32000          # ліміт символів на повідомлення
_LOCK = threading.Lock()

_ROLES = {"system", "user", "assistant"}

DEFAULT_PRESETS = [
    {"id": "assistant", "name": "Асистент", "model": "", "temp": 0.7,
     "system": "Ти дружній асистент. Відповідай українською, чітко і по суті."},
    {"id": "coder", "name": "Кодер", "model": "", "temp": 0.2,
     "system": "Ти senior-програміст. Давай тільки код з короткими поясненнями, українською."},
    {"id": "reviewer", "name": "Рев'юер", "model": "", "temp": 0.3,
     "system": "Ти експерт з код-рев'ю. Шукай баги, вразливості безпеки та погані практики; "
               "вказуй на них конкретно і стисло, українською."},
    {"id": "translator", "name": "Перекладач", "model": "", "temp": 0.3,
     "system": "Ти точний перекладач. Перекладай наданий текст, зберігаючи зміст і стиль. "
               "Відповідай лише перекладом, без коментарів."},
]

CHAT_CSS = """
.chatwrap{display:flex;gap:14px;align-items:flex-start;flex-wrap:wrap}
.chatside{width:250px;flex-shrink:0}
.chatmain{flex:1;min-width:320px}
.convrow{display:flex;justify-content:space-between;align-items:center;gap:6px;padding:5px 8px;border-radius:8px}
.convrow:hover{background:#1b2029}
.convrow.convon{background:#20304d}
.convrow a{color:inherit;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}
#chatbox{height:480px;overflow-y:auto;background:#12151c;border:1px solid #232833;border-radius:10px;padding:12px;display:flex;flex-direction:column;gap:10px}
.msg{max-width:85%;padding:8px 12px;border-radius:10px}
.msg .who{font-size:11px;color:#8b94a6;margin-bottom:3px}
.msg .btxt{white-space:pre-wrap;word-break:break-word;font-family:ui-monospace,Consolas,'Courier New',monospace;font-size:13px;line-height:1.5}
.msg.user{align-self:flex-end;background:#20304d;color:#eaf0fa}
.msg.bot{align-self:flex-start;background:#171b22;border:1px solid #262c38}
.sysnote{background:#1a2233;border:1px solid #2c3b5e;border-radius:8px;padding:6px 10px;font-size:12.5px;color:#9fb0d0;white-space:pre-wrap;margin-bottom:8px}
@media(max-width:820px){.chatside{width:100%}#chatbox{height:380px}}
"""


# ---------- дані: пресети ----------
def _clean_preset(p):
    if not isinstance(p, dict):
        return None
    try:
        temp = float(p.get("temp", 0.7))
    except Exception:
        temp = 0.7
    temp = min(2.0, max(0.0, temp))
    pid = str(p.get("id") or "").strip()[:64]
    name = str(p.get("name") or "").strip()[:60]
    if not pid or not name:
        return None
    return {"id": pid, "name": name,
            "system": str(p.get("system") or "")[:8000],
            "model": str(p.get("model") or "").strip()[:120],
            "temp": temp}


def load_presets():
    try:
        lst = json.loads(PRESETS_FILE.read_text())
        assert isinstance(lst, list)
    except Exception:
        lst = [dict(p) for p in DEFAULT_PRESETS]
        _save_presets(lst)
        return lst
    out, seen = [], set()
    for p in lst:
        c = _clean_preset(p)
        if c and c["id"] not in seen:
            seen.add(c["id"])
            out.append(c)
    if not out:
        out = [dict(p) for p in DEFAULT_PRESETS]
        _save_presets(out)
    return out


def _save_presets(lst):
    PRESETS_FILE.write_text(json.dumps(lst, ensure_ascii=False, indent=1))


# ---------- дані: історія розмов ----------
def _clean_msgs(raw):
    out = []
    if not isinstance(raw, list):
        return out
    for m in raw[:MAX_MSGS]:
        if not isinstance(m, dict):
            continue
        role, content = m.get("role"), m.get("content")
        if role not in _ROLES or not isinstance(content, str):
            continue
        content = content.strip()
        if not content:
            continue
        out.append({"role": role, "content": content[:MAX_CONTENT]})
    return out


def load_history():
    try:
        lst = json.loads(HISTORY_FILE.read_text())
        assert isinstance(lst, list)
    except Exception:
        return []
    out = []
    for c in lst:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        out.append({"id": str(c["id"])[:64],
                    "title": str(c.get("title") or "Без назви")[:80],
                    "model": str(c.get("model") or ""),
                    "preset": str(c.get("preset") or ""),
                    "created": str(c.get("created") or ""),
                    "msgs": _clean_msgs(c.get("msgs"))})
    out.sort(key=lambda c: c["created"], reverse=True)
    return out


def _save_history(hist):
    hist.sort(key=lambda c: c.get("created") or "")
    if len(hist) > HISTORY_LIMIT:
        hist = hist[-HISTORY_LIMIT:]      # найстаріші видаляються
    HISTORY_FILE.write_text(json.dumps(hist, ensure_ascii=False, indent=1))


def _js_json(obj):
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _bubble(role, content, who):
    cls = "user" if role == "user" else "bot"
    return (f"<div class='msg {cls}'><div class='who'>{e(who)}</div>"
            f"<div class='btxt'>{e(content)}</div></div>")


# ============================== сторінка ==============================
@router.get("/chat", response_class=HTMLResponse)
def chat_page(req: Request, tab: str = "", open: str = "", edit: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    presets = load_presets()
    if tab == "presets":
        return page("Пресети чату", _presets_tab(presets, edit), "/chat")
    return page("Чат", _chat_tab(req, presets, open), "/chat")


def _chat_tab(req, presets, open_id):
    convs = load_history()
    conv = next((c for c in convs if c["id"] == open_id), None) if open_id else None
    models = []
    tags = ollama_api("/api/tags", timeout=8)
    if tags:
        for m in tags.get("models", []):
            if isinstance(m, dict) and m.get("name"):
                models.append(str(m["name"]))

    # --- бічна панель розмов ---
    items = ""
    for c in convs:
        title = c["title"]
        on = " convon" if conv and c["id"] == conv["id"] else ""
        short = title if len(title) <= 34 else title[:33] + "…"
        delbtn = ("<form class='inline' method='post' action='/chat/delete' "
                  "onsubmit=\"return confirm('Видалити цю розмову?')\">"
                  f"<input type='hidden' name='id' value='{e(c['id'])}'>"
                  "<button class='danger' title='Видалити'>Видалити</button></form>")
        items += (f"<div class='convrow{on}'><a href='/chat?open={e(c['id'])}' "
                  f"title='{e(title)}'>{e(short)}</a>{delbtn}</div>")
    n_info = f"<p class='mut' style='font-size:12px'>Розмов: {len(convs)} / {HISTORY_LIMIT}</p>" if convs else ""
    empty = "<p class='mut' style='font-size:12.5px'>Поки немає розмов.</p>"
    sidebar = (f"<div class='card chatside'><a href='/chat' class='nav' style='margin-bottom:10px'>＋ Нова розмова</a>"
               f"{items or empty}{n_info}"
               f"<p style='margin:10px 0 0'><a href='/chat?tab=presets'>Пресети</a></p></div>")

    # --- селекти ---
    mopts = ""
    for m in models:
        sel = " selected" if conv and conv.get("model") == m else ""
        mopts += f"<option value='{e(m)}'{sel}>{e(m)}</option>"
    if conv and conv.get("model") and conv["model"] not in models:
        mopts += f"<option value='{e(conv['model'])}' selected>{e(conv['model'])} (не встановлена)</option>"
    if not mopts:
        mopts = "<option value=''>— немає моделей —</option>"
    popts = "<option value=''>— без пресету —</option>"
    for p in presets:
        sel = " selected" if conv and conv.get("preset") == p["id"] else ""
        popts += f"<option value='{e(p['id'])}'{sel}>{e(p['name'])}</option>"
    title_val = e(conv["title"]) if conv else ""

    msgs_html = ""
    sysnote = ""
    if conv:
        for m in conv["msgs"]:
            if m["role"] == "system":
                sysnote = (f"<div class='sysnote'><b>Системний промпт:</b><br>{e(m['content'])}</div>")
            else:
                who = "Ви" if m["role"] == "user" else (conv.get("model") or "Асистент")
                msgs_html += _bubble(m["role"], m["content"], who)
    else:
        msgs_html = "<p class='mut'>Почніть розмову — повідомлення з'являться тут.</p>"

    body = (head("Чат", "Розмова з локальними моделями Ollama. Відповіді стрімляться в реальному часі.")
            + (f"<div class='top-note'>Відкрито розмову «{e(conv['title'])}» · "
               f"<a href='/chat'>Нова розмова</a></div>" if conv else "")
            + f"<style>{CHAT_CSS}</style>"
            + f"<div class='chatwrap' style='margin-top:12px'>{sidebar}"
            + f"<div class='chatmain'>"
            + f"<div class='row' style='margin-bottom:10px'>"
            + f"<select id='model' style='min-width:210px'>{mopts}</select>"
            + f"<select id='preset' style='min-width:170px'>{popts}</select>"
            + f"<input id='title' placeholder='Назва розмови (необовʼязково)' maxlength='80' value='{title_val}' style='flex:1;min-width:160px'>"
            + f"</div><div id='sysbox'>{sysnote}</div>"
            + f"<div id='chatbox'>{msgs_html}</div>"
            + f"<form onsubmit='return false' style='display:flex;gap:8px;margin-top:10px;align-items:flex-end'>"
            + f"<textarea id='msginp' rows='3' placeholder='Повідомлення… (Enter — надіслати, Shift+Enter — новий рядок)' style='flex:1'></textarea>"
            + f"<button id='sendbtn' type='button'>Надіслати</button></form>"
            + f"<p class='mut' style='font-size:12px;margin:8px 0 0'>Системний промпт обраного пресету додається "
              f"першим повідомленням. Історія зберігається локально на сервері.</p>"
            + f"</div></div>"
            + f"<script>{_chat_js_data(open_id if conv else '', conv['msgs'] if conv else [])}</script>")
    return body


_CHAT_JS_TMPL = r"""
const PRESETS = __PRESETS__;
let OPEN_ID = __OPEN_ID__;
let msgs = __MSGS__.filter(m => m.role !== 'system').map(m => ({role: m.role, content: m.content}));
const box = document.getElementById('chatbox');
const inp = document.getElementById('msginp');
const btn = document.getElementById('sendbtn');
const presel = document.getElementById('preset');
const modelsel = document.getElementById('model');
const titleinp = document.getElementById('title');
const sysbox = document.getElementById('sysbox');

function addMsg(role, text, who){
  const w = document.createElement('div');
  w.className = 'msg ' + (role === 'user' ? 'user' : 'bot');
  const wh = document.createElement('div'); wh.className = 'who';
  wh.textContent = who || (role === 'user' ? 'Ви' : 'Асистент');
  const t = document.createElement('div'); t.className = 'btxt'; t.textContent = text;
  w.appendChild(wh); w.appendChild(t); box.appendChild(w);
  box.scrollTop = box.scrollHeight;
  return t;
}
function curPreset(){ return PRESETS.find(p => p.id === presel.value) || null; }
function showSys(){
  const p = curPreset();
  sysbox.innerHTML = '';
  if(p && p.system && p.system.trim()){
    const d = document.createElement('div'); d.className = 'sysnote';
    const b = document.createElement('b'); b.textContent = 'Системний промпт: ';
    d.appendChild(b); d.appendChild(document.createTextNode(p.system.trim()));
    sysbox.appendChild(d);
  }
}
presel.addEventListener('change', () => {
  showSys();
  const p = curPreset();
  if(p && p.model){
    for(const o of modelsel.options){ if(o.value === p.model){ modelsel.value = p.model; break; } }
  }
});
showSys();
function payload(){
  const out = [];
  const p = curPreset();
  if(p && p.system && p.system.trim()) out.push({role: 'system', content: p.system.trim()});
  for(const m of msgs) out.push({role: m.role, content: m.content});
  return out;
}
let busy = false;
async function save(){
  try{
    const r = await fetch('/chat/save', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({id: OPEN_ID, title: titleinp.value.trim(), model: modelsel.value,
                            preset: presel.value, messages: payload()})});
    if(r.ok){ const d = await r.json(); if(d.id) OPEN_ID = d.id; }
  }catch(e){}
}
async function send(){
  if(busy) return;
  const text = inp.value.trim();
  if(!text) return;
  const model = modelsel.value;
  if(!model){ alert('Спочатку оберіть модель.'); return; }
  busy = true; btn.disabled = true;
  inp.value = '';
  if(!titleinp.value.trim()) titleinp.value = text.slice(0, 60);
  msgs.push({role: 'user', content: text});
  addMsg('user', text);
  const td = addMsg('assistant', '', model);
  let full = '';
  try{
    const resp = await fetch('/chat/send', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({model: model, messages: payload(), temp: curPreset() ? curPreset().temp : null})});
    if(!resp.ok || !resp.body) throw new Error('HTTP ' + resp.status);
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    while(true){
      const r = await reader.read();
      if(r.done) break;
      buf += dec.decode(r.value, {stream: true});
      let i;
      while((i = buf.indexOf('\n')) >= 0){
        const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
        if(!line) continue;
        let obj; try{ obj = JSON.parse(line); }catch(e){ continue; }
        if(obj.error) throw new Error(String(obj.error));
        const t = obj.message && obj.message.content ? obj.message.content : '';
        if(t){ full += t; td.textContent += t; box.scrollTop = box.scrollHeight; }
      }
    }
  }catch(ex){
    td.textContent += (td.textContent ? '\n' : '') + 'Помилка: ' + ex.message;
  }
  if(full){
    msgs.push({role: 'assistant', content: full});
    await save();
  }
  busy = false; btn.disabled = false; inp.focus();
}
btn.addEventListener('click', send);
inp.addEventListener('keydown', ev => {
  if(ev.key === 'Enter' && !ev.shiftKey){ ev.preventDefault(); send(); }
});
"""


def _chat_js_data(open_id, msgs):
    js = _CHAT_JS_TMPL.replace("__PRESETS__", _js_json(load_presets()))
    js = js.replace("__OPEN_ID__", _js_json(open_id or ""))
    js = js.replace("__MSGS__", _js_json(msgs if msgs else []))
    return js


# ============================== стрімінг ==============================
@router.post("/chat/send")
async def chat_send(req: Request):
    if not session_ok(req):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    set_ip(req)
    try:
        d = await req.json()
    except Exception:
        d = {}
    if not isinstance(d, dict):
        return JSONResponse({"error": "bad request"}, status_code=400)
    model = str(d.get("model") or "").strip()[:120]
    messages = _clean_msgs(d.get("messages"))
    if not model or not messages:
        return JSONResponse({"error": "потрібні model та messages"}, status_code=400)
    payload = {"model": model, "messages": messages, "stream": True}
    temp = d.get("temp")
    if isinstance(temp, (int, float)) and 0.0 <= float(temp) <= 2.0:
        payload["options"] = {"temperature": round(float(temp), 3)}

    def gen():
        try:
            body = json.dumps(payload).encode()
            r = _Req(OLLAMA + "/api/chat", data=body, method="POST",
                     headers={"Content-Type": "application/json"})
            with _urlopen(r, timeout=600) as resp:
                for raw in resp:
                    line = raw.strip()
                    if line:
                        yield line + b"\n"
                        try:  # фінальний рядок містить лічильники токенів
                            _d = json.loads(line)
                            if _d.get("done"):
                                from app_usage import record_usage
                                record_usage(model, int(_d.get("prompt_eval_count", 0)),
                                             int(_d.get("eval_count", 0)))
                        except Exception:
                            pass
        except Exception as ex:
            yield (json.dumps({"error": str(ex)[:300]}, ensure_ascii=False) + "\n").encode()

    return StreamingResponse(gen(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache"})


# ============================== збереження ==============================
@router.post("/chat/save")
async def chat_save(req: Request):
    if not session_ok(req):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    set_ip(req)
    try:
        d = await req.json()
    except Exception:
        d = {}
    if not isinstance(d, dict):
        return JSONResponse({"error": "bad request"}, status_code=400)
    msgs = _clean_msgs(d.get("messages"))
    if not msgs:
        return JSONResponse({"error": "порожня розмова"}, status_code=400)
    title = str(d.get("title") or "").strip()[:80]
    if not title:
        first = next((m["content"] for m in msgs if m["role"] == "user"), "")
        title = (first[:60] or "Розмова")
    model = str(d.get("model") or "").strip()[:120]
    preset = str(d.get("preset") or "").strip()[:64]
    with _LOCK:
        try:
            hist = json.loads(HISTORY_FILE.read_text())
            assert isinstance(hist, list)
        except Exception:
            hist = []
        cid = str(d.get("id") or "").strip()[:64]
        rec = next((c for c in hist if isinstance(c, dict) and c.get("id") == cid), None) if cid else None
        if rec is None:
            cid = uuid.uuid4().hex[:12]
            rec = {"id": cid, "created": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            hist.append(rec)
        rec["title"] = title
        rec["model"] = model
        rec["preset"] = preset
        rec["msgs"] = msgs
        _save_history(hist)
    audit("chat_save", f"{title} | model={model} | preset={preset} | msgs={len(msgs)}")
    return JSONResponse({"id": cid})


@router.post("/chat/delete")
def chat_delete(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cid = id.strip()[:64]
    with _LOCK:
        try:
            hist = json.loads(HISTORY_FILE.read_text())
            assert isinstance(hist, list)
        except Exception:
            hist = []
        gone = next((c for c in hist if isinstance(c, dict) and c.get("id") == cid), None)
        hist = [c for c in hist if not (isinstance(c, dict) and c.get("id") == cid)]
        _save_history(hist)
    if gone:
        audit("chat_delete", f"{gone.get('title', '')} (id={cid})")
    return RedirectResponse("/chat", 303)


# ============================== пресети ==============================
def _presets_tab(presets, edit_id):
    editing = next((p for p in presets if p["id"] == edit_id), None) if edit_id else None
    ev = lambda k: e(editing[k]) if editing else ""
    etemp = f"{editing['temp']:.1f}".rstrip("0").rstrip(".") if editing and editing["temp"] is not None else "0.7"
    cancel = f" <a href='/chat?tab=presets' style='margin-left:8px'>Скасувати</a>" if editing else ""
    form = (f"<div class='card'><h2 style='margin-top:0'>{'Редагувати пресет' if editing else 'Новий пресет'}</h2>"
            f"<form method='post' action='/chat/preset/save'>"
            f"<input type='hidden' name='id' value='{ev('id')}'>"
            f"<div class='row'><input name='name' placeholder='Назва' maxlength='60' required value='{ev('name')}' style='min-width:200px'>"
            f"<input name='model' placeholder='Модель за замовчуванням (необовʼязково)' maxlength='120' value='{ev('model')}' style='min-width:220px'>"
            f"<input name='temp' type='number' step='0.1' min='0' max='2' placeholder='temp' value='{etemp}' data-tip='Температура 0–2 (менше — детермінованіше)' style='width:110px'>"
            f"</div><textarea name='system' rows='4' placeholder='Системний промпт…' style='margin-top:10px'>{ev('system')}</textarea>"
            f"<div style='margin-top:10px'><button>Зберегти</button>{cancel}</div></form></div>")
    rows = ""
    for p in presets:
        sys_prev = p["system"][:80] + ("…" if len(p["system"]) > 80 else "")
        delform = ("<form class='inline' method='post' action='/chat/preset/delete' "
                   "onsubmit=\"return confirm('Видалити цей пресет?')\">"
                   f"<input type='hidden' name='id' value='{e(p['id'])}'>"
                   "<button class='danger'>Видалити</button></form>")
        rows += (f"<tr><td><b>{e(p['name'])}</b></td><td>{e(p['model'] or '—')}</td>"
                 f"<td>{p['temp']}</td><td class='mut'>{e(sys_prev) or '—'}</td>"
                 f"<td><a href='/chat?tab=presets&edit={e(p['id'])}'>Редагувати</a> {delform}</td></tr>")
    table = (f"<div class='card'><table><tr><th>Назва</th><th>Модель</th><th>Temp</th>"
             f"<th>Системний промпт</th><th></th></tr>{rows}</table></div>"
             if rows else "<p class='mut'>Пресетів немає — додайте перший.</p>")
    return (head("Пресети чату", "Готові профілі: системний промпт, модель і температура.")
            + f"<p style='margin:0 0 10px'><a href='/chat'>До чату</a></p>" + form
            + f"<h2>Список пресетів</h2>" + table)


@router.post("/chat/preset/save")
def preset_save(req: Request, id: str = Form(""), name: str = Form(""),
                system: str = Form(""), model: str = Form(""), temp: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    name = name.strip()[:60]
    if not name:
        return RedirectResponse("/chat?tab=presets", 303)
    try:
        t = float(str(temp).replace(",", "."))
    except Exception:
        t = 0.7
    t = min(2.0, max(0.0, t))
    pid = id.strip()[:64]
    with _LOCK:
        presets = load_presets()
        rec = next((p for p in presets if p["id"] == pid), None) if pid else None
        if rec is None:
            pid = uuid.uuid4().hex[:8]
            rec = {"id": pid}
            presets.append(rec)
        rec["name"] = name
        rec["system"] = system.strip()[:8000]
        rec["model"] = model.strip()[:120]
        rec["temp"] = t
        _save_presets(presets)
    audit("preset_save", f"{name} (id={pid}, model={rec['model'] or '-'}, temp={t})")
    return RedirectResponse("/chat?tab=presets", 303)


@router.post("/chat/preset/delete")
def preset_delete(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    pid = id.strip()[:64]
    with _LOCK:
        presets = load_presets()
        gone = next((p for p in presets if p["id"] == pid), None)
        presets = [p for p in presets if p["id"] != pid]
        _save_presets(presets)
    if gone:
        audit("preset_delete", f"{gone['name']} (id={pid})")
    return RedirectResponse("/chat?tab=presets", 303)
