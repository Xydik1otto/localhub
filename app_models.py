#!/usr/bin/env python3
"""LocalHub v2 — моделі Ollama та датасети: сторінки, pull з прогресом, створення моделей."""
import json, re, subprocess, threading, time, uuid
from pathlib import Path
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from common import (DATA, DATASETS_DIR, OLLAMA, audit, e, fmt_size, head,
                    ollama_api, page, session_ok, set_ip)

router = APIRouter()

MODEL_NAME_RE = re.compile(r"^[\w./:-]+$")
DATASET_FILE_RE = re.compile(r"^[\w-]+\.jsonl$")
MAX_UPLOAD = 50 * 2**20  # 50 МБ
GGUF_CHUNK = 8 * 2**20   # 8 МБ — потоковий запис GGUF
GGUF_MAX = 40 * 2**30    # ліміт розміру GGUF-файлу (40 ГБ)
GGUF_DIR = DATA / "gguf"
GGUF_FILE_RE = re.compile(r"^[\w.-]+\.gguf$")
GGUF_DIR.mkdir(exist_ok=True)

# {job_id: {"name","status","done","total","err","t0"}}
pull_jobs = {}


# ---------- парсинг прикладів датасету ----------
def dataset_examples(text):
    """JSONL-текст -> [(user, assistant), ...]. Підтримувані формати рядка:
    {"messages":[{role, content}, ...]}, {instruction, input?, output},
    {prompt, response|answer|completion}. Невалідні рядки пропускаються."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        user = assistant = None
        msgs = d.get("messages")
        if isinstance(msgs, list):
            for m in msgs:
                if not isinstance(m, dict):
                    continue
                role, content = m.get("role"), m.get("content")
                if not isinstance(content, str) or not content.strip():
                    continue
                if role == "user":
                    user = content.strip()
                elif role == "assistant":
                    assistant = content.strip()
        elif isinstance(d.get("instruction"), str) and isinstance(d.get("output"), str):
            user = d["instruction"].strip()
            if isinstance(d.get("input"), str) and d["input"].strip():
                user += "\n" + d["input"].strip()
            assistant = d["output"].strip()
        elif isinstance(d.get("prompt"), str):
            ans = d.get("response") or d.get("answer") or d.get("completion")
            if isinstance(ans, str):
                user = d["prompt"].strip()
                assistant = ans.strip()
        if user and assistant:
            out.append((user, assistant))
    return out


# ---------- фонова pull-задача ----------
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


POLL_JS = """
async function pollJobs(){
  try{
    const r = await fetch('/models/jobs');
    if(!r.ok) return;
    const d = await r.json();
    const ids = Object.keys(d.jobs);
    const box = document.getElementById('jobs');
    if(!ids.length){ box.innerHTML = ''; return; }
    let h = '';
    for(const id of ids){
      const j = d.jobs[id];
      const pct = j.total ? Math.min(100, Math.round(j.done/j.total*100)) : 0;
      const cls = j.status==='done' ? 'g' : (j.status==='error' ? 'b' : '');
      h += "<div class='kv'><span>"+j.name+"</span><span>"+pct+"% · "+j.status+
           (j.err ? " <span class='err'>"+j.err+"</span>" : "")+"</span></div>"+
           "<div class='bar "+cls+"'><i style='width:"+pct+"%'></i></div>";
    }
    box.innerHTML = h;
    if(ids.some(k => d.jobs[k].status==='done' || d.jobs[k].status==='error'))
      setTimeout(()=>location.reload(), 4000);
  }catch(err){}
}
setInterval(pollJobs, 2000); pollJobs();
"""


# ---------- /models ----------
@router.get("/models", response_class=HTMLResponse)
def models_page(req: Request, ok: str = "", err: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ps = ollama_api("/api/ps") or {}
    tags = ollama_api("/api/tags") or {}

    note = ""
    if ok == "gguf":
        note = "<div class='top-note'><span class='ok'>✓</span> GGUF-модель успішно імпортовано в Ollama.</div>"
    elif err == "gguf":
        note = ("<div class='top-note'><span class='err'>✗</span> Імпорт GGUF не вдався — деталі в аудиті. "
                ".gguf-файл залишено в DATA/gguf: можна повторити спробу або взяти інше імʼя.</div>")
    elif err == "gguf_name":
        note = ("<div class='top-note'><span class='err'>✗</span> Імпорт GGUF: потрібне коректне імʼя моделі "
                "(літери, цифри, _ . -) та файл із розширенням .gguf.</div>")
    elif err == "gguf_size":
        note = "<div class='top-note'><span class='err'>✗</span> GGUF-файл більший за 40 ГБ — видалено.</div>"
    elif err == "gguf_file":
        note = "<div class='top-note'><span class='err'>✗</span> Такого .gguf файлу немає в DATA/gguf.</div>"

    loaded = ""
    for m in ps.get("models", []):
        size = m.get("size") or 0
        vram = m.get("size_vram") or 0
        pct = round(vram / size * 100) if size else 0
        loaded += (f"<div class='kv'><span><b>{e(m.get('name', '?'))}</b></span>"
                   f"<span><span class='badge ok'>в памʼяті</span> · {pct}% GPU · "
                   f"{fmt_size(vram)}</span></div>")
    if not loaded:
        loaded = "<p class='mut' data-tip='Використайте «Завантажити», щоб помістити модель у памʼять'>Нічого не завантажено в памʼять.</p>"

    allm = ""
    for m in tags.get("models", []):
        name = e(m.get("name", "?"))
        det = m.get("details") or {}
        btn = (lambda act, lbl, cls, tip:
               f"<form class='inline' method='post' action='/models/{act}'>"
               f"<input type='hidden' name='name' value='{name}'>"
               f"<button class='{cls}' data-tip='{tip}'>{lbl}</button></form>")
        allm += (f"<tr><td><a href='/models/detail?name={name}'><b>{name}</b></a>"
                 f"<br><span class='mut'>{e(det.get('family', '—'))} · "
                 f"{e(det.get('parameter_size', '—'))}</span></td>"
                 f"<td>{fmt_size(m.get('size', 0))}</td>"
                 f"<td>{btn('load', 'Завантажити', 'gray', 'Помістити модель у памʼять (keep_alive 2 години)')}"
                 f" {btn('unload', 'Вивантажити', 'gray', 'Вивільнити модель із памʼяті (keep_alive 0)')}"
                 f" {btn('delete', 'Видалити', 'danger', 'Безповоротно видалити модель з диска')}</td></tr>")
    if not allm:
        allm = "<tr><td colspan='3'>Моделей немає. Завантажте першу через форму pull нижче.</td></tr>"

    datasets = sorted(DATASETS_DIR.glob("*.jsonl"))
    ds_opts = "".join(f"<option value='{e(p.name)}'>{e(p.name)}</option>" for p in datasets)
    base_opts = "".join(f"<option value='{e(m.get('name', ''))}'>{e(m.get('name', ''))}</option>"
                        for m in tags.get("models", []))

    gguf_rows = ""
    for p in sorted(GGUF_DIR.glob("*.gguf")):
        fname = e(p.name)
        try:
            sz = fmt_size(p.stat().st_size)
        except OSError:
            sz = "?"
        imp = (f"<form class='inline' method='post' action='/models/import-gguf-raw'>"
               f"<input type='hidden' name='filename' value='{fname}'>"
               f"<input name='name' placeholder=\"імʼя моделі\" required style='width:170px' "
               f"data-tip='Нове імʼя моделі в Ollama (літери, цифри, _ . -)'>"
               f"<input name='template' placeholder='chatml / llama3' style='width:150px' "
               f"data-tip='Template: chatml для qwen, llama3 для llama — або залиш порожнім'>"
               f"<button class='gray' data-tip='Створити модель Ollama з уже завантаженого .gguf'>Імпортувати</button></form>")
        dele = (f"<form class='inline' method='post' action='/models/delete-gguf' "
                f"onsubmit=\"return confirm('Видалити {fname}?')\">"
                f"<input type='hidden' name='filename' value='{fname}'>"
                f"<button class='danger' data-tip='Видалити .gguf — напр. якщо upload обірвався або файл непотрібний'>Видалити</button></form>")
        gguf_rows += f"<tr><td><b>{fname}</b></td><td>{sz}</td><td>{imp} {dele}</td></tr>"
    if not gguf_rows:
        gguf_rows = "<tr><td colspan='3'>Файлів .gguf у DATA/gguf немає.</td></tr>"

    body = f"""
{head('Моделі', 'Керування Ollama: завантаження у памʼять, pull нових, створення з датасетів')}
{note}
<div class='card' id='jobs'></div>
<h2>Завантажено в памʼять</h2>
<div class='card'>{loaded}</div>
<h2>Всі моделі <span class='mut' style='font-size:12px'>({len(tags.get('models', []))})</span></h2>
<div class='card'><table><tr><th>Модель</th><th>Розмір</th><th>Дії</th></tr>{allm}</table></div>
<h2>Завантажити нову модель (pull)</h2>
<div class='card'>
<form method='post' action='/models/pull' style='display:flex;gap:10px;flex-wrap:wrap'>
<input name='name' placeholder='напр. llama3.2:3b або qwen2.5-coder:7b' style='flex:1;min-width:260px'
       data-tip='Імʼя моделі в реєстрі Ollama (library.ollama.com). Теги через двокрапку, напр. llama3.2:3b'>
