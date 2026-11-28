#!/usr/bin/env python3
"""LocalHub v2 — хаб датасетів: завантаження за посиланням (HuggingFace,
GitHub, прямий файл), зразки через datasets-server, нотатки й теги,
сортування та фільтри, автоматичний пошук нових датасетів."""
import json, re, shutil, tarfile, tempfile, threading, time, urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from common import (DATA, DATASETS_DIR, audit, e, head, page, session_ok, set_ip)
from app_models import dataset_examples

router = APIRouter()

META_FILE = DATA / "datasets_meta.json"
HF = "https://huggingface.co"
DS_SERVER = "https://datasets-server.huggingface.co"
REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
FLAT_RE = re.compile(r"^[\w-]+\.jsonl$")
MAX_UPLOAD = 50 * 2**20          # ручне завантаження — 50 МБ
DEFAULT_CAP = 20 * 2**30         # типовий ліміт завантаження за посиланням
MAX_CAP = 200 * 2**30
CHUNK = 256 * 1024
UA = {"User-Agent": "LocalHub/2 (homelab panel)"}

# {job_id: {"kind","label","status","done","total","file","msg","t0","cancel"}}
ds_jobs = {}
_jobs_lock = threading.Lock()
_meta_lock = threading.Lock()


# ---------- ---------- ----------
def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _http_json(url, timeout=20):
    req = _Req(url, headers=UA)
    with _urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _fmt_gb(n):
    n = float(n)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if n < 1024 or unit == "ТБ":
            return f"{n:.1f} {unit}" if unit not in ("Б", "КБ") else f"{int(n)} {unit}"
        n /= 1024


def _dir_size(path):
    total = 0
    for root, _dirs, files in _safe_walk(path):
        for f in files:
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:
                pass
    return total


def _safe_walk(path):
    """Обхід каталогу без урахування недоступних підкаталогів."""
    try:
        for root, dirs, files in __import__("os").walk(path):
            yield root, dirs, files
    except OSError:
        return


def _safe_rel(rel):
    """Шлях усередині датасет-каталогу без виходу за його межі."""
    parts = [p for p in re.split(r"[\\/]+", rel or "") if p not in ("", ".", "..")]
    if not parts or re.fullmatch(r"[A-Za-z]:", parts[0]):
        return None
    return Path(*parts)


def _safe_stem(name, limit=60):
    return re.sub(r"[^\w-]", "_", (name or "").strip())[:limit].strip("_") or "dataset"


def load_meta():
    try:
        return json.loads(META_FILE.read_text())
    except Exception:
        return {}


def save_meta(m):
    tmp = META_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False, indent=1))
    tmp.replace(META_FILE)


def meta_for(name):
    return load_meta().get(name, {})


def _entries():
    """Список датасетів: пласкі .jsonl + каталоги (завантажені репо)."""
    out = []
    for p in sorted(DATASETS_DIR.iterdir()):
        if p.name.startswith("."):
            continue
        if p.is_file() and p.suffix in (".jsonl", ".json", ".csv", ".txt", ".parquet"):
            out.append({"name": p.name, "kind": "file", "path": p})
        elif p.is_dir():
            out.append({"name": p.name, "kind": "folder", "path": p})
    return out


def _entry_examples(entry):
    m = meta_for(entry["name"])
    if "examples" in m and m["kind"] == entry["kind"]:
        return int(m["examples"])
    if entry["kind"] == "file":
        try:
            with entry["path"].open("r", encoding="utf-8", errors="replace") as fh:
                n = len(dataset_examples(fh.read(4 * 2**20)))
        except Exception:
            n = 0
    else:
        n = 0
        for f in list(entry["path"].rglob("*.jsonl"))[:50]:
            try:
                with f.open("r", encoding="utf-8", errors="replace") as fh:
                    n += len(dataset_examples(fh.read(2 * 2**20)))
            except Exception:
                pass
    _meta_update(entry["name"], {"examples": n, "kind": entry["kind"]})
    return n


def _meta_update(name, patch):
    with _meta_lock:
        m = load_meta()
        row = m.setdefault(name, {})
        row.update(patch)
        save_meta(m)


# ---------- фонові завдання ----------
def _job_new(kind, label, total=0):
    jid = uuid_hex()
    with _jobs_lock:
        ds_jobs[jid] = {"kind": kind, "label": label, "status": "running",
                        "done": 0, "total": total, "file": "", "msg": "",
                        "t0": time.time(), "cancel": False}
    return jid


def uuid_hex():
    import uuid
    return uuid.uuid4().hex[:12]


def _job_finish(jid, status="done", msg=""):
    with _jobs_lock:
        j = ds_jobs.get(jid)
        if j:
            j["status"], j["msg"] = status, msg


def _cancelled(jid):
    with _jobs_lock:
        return bool(ds_jobs.get(jid, {}).get("cancel"))


def _job_progress(jid, done, total=None, file=""):
    with _jobs_lock:
        j = ds_jobs.get(jid)
        if not j:
            return
        j["done"] = done
        if total is not None:
            j["total"] = total
        if file:
            j["file"] = file


def _download_to(url, dest, jid, cap, known_total=None, base=0, total_known=None):
    """Потокове завантаження з урахуванням ліміту і скасування. Повертає байтів."""
    req = _Req(url, headers=UA)
    got = 0
    with _urlopen(req, timeout=90) as r, dest.open("wb") as f:
        cdisp = r.headers.get("Content-Length")
        total = int(cdisp) if cdisp and cdisp.isdigit() else (known_total or 0)
        while True:
            if _cancelled(jid):
                raise InterruptedError("скасовано користувачем")
            chunk = r.read(CHUNK)
            if not chunk:
                break
            got += len(chunk)
            if cap and got > cap:
                raise ValueError(f"ліміт {cap // 2**30} ГБ перевищено")
            f.write(chunk)
            _job_progress(jid, base + got,
                          total_known if total_known is not None else total, dest.name)
    return got


