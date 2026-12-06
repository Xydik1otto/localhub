#!/usr/bin/env python3
"""LocalHub — «Коваль» (Forge): редактор Modelfile (FROM/SYSTEM/TEMPLATE/
PARAMETER + few-shot з датасетів), попередній перегляд, фоновий `ollama create`
зі списком задач, перелік моделей Ollama з редагуванням/видаленням.

Стан кованих моделей (налаштування для передзаповнення форми) — data/forge_models.json:
{name: {base, system, dataset, count, temperature, template, t0}}. Запис робиться
ДО старту задачі, щоб конфігурацію можна було виправити й повторити після невдачі.
"""
import json, re, subprocess, threading, time, uuid

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import i18n as _i18n
from common import (DATA, DATASETS_DIR, audit, e, fmt_size, head,
                    ollama_api, page, session_ok, set_ip)
from json_store import write_json
from app_models import MODEL_NAME_RE, dataset_examples

router = APIRouter()

# ANSI-епіліпти ollama-CLI ([?2026h тощо) — прибираємо з текстів задач
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")

# ---------- i18n ----------
_i18n.register("forge", {
    "subtitle": {"uk": "Коваль моделей: Modelfile з базової моделі, системного промпту, few-shot прикладів і параметрів",
                 "en": "Model forge: Modelfile from a base model, system prompt, few-shot examples and parameters",
                 "zh": "模型锻造炉：由基础模型、系统提示、few-shot 示例与参数组成的 Modelfile",
                 "hi": "मॉडल फोर्ज: बेस मॉडल, सिस्टम प्रॉम्प्ट, few-shot उदाहरणों और पैरामीटर्स से Modelfile",
                 "es": "Forja de modelos: Modelfile desde un modelo base, prompt de sistema, ejemplos few-shot y parámetros",
                 "fr": "Forge de modèles : Modelfile à partir d'un modèle de base, prompt système, exemples few-shot et paramètres",
                 "ar": "حدادة النماذج: Modelfile من نموذج أساس وموجه نظامية وأمثلة few-shot ومعاملات",
                 "pt": "Forja de modelos: Modelfile a partir de um modelo base, prompt de sistema, exemplos few-shot e parâmetros",
                 "de": "Modell-Schmiede: Modelfile aus Basismodell, Systemprompt, Few-Shot-Beispielen und Parametern",
                 "ja": "モデル锻冶場：ベースモデル、システムプロンプト、few-shot 例、パラメータからの Modelfile"},
    "h2_new": {"uk": "Нова модель", "en": "New model", "zh": "新模型", "hi": "नया मॉडल",
               "es": "Nuevo modelo", "fr": "Nouveau modèle", "ar": "نموذج جديد",
               "pt": "Novo modelo", "de": "Neues Modell", "ja": "新規モデル"},
    "edit_hint": {"uk": "«Редагувати» заповнює форму збереженими налаштуваннями — змініть поля та перегляньте Modelfile.",
                  "en": "«Edit» refills the form from saved settings — change the fields and preview the Modelfile.",
                  "zh": "「编辑」用已保存的设置填充表单——修改字段并预览 Modelfile。",
                  "hi": "«Edit» सहेज सेटिंग्स से फॉर्म भरता है — फ़ील्ड बदलें और Modelfile देखें।",
                  "es": "«Edit» rellena el formulario con los ajustes guardados: cambie los campos y previsualice.",
                  "fr": "« Edit » remplit le formulaire avec les réglages enregistrés — modifiez et prévisualisez.",
                  "ar": "يملأ «Edit» النموذج من الإعدادات المحفوظة — غيّر الحقول واعرض Modelfile.",
                  "pt": "«Edit» preenche o formulário com as definições guardadas — altere e pré-visualize.",
                  "de": "«Edit» füllt das Formular aus gespeicherten Einstellungen — ändern und Vorschau ansehen.",
                  "ja": "「編集」は保存済み設定でフォームを埋める — 変更して Modelfile をプレビュー。"},
    "lbl_name": {"uk": "Імʼя нової моделі", "en": "New model name", "zh": "新模型名",
                 "hi": "नए मॉडल का नाम", "es": "Nombre del nuevo modelo",
                 "fr": "Nom du nouveau modèle", "ar": "اسم النموذج الجديد",
                 "pt": "Nome do novo modelo", "de": "Name des neuen Modells",
                 "ja": "新規モデル名"},
    "lbl_base": {"uk": "Базова модель (FROM)", "en": "Base model (FROM)", "zh": "基础模型 (FROM)",
                 "hi": "बेस मॉडल (FROM)", "es": "Modelo base (FROM)",
                 "fr": "Modèle de base (FROM)", "ar": "النموذج الأساسي (FROM)",
                 "pt": "Modelo base (FROM)", "de": "Basismodell (FROM)",
                 "ja": "ベースモデル (FROM)"},
    "lbl_system": {"uk": "Системний промпт (SYSTEM)", "en": "System prompt (SYSTEM)",
                   "zh": "系统提示 (SYSTEM)", "hi": "सिस्टम प्रॉम्प्ट (SYSTEM)",
                   "es": "Prompt de sistema (SYSTEM)", "fr": "Prompt système (SYSTEM)",
                   "ar": "موجه النظام (SYSTEM)", "pt": "Prompt de sistema (SYSTEM)",
                   "de": "Systemprompt (SYSTEM)", "ja": "システムプロンプト (SYSTEM)"},
    "lbl_dataset": {"uk": "Датасет для few-shot", "en": "Dataset for few-shot",
                    "zh": "few-shot 数据集", "hi": "few-shot डेटासेट",
                    "es": "Dataset para few-shot", "fr": "Dataset pour few-shot",
                    "ar": "مجموعة بيانات few-shot", "pt": "Dataset para few-shot",
                    "de": "Dataset für Few-Shot", "ja": "few-shot データセット"},
    "lbl_count": {"uk": "Кількість прикладів", "en": "Number of examples",
                  "zh": "示例数量", "hi": "उदाहरणों की संख्या",
                  "es": "Número de ejemplos", "fr": "Nombre d'exemples",
                  "ar": "عدد الأمثلة", "pt": "Número de exemplos",
                  "de": "Anzahl Beispiele", "ja": "例の数"},
    "lbl_temperature": {"uk": "Температура", "en": "Temperature", "zh": "温度",
                        "hi": "तापमान", "es": "Temperatura", "fr": "Température",
                        "ar": "درجة الحرارة", "pt": "Temperatura",
                        "de": "Temperatur", "ja": "温度"},
    "lbl_template": {"uk": "Шаблон чату (TEMPLATE, опційно)",
                     "en": "Chat template (TEMPLATE, optional)",
                     "zh": "聊天模板 (TEMPLATE, 可选)", "hi": "चैट टेम्पलेट (TEMPLATE, वैकल्पिक)",
                     "es": "Plantilla de chat (TEMPLATE, opcional)",
                     "fr": "Modèle de chat (TEMPLATE, facultatif)",
                     "ar": "قالب المحادثة (TEMPLATE, اختياري)",
                     "pt": "Modelo de chat (TEMPLATE, opcional)",
                     "de": "Chat-Template (TEMPLATE, optional)",
                     "ja": "チャットテンプレート (TEMPLATE, 任意)"},
    "ph_name": {"uk": "my-robot-ua", "en": "my-robot-ua", "zh": "my-robot-ua",
                "hi": "my-robot-ua", "es": "my-robot-ua", "fr": "my-robot-ua",
                "ar": "my-robot-ua", "pt": "my-robot-ua", "de": "my-robot-ua",
                "ja": "my-robot-ua"},
    "ph_system": {"uk": "Хто модель, який тон, обмеження…",
                  "en": "Who the model is, tone, limits…", "zh": "模型身份、语气、限制…",
                  "hi": "मॉडल की भूमिका, लहजा, सीमाएँ…",
                  "es": "Quién es el modelo, tono, límites…",
                  "fr": "Qui est le modèle, ton, limites…",
                  "ar": "هوية النموذج والأسلوب والحدود…",
                  "pt": "Quem é o modelo, tom, limites…",
                  "de": "Wer das Modell ist, Ton, Grenzen…",
                  "ja": "モデルの役割、口調、制約…"},
    "ph_template": {"uk": "chatml / llama3 / …", "en": "chatml / llama3 / …",
                    "zh": "chatml / llama3 / …", "hi": "chatml / llama3 / …",
                    "es": "chatml / llama3 / …", "fr": "chatml / llama3 / …",
                    "ar": "chatml / llama3 / …", "pt": "chatml / llama3 / …",
                    "de": "chatml / llama3 / …", "ja": "chatml / llama3 / …"},
    "btn_preview": {"uk": "Переглянути", "en": "Preview", "zh": "预览", "hi": "पूर्वावलोकन",
                    "es": "Previsualizar", "fr": "Aperçu", "ar": "معاينة",
                    "pt": "Pré-visualizar", "de": "Vorschau", "ja": "プレビュー"},
    "btn_create": {"uk": "Створити модель", "en": "Create model", "zh": "创建模型",
                   "hi": "मॉडल बनाएँ", "es": "Crear modelo", "fr": "Créer le modèle",
                   "ar": "إنشاء النموذج", "pt": "Criar modelo",
                   "de": "Modell erstellen", "ja": "モデル作成"},
    "preview_h": {"uk": "Попередній перегляд Modelfile",
                  "en": "Modelfile preview", "zh": "Modelfile 预览",
                  "hi": "Modelfile पूर्वावलोकन", "es": "Previsualización del Modelfile",
                  "fr": "Aperçu du Modelfile", "ar": "معاينة Modelfile",
                  "pt": "Pré-visualização do Modelfile",
                  "de": "Modelfile-Vorschau", "ja": "Modelfile プレビュー"},
    "h2_list": {"uk": "Моделі Ollama", "en": "Ollama models", "zh": "Ollama 模型",
                "hi": "Ollama मॉडल", "es": "Modelos Ollama", "fr": "Modèles Ollama",
                "ar": "نماذج Ollama", "pt": "Modelos Ollama",
                "de": "Ollama-Modelle", "ja": "Ollama モデル"},
    "th_name": {"uk": "Модель", "en": "Model", "zh": "模型", "hi": "मॉडल",
                "es": "Modelo", "fr": "Modèle", "ar": "النموذج", "pt": "Modelo",
                "de": "Modell", "ja": "モデル"},
    "th_size": {"uk": "Розмір", "en": "Size", "zh": "大小", "hi": "आकार",
                "es": "Tamaño", "fr": "Taille", "ar": "الحجم", "pt": "Tamanho",
                "de": "Größe", "ja": "サイズ"},
    "th_family": {"uk": "Сімейство / параметри", "en": "Family / parameters",
                  "zh": "系列 / 参数", "hi": "फ़ैमिली / पैरामीटर",
                  "es": "Familia / parámetros", "fr": "Famille / paramètres",
                  "ar": "العائلة / المعاملات", "pt": "Família / parâmetros",
                  "de": "Familie / Parameter", "ja": "ファミリー / パラメータ"},
    "th_actions": {"uk": "Дії", "en": "Actions", "zh": "操作", "hi": "क्रियाएँ",
                   "es": "Acciones", "fr": "Actions", "ar": "إجراءات",
                   "pt": "Ações", "de": "Aktionen", "ja": "操作"},
    "btn_edit": {"uk": "Редагувати", "en": "Edit", "zh": "编辑", "hi": "संपादित",
                 "es": "Editar", "fr": "Éditer", "ar": "تحرير", "pt": "Editar",
                 "de": "Bearbeiten", "ja": "編集"},
    "badge_forged": {"uk": "кована", "en": "forged", "zh": "锻造的", "hi": "फोर्ज किया",
                     "es": "forjado", "fr": "forgé", "ar": "ملحوم", "pt": "forjado",
                     "de": "geschmiedet", "ja": "鍛冶済み"},
    "empty_forge": {"uk": "Моделей немає — створіть першу вище.",
                    "en": "No models yet — create the first one above.",
                    "zh": "还没有模型——在上面创建第一个。",
                    "hi": "अभी मॉडल नहीं — ऊपर पहला बनाएँ।",
                    "es": "Aún no hay modelos: cree el primero arriba.",
                    "fr": "Aucun modèle — créez le premier ci-dessus.",
                    "ar": "لا نماذج بعد — أنشئ الأول أعلاه.",
                    "pt": "Ainda não há modelos — crie o primeiro acima.",
                    "de": "Noch keine Modelle — erstellen Sie oben das erste.",
                    "ja": "モデルはまだありません — 上で最初の1つを作成。"},
    "note_slow": {"uk": "«Створити модель» запускає фонова задачу ollama create — "
                       "прогрес у панелі задач; створення може тривати довго.",
                  "en": "«Create model» starts a background ollama create job — "
                        "watch the jobs panel; it can take a while.",
                  "zh": "「创建模型」启动后台 ollama create 任务——在任务面板查看进度；可能耗时较长。",
                  "hi": "«Create model» फ़ोनग्राउंड ollama create_job चालू करता है — "
                        "जॉब पैनल में देखें; इस में समय लग सकता है।",
                  "es": "«Crear modelo» lanza un trabajo ollama create en segundo plano — "
                        "vigile el panel de tareas; puede tardar.",
                  "fr": "« Créer le modèle » lance un travail ollama create en arrière-plan — "
                        "suivez le panneau des tâches ; cela peut durer.",
                  "ar": "يشغّل «إنشاء النموذج» مهمة ollama create في الخلفية — "
                        "تابع لوحة المهام؛ قد تستغرق وقتاً.",
                  "pt": "«Criar modelo» inicia um trabalho ollama create em segundo plano — "
                        "acompanhe o painel de tarefas; pode demorar.",
                  "de": "«Modell erstellen» startet einen Hintergrundjob ollama create — "
                        "Verlauf im Aufgabenpanel; es kann dauern.",
                  "ja": "「モデル作成」はバックグラウンドの ollama create ジョブを開始 — "
                        "ジョブパネルで確認；時間がかかることがある。"},
    "err_name": {"uk": "Імʼя моделі: літери, цифри, _ . - : / (як в Ollama).",
                 "en": "Model name: letters, digits, _ . - : / (as in Ollama).",
                 "zh": "模型名：字母、数字、_ . - : /（与 Ollama 相同）。",
                 "hi": "मॉडल नाम: अक्षर, अंक, _ . - : / (Ollama जैसा)।",
                 "es": "Nombre del modelo: letras, dígitos, _ . - : / (como Ollama).",
                 "fr": "Nom du modèle : lettres, chiffres, _ . - : / (comme Ollama).",
                 "ar": "اسم النموذج: أحرف وأرقام و _ . - : / (مثل Ollama).",
                 "pt": "Nome do modelo: letras, dígitos, _ . - : / (como Ollama).",
                 "de": "Modellname: Buchstaben, Ziffern, _ . - : / (wie Ollama).",
                 "ja": "モデル名：英数字と _ . - : /（Ollama 準拠）。"},
    "err_base": {"uk": "Потрібна базова модель зі списку.",
                 "en": "A base model from the list is required.",
                 "zh": "需要列表中的基础模型。", "hi": "सूची से बेस मॉडल आवश्यक।",
                 "es": "Se necesita un modelo base de la lista.",
                 "fr": "Un modèle de base de la liste est requis.",
                 "ar": "مطلوب نموذج أساسي من القائمة.",
                 "pt": "É necessário um modelo base da lista.",
                 "de": "Ein Basismodell aus der Liste ist erforderlich.",
                 "ja": "一覧からのベースモデルが必要。"},
    "ok_created": {"uk": "Задачу створення моделі запущено у фоні.",
                   "en": "Model creation job started in the background.",
                   "zh": "模型创建任务已在后台启动。",
                   "hi": "मॉडल निर्माण कार्य पृष्ठभूमि में शुरू हुआ.",
                   "es": "Trabajo de creación de modelo iniciado en segundo plano.",
                   "fr": "Travail de création de modèle lancé en arrière-plan.",
                   "ar": "بدأت مهمة إنشاء النموذج في الخلفية.",
                   "pt": "Trabalho de criação de modelo iniciado em segundo plano.",
                   "de": "Modellerstellung im Hintergrund gestartet.",
                   "ja": "モデル作成ジョブをバックグラウンドで開始。"},
    "confirm_delete": {"uk": "Видалити модель {name} з диска?",
                       "en": "Delete model {name} from disk?",
                       "zh": "从磁盘删除模型 {name}？",
                       "hi": "डिस्क से मॉडल {name} हटाएँ?",
                       "es": "¿Eliminar el modelo {name} del disco?",
                       "fr": "Supprimer le modèle {name} du disque ?",
                       "ar": "حذف النموذج {name} من القرص؟",
                       "pt": "Eliminar o modelo {name} do disco?",
                       "de": "Modell {name} vom Datenträger löschen?",
                       "ja": "モデル {name} をディスクから削除しますか？"},
    "job_starting": {"uk": "стартує…", "en": "starting…", "zh": "启动中…",
                     "hi": "शुरू हो रहा…", "es": "iniciando…", "fr": "démarrage…",
                     "ar": "يبدأ…", "pt": "a iniciar…", "de": "startet…",
                     "ja": "開始中…"},
    "opt_no_models": {"uk": "— немає моделей —", "en": "— no models —",
                      "zh": "— 无模型 —", "hi": "— कोई मॉडल नहीं —",
                      "es": "— sin modelos —", "fr": "— aucun modèle —",
                      "ar": "— لا نماذج —", "pt": "— sem modelos —",
                      "de": "— keine Modelle —", "ja": "— モデルなし —"},
    "opt_no_datasets": {"uk": "— без датасету —", "en": "— no dataset —",
                        "zh": "— 无数据集 —", "hi": "— कोई डेटासेट नहीं —",
                        "es": "— sin dataset —", "fr": "— aucun dataset —",
                        "ar": "— بلا مجموعة بيانات —", "pt": "— sem dataset —",
                        "de": "— kein Dataset —", "ja": "— データセットなし —"},
    "opt_ex": {"uk": "{n} прикладів", "en": "{n} examples", "zh": "{n} 个示例",
               "hi": "{n} उदाहरण", "es": "{n} ejemplos", "fr": "{n} exemples",
               "ar": "{n} أمثلة", "pt": "{n} exemplos", "de": "{n} Beispiele",
               "ja": "{n} 例"},
    "lbl_examples_temp": {"uk": "прикладів / температура",
                          "en": "examples / temperature", "zh": "示例 / 温度",
                          "hi": "उदाहरण / तापमान", "es": "ejemplos / temperatura",
                          "fr": "exemples / température", "ar": "أمثلة / حرارة",
                          "pt": "exemplos / temperatura",
                          "de": "Beispiele / Temperatur", "ja": "例数 / 温度"},
})