<button>Завантажити з реєстру</button></form>
<p class='mut' style='font-size:12px'>Прогрес оновлюється кожні 2 секунди нижче.</p>
</div>
<h2>Створити модель з датасету</h2>
<div class='card'>
<form method='post' action='/models/create'>
<div class='row'>
<select name='base' data-tip='Базова модель, від якої успадковуються ваги'> {base_opts or "<option value=''>— немає моделей —</option>"}</select>
<select name='dataset' data-tip='JSONL-датасет із розділу «Датасети»'>{ds_opts or "<option value=''>— немає датасетів —</option>"}</select>
<input name='name' placeholder="нове ім'я, напр. my-assistant" data-tip='Імʼя нової моделі: літери, цифри, _ . - (до 40 символів)'>
</div>
<div class='row' style='margin-top:10px'>
<select name='count' data-tip='Скільки пар прикладів із датасету вшити в Modelfile (обрізання зверху вниз)'>
<option value='4'>4 приклади</option>
<option value='8'>8 прикладів</option>
<option value='12' selected>12 прикладів</option>
<option value='24'>24 приклади</option>
</select>
<input name='temperature' type='number' min='0' max='2' step='0.1' value='0.7' style='width:130px'
       data-tip='Temperature 0.0–2.0 (крок 0.1): нижче — точніші/детермінованіші відповіді'>