# --- HF: зразок рядків через datasets-server ---
def _rows_sample_worker(jid, repo, cfg, split, limit, dest):
    try:
        offset, saved = 0, 0
        page_len = 100
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("w", encoding="utf-8") as f:
            while saved < limit:
                if _cancelled(jid):
                    raise InterruptedError("скасовано користувачем")
                url = (f"{DS_SERVER}/rows?dataset={urllib.parse.quote(repo)}"
                       f"&config={urllib.parse.quote(cfg)}&split={urllib.parse.quote(split)}"
                       f"&offset={offset}&length={page_len}")
                d = _http_json(url, timeout=60)
                if "error" in d:
                    raise ValueError(str(d["error"])[:300])
                rows = d.get("rows") or []
                if not rows:
                    break
                for r in rows:
                    f.write(json.dumps(r.get("row", {}), ensure_ascii=False) + "\n")
                    saved += 1
                    if saved >= limit:
                        break
                offset += len(rows)
                _job_progress(jid, saved, limit, dest.name)
        _meta_update(dest.name, {"source": f"{HF}/datasets/{repo}",
                                 "tags": ["hf", "зразок"], "added": _now(),
                                 "examples": saved, "kind": "file",
                                 "comment": f"зразок {cfg}/{split} з {repo}"})
        audit("dataset_sample_ok", f"{repo} {cfg}/{split} -> {dest.name} ({saved})")
        _job_finish(jid, "done", f"{saved} рядків -> {dest.name}")
    except InterruptedError as ex:
        dest.unlink(missing_ok=True)
        _job_finish(jid, "cancelled", str(ex))
    except Exception as ex:
        dest.unlink(missing_ok=True)
        audit("dataset_sample_err", f"{repo}: {str(ex)[:200]}")
        _job_finish(jid, "error", str(ex)[:300])


# --- HF: завантаження файлів (вибраних або всіх) ---
def _hf_files_worker(jid, repo, rels, cap, base_dir):
    try:
        total_known = 0
        sizes = []
        for rel in rels:
            sizes.append((rel, _hf_size(repo, rel)))
            if _cancelled(jid):
                raise InterruptedError("скасовано користувачем")
        total_known = sum(s for _r, s in sizes if s)
        if cap and total_known > cap:
            raise ValueError(f"вибрані файли займають {_fmt_gb(total_known)}, "
                             f"ліміт {_fmt_gb(cap)}")
        done = 0
        for rel, size in sizes:
            dest = base_dir / _safe_rel(rel)
            if dest is None:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            url = f"{HF}/datasets/{repo}/resolve/main/{urllib.parse.quote(rel)}"
            got = _download_to(url, dest, jid, cap, known_total=size,
                               base=done, total_known=total_known)
            done += got
            _job_progress(jid, done, total_known, rel)
        _meta_update(base_dir.name, {"source": f"{HF}/datasets/{repo}",
                                     "tags": ["hf"], "added": _now(),
                                     "kind": "folder", "comment": ""})
        audit("dataset_files_ok", f"{repo}: {len(rels)} файлів")
        _job_finish(jid, "done", f"{len(rels)} файл(ів) -> {base_dir.name}/")
    except InterruptedError as ex:
        _job_finish(jid, "cancelled", f"{str(ex)} (часткові файли у {base_dir.name}/)")
    except Exception as ex:
        audit("dataset_files_err", f"{repo}: {str(ex)[:200]}")
        _job_finish(jid, "error", f"{str(ex)[:280]} (часткові файли у {base_dir.name}/)")


def _hf_size(repo, rel):
    try:
        info = _http_json(f"{HF}/api/datasets/{repo}/tree/main/{urllib.parse.quote(rel)}", 15)
        if isinstance(info, dict):
            return int(info.get("size") or 0)
    except Exception:
        pass
    return 0


def _hf_all_rels(repo, cap):
    """Рекурсивний обхід дерева репо з пагінацією (Link-заголовок); [(шлях, розмір), ...]."""
    rels = []
    cursor = ""
    while True:
        url = (f"{HF}/api/datasets/{repo}/tree/main?recursive=true&expand=false&limit=1000"
               + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else ""))
        req = _Req(url, headers=UA)
        with _urlopen(req, timeout=60) as r:
            items = json.loads(r.read().decode("utf-8", "replace"))
            link = r.headers.get("Link") or ""
        if not isinstance(items, list):
            raise ValueError("неочікувана відповідь дерева HF")
        for it in items:
            if it.get("type") != "file":
                continue
            rel = it.get("path", "")
            size = int(it.get("size") or 0)
            if cap and size > cap:
                continue
            if _safe_rel(rel) is None:
                continue
            rels.append((rel, size))
        m = re.search(r"[?&]cursor=([^&>]+)", link)
        if not m or len(rels) > 20000:
            break
        cursor = urllib.parse.unquote(m.group(1))
    return rels


# --- GitHub: tarball репо ---
def _gh_worker(jid, url, cap):
    try:
        m = re.match(r"https?://github\.com/([\w.-]+)/([\w.-]+)(?:/tree/([\w./-]+))?", url)
        if not m:
            raise ValueError("посилання не схоже на репозиторій GitHub")
        owner, repo, branch = m.group(1), m.group(2), m.group(3) or ""
        # гілку дізнаємось з API, якщо не вказано в URL
        if not branch:
            api = _http_json(f"https://api.github.com/repos/{owner}/{repo}", 20)
            branch = api.get("default_branch") or "main"
        base = DATASETS_DIR / _safe_stem(f"{owner}__{repo}-{branch}", 80)
        if base.exists():
            raise ValueError(f"каталог {base.name} вже існує — спершу видаліть його")
        tmp = Path(tempfile.mkdtemp(prefix="lh_gh_"))
        try:
            tarball = tmp / "repo.tar.gz"
            gh_url = f"https://codeload.github.com/{owner}/{repo}/tar.gz/refs/heads/{urllib.parse.quote(branch)}"
            _download_to(gh_url, tarball, jid, cap)
            with tarfile.open(tarball, "r:gz") as tf:
                tf.extractall(tmp / "x", filter="data")
            src_root = tmp / "x"
            inner = list(src_root.iterdir())
            root = inner[0] if len(inner) == 1 else src_root
            shutil.move(str(root), str(base))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        found = [str(p.relative_to(base)) for p in base.rglob("*")
                 if p.is_file() and p.suffix in (".jsonl", ".json", ".csv", ".parquet", ".txt")][:200]
        _meta_update(base.name, {"source": url, "tags": ["github"], "added": _now(),
                                 "kind": "folder",
                                 "comment": f"файлів-даних усередині: {len(found)}"})
        audit("dataset_gh_ok", f"{owner}/{repo}@{branch} -> {base.name}")
        _job_finish(jid, "done", f"{owner}/{repo}@{branch} -> {base.name}/ "
                                 f"(файлів-даних: {len(found)})")
    except InterruptedError as ex:
        _job_finish(jid, "cancelled", str(ex))
    except Exception as ex:
        audit("dataset_gh_err", str(ex)[:200])
        _job_finish(jid, "error", str(ex)[:300])


