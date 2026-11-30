#!/usr/bin/env python3
"""LocalHub v2 — бенчмарки локальних моделей: набори задач з відомими відповідями,
фонова ітерація через ollama_api, tok/s, історія запусків і порівняння моделей."""
import json, re, threading, time, uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from common import DATA, audit, e, head, ollama_api, page, session_ok, set_ip

import i18n as _i18n

# ---------- i18n: ключі модуля bench (реєстрація на рівні імпорту) ----------
_i18n.register("bench", {
    "set_code": {"uk": "Код", "en": "Code",
                 "zh": "代码", "hi": "कोड",
                 "es": "Código", "fr": "Code",
                 "ar": "الشيفرة", "pt": "Código",
                 "de": "Code", "ja": "コード"},
    "set_logic": {"uk": "Логіка", "en": "Logic",
                  "zh": "逻辑", "hi": "लॉजिक",
                  "es": "Lógica", "fr": "Logique",
                  "ar": "المنطق", "pt": "Lógica",
                  "de": "Logik", "ja": "ロジック"},
    "set_refactor": {"uk": "Рефакторинг", "en": "Refactoring",
                     "zh": "重构", "hi": "रिफैक्टरिंग",
                     "es": "Refactorización", "fr": "Refactorisation",
                     "ar": "إعادة الهيكلة", "pt": "Refatoração",
                     "de": "Refactoring", "ja": "リファクタリング"},
    "status_run": {"uk": "запуск…", "en": "starting…",
                   "zh": "启动中…", "hi": "शुरू हो रहा है…",
                   "es": "iniciando…", "fr": "démarrage…",
                   "ar": "جارٍ البدء…", "pt": "a iniciar…",
                   "de": "startet…", "ja": "開始中…"},
    "q_progress": {"uk": "питання {idx}/{total}", "en": "question {idx}/{total}",
                   "zh": "问题 {idx}/{total}", "hi": "प्रश्न {idx}/{total}",
                   "es": "pregunta {idx}/{total}", "fr": "question {idx}/{total}",
                   "ar": "سؤال {idx}/{total}", "pt": "pergunta {idx}/{total}",
                   "de": "Frage {idx}/{total}", "ja": "質問 {idx}/{total}"},
    "ollama_no_answer": {"uk": "Ollama не відповіла", "en": "Ollama did not respond",
                         "zh": "Ollama 没有响应", "hi": "Ollama ने जवाब नहीं दिया",
                         "es": "Ollama no respondió", "fr": "Ollama n'a pas répondu",
                         "ar": "لم يستجب Ollama", "pt": "Ollama não respondeu",
                         "de": "Ollama hat nicht geantwortet", "ja": "Ollama が応答しません"},
    "note_run": {"uk": "Бенчмарк запущено — прогрес нижче, оновлюється кожні 2 с.",
                 "en": "Benchmark started — progress below, refreshes every 2 s.",
                 "zh": "基准测试已启动——进度在下方，每 2 秒刷新。",
                 "hi": "बेंचमार्क शुरू हो गया — प्रगति नीचे, हर 2 सेकंड में अपडेट होती है।",
                 "es": "Benchmark iniciado — el progreso está abajo, se actualiza cada 2 s.",
                 "fr": "Benchmark lancé — la progression est ci-dessous, actualisée toutes les 2 s.",
                 "ar": "تم تشغيل اختبار الأداء — التقدم أدناه، يتحدث كل ثانيتين.",
                 "pt": "Benchmark iniciado — o progresso está abaixo, atualiza a cada 2 s.",
                 "de": "Benchmark gestartet — Fortschritt unten, Aktualisierung alle 2 Sek.",
                 "ja": "ベンチマークを開始しました——進行状況は下に表示され、2 秒ごとに更新されます。"},
    "note_empty": {"uk": "Оберіть хоча б один набір задач і коректну модель.",
                   "en": "Choose at least one task set and a valid model.",
                   "zh": "请至少选择一个任务集和有效的模型。",
                   "hi": "कम से कम एक टास्क सेट और मान्य मॉडल चुनें।",
                   "es": "Elige al menos un conjunto de tareas y un modelo válido.",
                   "fr": "Choisissez au moins un jeu de tâches et un modèle valide.",
                   "ar": "اختر مجموعة مهام واحدة على الأقل ونموذجًا صالحًا.",
                   "pt": "Escolha pelo menos um conjunto de tarefas e um modelo válido.",
                   "de": "Wähle mindestens einen Aufgabensatz und ein gültiges Modell.",
                   "ja": "少なくとも 1 つのタスクセットと有効なモデルを選択してください。"},
    "sub": {"uk": "Перевірка локальних моделей на наборах задач з відомими відповідями: правильність, tok/s, час",
            "en": "Testing local models on task sets with known answers: correctness, tok/s, time",
            "zh": "用已知答案的任务集检验本地模型：正确率、tok/s、耗时",
            "hi": "ज्ञात उत्तरों वाले टास्क सेट पर लोकल मॉडलों की जाँच: सटीकता, tok/s, समय",
            "es": "Prueba de modelos locales en conjuntos de tareas con respuestas conocidas: precisión, tok/s, tiempo",
            "fr": "Test des modèles locaux sur des jeux de tâches aux réponses connues : justesse, tok/s, durée",
            "ar": "اختبار النماذج المحلية على مجموعات مهام بإجابات معروفة: الدقة، tok/s، الوقت",
            "pt": "Teste de modelos locais em conjuntos de tarefas com respostas conhecidas: precisão, tok/s, tempo",
            "de": "Test lokaler Modelle an Aufgabensätzen mit bekannten Antworten: Korrektheit, tok/s, Zeit",
            "ja": "既知の答えを持つタスクセットでローカルモデルを検証：正解率、tok/s、時間"},
    "h2_new": {"uk": "Новий запуск", "en": "New run",
               "zh": "新运行", "hi": "नया रन",
               "es": "Nueva ejecución", "fr": "Nouveau lancement",
               "ar": "تشغيل جديد", "pt": "Nova execução",
               "de": "Neuer Lauf", "ja": "新規実行"},
    "tip_model": {"uk": "Модель з /api/tags, на якій ганятимуться промпти",
                  "en": "Model from /api/tags that will run the prompts",
                  "zh": "来自 /api/tags 的模型，将对其运行提示词",
                  "hi": "/api/tags से मॉडल, जिस पर प्रॉम्प्ट चलाए जाएँगे",
                  "es": "Modelo de /api/tags sobre el que se ejecutarán los prompts",
                  "fr": "Modèle de /api/tags sur lequel les prompts seront exécutés",
                  "ar": "نموذج من /api/tags سيُجرى عليه الموجهات",
                  "pt": "Modelo de /api/tags no qual os prompts serão executados",
                  "de": "Modell aus /api/tags, auf dem die Prompts laufen",
                  "ja": "/api/tags のモデル。ここにプロンプトを送ります"},
    "opt_no_models": {"uk": "— немає моделей —", "en": "— no models —",
                      "zh": "— 没有模型 —", "hi": "— कोई मॉडल नहीं —",
                      "es": "— no hay modelos —", "fr": "— aucun modèle —",
                      "ar": "— لا توجد نماذج —", "pt": "— sem modelos —",
                      "de": "— keine Modelle —", "ja": "— モデルなし —"},
    "lbl_sets": {"uk": "набори:", "en": "sets:",
                 "zh": "任务集：", "hi": "सेट:",
                 "es": "conjuntos:", "fr": "ensembles :",
                 "ar": "المجموعات:", "pt": "conjuntos:",
                 "de": "Sätze:", "ja": "セット:"},
    "tip_count": {"uk": "Скільки питань задати на КОЖЕН обраний набір",
                  "en": "How many questions to ask per EACH selected set",
                  "zh": "每个所选任务集要问多少个问题",
                  "hi": "हर चुने गए सेट पर कितने प्रश्न पूछने हैं",
                  "es": "Cuántas preguntas hacer por CADA conjunto seleccionado",
                  "fr": "Combien de questions poser pour CHAQUE ensemble sélectionné",
                  "ar": "كم سؤالًا يُطرح على كل مجموعة مختارة",
                  "pt": "Quantas perguntas fazer por CADA conjunto selecionado",
                  "de": "Wie viele Fragen pro JEDEM gewählten Satz gestellt werden",
                  "ja": "選択した各セットに何問出題するか"},
    "btn_run": {"uk": "Запустити", "en": "Run",
                "zh": "运行", "hi": "चलाएँ",
                "es": "Ejecutar", "fr": "Lancer",
                "ar": "تشغيل", "pt": "Executar",
                "de": "Starten", "ja": "実行"},
    "tasks_note": {"uk": "Задачі: is_palindrome (реверс), fibonacci з memo, множення (точна відповідь),\nSQL SELECT (евристика), sorted(list) (точна відповідь). Оцінка 0/1 на кожне питання.",
                   "en": "Tasks: is_palindrome (reverse), fibonacci with memo, multiplication (exact answer),\nSQL SELECT (heuristic), sorted(list) (exact answer). Score 0/1 per question.",
                   "zh": "任务：is_palindrome（反转）、fibonacci 带记忆化、乘法（精确答案）、\nSQL SELECT（启发式）、sorted(list)（精确答案）。每题 0/1 计分。",
                   "hi": "टास्क: is_palindrome (रिवर्स), fibonacci memo के साथ, गुणा (सटीक उत्तर),\nSQL SELECT (ह्यूरिस्टिक), sorted(list) (सटीक उत्तर)। हर प्रश्न पर 0/1 स्कोर।",
                   "es": "Tareas: is_palindrome (reversa), fibonacci con memo, multiplicación (respuesta exacta),\nSQL SELECT (heurística), sorted(list) (respuesta exacta). Puntuación 0/1 por pregunta.",
                   "fr": "Tâches : is_palindrome (reverse), fibonacci avec mémo, multiplication (réponse exacte),\nSQL SELECT (heuristique), sorted(list) (réponse exacte). Score 0/1 par question.",
                   "ar": "المهام: is_palindrome (عكس)، fibonacci مع memo، الضرب (إجابة دقيقة)،\nSQL SELECT (استدلال)، sorted(list) (إجابة دقيقة). التقييم 0/1 لكل سؤال.",
                   "pt": "Tarefas: is_palindrome (reverso), fibonacci com memo, multiplicação (resposta exata),\nSQL SELECT (heurística), sorted(list) (resposta exata). Pontuação 0/1 por pergunta.",
                   "de": "Aufgaben: is_palindrome (Reverse), fibonacci mit Memo, Multiplikation (exakte Antwort),\nSQL SELECT (Heuristik), sorted(list) (exakte Antwort). Bewertung 0/1 pro Frage.",
                   "ja": "タスク: is_palindrome（反転）、fibonacci（メモ化）、掛け算（正確な答え）、\nSQL SELECT（ヒューリスティック）、sorted(list)（正確な答え）。各質問を 0/1 で採点。"},
    "h2_compare": {"uk": "Порівняння моделей", "en": "Model comparison",
                   "zh": "模型对比", "hi": "मॉडल तुलना",
                   "es": "Comparación de modelos", "fr": "Comparaison des modèles",
                   "ar": "مقارنة النماذج", "pt": "Comparação de modelos",
                   "de": "Modellvergleich", "ja": "モデル比較"},
    "badge_top3": {"uk": "топ-3 за pass-rate", "en": "top-3 by pass-rate",
                   "zh": "按通过率排名前三", "hi": "पास-रेट के टॉप-3",
                   "es": "top-3 por tasa de acierto", "fr": "top-3 par taux de réussite",
                   "ar": "أفضل 3 حسب معدل النجاح", "pt": "top-3 por taxa de acerto",
                   "de": "Top-3 nach Bestehensquote", "ja": "合格率トップ 3"},
    "h2_history": {"uk": "Історія запусків", "en": "Run history",
                   "zh": "运行历史", "hi": "रन इतिहास",
                   "es": "Historial de ejecuciones", "fr": "Historique des lancements",
                   "ar": "سجل التشغيلات", "pt": "Histórico de execuções",
                   "de": "Lauf-Historie", "ja": "実行履歴"},
    "hist_meta": {"uk": "({n}, нові зверху)", "en": "({n}, newest first)",
                  "zh": "（{n}，最新的在前）", "hi": "({n}, नए सबसे ऊपर)",
                  "es": "({n}, las más nuevas arriba)", "fr": "({n}, les plus récents en haut)",
                  "ar": "({n}، الأحدث أولاً)", "pt": "({n}, mais recentes primeiro)",
                  "de": "({n}, neueste zuerst)", "ja": "({n}、新しい順)"},
    "th_date": {"uk": "Дата", "en": "Date",
                "zh": "日期", "hi": "तारीख",
                "es": "Fecha", "fr": "Date",
                "ar": "التاريخ", "pt": "Data",
                "de": "Datum", "ja": "日時"},
    "th_model": {"uk": "Модель", "en": "Model",
                 "zh": "模型", "hi": "मॉडल",
                 "es": "Modelo", "fr": "Modèle",
                 "ar": "النموذج", "pt": "Modelo",
                 "de": "Modell", "ja": "モデル"},
    "th_set": {"uk": "Набір", "en": "Set",
               "zh": "任务集", "hi": "सेट",
               "es": "Conjunto", "fr": "Ensemble",
               "ar": "المجموعة", "pt": "Conjunto",
               "de": "Satz", "ja": "セット"},
    "th_passed": {"uk": "Пройдено", "en": "Passed",
                  "zh": "通过", "hi": "उत्तीर्ण",
                  "es": "Superado", "fr": "Réussis",
                  "ar": "ناجح", "pt": "Aprovado",
                  "de": "Bestanden", "ja": "合格"},
    "th_time": {"uk": "Час", "en": "Time",
                "zh": "耗时", "hi": "समय",
                "es": "Tiempo", "fr": "Durée",
                "ar": "الوقت", "pt": "Tempo",
                "de": "Zeit", "ja": "時間"},
    "empty_history": {"uk": "Запусків ще не було — обери модель і натисни «Запустити».",
                      "en": "No runs yet — pick a model and press «Run».",
                      "zh": "还没有运行记录——选择模型并点击「运行」。",
                      "hi": "अभी कोई रन नहीं — मॉडल चुनें और «चलाएँ» दबाएँ।",
                      "es": "Aún no hay ejecuciones — elige un modelo y pulsa «Ejecutar».",
                      "fr": "Aucun lancement pour l'instant — choisis un modèle et clique sur « Lancer ».",
                      "ar": "لا توجد تشغيلات بعد — اختر نموذجًا واضغط «تشغيل».",
                      "pt": "Ainda não há execuções — escolhe um modelo e clica em «Executar».",
                      "de": "Noch keine Läufe — wähle ein Modell und klicke auf «Starten».",
                      "ja": "まだ実行がありません — モデルを選んで「実行」を押してください。"},
    "empty_compare": {"uk": "Немає даних — запусти перший бенчмарк.",
                      "en": "No data yet — run the first benchmark.",
                      "zh": "暂无数据——先运行一次基准测试。",
                      "hi": "कोई डेटा नहीं — पहला बेंचमार्क चलाएँ।",
                      "es": "Sin datos — ejecuta el primer benchmark.",
                      "fr": "Pas de données — lance le premier benchmark.",
                      "ar": "لا توجد بيانات — شغّل أول اختبار أداء.",
                      "pt": "Sem dados — executa o primeiro benchmark.",
                      "de": "Keine Daten — führe den ersten Benchmark aus.",
                      "ja": "データがありません — 最初のベンチマークを実行してください。"},
})