<span class='mut' style='align-self:center'>прикладів · temperature</span>
</div>
<br><textarea name='system' rows='3' placeholder='Системна інструкція (необовʼязково), напр.: Ти — стислий помічник, відповідай українською.'></textarea>
<br><br><button>Створити модель</button>
<p class='mut' style='font-size:12px'>Обрані пари прикладів вшиваються в Modelfile (MESSAGE USER/ASSISTANT) разом із PARAMETER temperature.</p>
</form></div>
<h2>⬆ Імпорт GGUF файлу</h2>
<div class='card'>
<form method='post' action='/models/import-gguf' enctype='multipart/form-data'>
<div class='row'>
<input name='name' placeholder="нове ім'я моделі, напр. my-qwen" required
       data-tip='Імʼя нової моделі в Ollama: літери, цифри, _ . - (до 40 символів)'>
<input type='file' name='file' accept='.gguf' required
       data-tip='Завантаж .gguf на своєму ПК з huggingface.co (там CDN доступний) і передай файлом по LAN. Ліміт 40 ГБ'>
<input name='template' placeholder='template: chatml (qwen) / llama3 — або порожньо'
       data-tip='Template: chatml для qwen, llama3 для llama — або залиш порожнім (Ollama спробує взяти шаблон із метаданих GGUF)'>
