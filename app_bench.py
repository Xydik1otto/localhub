#!/usr/bin/env python3
"""LocalHub v2 — бенчмарки локальних моделей: набори задач з відомими відповідями,
фонова ітерація через ollama_api, tok/s, історія запусків і порівняння моделей."""
import json, re, threading, time, uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from common import DATA, audit, e, head, ollama_api, page, session_ok, set_ip

router = APIRouter()

BENCH_FILE = DATA / "bench_results.json"
BENCH_JOBS = {}  # {job_id: {model, set_label, status, done, total, passed, err, t0}}

MODEL_NAME_RE = re.compile(r"^[\w./:-]+$")
SET_KEYS = ("code", "logic", "refactor")
SET_LABELS = {"code": "Код", "logic": "Логіка", "refactor": "Рефакторинг"}
COUNTS = (3, 5, 10)


# ---------- статичні задачі зі ЗНАЄМИМИ відповідями ----------
# кожен генератор: gen(variant_i) -> (prompt, check_fn(response_text) -> bool)
_MULT = [(17, 23), (14, 19), (12, 31), (23, 41), (16, 17),
         (9, 13), (25, 8), (33, 11), (18, 24), (7, 26)]
_SORTED = [[3, 1, 2], [5, 2, 9], [7, 4, 1], [9, 0, 3], [6, 2, 8],
           [4, 3, 2], [8, 1, 5], [2, 7, 6], [10, 3, 7], [1, 9, 4]]
_SQL_AGE = [30, 25, 40, 18, 21, 35, 50, 65, 16, 45]


def _t_palindrome(i):
    """а) is_palindrome — евристика: наявність def is_palindrome + реверсу."""
    prompt = ("Напиши на Python функцію is_palindrome(s), яка повертає True, якщо рядок s — паліндром. "
              "Тільки код, без пояснень.")

    def check(r):
        low = r.lower()
        has_def = "def is_palindrome" in low
        has_rev = ("[::-1]" in r or "reversed(" in low or ".reverse(" in low)
        return has_def and has_rev
    return prompt, check


def _t_fib(i):
    """г) fibonacci з мемоізацією — евристика: def fib + memo/cache."""
    prompt = ("Напиши на Python функцію fibonacci(n), яка обчислює n-те число Фібоначчі "
              "з мемоізацією (словник memo/cache або lru_cache). Тільки код.")

    def check(r):
        low = r.lower()
        return "def fib" in low and ("memo" in low or "cache" in low)
    return prompt, check


def _t_mul(i):
    """б) множення — сувора перевірка: точне число в тексті."""
    a, b = _MULT[i % len(_MULT)]
    prompt = f"Скільки буде {a}*{b}? Відповідай лише числом."
    want = str(a * b)

    def check(r, want=want):
        return want in r
    return prompt, check


def _t_sorted(i):
    """д) sorted(...) — сувора перевірка: точний список (без урахування пробілів)."""
    lst = _SORTED[i % len(_SORTED)]
    prompt = f"Що поверне sorted({lst}) у Python? Відповідай лише списком."
    want = "[" + ",".join(str(x) for x in sorted(lst)) + "]"

    def check(r, want=want):
        return want in r.replace(" ", "")
    return prompt, check


def _t_sql(i):
    """в) SQL-запит — евристика: SELECT, FROM users, age, поріг."""
    age = _SQL_AGE[i % len(_SQL_AGE)]
    prompt = (f"Напиши SQL-запит: вибрати email користувачів старших {age} років "
              f"з таблиці users. Тільки запит.")

    def check(r, age=age):
        n = " ".join(r.lower().split()).replace("`", "").replace('"', "")
        return ("select" in n and "from users" in n and "where" in n
                and "age" in n and str(age) in n)
    return prompt, check


TASKS = {
    "code": [_t_palindrome, _t_fib],
    "logic": [_t_mul, _t_sorted],
    "refactor": [_t_sql],
}
TASK_LABELS = {"palindrome": "is_palindrome", "fib": "fibonacci+memo", "mul": "множення",
               "sorted": "sorted(list)", "sql": "SQL SELECT"}


def build_questions(sets, n):
    """[(set_key, label, prompt, check_fn)] — N питань на кожен обраний набір,
    задачі цикляться з варіантами (різні числа/пороги, детерміновані відповіді)."""
    out = []
    for skey in [s for s in SET_KEYS if s in sets]:
        pool = TASKS[skey]
        for k in range(n):
            gen = pool[k % len(pool)]
            variant = k // len(pool)
            prompt, check = gen(variant)
            label = TASK_LABELS[gen.__name__.replace("_t_", "")]
            out.append((skey, label, prompt, check))
    return out