STATE_FILE = DATA / "forge_models.json"
FORGE_EX_MAX = 24          # верхня межа few-shot прикладів
FORGE_JOBS_KEEP = 20       # скільки завершених задач тримати у памʼяті

FORGE_JOBS = {}            # {job_id: {"name","status","err","t0"}}
# RLock: _forge_gc береться і з-під утриманого замка (forge_create), і з воркера
FORGE_LOCK = threading.RLock()


# ---------- стан кованих моделей ----------
def _state() -> dict:
    try:
        d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(d: dict):
    write_json(STATE_FILE, d)


# ---------- збірка Modelfile ----------
def _q(text: str) -> str:
    """Значення у потрійні лапки; внутрішні потрійні лапки замінюємо на апострофи."""
    return '"""' + str(text).replace('"""', "'''") + '"""'


def _assemble(base: str, system: str, examples, temperature=None,
              template: str = "") -> str:
    """Modelfile-текст: FROM, TEMPLATE, SYSTEM, MESSAGE-пари, PARAMETER."""
    lines = [f"FROM {str(base).strip()}"]
    if template and template.strip():
        lines.append(f"TEMPLATE {_q(template.strip())}")
    if system and system.strip():
        lines.append(f"SYSTEM {_q(system.strip())}")
    for user, assistant in (examples or []):
        lines.append(f"MESSAGE user {_q(user)}")
        lines.append(f"MESSAGE assistant {_q(assistant)}")
    try:
        t = round(float(temperature), 3)
    except (TypeError, ValueError):
        t = None
    if t is not None:
        lines.append(f"PARAMETER temperature {t}")
    return "\n".join(lines)