</div>
<br><textarea name='system' rows='2' placeholder='System prompt (необовʼязково), напр.: Ти — стислий помічник, відповідай українською.'></textarea>
<br><br><button>⬆ Імпорт GGUF файлу</button>
<p class='mut' style='font-size:12px'>Файловий CDN huggingface.co заблокований на сервері, тому модель не можна pullʼнути звідси напряму.
Завантаж .gguf на своєму ПК з huggingface.co (там CDN доступний) і передай файлом по LAN.
Імпорт 5ГБ файлу займає ~1-2 хв по LAN + ~2 хв на імпорт в Ollama.</p>
</form></div>
<h2>Завантажені .gguf файли <span class='mut' style='font-size:12px'>(DATA/gguf)</span></h2>
<div class='card'><table><tr><th>Файл</th><th>Розмір</th><th>Дії</th></tr>{gguf_rows}</table></div>
<script>{POLL_JS}</script>"""
    return page("Моделі", body, active="/models")


@router.get("/models/jobs")
def models_jobs(req: Request):
    if not session_ok(req):
        return JSONResponse({"jobs": {}}, status_code=401)
    return JSONResponse({"jobs": pull_jobs})


@router.post("/models/pull")
async def models_pull(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    name = name.strip()
    if not MODEL_NAME_RE.match(name):
        audit("model_pull_reject", name[:80])
        return RedirectResponse("/models?err=name", 303)
    job_id = uuid.uuid4().hex[:12]
    pull_jobs[job_id] = {"name": name, "status": "запуск…", "done": 0,
                         "total": 0, "err": "", "t0": time.time()}
    # тримаємо словник компактним: прибираємо завершені задачі старші за 1 год
    now = time.time()
    for jid in [j for j, v in pull_jobs.items()
                if v["status"] in ("done", "error") and now - v["t0"] > 3600]:
        pull_jobs.pop(jid, None)
    threading.Thread(target=_pull_worker, args=(job_id, name), daemon=True).start()
    audit("model_pull_start", name)
    return RedirectResponse("/models", 303)


@router.post("/models/load")
def models_load(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ollama_api("/api/generate", "POST", {"model": name, "keep_alive": "2h"}, timeout=600)
    audit("model_load", name)
    return RedirectResponse("/models", 303)


@router.post("/models/unload")
def models_unload(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ollama_api("/api/generate", "POST", {"model": name, "keep_alive": 0}, timeout=60)
    audit("model_unload", name)
    return RedirectResponse("/models", 303)


@router.post("/models/delete")
def models_delete(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ollama_api("/api/delete", "DELETE", {"model": name}, timeout=30)
    audit("model_delete", name)
    return RedirectResponse("/models", 303)


# ---------- /datasets ----------
@router.get("/datasets", response_class=HTMLResponse)
def datasets_page(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    rows = ""
    for p in sorted(DATASETS_DIR.glob("*.jsonl")):
        try:
            n = len(dataset_examples(p.read_text(errors="replace")))
        except OSError:
            n = 0
        rows += (f"<tr><td><b>{e(p.name)}</b></td><td>{n}</td><td>{p.stat().st_size // 1024} КБ</td>"
                 f"<td><a href='/datasets/view?f={e(p.name)}'>Переглянути</a> "
                 f"<form class='inline' method='post' action='/datasets/delete' "
                 f"onsubmit=\"return confirm('Видалити {e(p.name)}?')\">"
                 f"<input type='hidden' name='name' value='{e(p.name)}'>"
                 f"<button class='danger' data-tip='Безповоротно видалити файл датасету'>Видалити</button></form></td></tr>")
    if not rows:
        rows = "<tr><td colspan='4'>Датасетів немає. Завантажте перший (.jsonl або .txt).</td></tr>"

    hint = ("<p class='mut' style='font-size:12px'>Формат JSONL — один JSON-обʼєкт на рядок. Приклади рядків:</p>"
            "<pre>{\"instruction\": \"Як сделать X?\", \"input\": \"\", \"output\": \"Так: ...\"}\n"
            "{\"prompt\": \"Питання?\", \"response\": \"Відповідь.\"}\n"
            "{\"messages\": [{\"role\": \"user\", \"content\": \"Привіт\"}, "
            "{\"role\": \"assistant\", \"content\": \"Привіт! Чим можу допомогти?\"}]}</pre>")

    body = f"""
{head('Датасети', 'Навчальні приклади для створення власних моделей Ollama')}
<h2>Список <span class='mut' style='font-size:12px'>({len(rows.splitlines())})</span></h2>
<div class='card'><table><tr><th>Файл</th><th>Прикладів</th><th>Розмір</th><th>Дії</th></tr>{rows}</table></div>
<h2>Завантажити датасет</h2>
<div class='card'>
<form method='post' action='/datasets/upload' enctype='multipart/form-data'>
<div class='row'>
<input name='name' placeholder="імʼя файлу, напр. faq-ua" data-tip='Без розширення — .jsonl буде додано автоматично'>
<input type='file' name='file' accept='.jsonl,.txt' data-tip='Файл до 50 МБ, розширення .jsonl або .txt'>
</div>
<br><textarea name='text' rows='5' placeholder='…або вставте вміст JSONL сюди (alternativa до файлу)'></textarea>
<br><br><button>Завантажити</button>
</form>
{hint}</div>"""
    return page("Датасети", body, active="/datasets")


@router.get("/datasets/view", response_class=HTMLResponse)
def datasets_view(req: Request, f: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not DATASET_FILE_RE.match(f):
        return RedirectResponse("/datasets", 303)
    path = DATASETS_DIR / f
    if not path.is_file():
        return RedirectResponse("/datasets", 303)
    text = path.read_text(errors="replace")
    examples = dataset_examples(text)
    prev = ""
    for user, assistant in examples[:10]:
        prev += f"<pre><b>USER:</b> {e(user)}\n<b>ASSISTANT:</b> {e(assistant)}</pre>"
    if not prev:
        prev = "<p class='err'>Не розпізнано жодного прикладу — перевірте формат JSONL.</p>"
    v_title = f"Датасет: {e(f)}"
    v_sub = f"{len(examples)} розпізнаних прикладів · превʼю перших 10"
    body = f"""
{head(v_title, v_sub)}
<div class='card'>{prev}</div>
<p><a href='/datasets'>← До списку датасетів</a></p>"""
    return page("Перегляд датасету", body, active="/datasets")


@router.post("/datasets/upload")
async def datasets_upload(req: Request, name: str = Form(""),
                          file: UploadFile = File(None), text: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    data = b""
    if file is not None and file.filename:
        stem = re.sub(r"[^\w-]", "_", Path(file.filename).stem.strip("._") or "dataset")[:40] or "dataset"
        chunks = []
        total = 0
        while chunk := await file.read(2**20):
            total += len(chunk)
            if total > MAX_UPLOAD:
                audit("dataset_upload_reject", f"{file.filename}: >50 МБ")
                return RedirectResponse("/datasets?err=size", 303)
            chunks.append(chunk)
        data = b"".join(chunks)
        if not name.strip():
            name = stem
    if text.strip():
        data = text.strip().encode()
    fname = re.sub(r"[^\w-]", "_", name.strip())[:40].strip("_")
    if not fname or not data:
        audit("dataset_upload_reject", name[:40] or "(порожньо)")
        return RedirectResponse("/datasets?err=empty", 303)
    if not fname.endswith(".jsonl"):
        fname += ".jsonl"
    (DATASETS_DIR / fname).write_bytes(data)
    audit("dataset_upload", f"{fname} ({len(data) // 1024} КБ)")
    return RedirectResponse("/datasets", 303)


@router.post("/datasets/delete")
async def datasets_delete(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not DATASET_FILE_RE.match(name):
        audit("dataset_delete_reject", name[:80])
        return RedirectResponse("/datasets", 303)
    path = DATASETS_DIR / name
    try:
        path.unlink()
        audit("dataset_delete", name)
    except OSError:
        pass
    return RedirectResponse("/datasets", 303)


# ---------- створення моделі з датасету ----------
@router.post("/models/create")
def models_create(req: Request, base: str = Form(""), dataset: str = Form(""),
                  name: str = Form(""), system: str = Form(""),
                        count: int = Form(12), temperature: float = Form(0.7)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not MODEL_NAME_RE.match(base) or not DATASET_FILE_RE.match(dataset) or not name.strip():
        audit("model_create_reject", f"{base} / {dataset} / {name[:40]}")
        return RedirectResponse("/models?err=create", 303)
    if not (1 <= count <= 24):
        count = 12
    temperature = round(min(2.0, max(0.0, temperature)), 2)
    safe_name = re.sub(r"[^\w.-]", "_", name.strip())[:40]
    path = DATASETS_DIR / dataset
    if not path.is_file():
        audit("model_create_reject", f"немає датасету {dataset}")
        return RedirectResponse("/models?err=create", 303)
    examples = dataset_examples(path.read_text(errors="replace"))[:count]

    lines = [f"FROM {base}"]
    system = system.strip()
    if system:
        lines.append(f'SYSTEM """{system.replace(chr(34) * 3, chr(39) * 3)}"""')
    lines.append(f"PARAMETER temperature {temperature}")
    for user, assistant in examples:
        u = user[:1500].replace('"""', "'''")
        a = assistant[:2500].replace('"""', "'''")
        lines.append(f'MESSAGE user """{u}"""')
        lines.append(f'MESSAGE assistant """{a}"""')

    mf = DATA / f"modelfile_{safe_name}.tmp"
    try:
        mf.write_text("\n".join(lines) + "\n")
        try:
            proc = subprocess.run(["ollama", "create", safe_name, "-f", str(mf)],
                                  timeout=300, capture_output=True, text=True)
            ok = proc.returncode == 0
            detail = f"{safe_name} з {dataset} ({len(examples)} пар, T={temperature})"
            audit("model_create" if ok else "model_create_fail",
                  detail if ok else f"{safe_name}: {proc.stderr[-200:]}")
        except Exception as ex:
            audit("model_create_fail", f"{safe_name}: {ex}")
    finally:
        try:
            mf.unlink()
        except OSError:
            pass
    return RedirectResponse("/models", 303)