# --- прямий файл ---
def _url_worker(jid, url, fname, cap):
    try:
        dest = DATASETS_DIR / fname
        got = _download_to(url, dest, jid, cap)
        n = 0
        if dest.suffix == ".jsonl":
            try:
                with dest.open("r", encoding="utf-8", errors="replace") as fh:
                    n = len(dataset_examples(fh.read(4 * 2**20)))
            except Exception:
                pass
        _meta_update(fname, {"source": url, "tags": [], "added": _now(),
                             "examples": n, "kind": "file", "comment": ""})
        audit("dataset_url_ok", f"{url} -> {fname} ({got // 1024} КБ)")
        _job_finish(jid, "done", f"{fname} ({_fmt_gb(got)})")
    except InterruptedError as ex:
        (DATASETS_DIR / fname).unlink(missing_ok=True)
        _job_finish(jid, "cancelled", str(ex))
    except Exception as ex:
        (DATASETS_DIR / fname).unlink(missing_ok=True)
        audit("dataset_url_err", f"{url}: {str(ex)[:200]}")
        _job_finish(jid, "error", str(ex)[:300])


# ---------- пошук ----------
# формати та типи датасетів у термінах HuggingFace Hub (як у фільтрах на сайті)
DS_FORMATS = ["json", "csv", "parquet", "optimized-parquet", "imagefolder",
              "soundfolder", "webdataset", "text", "arrow"]
DS_TYPES = [("Benchmark", "benchmark"), ("Traces", "traces"),
            ("RL Environment", "rl-env")]
_ds_type_labels = {v: lbl for lbl, v in DS_TYPES}
# найпопулярніші завдання ШІ на HuggingFace (task_categories) — для навчання
# різних видів моделей: текст, код, мультимодальність, аудіо, 3D, агенти
DS_TASKS = [
    ("text-generation", "Генерація тексту"), ("text2text-generation", "Текст-Текст"),
    ("question-answering", "Питання-Відповіді"), ("summarization", "Сумаризація"),
    ("translation", "Переклад"), ("fill-mask", "Fill-Mask"),
    ("text-classification", "Класифікація тексту"), ("token-classification", "NER"),
    ("code-generation", "Генерація коду"), ("text-to-sql", "Text-to-SQL"),
    ("conversational", "Діалоги"), ("instruction-tuning", "Instruction-tuning"),
    ("image-classification", "Класифікація зображень"),
    ("object-detection", "Детекція обʼєктів"),
    ("image-to-text", "Зображення-Текст"), ("text-to-image", "Текст-Зображення"),
    ("visual-question-answering", "VQA"),
    ("automatic-speech-recognition", "Розпізнавання мови"),
    ("text-to-speech", "Синтез мови"), ("audio-classification", "Класифікація аудіо"),
    ("text-to-3d", "Текст-3D"), ("image-to-3d", "Зображення-3D"),
    ("tabular-classification", "Табличні дані"),
    ("time-series-forecasting", "Часові ряди"),
    ("reinforcement-learning", "Підкріплення"), ("robotics", "Робототехніка"),
    ("feature-extraction", "Ембедингі"), ("sentence-similarity", "Семант. подібність"),
]


def _hf_search(q, sort="downloads", limit=20, fmt=None, dtype=None):
    """Пошук датасетів HF. fmt — фільтр формату (див. DS_FORMATS),
    dtype — тип (benchmark / traces / rl-env) або task-категорія."""
    url = (f"{HF}/api/datasets?search={urllib.parse.quote(q)}&limit={limit}"
           f"&sort={urllib.parse.quote(sort)}&direction=-1&full=false")
    if fmt in DS_FORMATS:
        url += f"&format={urllib.parse.quote(fmt)}"
    if dtype:
        if dtype in _ds_type_labels:
            url += f"&type={dtype}"
        else:
            url += f"&filter=task_categories:{urllib.parse.quote(dtype)}"
    items = _http_json(url, timeout=25)
    out = []
    for it in items if isinstance(items, list) else []:
        raw_tags = it.get("tags") or []
        out.append({"id": it.get("id", ""), "likes": it.get("likes", 0),
                    "downloads": it.get("downloads", 0),
                    "trend": it.get("trendingScore", 0),
                    "modified": (it.get("lastModified") or "")[:10],
                    "tags": [t for t in raw_tags if ":" not in t][:6],
                    "fmt": next((t.split(":", 1)[1] for t in raw_tags
                                 if t.startswith("format:")), ""),
                    "tasks": [t.split(":", 1)[1] for t in raw_tags
                              if t.startswith("task_categories:")][:3],
                    "gated": bool(it.get("gated")) or bool(it.get("private")),
                    "desc": re.sub(r"\s+", " ", (it.get("description") or "")).strip()[:220]})
    return out


def _gh_search(q, limit=10):
    url = (f"https://api.github.com/search/repositories?q={urllib.parse.quote(q)}"
           f"&per_page={limit}&sort=stars")
    req = _Req(url, headers={**UA, "Accept": "application/vnd.github+json"})
    with _urlopen(req, timeout=25) as r:
        d = json.loads(r.read().decode("utf-8", "replace"))
    out = []
    for it in d.get("items", []):
        out.append({"full": it.get("full_name", ""), "stars": it.get("stargazers_count", 0),
                    "desc": re.sub(r"\s+", " ", it.get("description") or "")[:200],
                    "lang": it.get("language") or "", "pushed": (it.get("pushed_at") or "")[:10]})
    return out


# ---------- сторінки ----------
def _jobs_area_js():
    return """
<script>
async function pollDs(){
  try{
    const r = await fetch('/datasets/jobs');
    if(!r.ok) return;
    const d = await r.json();
    const box = document.getElementById('dsjobs');
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    let html = '';
    for(const [id, j] of Object.entries(d.jobs||{})){
      const pct = j.total ? Math.min(100, Math.round(j.done/j.total*100)) : 0;
      const cls = j.status==='done'?'ok':(j.status==='error'?'bad':(j.status==='cancelled'?'warn':''));
      html += `<div class='card' style='padding:8px 12px;margin-bottom:8px'>
        <b>${esc(j.label)}</b> <span class='badge ${cls}'>${j.status}</span>
        ${j.file?`<span class='mut'>${esc(j.file)}</span>`:''}
        <div class='bar'><i style='width:${pct}%'></i></div>
        <span class='mut' style='font-size:12px'>${esc(j.msg||'')} ${j.total?`${(j.done/2**20).toFixed(1)} / ${(j.total/2**20).toFixed(1)} МБ`:`${(j.done/2**20).toFixed(1)} МБ`}</span>
        ${j.status==='running'?`<form class='inline' method='post' action='/datasets/job-cancel'><input type='hidden' name='id' value='${id}'><button class='gray' style='padding:3px 10px;font-size:12px'>Скасувати</button></form>`:''}
      </div>`;
    }
    box.innerHTML = html;
    const active = Object.values(d.jobs||{}).some(j=>j.status==='running');
    if(active) setTimeout(pollDs, 1500); else if(box.dataset.had==='1') setTimeout(()=>location.reload(), 1200);
    box.dataset.had = active ? '1' : box.dataset.had;
  }catch(e){}
}
pollDs();
</script>"""