def _forge_examples(dataset: str, count: int):
    """(user, assistant)-пари з DATASETS_DIR/<dataset>.jsonl, не більше count."""
    dataset = re.sub(r"[^\w.-]+", "_", str(dataset or "").strip())[:60].strip("._-")
    if not dataset or not dataset.endswith(".jsonl"):
        dataset = (dataset + ".jsonl") if dataset else ""
    if not dataset:
        return []
    path = DATASETS_DIR / dataset
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    n = max(1, min(int(count or 12), FORGE_EX_MAX))
    return dataset_examples(text)[:n]


def _clamp_count(v) -> int:
    try:
        return max(1, min(int(v), FORGE_EX_MAX))
    except (TypeError, ValueError):
        return 12


def _clamp_temp(v) -> float:
    try:
        return round(max(0.0, min(float(v), 2.0)), 2)
    except (TypeError, ValueError):
        return 0.7


# ---------- фонова задача ollama create ----------
def _forge_gc():
    """Прибрати завершені задачі старші за годину; тримати не більше FORGE_JOBS_KEEP."""
    now = time.time()
    with FORGE_LOCK:
        for jid in [j for j, v in FORGE_JOBS.items()
                    if v["status"] in ("done", "error") and now - v["t0"] > 3600]:
            FORGE_JOBS.pop(jid, None)
        if len(FORGE_JOBS) > FORGE_JOBS_KEEP:
            done = [j for j, v in FORGE_JOBS.items() if v["status"] in ("done", "error")]
            done.sort(key=lambda j: FORGE_JOBS[j]["t0"])
            for jid in done[:len(FORGE_JOBS) - FORGE_JOBS_KEEP]:
                FORGE_JOBS.pop(jid, None)