# ---------- імпорт GGUF файлом (HF-CDN заблокований на сервері -> LAN-upload) ----------
# named templates для популярних сімейств: повний текст підставляється в Modelfile
_GGUF_TEMPLATES = {
    "chatml": "{{ if .System }}<|im_start|>system\n{{ .System }}<|im_end|>\n{{ end }}"
              "{{ if .Prompt }}<|im_start|>user\n{{ .Prompt }}<|im_end|>\n{{ end }}"
              "<|im_start|>assistant\n{{ .Response }}<|im_end|>\n",
    "llama3": "{{- if .System }}<|start_header_id|>system<|end_header_id|>\n\n{{ .System }}<|eot_id|>{{ end }}"
              "{{- if .Prompt }}<|start_header_id|>user<|end_header_id|>\n\n{{ .Prompt }}<|eot_id|>{{ end }}"
              "<|start_header_id|>assistant<|end_header_id|>\n\n{{ .Response }}<|eot_id|>\n",
}


def _gguf_ollama_create(gguf_path, safe_name, system="", template=""):
    """Modelfile FROM <абсолютний шлях до .gguf> (+ SYSTEM/TEMPLATE + temperature,
    стиль /models/create) -> `ollama create` з великим таймаутом (файли до 40 ГБ).
    True у разі успіху; при помилці — audit('gguf_import_fail', stderr)."""
    lines = [f"FROM {gguf_path.resolve()}"]
    system = system.strip()
    if system:
        lines.append(f'SYSTEM """{system.replace(chr(34) * 3, chr(39) * 3)}"""')
    tpl = template.strip()
    if tpl:
        tpl = _GGUF_TEMPLATES.get(tpl.lower(), tpl)
        if "{{" in tpl:
            lines.append(f'TEMPLATE """{tpl.replace(chr(34) * 3, chr(39) * 3)}"""')
    lines.append("PARAMETER temperature 0.7")
    mf = DATA / f"modelfile_{safe_name}.gguf.tmp"
    try:
        mf.write_text("\n".join(lines) + "\n")
        try:
            proc = subprocess.run(["ollama", "create", safe_name, "-f", str(mf)],
                                  timeout=1800, capture_output=True, text=True)
            if proc.returncode == 0:
                return True
            audit("gguf_import_fail", f"{safe_name}: ollama create: {(proc.stderr or '')[-300:]}")
        except Exception as ex:
            audit("gguf_import_fail", f"{safe_name}: {ex}")
    finally:
        try:
            mf.unlink()
        except OSError:
            pass
    return False