# ---------- фонова задача бенчмарку (стиль pull_jobs в app_models) ----------
def _bench_worker(job_id, model, questions):
    job = BENCH_JOBS[job_id]
    details = []
    passed = 0
    tok_sum = 0.0
    tok_n = 0
    t0 = time.time()
    total = len(questions)
    for idx, (skey, label, prompt, check) in enumerate(questions):
        job["done"] = idx
        job["status"] = f"питання {idx + 1}/{total}"
        res = ollama_api("/api/generate", "POST",
                         {"model": model, "prompt": prompt, "stream": False}, timeout=120)
        if not res or res.get("error") or "response" not in res:
            err = (res or {}).get("error") or "Ollama не відповіла"
            details.append({"set": skey, "task": label, "ok": 0, "err": str(err)[:200]})
            job["passed"] = passed
            continue
        resp_text = res.get("response", "")
        ok = 1 if check(resp_text) else 0
        passed += ok
        dur = res.get("eval_duration") or 0
        cnt = res.get("eval_count") or 0
        if dur and cnt:
            tok_sum += cnt / (dur / 1e9)
            tok_n += 1
        details.append({"set": skey, "task": label, "ok": ok,
                        "snippet": resp_text[:200]})
        job["passed"] = passed
    tokps = round(tok_sum / tok_n, 1) if tok_n else 0.0
    elapsed = round(time.time() - t0, 1)
    entry = {"date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
             "model": model, "set": job["set_label"],
             "passed": passed, "total": total, "tokps": tokps,
             "elapsed": elapsed, "details": details}
    try:
        results = json.loads(BENCH_FILE.read_text()) if BENCH_FILE.exists() else []
    except (OSError, json.JSONDecodeError):
        results = []
    results.append(entry)
    BENCH_FILE.write_text(json.dumps(results[-200:], ensure_ascii=False))
    job.update({"status": "done", "done": total, "passed": passed,
                "total": total, "tokps": tokps, "elapsed": elapsed})


def _cleanup_jobs():
    now = time.time()
    for jid in [j for j, v in BENCH_JOBS.items()
                if v.get("status") in ("done", "error") and now - v.get("t0", 0) > 3600]:
        BENCH_JOBS.pop(jid, None)


