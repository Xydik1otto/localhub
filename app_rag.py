#!/usr/bin/env python3
"""LocalHub v2 — RAG-база знань «Питай свої документи».

Ембединги через локальний Ollama (nomic-embed-text), косинусний пошук
чистим Python, відповіді через /api/generate. Сховище: DATA/rag_store.json.
"""
import json, math, re, threading, time, uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from urllib.parse import quote

from common import DATA, audit, e, head, ollama_api, page, session_ok, set_ip

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

STORE_FILE = DATA / "rag_store.json"
MAX_STORE = 50 * 2**20          # ліміт розміру rag_store.json (~50 МБ)
MAX_UPLOAD = 2 * 2**20          # ліміт файлу, що завантажується (2 МБ)
CHUNK_SIZE = 800                # цільова довжина чанка, символів
OVERLAP = 100                   # перекриття між сусідніми чанками
TOP_K = 5                       # скільки чанків підставляти в контекст
EMBED_MODEL = "nomic-embed-text"
ASK_TIMEOUT = 300
EMBED_TIMEOUT = 30
SYS_PROMPT = ("Відповідай українською, спираючись тільки на наданий контекст; "
              "якщо відповіді немає в контексті — скажи це.")

_lock = threading.Lock()


def _redir(msg="", err=""):
    """Редирект на /rag з URL-закодованим повідомленням/помилкою."""
    if msg:
        return RedirectResponse("/rag?msg=" + quote(msg), 303)
    if err:
        return RedirectResponse("/rag?err=" + quote(err), 303)
    return RedirectResponse("/rag", 303)


# ---------- сховище ----------
def _empty_store():
    return {"docs": [], "vectors": {}, "texts": {}}


def load_store():
    try:
        st = json.loads(STORE_FILE.read_text())
        if not isinstance(st, dict):
            return _empty_store()
    except Exception:
        return _empty_store()
    st.setdefault("docs", [])
    st.setdefault("vectors", {})
    st.setdefault("texts", {})
    return st


def _estimate_size(st):
    """Швидка верхня оцінка розміру JSON (до serialize): числа ≤8 байтів кожне."""
    n_nums = sum(len(v) * len(vec) for vec in st["vectors"].values() for v in vec)
    head = len(json.dumps({"docs": st["docs"], "texts": st["texts"]}, ensure_ascii=False).encode())
    return n_nums * 8 + head + 4096


def save_store(st):
    """Пише сховище; повертає (ok, розмір_байт). Відмова при перевищенні ліміту."""
    est = _estimate_size(st)
    if est > MAX_STORE:
        return False, est
    payload = json.dumps(st, ensure_ascii=False)
    size = len(payload.encode())
    if size > MAX_STORE:
        return False, size
    tmp = STORE_FILE.with_suffix(".tmp")
    tmp.write_text(payload)
    tmp.replace(STORE_FILE)
    return True, size


def store_size():
    try:
        return STORE_FILE.stat().st_size
    except OSError:
        return 0


def fmt_mb(b):
    if b >= 2**20:
        return f"{b / 2**20:.1f} МБ"
    return f"{b / 2**10:.0f} КБ"