@router.post("/models/import-gguf")
async def models_import_gguf(req: Request, name: str = Form(""), system: str = Form(""),
                             template: str = Form(""), file: UploadFile = File(None)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    safe_name = re.sub(r"[^\w.-]", "_", name.strip())[:40]
    fname = (file.filename if file else "") or ""
    if not safe_name or not fname.lower().endswith(".gguf"):
        audit("gguf_import_fail", f"reject: {name[:40]} / {fname[:80]}")
        return RedirectResponse("/models?err=gguf_name", 303)
    dest = GGUF_DIR / f"{safe_name}.gguf"
    total = 0
    try:
        # потоковий запис: 8 МБ chunks з UploadFile.file, НЕ читаємо все в памʼять
        with dest.open("wb") as out:
            while chunk := await file.read(GGUF_CHUNK):
                total += len(chunk)
                out.write(chunk)
    except Exception as ex:
        audit("gguf_import_fail", f"{safe_name}: запис: {ex}")
        return RedirectResponse("/models?err=gguf", 303)
    if total > GGUF_MAX:
        try:
            dest.unlink()
        except OSError:
            pass
        audit("gguf_import_fail", f"{safe_name}: {fmt_size(total)} > 40 ГБ — файл видалено")
        return RedirectResponse("/models?err=gguf_size", 303)
    if _gguf_ollama_create(dest, safe_name, system, template):
        audit("gguf_import", f"{safe_name}: {fmt_size(total)} (ollama копіює blob у своє сховище)")
        try:
            dest.unlink()  # ollama create копіює вміст у blobs — оригінал більше не потрібен
        except OSError:
            pass
        return RedirectResponse("/models?ok=gguf", 303)
    return RedirectResponse("/models?err=gguf", 303)


@router.post("/models/import-gguf-raw")
async def models_import_gguf_raw(req: Request, filename: str = Form(""), name: str = Form(""),
                                 system: str = Form(""), template: str = Form("")):
    """Створити модель з .gguf, уже завантаженого в DATA/gguf (напр. після обірваного імпорту)."""
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    safe_name = re.sub(r"[^\w.-]", "_", name.strip())[:40]
    if not safe_name or not GGUF_FILE_RE.match(filename):
        audit("gguf_import_fail", f"raw reject: {filename[:80]} / {name[:40]}")
        return RedirectResponse("/models?err=gguf_name", 303)
    src = GGUF_DIR / filename
    if not src.is_file():
        audit("gguf_import_fail", f"raw: немає файлу {filename}")
        return RedirectResponse("/models?err=gguf_file", 303)
    if _gguf_ollama_create(src, safe_name, system, template):
        audit("gguf_import", f"{safe_name} з {filename} ({fmt_size(src.stat().st_size)})")
        return RedirectResponse("/models?ok=gguf", 303)
    return RedirectResponse("/models?err=gguf", 303)


@router.post("/models/delete-gguf")
async def models_delete_gguf(req: Request, filename: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not GGUF_FILE_RE.match(filename):
        audit("gguf_delete_reject", filename[:80])
        return RedirectResponse("/models", 303)
    try:
        (GGUF_DIR / filename).unlink()
        audit("gguf_delete", filename)
    except OSError:
        pass
    return RedirectResponse("/models", 303)


# ---------- детальна сторінка моделі ----------
def _kv(label, value):
    return f"<div class='kv'><span>{label}</span><span>{value}</span></div>"


def _pre_block(title, text, limit=3000):
    if not text:
        return ""
    text = str(text).strip()
    if len(text) > limit:
        text = text[:limit] + f"\n… (обрізано, всього {len(text)} символів)"
    return f"<h2>{title}</h2><div class='card'><pre>{e(text)}</pre></div>"


def _model_exists(name):
    tags = ollama_api("/api/tags") or {}
    return any(m.get("name") == name for m in tags.get("models", []))


def _detail_body(name, note=""):
    show = ollama_api("/api/show", "POST", {"model": name}, timeout=30) or {}
    ps = ollama_api("/api/ps") or {}
    tags = ollama_api("/api/tags") or {}
    entry = next((m for m in tags.get("models", []) if m.get("name") == name), None)

    size = (entry or {}).get("size", 0)
    modified = "—"
    if entry and entry.get("modified_at"):
        modified = str(entry["modified_at"]).replace("T", " ")[:19]

    loaded_row = _kv("Стан", "<span class='badge'>не в памʼяті</span>")
    for m in ps.get("models", []):
        if m.get("name") == name:
            s = m.get("size") or 0
            vram = m.get("size_vram") or 0
            pct = round(vram / s * 100) if s else 0
            loaded_row = _kv("Стан", f"<span class='badge ok'>в памʼяті</span> · {pct}% GPU · {fmt_size(vram)}")

    def act(act_, lbl, cls, tip):
        return (f"<form class='inline' method='post' action='/models/{act_}'>"
                f"<input type='hidden' name='name' value='{e(name)}'>"
                f"<button class='{cls}' data-tip='{tip}'>{lbl}</button></form>")

    buttons = (act("load", "Завантажити", "gray", "Помістити модель у памʼять (keep_alive 2 години)")
               + " " + act("unload", "Вивантажити", "gray", "Вивільнити модель із памʼяті (keep_alive 0)")
               + " " + act("delete", "Видалити", "danger", "Безповоротно видалити модель з диска"))

    det = show.get("details") or {}
    fam = e(det.get("family", "—"))
    if show.get("families"):
        fam += f" <span class='mut'>({e(', '.join(show['families']))})</span>"
    overview = "<div class='card'>" + "".join([
        _kv("Імʼя", f"<b>{e(name)}</b>"),
        _kv("Розмір", fmt_size(size) if size else "—"),
        _kv("Дата модифікації", modified),
        _kv("Сімейство", fam),
        _kv("Параметри", e(det.get("parameter_size", "—"))),
        _kv("Квантизація", e(det.get("quantization_level", "—"))),
        loaded_row,
    ]) + f"<br>{buttons}</div>"

    test_form = f"""
<h2>Тестовий запит</h2>
<div class='card'>
<form method='post' action='/models/detail/test'>
<input type='hidden' name='name' value='{e(name)}'>
<textarea name='prompt' rows='4' placeholder='Промпт для перевірки моделі, напр.: Привіт, хто ти?'></textarea>
<br><br><button>Надати запит</button>
<span class='mut' style='margin-left:12px'>stream: false — відповідь і швидкість (tok/s) зʼявляться вгорі сторінки.</span>
</form></div>"""

    top = f"<div class='top-note'>{note}</div>" if note else ""
    return (head(f"Модель: {e(name)}", "Детальна інформація з /api/show та /api/ps: license, template, parameters, стан памʼяті")
            + top + overview
            + _pre_block("License", show.get("license"), 2000)
            + _pre_block("System", show.get("system"), 3000)
            + _pre_block("Template", show.get("template"), 4000)
            + _pre_block("Parameters", show.get("parameters"), 2000)
            + _pre_block("Families", ", ".join(show.get("families") or []) or "", 500)
            + _pre_block("Modelfile", show.get("modelfile"), 6000)
            + test_form
            + "<p><a href='/models'>← До списку моделей</a></p>")


@router.get("/models/detail", response_class=HTMLResponse)
def models_detail(req: Request, name: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not MODEL_NAME_RE.match(name) or not _model_exists(name):
        return RedirectResponse("/models", 303)
    return page(f"Модель: {e(name)}", _detail_body(name), active="/models")


@router.post("/models/detail/test")
def models_detail_test(req: Request, name: str = Form(""), prompt: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    prompt = prompt.strip()[:8000]
    if not MODEL_NAME_RE.match(name) or not prompt:
        return RedirectResponse("/models", 303)
    res = ollama_api("/api/generate", "POST",
                     {"model": name, "prompt": prompt, "stream": False}, timeout=300) or {}
    if res.get("error"):
        note = f"<b>Тестовий запит:</b> <span class='err'>помилка Ollama: {e(res['error'])}</span>"
    elif "response" not in res:
        note = "<b>Тестовий запит:</b> <span class='err'>Ollama не відповіла.</span>"
    else:
        dur = res.get("eval_duration") or 0
        cnt = res.get("eval_count") or 0
        tps = f"{cnt / (dur / 1e9):.1f}" if dur and cnt else "—"
        extra = f" · {cnt} токенів за {dur / 1e9:.2f} с" if dur and cnt else ""
        note = (f"<b>Тестовий запит до {e(name)}:</b>"
                f"<pre>{e(res.get('response', ''))}</pre>"
                f"<span class='mut'>tok/s: <b>{tps}</b>{extra}</span>")
    audit("model_test", name)
    return page(f"Модель: {e(name)}", _detail_body(name, note), active="/models")