def _forge_worker(job_id: str, name: str, mf_path):
    job = FORGE_JOBS.get(job_id)
    if job is None:
        return
    try:
        proc = subprocess.run(["ollama", "create", name, "-f", str(mf_path)],
                              timeout=3600, capture_output=True, text=True)
        if proc.returncode == 0:
            job["status"] = "done"
        else:
            job["status"] = "error"
            job["err"] = (_ANSI_RE.sub("", proc.stderr or proc.stdout or "").strip())[-300:]
    except Exception as ex:
        job["status"], job["err"] = "error", str(ex)[:300]
    finally:
        try:
            mf_path.unlink()
        except OSError:
            pass
        _forge_gc()


POLL_JS = """
async function pollForgeJobs(){
  try{
    const r = await fetch('/forge/jobs');
    if(!r.ok) return;
    const d = await r.json();
    const ids = Object.keys(d.jobs);
    const box = document.getElementById('fjobs');
    if(!ids.length){ box.innerHTML = ''; box.style.display='none'; return; }
    let h = '';
    for(const id of ids){
      const j = d.jobs[id];
      const cls = j.status==='done' ? 'g' : (j.status==='error' ? 'b' : '');
      h += "<div class='kv'><span>"+j.name+"</span><span>"+j.status+
           (j.err ? " <span class='err'>"+j.err+"</span>" : "")+"</span></div>"+
           "<div class='bar "+cls+"'><i style='width:"+(j.status==='done'?100:100)+"%'></i></div>";
    }
    box.innerHTML = h;
    box.style.display='';
    if(ids.some(k => d.jobs[k].status==='done' || d.jobs[k].status==='error'))
      setTimeout(()=>location.reload(), 4000);
  }catch(err){}
}
setInterval(pollForgeJobs, 2000); pollForgeJobs();
"""