# ---------- чанкінг ----------
def chunk_text(text):
    """Розбивка по ~800 символів на абзацних межах (\\n\\n), перекриття 100 символів."""
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        return []
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    parts = []
    for p in paras:                      # надто довгий абзац — жорстко ріжемо
        while len(p) > CHUNK_SIZE:
            cut = p.rfind(" ", CHUNK_SIZE // 2, CHUNK_SIZE)
            if cut <= 0:
                cut = CHUNK_SIZE
            parts.append(p[:cut])
            p = p[max(cut - OVERLAP, 0):].lstrip()
        if p:
            parts.append(p)
    chunks, cur = [], ""
    for p in parts:
        cand = (cur + "\n\n" + p) if cur else p
        if len(cand) > CHUNK_SIZE and cur:
            chunks.append(cur)
            tail = cur[-OVERLAP:].strip()
            cur = (tail + "\n\n" + p) if tail else p
        else:
            cur = cand
    if cur:
        chunks.append(cur)
    return chunks


# ---------- ембединги та пошук ----------
def has_embed_model():
    tags = ollama_api("/api/tags", "GET", None, 5)
    if not tags:
        return False
    for m in tags.get("models", []):
        name = (m.get("name") or "").split(":")[0]
        if name == EMBED_MODEL:
            return True
    return False


def embed(text):
    """Вектор чанка/питання або None при помилці."""
    r = ollama_api("/api/embeddings", "POST",
                   {"model": EMBED_MODEL, "prompt": text}, EMBED_TIMEOUT)
    if not r or not isinstance(r.get("embedding"), list) or not r["embedding"]:
        return None
    return [round(float(x), 4) for x in r["embedding"]]


def _norm2(v):
    return sum(x * x for x in v) or 1e-12


def _cosine(a, b):
    n = min(len(a), len(b))
    if n == 0:
        return 0.0
    dot = sum(a[i] * b[i] for i in range(n))
    return dot / (math.sqrt(_norm2(a)) * math.sqrt(_norm2(b)))


def search(st, qvec, top=TOP_K):
    """Топ-K чанків: (score, doc_id, chunk_idx) — чистий Python, без numpy."""
    names = {d["id"]: d.get("name", "?") for d in st["docs"]}
    hits = []
    for doc_id, vecs in st["vectors"].items():
        for idx, v in enumerate(vecs):
            if not v:
                continue
            hits.append((_cosine(qvec, v), doc_id, idx))
    hits.sort(key=lambda h: h[0], reverse=True)
    out = []
    for score, doc_id, idx in hits[:top]:
        out.append({"score": score, "doc_id": doc_id, "idx": idx,
                    "name": names.get(doc_id, "?"),
                    "text": (st["texts"].get(doc_id) or [""] * (idx + 1))[idx]
                    if idx < len(st["texts"].get(doc_id) or []) else ""})
    return out


# ---------- сторінка ----------
def _msg_html(msg, err):
    out = ""
    if msg:
        out += f"<div class='top-note'><span class='ok'>✓</span> {e(msg)}</div>"
    if err:
        out += f"<div class='top-note'><span class='err'>✗</span> {e(err)}</div>"
    return out


def _status_row(st):
    n_docs = len(st["docs"])
    n_chunks = sum(d.get("chunks", 0) for d in st["docs"])
    size = fmt_mb(store_size())
    emb_ok = has_embed_model()
    emb_badge = ("<span class='badge ok'>є</span>" if emb_ok
                 else "<span class='badge bad'>немає</span>")
    return (f"<div class='row'>"
            f"<div class='card stat'><div class='v'>{n_docs}</div><div class='l'>Документів</div></div>"
            f"<div class='card stat'><div class='v'>{n_chunks}</div><div class='l'>Чанків</div></div>"
            f"<div class='card stat'><div class='v'>{size}</div><div class='l'>Розмір сховища (ліміт 50 МБ)</div></div>"
            f"<div class='card stat'><div class='v' style='font-size:15px;padding-top:5px'>{emb_badge}</div>"
            f"<div class='l'>nomic-embed-text (ембединги)</div></div></div>")


def _models_select():
    tags = ollama_api("/api/tags", "GET", None, 5)
    models = [(m.get("name") or "") for m in (tags or {}).get("models", []) if m.get("name")]
    if not models:
        return "", "<p class='mut'>Ollama недоступна або моделей немає — запит неможливий.</p>"
    opts = "".join(f"<option value='{e(m)}'>{e(m)}</option>" for m in models)
    return (f"<select name='model' style='min-width:220px'>{opts}</select> "
            f"<span class='mut'>модель для відповіді</span>"), ""


@router.get("/rag", response_class=HTMLResponse)
def rag_page(req: Request, msg: str = "", err: str = ""):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    st = load_store()

    note = ""
    if not has_embed_model():
        note = ("<div class='top-note'><b>⚠ Моделі ембедингів немає.</b> "
                "Додавання документів і запити потребують nomic-embed-text. Виконай на сервері:"
                "<pre>ollama pull nomic-embed-text</pre></div>")

    # --- форма додавання ---
    add_form = f"""
<form method='post' action='/rag/add' enctype='multipart/form-data'>
<div class='kv'><span>Назва документа</span></div>
<input type='text' name='name' placeholder='Напр.: Інструкція сервера' style='width:100%;max-width:480px'>
<div class='kv' style='margin-top:10px'><span>Текст (абзаци розділяй порожнім рядком)</span></div>
<textarea name='text' rows='8' placeholder='Встав текст документа тут…'></textarea>
<div class='kv' style='margin-top:10px'><span>…або файл</span></div>
<input type='file' name='file' accept='.txt,.md' style='padding:6px'>
<p class='mut' style='margin:8px 0 10px'>.txt / .md, до 2 МБ. Чанкінг ~{CHUNK_SIZE} символів на абзацних межах,
ембединги nomic-embed-text (кожен чанк — до {EMBED_TIMEOUT} с, терпляче).</p>
<button>Додати документ</button>
</form>"""

    # --- список документів ---
    rows = ""
    for d in st["docs"]:
        rows += (f"<tr><td><b>{e(d.get('name', '?'))}</b></td>"
                 f"<td>{d.get('chunks', 0)}</td>"
                 f"<td class='mut'>{e(d.get('added', '—'))}</td>"
                 f"<td>{fmt_mb(d.get('size', 0))}</td>"
                 f"<td><form class='inline' method='post' action='/rag/delete' "
                 f"onsubmit='return confirm(\"Видалити документ разом із векторами?\")'>"
                 f"<input type='hidden' name='id' value='{e(d.get('id', ''))}'>"
                 f"<button class='danger'>Видалити</button>"
                 f"</form></td></tr>")
    docs_html = (f"<table><tr><th>Назва</th><th>Чанків</th><th>Додано</th><th>Розмір</th><th></th></tr>{rows}</table>"
                 if rows else "<p class='mut'>Документів ще немає — додай перший вище.</p>")

    # --- форма «Запитати» ---
    sel_html, sel_note = _models_select()
    ask_form = f"""
<form method='post' action='/rag/ask'>
<textarea name='q' rows='3' placeholder='Напр.: Який порт у Dockge?'></textarea>
<p style='margin:10px 0'>{sel_html}</p>
<button {'disabled' if not sel_html else ''}>Запитати</button>
</form>{sel_note}"""

    body = (head("Питай свої документи",
                 "RAG-база знань: локальні ембединги Ollama, косинусний пошук по чанках, відповіді локальними моделями")
            + _msg_html(msg, err) + _status_row(st) + note
            + "<h2>Додати документ</h2><div class='card'>" + add_form + "</div>"
            + f"<h2>Документи ({len(st['docs'])})</h2><div class='card'>{docs_html}</div>"
            + "<h2>Запитати</h2><div class='card'>" + ask_form + "</div>")
    return page("Питай свої документи", body, "/rag")


# ---------- додавання ----------
@router.post("/rag/add")
async def rag_add(req: Request, name: str = Form(""), text: str = Form(""),
                  file: UploadFile = File(None)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    st = load_store()

    data = b""
    fname = ""
    if file is not None and file.filename:
        ext = Path(file.filename).suffix.lower()
        if ext not in (".txt", ".md"):
            audit("rag_add_reject", f"{file.filename}: не .txt/.md")
            return _redir(err="Файл має бути .txt або .md")
        chunks_b = []
        total = 0
        while True:
            part = await file.read(2**20)
            if not part:
                break
            total += len(part)
            if total > MAX_UPLOAD:
                audit("rag_add_reject", f"{file.filename}: >2 МБ")
                return _redir(err="Файл більший за 2 МБ")
            chunks_b.append(part)
        data = b"".join(chunks_b)
        fname = Path(file.filename).stem
    if text.strip():
        data = text.strip().encode()
        fname = fname or ""
    if not name.strip() and fname:
        name = fname
    name = name.strip()[:80]
    if not name or not data:
        audit("rag_add_reject", name[:40] or "(порожньо)")
        return _redir(err="Вкажи назву та текст або файл")

    doc_text = data.decode("utf-8", errors="replace")
    chunks = chunk_text(doc_text)
    if not chunks:
        return _redir(err="Текст порожній після чанкінгу")
    if not has_embed_model():
        return _redir(err="nomic-embed-text не встановлена — спочатку ollama pull nomic-embed-text")

    vecs = []
    for i, ch in enumerate(chunks):
        v = embed(ch)
        if v is None:
            audit("rag_add_fail", f"{name}: ембединг чанка {i + 1}/{len(chunks)} не вдався")
            return _redir(err=f"Ollama не відповіла на чанку {i + 1} з {len(chunks)} — спробуй ще раз")
        vecs.append(v)

    doc_id = uuid.uuid4().hex[:12]
    with _lock:
        st = load_store()  # перечитати під локом
        st["docs"].append({"id": doc_id, "name": name, "chunks": len(chunks),
                           "added": datetime.now().strftime("%d.%m.%Y %H:%M"),
                           "size": len(data)})
        st["vectors"][doc_id] = vecs
        st["texts"][doc_id] = chunks
        ok, size = save_store(st)
        if not ok:
            st["docs"].pop()
            st["vectors"].pop(doc_id, None)
            st["texts"].pop(doc_id, None)
            audit("rag_add_reject", f"{name}: сховище перевищило б ліміт {fmt_mb(MAX_STORE)}")
            return _redir(err=f"Сховище перевищило б ліміт {fmt_mb(MAX_STORE)} — видали старі документи")
    audit("rag_add", f"{name}: {len(chunks)} чанків, {fmt_mb(len(data))}")
    return _redir(msg=f'Додано «{name}»: {len(chunks)} чанків')


# ---------- видалення ----------
@router.post("/rag/delete")
async def rag_delete(req: Request, id: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    with _lock:
        st = load_store()
        doc = next((d for d in st["docs"] if d.get("id") == id), None)
        if not doc:
            return _redir(err="Документ не знайдено")
        st["docs"] = [d for d in st["docs"] if d.get("id") != id]
        st["vectors"].pop(id, None)
        st["texts"].pop(id, None)
        save_store(st)
    audit("rag_delete", doc.get("name", id))
    return _redir(msg=f"Видалено «{doc.get('name', id)}»")


# ---------- запит ----------
@router.post("/rag/ask", response_class=HTMLResponse)
def rag_ask(req: Request, q: str = Form(""), model: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    q = (q or "").strip()
    if not q:
        return _redir(err="Питання порожнє")
    audit("rag_ask", f"{q[:120]} | {model[:60]}")

    st = load_store()
    answer_html = ""
    if not any(st["vectors"].values()):
        answer_html = "<p class='err'>Сховище порожнє — спочатку додай документи.</p>"
    elif not has_embed_model():
        answer_html = ("<div class='top-note'><b>⚠ Моделі ембедингів немає.</b>"
                       "<pre>ollama pull nomic-embed-text</pre></div>")
    else:
        qvec = embed(q)
        if qvec is None:
            answer_html = "<p class='err'>Ollama не відповіла на запит ембедингу питання.</p>"
        else:
            hits = search(st, qvec)
            if not hits or all(h["score"] <= 0 for h in hits):
                answer_html = ("<div class='top-note'>Нічого схожого не знайдено в документах.</div>")
            else:
                ctx_parts = []
                for i, h in enumerate(hits, 1):
                    ctx_parts.append(f"[{i}] Документ «{h['name']}», чанк {h['idx'] + 1}:\n{h['text']}")
                context = "\n\n".join(ctx_parts)
                prompt = (f"{SYS_PROMPT}\n\nКонтекст:\n{context}\n\nПитання: {q}\n\nВідповідь:")
                gen = ollama_api("/api/generate", "POST",
                                 {"model": model, "prompt": prompt, "stream": False}, ASK_TIMEOUT)
                if not gen or not gen.get("response"):
                    answer_html = "<p class='err'>Модель не відповіла (таймаут або помилка Ollama).</p>"
                else:
                    src_rows = "".join(
                        f"<div class='kv'><span>{e(h['name'])}</span>"
                        f"<span class='mut'>чанк {h['idx'] + 1} · схожість {h['score']:.3f}</span></div>"
                        for h in hits)
                    answer_html = (f"<div class='card'><pre style='white-space:pre-wrap'>{e(gen['response'].strip())}</pre></div>"
                                   f"<h2>Джерела</h2><div class='card'>{src_rows}</div>")

    note = "" if has_embed_model() else (
        "<div class='top-note'><b>⚠ Моделі ембедингів немає.</b>"
        "<pre>ollama pull nomic-embed-text</pre></div>")
    sel_html, sel_note = _models_select()
    ask_form = (f"<form method='post' action='/rag/ask'>"
                f"<textarea name='q' rows='3'>{e(q)}</textarea>"
                f"<p style='margin:10px 0'>{sel_html}</p>"
                f"<button>Запитати</button></form>{sel_note}")
    body = (head("Питай свої документи", "Відповідь на запит із бази знань")
            + answer_html
            + "<h2>Ще один запит</h2><div class='card'>" + ask_form + "</div>"
            + f"<p style='margin-top:14px'><a href='/rag'>← До бази знань</a></p>")
    return page("Відповідь", body, "/rag")