def load_results():
    try:
        return json.loads(BENCH_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return []


POLL_JS = """
async function pollBench(){
  try{
    const r = await fetch('/bench/jobs');
    if(!r.ok) return;
    const d = await r.json();
    const ids = Object.keys(d.jobs);
    const box = document.getElementById('benchjobs');
    if(!ids.length){ box.innerHTML = ''; return; }
    let h = '';
    for(const id of ids){
      const j = d.jobs[id];
      const pct = j.total ? Math.min(100, Math.round(j.done/j.total*100)) : 0;
      const cls = j.status==='done' ? 'g' : (j.status==='error' ? 'b' : '');
      h += "<div class='kv'><span>"+j.model+" · "+j.set_label+"</span><span>"+pct+"% · "+j.status+
           (j.err ? " <span class='err'>"+j.err+"</span>" : "")+"</span></div>"+
           "<div class='bar "+cls+"'><i style='width:"+pct+"%'></i></div>";
    }
    box.innerHTML = h;
    if(ids.some(k => d.jobs[k].status==='done' || d.jobs[k].status==='error'))
      setTimeout(()=>location.reload(), 4000);
  }catch(err){}
}
setInterval(pollBench, 2000); pollBench();
"""


# ---------- сторінка /bench ----------
@router.get("/bench", response_class=HTMLResponse)
def bench_page(req: Request, ok: str = "", err: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    tags = ollama_api("/api/tags") or {}
    models = tags.get("models", [])

    note = ""
    if ok == "run":
        note = "<div class='top-note'><span class='ok'>✓</span> Бенчмарк запущено — прогрес нижче, оновлюється кожні 2 с.</div>"
    elif err == "empty":
        note = "<div class='top-note'><span class='err'>✗</span> Оберіть хоча б один набір задач і коректну модель.</div>"

    opts = "".join(f"<option value='{e(m.get('name', ''))}'>{e(m.get('name', ''))}</option>"
                   for m in models)
    boxes = "".join(
        f"<label style='margin-right:14px'><input type='checkbox' name='sets' value='{k}' checked> {v}</label>"
        for k, v in SET_LABELS.items())
    cnt_opts = "".join(f"<option value='{c}'{' selected' if c == 3 else ''}>{c}</option>" for c in COUNTS)

    results = load_results()
    hist_rows = ""
    for r in sorted(results, key=lambda x: x.get("date", ""), reverse=True):
        p, t = r.get("passed", 0), r.get("total", 0)
        pct = round(p / t * 100) if t else 0
        bcls = "ok" if pct >= 80 else ("warn" if pct >= 50 else "bad")
        hist_rows += (f"<tr><td class='mut'>{e(r.get('date', ''))}</td>"
                      f"<td><b>{e(r.get('model', ''))}</b></td>"
                      f"<td>{e(r.get('set', ''))}</td>"
                      f"<td><span class='badge {bcls}'>{p}/{t} ({pct}%)</span></td>"
                      f"<td>{r.get('tokps', 0)}</td>"
                      f"<td class='mut'>{r.get('elapsed', '—')} с</td></tr>")
    if not hist_rows:
        hist_rows = "<tr><td colspan='6' class='mut'>Запусків ще не було — обери модель і натисни «Запустити».</td></tr>"

    # порівняння моделей: топ-3 за pass-rate (агреговано по всіх запусках)
    agg = {}
    for r in results:
        m = r.get("model", "")
        a = agg.setdefault(m, {"passed": 0, "total": 0})
        a["passed"] += r.get("passed", 0)
        a["total"] += r.get("total", 0)
    top = sorted(((m, d) for m, d in agg.items() if d["total"]),
                 key=lambda kv: -kv[1]["passed"] / kv[1]["total"])[:3]
    cmp_rows = ""
    for m, d in top:
        pct = round(d["passed"] / d["total"] * 100) if d["total"] else 0
        cmp_rows += (f"<div class='kv'><span><b>{e(m)}</b></span>"
                     f"<span>{d['passed']}/{d['total']} · {pct}%</span></div>"
                     f"<div class='bar {'g' if pct >= 80 else ('w' if pct >= 50 else 'b')}'>"
                     f"<i style='width:{pct}%'></i></div>")
    if not cmp_rows:
        cmp_rows = "<p class='mut'>Немає даних — запусти перший бенчмарк.</p>"

    body = f"""
{head('Бенчмарки', 'Перевірка локальних моделей на наборах задач з відомими відповідями: правильність, tok/s, час')}
{note}
<div class='card' id='benchjobs'></div>
<h2>Новий запуск</h2>
<div class='card'>
<form method='post' action='/bench/run'>
<div class='row'>
<select name='model' data-tip='Модель з /api/tags, на якій ганятимуться промпти'>
  {opts or "<option value=''>— немає моделей —</option>"}</select>
<span style='align-self:center'>набори:</span>
{boxes}
<select name='n' data-tip='Скільки питань задати на КОЖЕН обраний набір'>
  {cnt_opts}</select>
<button>Запустити</button>
</div>
<p class='mut' style='font-size:12px'>Задачі: is_palindrome (реверс), fibonacci з memo, множення (точна відповідь),
SQL SELECT (евристика), sorted(list) (точна відповідь). Оцінка 0/1 на кожне питання.</p>
</form></div>
<h2>Порівняння моделей <span class='badge'>топ-3 за pass-rate</span></h2>
<div class='card'>{cmp_rows}</div>
<h2>Історія запусків <span class='mut' style='font-size:12px'>({len(results)}, нові зверху)</span></h2>
<div class='card'><table><tr><th>Дата</th><th>Модель</th><th>Набір</th><th>Пройдено</th><th>tok/s</th><th>Час</th></tr>
{hist_rows}</table></div>
<script>{POLL_JS}</script>"""
    return page("Бенчмарки", body, active="/bench")


@router.get("/bench/jobs")
def bench_jobs(req: Request):
    if not session_ok(req):
        return JSONResponse({"jobs": {}}, status_code=401)
    return JSONResponse({"jobs": BENCH_JOBS})


@router.post("/bench/run")
async def bench_run(req: Request, model: str = Form(""),
                    sets: list[str] = Form([]), n: int = Form(3)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    model = model.strip()
    chosen = [s for s in SET_KEYS if s in sets]
    if not MODEL_NAME_RE.match(model) or not chosen or n not in COUNTS:
        audit("bench_run_reject", f"{model[:60]} / {','.join(chosen)} / {n}")
        return RedirectResponse("/bench?err=empty", 303)
    questions = build_questions(chosen, n)
    job_id = uuid.uuid4().hex[:12]
    _cleanup_jobs()
    BENCH_JOBS[job_id] = {"model": model, "set_label": "+".join(SET_LABELS[s] for s in chosen),
                          "status": "запуск…", "done": 0, "total": len(questions),
                          "passed": 0, "err": "", "t0": time.time()}
    threading.Thread(target=_bench_worker, args=(job_id, model, questions), daemon=True).start()
    audit("bench_run", f"{model}: {len(questions)} питань ({'+'.join(chosen)})")
    return RedirectResponse("/bench?ok=run", 303)