# ---------- рендер ----------
def _prefill(edit: str) -> dict:
    rec = _state().get(edit or "") or {}
    if not isinstance(rec, dict):
        return {}
    return {
        "name": edit or "",
        "base": str(rec.get("base") or ""),
        "system": str(rec.get("system") or ""),
        "dataset": str(rec.get("dataset") or ""),
        "count": _clamp_count(rec.get("count", 12)),
        "temperature": _clamp_temp(rec.get("temperature", 0.7)),
        "template": str(rec.get("template") or ""),
    }


def _form_values(src) -> dict:
    """Нормалізує значення форми (str або list з QueryParams/Form-пакетів)."""
    def val(key, default=""):
        v = src.get(key, default) if hasattr(src, "get") else default
        if isinstance(v, (list, tuple)):
            v = v[0] if v else default
        return v
    return {"name": val("name"), "base": val("base"), "system": val("system"),
            "dataset": val("dataset"), "count": val("count", "12"),
            "temperature": val("temperature", "0.7"), "template": val("template")}


def _render(note="", prefill=None, preview="", active_edit=""):
    tr = _i18n.tr
    pf = prefill or {}
    tags = ollama_api("/api/tags") or {}
    models = [str(m.get("name", "")) for m in tags.get("models", []) if m.get("name")]
    st = _state()

    # --- форми: базові моделі / датасети ---
    base_opts = "".join(f"<option value='{e(m)}'{' selected' if m == pf.get('base') else ''}>{e(m)}</option>"
                        for m in models)
    if not base_opts:
        base_opts = f"<option value=''>{e(tr('forge.opt_no_models'))}</option>"
    ds = sorted(DATASETS_DIR.glob("*.jsonl"))
    ds_opts = "".join(
        f"<option value='{e(p.name)}'{' selected' if p.name == pf.get('dataset') else ''}>{e(p.name)}</option>"
        for p in ds)
    ds_opts = (f"<option value=''>{e(tr('forge.opt_no_datasets'))}</option>" + ds_opts)
    count_opts = "".join(
        f"<option value='{n}'{' selected' if int(n) == int(pf.get('count') or 12) else ''}>"
        f"{e(tr('forge.opt_ex').format(n=n))}</option>" for n in (4, 8, 12, 24))

    form = (
        f"<form method='post' action='/forge/create'>"
        f"<div class='row'>"
        f"<input name='name' value='{e(str(pf.get('name') or ''))}' "
        f"placeholder='{e(tr('forge.ph_name'))}' required>"
        f"<select name='base'>{base_opts}</select>"
        f"</div>"
        f"<div class='row' style='margin-top:10px'>"
        f"<select name='dataset'>{ds_opts}</select>"
        f"<select name='count'>{count_opts}</select>"
        f"<input name='temperature' type='number' min='0' max='2' step='0.1' "
        f"value='{e(str(pf.get('temperature', 0.7)))}' style='width:130px'>"
        f"<span class='mut' style='align-self:center'>{e(tr('forge.lbl_examples_temp'))}</span>"
        f"</div>"
        f"<div class='row' style='margin-top:10px'>"
        f"<input name='template' value='{e(str(pf.get('template') or ''))}' "
        f"placeholder='{e(tr('forge.ph_template'))}' style='flex:1'>"
        f"</div>"
        f"<br><textarea name='system' rows='4' style='width:100%' "
        f"placeholder='{e(tr('forge.ph_system'))}'>{e(str(pf.get('system') or ''))}</textarea>"
        f"<br><br>"
        f"<button class='gray' formaction='/forge/preview'>{e(tr('forge.btn_preview'))}</button> "
        f"<button>{e(tr('forge.btn_create'))}</button>"
        f"<p class='mut' style='font-size:12px'>{e(tr('forge.note_slow'))}</p>"
        f"</form>")

    if active_edit:
        form = (f"<p class='mut'>{e(tr('forge.edit_hint'))}</p>" + form)

    preview_html = ""
    if preview:
        preview_html = (f"<h2>{e(tr('forge.preview_h'))}</h2>"
                        f"<div class='card'><pre>{e(preview)}</pre></div>")

    # --- список моделей ---
    rows = ""
    for m in tags.get("models", []):
        name = str(m.get("name", "?"))
        det = m.get("details") or {}
        badge = (f" <span class='badge ok'>{e(tr('forge.badge_forged'))}</span>"
                 if name in st else "")
        esc_name = e(name)
        edit_btn = (f"<form class='inline' method='get' action='/forge'>"
                    f"<input type='hidden' name='edit' value='{esc_name}'>"
                    f"<button class='gray'>{e(tr('forge.btn_edit'))}</button></form>")
        cfr = e(tr("forge.confirm_delete").format(name=name))
        del_btn = (f"<form class='inline' method='post' action='/forge/delete' "
                   f"onsubmit=\"return confirm('{cfr}')\">"
                   f"<input type='hidden' name='name' value='{esc_name}'>"
                   f"<button class='danger'>{e(tr('ui.delete'))}</button></form>")
        rows += (f"<tr><td><b>{esc_name}</b>{badge}"
                 f"<br><span class='mut'>{e(det.get('family', '—'))} · "
                 f"{e(det.get('parameter_size', '—'))}</span></td>"
                 f"<td>{fmt_size(m.get('size', 0))}</td>"
                 f"<td>{edit_btn} {del_btn}</td></tr>")
    if not rows:
        rows = f"<tr><td colspan='3'>{e(tr('forge.empty_forge'))}</td></tr>"

    body = f"""
{head(e(tr('nav.forge')), e(tr('forge.subtitle')))}
{note}
<div class='card' id='fjobs' style='display:none'></div>
<h2>{e(tr('forge.h2_new'))}</h2>
<div class='card'>{form}</div>
{preview_html}
<h2>{e(tr('forge.h2_list'))} <span class='mut' style='font-size:12px'>({len(models)})</span></h2>
<div class='card'><table><tr><th>{e(tr('forge.th_name'))}</th>
<th>{e(tr('forge.th_size'))}</th><th>{e(tr('forge.th_actions'))}</th></tr>{rows}</table></div>
<script>{POLL_JS}</script>"""
    return page(tr("nav.forge"), body, active="/forge")