@router.get("/datasets/jobs")
def datasets_jobs(req: Request):
    if not session_ok(req):
        return JSONResponse({"jobs": {}}, status_code=401)
    set_ip(req)
    cutoff = time.time() - 1800
    cutoff_run = time.time() - 7200
    with _jobs_lock:
        stale = [k for k, j in ds_jobs.items()
                 if (j["status"] in ("done", "error", "cancelled") and j["t0"] < cutoff)
                 or (j["status"] == "running" and j["t0"] < cutoff_run)]
        for k in stale:
            ds_jobs.pop(k, None)
        jobs = {k: {kk: vv for kk, vv in j.items() if kk != "cancel"}
                for k, j in ds_jobs.items()}
    return JSONResponse({"jobs": jobs})


@router.post("/datasets/job-cancel")
async def datasets_job_cancel(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    with _jobs_lock:
        j = ds_jobs.get(id)
        if j and j["status"] == "running":
            j["cancel"] = True
    audit("dataset_job_cancel", id)
    return RedirectResponse("/datasets", 303)


def _disk_note():
    try:
        free = shutil.disk_usage(DATASETS_DIR).free
        return f"Вільно на диску: <b>{_fmt_gb(free)}</b>"
    except Exception:
        return ""


@router.get("/datasets", response_class=HTMLResponse)
def datasets_page(req: Request, q: str = "", tag: str = "",
                  sort: str = "name", d: str = "asc", err: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    entries = _entries()
    meta = load_meta()
    tag_set = [t.strip().lower() for t in tag.split(",") if t.strip()]
    ql = q.strip().lower()
    view = []
    for en in entries:
        m = meta.get(en["name"], {})
        tags = [t.lower() for t in m.get("tags", [])]
        if ql and ql not in en["name"].lower() and ql not in " ".join(tags) \
                and ql not in (m.get("comment", "") or "").lower():
            continue
        if tag_set and not all(t in tags for t in tag_set):
            continue
        try:
            mtime = en["path"].stat().st_mtime
            size = en["path"].stat().st_size if en["kind"] == "file" else _dir_size(en["path"])
        except OSError:
            continue
        view.append({"en": en, "meta": m, "size": size,
                     "mtime": mtime,
                     "examples": m.get("examples") if m.get("kind") == en["kind"] else None})
    rev = d == "desc"
    key = {"size": lambda x: x["size"], "date": lambda x: x["mtime"]}.get(sort)
    if key:
        view.sort(key=key, reverse=rev)
    elif sort == "examples":
        view.sort(key=lambda x: (x["examples"] or 0), reverse=rev)
    else:
        view.sort(key=lambda x: x["en"]["name"].lower(), reverse=rev)

    rows = ""
    for v in view:
        en, m = v["en"], v["meta"]
        tags_html = " ".join(f"<span class='badge ok'>{e(t)}</span>" for t in m.get("tags", []))
        ex = v["examples"]
        ex_txt = f"{ex}" if ex is not None else "<span class='mut'>—</span>"
        src = m.get("source", "")
        src_link = f" <a href='{e(src)}' data-tip='Джерело завантаження'>Джерело</a>" if src else ""
        edit = (f"<details><summary class='mut' style='cursor:pointer;font-size:12.5px'>Нотатки/теги</summary>"
                f"<form method='post' action='/datasets/meta' style='margin-top:6px'>"
                f"<input type='hidden' name='name' value='{e(en['name'])}'>"
                f"<input name='tags' value='{e(', '.join(m.get('tags', [])))}' placeholder='теги через кому' style='width:100%'>"
                f"<textarea name='comment' rows='2' placeholder='твій коментар до датасету' style='width:100%;margin-top:5px'>{e(m.get('comment', ''))}</textarea>"
                f"<br><button style='margin-top:5px;padding:5px 14px;font-size:12.5px'>Зберегти</button></form></details>")
        open_link = (f"/datasets/view?f={e(en['name'])}")
        rows += (f"<tr><td><b><a href='{open_link}'>{e(en['name'])}</a></b>{src_link}"
                 f"<br><span class='mut' style='font-size:12px'>{e((m.get('comment') or '')[:110])}</span></td>"
                 f"<td>{ex_txt}</td><td>{_fmt_gb(v['size'])}</td>"
                 f"<td style='white-space:nowrap'>{datetime.fromtimestamp(v['mtime']).strftime('%d.%m %H:%M')}</td>"
                 f"<td>{tags_html}</td><td>{edit} "
                 f"<form class='inline' method='post' action='/datasets/delete' "
                 f"onsubmit=\"return confirm('Видалити {e(en['name'])}?')\">"
                 f"<input type='hidden' name='name' value='{e(en['name'])}'>"
                 f"<button class='danger' data-tip='Безповоротно видалити'>Видалити</button></form></td></tr>")
    if not rows:
        rows = (f"<tr><td colspan='6'>Нічого не знайдено."
                f"{' Спробуй інший фільтр.' if (q or tag) else ' Завантаж перший датасет за посиланням нижче.'}</td></tr>")

    def th(label, s_key):
        nd = "asc" if (sort == s_key and d == "asc") else ("desc" if sort == s_key else "asc")
        params = urllib.parse.urlencode({**{"q": q, "tag": tag}, "sort": s_key, "d": nd})
        arrow = {"asc": " (за зростанням)", "desc": " (за спаданням)"}.get(d) if sort == s_key else ""
        return f"<th><a href='/datasets?{params}'>{label} {arrow}</a></th>"

    all_tags = {}
    for m in meta.values():
        for t in m.get("tags", []):
            all_tags[t] = all_tags.get(t, 0) + 1
    tag_chips = " ".join(
        f"<a class='badge {'ok' if t in tag_set else ''}' href='/datasets?tag={e(t if t in tag_set else (tag + ',' + t) if tag else t)}&q={e(q)}'>{e(t)} ×{n}</a>"
        for t, n in sorted(all_tags.items()))

    err_note = {"size": "<span class='err'>Файл більший за 50 МБ.</span>",
                "empty": "<span class='err'>Порожнє імʼя або вміст.</span>",
                "name": "<span class='err'>Некоректне імʼя.</span>",
                "net": "<span class='err'>Мережа/HF недоступні — спробуй пізніше.</span>"}.get(err, "")

    body = f"""
{head('Датасети', 'Навчальні дані: завантаження за посиланням, теги, нотатки, сортування')}
{err_note}
<div class='top-note'>Для тренування моделей Ollama підходять пласкі .jsonl (ShareGPT / instruction-output). Каталоги — завантажені репозиторії; потрібний .jsonl можна витягнути кнопкою у перегляді.</div>
<div id='dsjobs' data-had='1' style='margin-top:10px'></div>

<h2>Знайдені датасети <span class='mut' style='font-size:12px'>({len(view)})</span></h2>
<div class='card' style='margin-bottom:8px'>
<form method='get' action='/datasets' class='inline' style='display:flex;gap:8px;flex-wrap:wrap;align-items:center'>
<input name='q' value='{e(q)}' placeholder='пошук: назва, тег, нотатка' style='min-width:220px'>
<input type='hidden' name='tag' value='{e(tag)}'><input type='hidden' name='sort' value='{e(sort)}'><input type='hidden' name='d' value='{e(d)}'>
<button class='gray'>Фільтрувати</button>
{'<a class=badge href=\"/datasets\">Скинути</a>' if (q or tag) else ''}
</form>
<div style='margin-top:8px'>{tag_chips or "<span class='mut' style='font-size:12px'>Тегів ще немає — додай їх у «Нотатки/теги».</span>"}</div>
</div>
<div class='card'><table><tr>{th('Назва','name')}{th('Прикладів','examples')}{th('Розмір','size')}{th('Змінено','date')}<th>Теги</th><th>Дії</th></tr>{rows}</table></div>

<h2>Завантажити за посиланням</h2>
<div class='card'>
<form method='post' action='/datasets/url-start'>
<div class='row'>
<input name='url' placeholder='https://… (.jsonl, .tar.gz, будь-який файл)' style='flex:1;min-width:260px'>
<input name='name' placeholder="імʼя (необовʼязково)" style='width:180px'>
<input name='cap_gb' type='number' value='20' min='1' max='200' style='width:90px' data-tip='Ліміт розміру завантаження, ГБ'>
<button>Старт</button>
</div>
<p class='mut' style='font-size:12px;margin:8px 0 0'>HuggingFace-репозиторії краще завантажувати через «Огляд репо» після пошуку — там можна вибрати окремі файли або зразок рядків без повного скачування.</p>
</form>
</div>

<h2>Автопошук нових датасетів</h2>
<div class='card'>
<form method='get' action='/datasets/search' style='display:flex;gap:8px;flex-wrap:wrap'>
<input name='q' placeholder='напр. blender python, ukrainian tts, cadquery' style='flex:1;min-width:220px'>
<button>Шукати</button>
<a class='badge' href='/datasets/search?preset=new'>Що нового</a>
<a class='badge' href='/datasets/search?preset=trend'>Тренди</a>
<a class='badge' href='/datasets/search?preset=top'>Найпопулярніші</a>
</form>
<p class='mut' style='font-size:12px;margin:8px 0 0'>Шукає одночасно на HuggingFace (датасети) та GitHub (репозиторії). {_disk_note()}</p>
</div>

<h2>Ручне завантаження</h2>
<div class='card'>
<form method='post' action='/datasets/upload' enctype='multipart/form-data'>
<div class='row'>
<input name='name' placeholder="імʼя файлу, напр. faq-ua">
<input type='file' name='file' accept='.jsonl,.txt'>
</div>
<br><textarea name='text' rows='4' placeholder='…або встав вміст JSONL сюди (альтернатива файлу)'></textarea>
<br><input name='tags' placeholder='теги через кому (необовʼязково)' style='margin-top:6px'>
<br><br><button>Завантажити</button>
</form>
<p class='mut' style='font-size:12px'>Формат JSONL — один JSON-обʼєкт на рядок: {e('{\"instruction\": …, \"output\": …}')} або ShareGPT {e('{\"messages\": [...]}')}.</p>
</div>
{_jobs_area_js()}"""
    return page("Датасети", body, active="/datasets")


@router.post("/datasets/meta")
async def datasets_meta(req: Request, name: str = Form(""), tags: str = Form(""),
                        comment: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not name or "/" in name or ".." in name:
        return RedirectResponse("/datasets?err=name", 303)
    tag_list = [t.strip()[:24] for t in re.split(r"[,;]+", tags) if t.strip()][:12]
    _meta_update(name, {"tags": tag_list,
                        "comment": comment.strip()[:2000],
                        "edited": _now()})
    audit("dataset_meta", f"{name}: tags={len(tag_list)}")
    return RedirectResponse("/datasets", 303)


@router.get("/datasets/search", response_class=HTMLResponse)
def datasets_search(req: Request, q: str = "", preset: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if preset == "new":
        q, sort = "", "lastModified"
    elif preset == "trend":
        q, sort = "", "trendingScore"
    elif preset == "top":
        q, sort = "", "downloads"
    else:
        sort = "downloads"
    fmt = req.query_params.get("fmt", "")
    dtype = req.query_params.get("type", "")
    hf, gh, note = [], [], ""
    try:
        hf = _hf_search(q or "dataset", sort=sort, fmt=fmt, dtype=dtype)
    except Exception as ex:
        note = f"HF: {str(ex)[:120]}; "
    try:
        gh = _gh_search(f"{q} dataset" if q else "dataset") if q else []
    except Exception as ex:
        note += f"GitHub: {str(ex)[:120]}"
    titles = {"new": "Що нового на HuggingFace", "trend": "Тренди HuggingFace",
              "top": "Найпопулярніші датасети"}.get(preset, f"Результати: {e(q)}")

    def _keep(k, v):
        """посилання з поточними фільтрами і одним зміненим ключем"""
        prm = urllib.parse.urlencode({**{"q": q, "preset": preset, "fmt": fmt,
                                        "type": dtype}, k: v})
        return f"/datasets/search?{prm}"

    fmt_bar = "<span class='mut' style='font-size:12px'>Формат: </span>" + " ".join(
        (f"<a class='badge ok' href='{_keep('fmt', fmt)}'>{f} ×</a>" if f == fmt
         else f"<a class='badge' href='{_keep('fmt', f)}'>{f}</a>") for f in DS_FORMATS)
    type_bar = "<span class='mut' style='font-size:12px'>Тип: </span>" + " ".join(
        (f"<a class='badge ok' href='{_keep('type', dtype)}'>{lbl} ×</a>" if dtype == v
         else f"<a class='badge' href='{_keep('type', v)}'>{lbl}</a>") for lbl, v in DS_TYPES)
    task_bar = ("<span class='mut' style='font-size:12px'>Завдання: </span>" + " ".join(
        (f"<a class='badge ok' href='{_keep('type', t)}'>{lbl} ×</a>" if dtype == t
         else f"<a class='badge' href='{_keep('type', t)}'>{lbl}</a>")
        for t, lbl in DS_TASKS))
    cards = ""
    for r in hf:
        dl = f"{r['downloads']:,}".replace(",", " ")
        gate = "<span class='badge warn'>gated</span>" if r.get("gated") else ""
        tasks = " ".join(f"<span class='badge ok'>{e(t)}</span>" for t in r.get("tasks", []))
        cards += (f"<div class='card stat' style='min-width:340px'>"
                  f"<b>{e(r['id'])}</b> {gate}"
                  f"<div class='mut' style='font-size:12px'>Завантаження: {dl} · Лайки: {r['likes']} · {e(r['modified'])}"
                  + (f" · тренд {r['trend']}" if r['trend'] else "")
                  + (f" · {e(r['fmt'])}" if r.get('fmt') else "") + "</div>"
                  f"<p style='font-size:12.5px;margin:6px 0'>{e(r['desc'])}</p>"
                  f"<div>{' '.join(f'<span class=badge>{e(t)}</span>' for t in r['tags'][:4])}"
                  + (" " + tasks if tasks else "") + "</div>"
                  f"<div style='margin-top:8px'><a class='badge ok' href='/datasets/hf?repo={e(r['id'])}'>Огляд і завантаження</a></div></div>")
    gcards = ""
    for r in gh:
        gcards += (f"<div class='card stat' style='min-width:340px'><b>{e(r['full'])}</b>"
                   f"<div class='mut' style='font-size:12px'>Зірок: {r['stars']} · {e(r['lang'])} · push {e(r['pushed'])}</div>"
                   f"<p style='font-size:12.5px;margin:6px 0'>{e(r['desc'])}</p>"
                   f"<form method='post' action='/datasets/gh-start'>"
                   f"<input type='hidden' name='url' value='https://github.com/{e(r['full'])}'>"
                   f"<input type='hidden' name='cap_gb' value='20'>"
                   f"<button style='padding:5px 12px;font-size:12.5px'>Клонувати як датасет</button></form></div>")
    if not cards and not gcards:
        cards = f"<p class='err'>Нічого не знайдено. {e(note)}</p>"
    body = f"""
{head(titles, 'HuggingFace датасети + GitHub репозиторії — безкоштовні публічні API')}
<div class='card' style='margin-bottom:10px'>
<form method='get' action='/datasets/search' style='display:flex;gap:8px;flex-wrap:wrap'>
<input name='q' value='{e(q)}' placeholder='запит' style='flex:1;min-width:220px'>
<button>Шукати</button>
<a class='badge' href='/datasets/search?preset=new'>Нові</a>
<a class='badge' href='/datasets/search?preset=trend'>Тренди</a>
<a class='badge' href='/datasets/search?preset=top'>Топ</a>
</form>
<div style='margin-top:10px'>{fmt_bar}</div>
<div style='margin-top:6px'>{type_bar}</div>
<div style='margin-top:6px'>{task_bar}</div></div>
<h2>HuggingFace</h2><div class='row'>{cards or "<span class='mut'>—</span>"}</div>
<h2>GitHub</h2><div class='row'>{gcards or "<span class='mut'>—</span>"}</div>
<p style='margin-top:14px'><a href='/datasets'>До списку датасетів</a></p>"""
    return page("Пошук датасетів", body, active="/datasets")


@router.get("/datasets/hf", response_class=HTMLResponse)
def datasets_hf(req: Request, repo: str = "", path: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not REPO_RE.match(repo):
        return RedirectResponse("/datasets", 303)
    info, tree, splits, err, files = None, [], [], "", []
    tree_err = ""
    try:
        info = _http_json(f"{HF}/api/datasets/{repo}", 20)
    except Exception as ex:
        err = f"Репозиторій недоступний: {str(ex)[:150]}"
    try:
        turl = f"{HF}/api/datasets/{repo}/tree/main?recursive=true"
        items = _http_json(turl, 60)
        files = [it for it in items if it.get("type") == "file"]
        if path:
            pref = path.rstrip("/") + "/"
            files = [it for it in files if it.get("path", "").startswith(pref)]
        tree = sorted(files, key=lambda x: x.get("path", ""))[:500]
        n_more = len(files) - len(tree)
    except Exception as ex:
        tree_err = f"Дерево файлів недоступне: {str(ex)[:150]}"
        n_more = 0
    err = "; ".join(x for x in (err, tree_err) if x)
    try:
        sp = _http_json(f"{DS_SERVER}/splits?dataset={urllib.parse.quote(repo)}", 20)
        splits = sp.get("splits") or []
    except Exception:
        splits = []
    total_size = sum(int(it.get("size") or 0) for it in files)
    rows_ok = bool(splits)
    card = ""
    if info:
        lic = (info.get("cardData") or {}).get("license")
        dl = f"{int(info.get('downloads') or 0):,}".replace(",", " ")
        card = (f"<div class='card' style='margin-bottom:10px'><b>{e(info.get('id', repo))}</b> "
                f"<span class='badge'>Лайки: {info.get('likes', 0)}</span> "
                f"<span class='badge'>Завантаження: {dl}</span> "
                f"<span class='badge'>{e((info.get('lastModified') or '')[:10])}</span>"
                + (f"<p class='mut' style='font-size:12.5px;margin:6px 0'>Ліцензія: {e(lic)}</p>" if lic else "")
                + "</div>")
    trs = ""
    for it in tree:
        rel, sz = it.get("path", ""), int(it.get("size") or 0)
        trs += (f"<tr><td style='font-family:monospace;font-size:12px'>{e(rel)}</td>"
                f"<td>{_fmt_gb(sz)}</td>"
                f"<td><input type='checkbox' name='f' value='{e(rel)}'></td></tr>")
    if n_more > 0:
        trs += f"<tr><td colspan='3' class='mut'>… і ще {n_more} файлів (уточни підпапкою)</td></tr>"
    split_opts = "".join(f"<option value='{e(s['config'])}|{e(s['split'])}'>"
                         f"{e(s['config'])} / {e(s['split'])}</option>" for s in splits)
    sample_form = (f"""<form method='post' action='/datasets/hf-start'>
<input type='hidden' name='repo' value='{e(repo)}'>
<input type='hidden' name='mode' value='sample'>
<div class='row'><select name='cfg_split'>{split_opts or "<option value='default|train'>default / train</option>"}</select>
<input name='limit' type='number' value='1000' min='10' max='50000' style='width:120px' data-tip='Скільки рядків витягнути у .jsonl'>
<button>Витягнути зразок</button></div>
<p class='mut' style='font-size:12px;margin:6px 0 0'>Пише рядки як JSONL у список датасетів — готово для тренування. Для дуже великих датасетів viewer може бути недоступний — тоді качай файли.</p></form>"""
                    if rows_ok else
                    "<p class='mut' style='font-size:12.5px'>Переглядач рядків (datasets-server) для цього репо недоступний — використовуй завантаження файлів.</p>")
    files_form = (f"""<form method='post' action='/datasets/hf-start'>
<input type='hidden' name='repo' value='{e(repo)}'>
<input type='hidden' name='mode' value='files'>
<div class='row'><input name='pattern' placeholder='маска, напр. *_llamafactory_text/*' style='flex:1;min-width:200px'>
<input name='cap_gb' type='number' value='20' min='1' max='200' style='width:90px' data-tip='Ліміт, ГБ'>
<button class='gray' name='which' value='mask'>Завантажити за маскою</button></div>
<p class='mut' style='font-size:12px;margin:6px 0 0'>…або познач галочки і натисни «Завантажити вибране».</p>
<table><tr><th>Файл</th><th>Розмір</th><th></th></tr>{trs}</table>
<br><div class='row'><input name='cap_gb2' type='number' value='20' min='1' max='200' style='width:90px'>
<button name='which' value='sel'>Завантажити вибране</button></div></form>"""
                    if trs else "")
    body = f"""
{head('Огляд: ' + e(repo), 'Вибери спосіб завантаження')}
{card}{'<p class=err>' + e(err) + '</p>' if err else ''}
<div class='row'>
<div class='card stat'><h2 style='margin-top:0'>Зразок рядків у .jsonl</h2>{sample_form}</div>
<div class='card stat'><h2 style='margin-top:0'>Файли репозиторію</h2>
<p class='mut' style='font-size:12px'>Повний обсяг файлів: <b>{_fmt_gb(total_size)}</b> (без каталогів-піддиректорій поза деревом)</p>
{files_form}</div>
</div>
<form method='post' action='/datasets/hf-start' style='margin-top:10px'>
<input type='hidden' name='repo' value='{e(repo)}'>
<input type='hidden' name='mode' value='all'>
<div class='row'><input name='cap_gb' type='number' value='20' min='1' max='200' style='width:90px'>
<button class='danger'>Завантажити ВЕСЬ репозиторій (з урахуванням ліміту)</button></div>
</form>
<p style='margin-top:14px'><a href='/datasets/search?q={e(repo.split("/")[0])}'>До пошуку</a> · <a href='/datasets'>До списку</a></p>"""
    return page("Огляд датасету", body, active="/datasets")


@router.post("/datasets/hf-start")
async def datasets_hf_start(req: Request, repo: str = Form(""), mode: str = Form(""),
                            cfg_split: str = Form("default|train"), limit: int = Form(1000),
                            pattern: str = Form(""), cap_gb: int = Form(20),
                            cap_gb2: int = Form(20), f: list[str] = Form([]),
                            which: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not REPO_RE.match(repo) or mode not in ("sample", "files", "all"):
        return RedirectResponse("/datasets?err=name", 303)
    gb = cap_gb if (mode != "files" or which == "mask") else cap_gb2
    cap = min(max(gb, 1), 200) * 2**30
    safe = _safe_stem(repo.replace("/", "__"), 80)
    try:
        free = shutil.disk_usage(DATASETS_DIR).free
        if free < cap and mode != "sample":
            audit("dataset_start_reject", f"{repo}: мало місця ({_fmt_gb(free)})")
            return RedirectResponse("/datasets?err=size", 303)
    except Exception:
        pass
    if mode == "sample":
        cfg, _, split = cfg_split.partition("|")
        cfg, split = cfg or "default", split or "train"
        limit = min(max(int(limit), 10), 100000)
        dest = DATASETS_DIR / f"{safe}__{re.sub(r'[^\w-]', '_', cfg)}_{re.sub(r'[^\w-]', '_', split)}_sample.jsonl"
        jid = _job_new("sample", f"Зразок {repo} ({cfg}/{split})", total=int(limit))
        threading.Thread(target=_rows_sample_worker,
                         args=(jid, repo, cfg, split, int(limit), dest), daemon=True).start()
        audit("dataset_sample_start", f"{repo} {cfg}/{split} limit={limit}")
        return RedirectResponse("/datasets", 303)
    if mode == "all":
        try:
            rels = [r for r, _s in _hf_all_rels(repo, cap)]
        except Exception as ex:
            audit("dataset_all_err", f"{repo}: {str(ex)[:150]}")
            return RedirectResponse("/datasets?err=net", 303)
        base = DATASETS_DIR / safe
        if base.exists():
            return RedirectResponse("/datasets?err=name", 303)
        jid = _job_new("files", f"Повне завантаження {repo}", total=0)
        threading.Thread(target=_hf_files_worker,
                         args=(jid, repo, rels, cap, base), daemon=True).start()
        audit("dataset_all_start", f"{repo}: {len(rels)} файлів, cap={cap // 2**30} ГБ")
        return RedirectResponse("/datasets", 303)
    # mode == files: маска або галочки
    if pattern.strip():
        pat = re.compile("^" + re.escape(pattern.strip()).replace(r"\*", ".*").replace(r"\?", ".") + "$")
        try:
            rels = [r for r, s in _hf_all_rels(repo, None) if pat.match(r) and s <= cap]
        except Exception as ex:
            audit("dataset_files_err", f"{repo}: {str(ex)[:150]}")
            return RedirectResponse("/datasets?err=net", 303)
    else:
        rels = [x for x in f if _safe_rel(x) is not None][:300]
    if not rels:
        return RedirectResponse(f"/datasets/hf?repo={urllib.parse.quote(repo)}", 303)
    base = DATASETS_DIR / safe
    jid = _job_new("files", f"Файли {repo}", total=0)
    threading.Thread(target=_hf_files_worker,
                     args=(jid, repo, rels, cap, base), daemon=True).start()
    audit("dataset_files_start", f"{repo}: {len(rels)} файлів")
    return RedirectResponse("/datasets", 303)


@router.post("/datasets/gh-start")
async def datasets_gh_start(req: Request, url: str = Form(""), cap_gb: int = Form(20)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    url = url.strip()
    if not url.startswith("https://github.com/"):
        return RedirectResponse("/datasets?err=name", 303)
    jid = _job_new("gh", f"GitHub {url.split('github.com/')[-1]}", total=0)
    threading.Thread(target=_gh_worker, args=(jid, url, min(max(cap_gb, 1), 200) * 2**30),
                     daemon=True).start()
    audit("dataset_gh_start", url[:120])
    return RedirectResponse("/datasets", 303)


@router.post("/datasets/url-start")
async def datasets_url_start(req: Request, url: str = Form(""), name: str = Form(""),
                             cap_gb: int = Form(20)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        return RedirectResponse("/datasets?err=name", 303)
    fname = _safe_stem(name or Path(urllib.parse.urlparse(url).path).name or "dataset")[:60]
    if Path(fname).suffix.lower() not in (".jsonl", ".json", ".csv", ".txt", ".parquet",
                                          ".tar", ".gz", ".tgz", ".zip"):
        fname = _safe_stem(Path(fname).stem) + ".jsonl"
    jid = _job_new("url", f"Файл {url[:60]}", total=0)
    threading.Thread(target=_url_worker, args=(jid, url, fname, min(max(cap_gb, 1), 200) * 2**30),
                     daemon=True).start()
    audit("dataset_url_start", url[:120])
    return RedirectResponse("/datasets", 303)


@router.get("/datasets/view", response_class=HTMLResponse)
def datasets_view(req: Request, f: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    target = (DATASETS_DIR / f if f and f not in (".", "..")
              and "/" not in f and "\\" not in f and ".." not in f else None)
    if target is None or not target.exists():
        return RedirectResponse("/datasets", 303)
    m = meta_for(f)
    meta_form = (f"<form method='post' action='/datasets/meta'>"
                 f"<input type='hidden' name='name' value='{e(f)}'>"
                 f"<input name='tags' value='{e(', '.join(m.get('tags', [])))}' placeholder='теги через кому'> "
                 f"<button class='gray' style='padding:5px 12px;font-size:12.5px'>Зберегти теги</button><br>"
                 f"<textarea name='comment' rows='3' placeholder='твій коментар' style='margin-top:6px'>{e(m.get('comment', ''))}</textarea><br>"
                 f"<button style='margin-top:6px'>Зберегти нотатку</button></form>")
    src = m.get("source", "")
    inner = ""
    if target.is_dir():
        files = sorted(target.rglob("*"))[:400]
        jsonl_list = []
        for p in files:
            if p.is_file() and p.suffix == ".jsonl":
                jsonl_list.append(p)
        inner = (f"<h2>Файли ({len(files)})</h2><div class='card'>"
                 + "<pre style='max-height:340px'>" + e("\n".join(
                     str(p.relative_to(target)) for p in files)) + "</pre></div>")
        if jsonl_list:
            opts = "".join(f"<option value='{e(str(p.relative_to(target)))}'>{e(p.name)}</option>"
                           for p in jsonl_list[:100])
            inner += (f"<h2>Витягнути .jsonl у загальний список</h2><div class='card'>"
                      f"<form method='post' action='/datasets/flatten'>"
                      f"<input type='hidden' name='folder' value='{e(f)}'>"
                      f"<select name='rel'>{opts}</select> "
                      f"<button>Витягнути як плаский .jsonl</button></form>"
                      f"<p class='mut' style='font-size:12px'>Копіює файл під імʼям «{e(f)}__<файл>.jsonl» — зʼявиться у виборі датасетів для створення моделі.</p></div>")
    elif target.suffix == ".jsonl":
        with target.open("r", encoding="utf-8", errors="replace") as fh:
            text = fh.read(4 * 2**20)
        examples = dataset_examples(text)
        _meta_update(f, {"examples": len(examples), "kind": "file"})
        prev = ""
        for user, assistant in examples[:10]:
            prev += f"<pre><b>USER:</b> {e(user[:600])}\n<b>ASSISTANT:</b> {e(assistant[:600])}</pre>"
        if not prev:
            prev = "<p class='err'>Не розпізнано прикладів — перевірте формат JSONL.</p>"
        inner = (f"<h2>Приклади ({len(examples)})</h2><div class='card'>{prev}</div>")
    body = f"""
{head('Датасет: ' + e(f), f"{e(m.get('source', 'локальний'))} · додано {e((m.get('added') or '')[:10])}")}
<p>{f" <a href='{e(src)}'>джерело</a>" if src else ""} <a href='/datasets'>До списку</a></p>
<div class='card' style='margin-bottom:10px'><h2 style='margin-top:0'>Теги і нотатки</h2>{meta_form}</div>
{inner}"""
    return page("Перегляд датасету", body, active="/datasets")


@router.post("/datasets/flatten")
async def datasets_flatten(req: Request, folder: str = Form(""), rel: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    base = (DATASETS_DIR / folder if folder and folder not in (".", "..")
            and "/" not in folder and "\\" not in folder and ".." not in folder else None)
    if base is None or not base.is_dir():
        return RedirectResponse("/datasets", 303)
    rp = _safe_rel(rel)
    src = base / rp if rp else None
    if src is None or not src.is_file() or DATASETS_DIR not in src.resolve().parents:
        audit("dataset_flatten_reject", f"{folder}/{rel}")
        return RedirectResponse(f"/datasets/view?f={urllib.parse.quote(folder)}", 303)
    stem = _safe_stem(Path(rel).stem, 50)
    dest = DATASETS_DIR / f"{_safe_stem(folder, 50)}__{stem}.jsonl"
    shutil.copy2(src, dest)
    n = len(dataset_examples(dest.read_text(errors="replace")))
    _meta_update(dest.name, {"source": meta_for(folder).get("source", ""),
                             "tags": meta_for(folder).get("tags", []),
                             "added": _now(), "examples": n, "kind": "file",
                             "comment": f"витягнуто з {folder}/{rel}"})
    audit("dataset_flatten", f"{folder}/{rel} -> {dest.name} ({n})")
    return RedirectResponse("/datasets", 303)


@router.post("/datasets/upload")
async def datasets_upload(req: Request, name: str = Form(""), tags: str = Form(""),
                          file: UploadFile = File(None), text: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    data = b""
    if file is not None and file.filename:
        stem = _safe_stem(Path(file.filename).stem.strip("._"), 40) or "dataset"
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
        if len(data) > MAX_UPLOAD:
            audit("dataset_upload_reject", "text >50 МБ")
            return RedirectResponse("/datasets?err=size", 303)
    fname = _safe_stem(name.strip(), 40)
    if not fname or not data:
        audit("dataset_upload_reject", name[:40] or "(порожньо)")
        return RedirectResponse("/datasets?err=empty", 303)
    fname += ".jsonl"
    (DATASETS_DIR / fname).write_bytes(data)
    tag_list = [t.strip()[:24] for t in re.split(r"[,;]+", tags) if t.strip()][:12]
    n = len(dataset_examples(data.decode("utf-8", "replace")))
    _meta_update(fname, {"tags": tag_list, "added": _now(), "examples": n,
                         "kind": "file", "comment": "", "source": ""})
    audit("dataset_upload", f"{fname} ({len(data) // 1024} КБ, {n} прикладів)")
    return RedirectResponse("/datasets", 303)


@router.post("/datasets/delete")
def datasets_delete(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not name or name in (".", "..") or "/" in name or "\\" in name or ".." in name:
        audit("dataset_delete_reject", name[:80])
        return RedirectResponse("/datasets", 303)
    path = DATASETS_DIR / name
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        with _meta_lock:
            m = load_meta()
            m.pop(name, None)
            save_meta(m)
        audit("dataset_delete", name)
    except OSError:
        pass
    return RedirectResponse("/datasets", 303)