router = APIRouter()

BENCH_FILE = DATA / "bench_results.json"
BENCH_JOBS = {}  # {job_id: {model, set_label, status, done, total, passed, err, t0}}

MODEL_NAME_RE = re.compile(r"^[\w./:-]+$")
SET_KEYS = ("code", "logic", "refactor")
# лейбли наборів: рендеряться в чекбоксах форми, у статусі job і в колонці
# Набір історії (у JSON результатів лишається переклад на момент запуску)
SET_LABEL_KEYS = {"code": "bench.set_code", "logic": "bench.set_logic",
                  "refactor": "bench.set_refactor"}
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
        job["status"] = _i18n.tr("bench.q_progress").format(idx=idx + 1, total=total)
        res = ollama_api("/api/generate", "POST",
                         {"model": model, "prompt": prompt, "stream": False}, timeout=120)
        if not res or res.get("error") or "response" not in res:
            err = (res or {}).get("error") or _i18n.tr("bench.ollama_no_answer")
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
    if(!ids.length){ box.innerHTML = ''; box.style.display='none'; return; }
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
    box.style.display='';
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
        note = f"<div class='top-note'>{_i18n.tr('bench.note_run')}</div>"
    elif err == "empty":
        note = f"<div class='top-note'>{_i18n.tr('bench.note_empty')}</div>"

    # дефолт вибору моделі в «новому запуску» — НАЙМЕНША за розміром:
    # важкий довгий прогін користувач має вибирати свідомо, а не випадково
    ordered = sorted(models, key=lambda m: (m.get("size", 0)
                                            if isinstance(m.get("size"), (int, float)) else 0,
                                            str(m.get("name", ""))))
    opts = "".join(f"<option value='{e(m.get('name', ''))}'"
                   f"{' selected' if i == 0 else ''}>{e(m.get('name', ''))}</option>"
                   for i, m in enumerate(ordered))
    boxes = "".join(
        f"<label style='margin-right:14px'><input type='checkbox' name='sets' value='{k}' checked> {_i18n.tr(SET_LABEL_KEYS[k])}</label>"
        for k in SET_KEYS)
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
                      f"<td class='mut'>{r.get('elapsed', '—')} {_i18n.tr('time.sec')}</td></tr>")
    if not hist_rows:
        hist_rows = f"<tr><td colspan='6' class='mut'>{_i18n.tr('bench.empty_history')}</td></tr>"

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
        cmp_rows = f"<p class='mut'>{_i18n.tr('bench.empty_compare')}</p>"

    opt_no_models = f"<option value=''>{_i18n.tr('bench.opt_no_models')}</option>"
    hist_meta = _i18n.tr("bench.hist_meta").format(n=len(results))
    body = f"""
{head(_i18n.tr('nav.bench'), _i18n.tr('bench.sub'))}
{note}
<div class='card' id='benchjobs' style='display:none'></div>
<h2>{_i18n.tr('bench.h2_new')}</h2>
<div class='card'>
<form method='post' action='/bench/run'>
<div class='row'>
<select name='model' data-tip='{e(_i18n.tr('bench.tip_model'))}'>
  {opts or opt_no_models}</select>
<span style='align-self:center'>{_i18n.tr('bench.lbl_sets')}</span>
{boxes}
<select name='n' data-tip='{e(_i18n.tr('bench.tip_count'))}'>
  {cnt_opts}</select>
<button>{_i18n.tr('bench.btn_run')}</button>
</div>
<p class='mut' style='font-size:12px'>{_i18n.tr('bench.tasks_note')}</p>
</form></div>
<h2>{_i18n.tr('bench.h2_compare')} <span class='badge'>{_i18n.tr('bench.badge_top3')}</span></h2>
<div class='card'>{cmp_rows}</div>
<h2>{_i18n.tr('bench.h2_history')} <span class='mut' style='font-size:12px'>{hist_meta}</span></h2>
<div class='card'><table><tr><th>{_i18n.tr('bench.th_date')}</th><th>{_i18n.tr('bench.th_model')}</th><th>{_i18n.tr('bench.th_set')}</th><th>{_i18n.tr('bench.th_passed')}</th><th>tok/s</th><th>{_i18n.tr('bench.th_time')}</th></tr>
{hist_rows}</table></div>
<script>{POLL_JS}</script>"""
    return page(_i18n.tr("nav.bench"), body, active="/bench")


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
    BENCH_JOBS[job_id] = {"model": model,
                          "set_label": "+".join(_i18n.tr(SET_LABEL_KEYS[s]) for s in chosen),
                          "status": _i18n.tr("bench.status_run"), "done": 0, "total": len(questions),
                          "passed": 0, "err": "", "t0": time.time()}
    threading.Thread(target=_bench_worker, args=(job_id, model, questions), daemon=True).start()
    audit("bench_run", f"{model}: {len(questions)} питань ({'+'.join(chosen)})")
    return RedirectResponse("/bench?ok=run", 303)