def _note(ok: str, err: str) -> str:
    tr = _i18n.tr
    if ok:
        key = f"forge.ok_{ok}"
        txt = _i18n.tr(key)
        return f"<div class='top-note'>{e(txt)}</div>" if txt != key else ""
    if err:
        key = f"forge.err_{err}"
        txt = _i18n.tr(key)
        return (f"<div class='top-note'>{e(txt if txt != key else err)}</div>")
    return ""


# ---------- маршрути ----------
@router.get("/forge", response_class=HTMLResponse)
def forge_page(req: Request, ok: str = "", err: str = "", edit: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    return _render(note=_note(ok, err), prefill=_prefill(edit),
                  active_edit=edit.strip())


@router.post("/forge/preview", response_class=HTMLResponse)
def forge_preview(req: Request, name: str = Form(""), base: str = Form(""),
                  system: str = Form(""), dataset: str = Form(""),
                  count: int = Form(12), temperature: float = Form(0.7),
                  template: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    prefill = _form_values({"name": name, "base": base, "system": system,
                            "dataset": dataset, "count": count,
                            "temperature": temperature, "template": template})
    examples = _forge_examples(prefill["dataset"], _clamp_count(prefill["count"]))
    preview = _assemble(prefill["base"], prefill["system"], examples,
                        _clamp_temp(prefill["temperature"]), prefill["template"])
    return _render(prefill={**prefill, "name": name}, preview=preview)


@router.post("/forge/create", response_class=HTMLResponse)
def forge_create(req: Request, name: str = Form(""), base: str = Form(""),
                 system: str = Form(""), dataset: str = Form(""),
                 count: int = Form(12), temperature: float = Form(0.7),
                 template: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    name = name.strip()
    if not MODEL_NAME_RE.match(name):
        audit("forge_create_reject", name[:60])
        return RedirectResponse("/forge?err=name", 303)
    base = base.strip()
    if not base:
        audit("forge_create_reject", f"no base / {name[:40]}")
        return RedirectResponse("/forge?err=base", 303)
    count = _clamp_count(count)
    temperature = _clamp_temp(temperature)
    examples = _forge_examples(dataset, count)
    mf_text = _assemble(base, system.strip(), examples, temperature, template)

    st = _state()
    st[name] = {"base": base, "system": system.strip(),
                "dataset": re.sub(r"[^\w.-]+", "_", dataset.strip())[:60].strip("._-"),
                "count": count, "temperature": temperature,
                "template": template.strip(),
                "t0": datetime_now()}
    _save_state(st)

    mf = DATA / f"modelfile_forge_{uuid.uuid4().hex[:8]}.tmp"
    mf.write_text(mf_text + "\n", encoding="utf-8")
    job_id = uuid.uuid4().hex[:12]
    with FORGE_LOCK:
        _forge_gc()
        FORGE_JOBS[job_id] = {"name": name,
                              "status": _i18n.tr("forge.job_starting"),
                              "err": "", "t0": time.time()}
    threading.Thread(target=_forge_worker, args=(job_id, name, mf),
                     daemon=True).start()
    audit("forge_create", f"{name} <- {base} ({len(examples)} examples)")
    return RedirectResponse("/forge?ok=created", 303)


@router.post("/forge/delete", response_class=HTMLResponse)
def forge_delete(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    name = name.strip()
    ollama_api("/api/delete", "DELETE", {"model": name}, timeout=60)
    st = _state()
    if st.pop(name, None) is not None:
        _save_state(st)
    audit("forge_delete", name)
    return RedirectResponse("/forge", 303)


@router.get("/forge/jobs")
def forge_jobs(req: Request):
    if not session_ok(req):
        return JSONResponse({"jobs": {}}, status_code=401)
    with FORGE_LOCK:
        return JSONResponse({"jobs": dict(FORGE_JOBS)})


def datetime_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")