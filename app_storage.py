#!/usr/bin/env python3
"""LocalHub — «Сховище»: провідник ваг і моделей. Кореневі теки (data/storage_roots.json:
[{"name","path"}], типовий корінь — DATA/gguf), огляд теки з .gguf-файлів, завантаження
за URL у будь-яку теку, пошук по всіх коренях і по HuggingFace, перелік моделей Ollama.

Задачі (скачування/імпорт) — ST_JOBS + /storage/jobs (той самий патерн прогрес-барів,
що в app_models). Імпорт у Ollama перевикористовує app_models._gguf_ollama_create."""
import json, os, re, subprocess, threading, time, uuid
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import i18n as _i18n
from common import DATA, audit, e, fmt_size, head, ollama_api, page, session_ok, set_ip
from json_store import write_json
from app_models import MODEL_NAME_RE, _gguf_ollama_create

router = APIRouter()

GGUF_DIR = DATA / "gguf"
ROOTS_FILE = DATA / "storage_roots.json"
ST_JOBS = {}                       # {job_id: {name,status,done,total,err,t0}}
JOBS_KEEP = 24
GGUF_MAX = 40 * 2**30
GGUF_CHUNK = 8 * 2**20
SEARCH_CAP = 300

# ---------- i18n ----------
_i18n.register("storage", {
    "subtitle": {"uk": "Сховище ваг і моделей: провідник, завантаження, пошук локально і на HuggingFace",
                 "en": "Weights and models storage: explorer, downloads, local and HuggingFace search",
                 "zh": "权重与模型仓库：资源管理器、下载、本地与 HuggingFace 搜索",
                 "hi": "वेट्स और मॉडल स्टोरेज: एक्सप्लोरर, डाउनलोड, लोकल और HuggingFace खोज",
                 "es": "Almacén de pesos y modelos: explorador, descargas, búsqueda local y en HuggingFace",
                 "fr": "Stockage de poids et modèles : explorateur, téléchargements, recherche locale et HuggingFace",
                 "ar": "مخزن الأوزان والنماذج: مستكشف وتنزيل وبحث محلي وعلى HuggingFace",
                 "pt": "Armazém de pesos e modelos: explorador, downloads, busca local e no HuggingFace",
                 "de": "Gewichts- und Modell-Speicher: Explorer, Downloads, Suche lokal und auf HuggingFace",
                 "ja": "重みとモデルのストレージ：エクスプローラー、ダウンロード、ローカルと HuggingFace 検索"},
    "h2_roots": {"uk": "Кореневі теки", "en": "Root folders", "zh": "根文件夹", "hi": "रूट फ़ोल्डर",
                 "es": "Carpetas raíz", "fr": "Dossiers racines", "ar": "المجلدات الجذرية",
                 "pt": "Pastas raízes", "de": "Wurzelordner", "ja": "ルートフォルダ"},
    "roots_hint": {"uk": "Усі .gguf у цих теках бачаться пошуку та провіднику. Шлях створюється, якщо нема.",
                   "en": "All .gguf in these folders are visible to search and the explorer. A missing path is created.",
                   "zh": "这些文件夹中的所有 .gguf 都对手索和浏览器可见；缺失的路径会创建。",
                   "hi": "इन फ़ोल्डरों की सभी .gguf खोज और एक्सप्लोरर में दिखेंगी; नया पथ बन जाएगा।",
                   "es": "Todos los .gguf de estas carpetas son visibles para la búsqueda y el explorador; la ruta se crea.",
                   "fr": "Tous les .gguf de ces dossiers sont visibles ; un chemin manquant est créé.",
                   "ar": "كل ملفات .gguf في هذه المجلدات تظهر للبحث والمستكشف؛ يُنشأ المسار الناقص.",
                   "pt": "Todos os .gguf destas pastas ficam visíveis; o caminho em falta é criado.",
                   "de": "Alle .gguf in diesen Ordnern sind sichtbar; fehlende Pfade werden angelegt.",
                   "ja": "これらのフォルダの .gguf はすべて検索とエクスプローラーに見える； absent パスは作成される。"},
    "ph_root_path": {"uk": "тека, напр. G:/Models або /home/user/models", "en": "folder, e.g. G:/Models or /home/user/models",
                     "zh": "文件夹，如 G:/Models 或 /home/user/models", "hi": "फ़ोल्डर, जैसे G:/Models या /home/user/models",
                     "es": "carpeta, p. G:/Models o /home/user/models", "fr": "dossier, ex. G:/Models ou /home/user/models",
                     "ar": "مجلد، مثل G:/Models أو /home/user/models", "pt": "pasta, ex. G:/Models ou /home/user/models",
                     "de": "Ordner, z. B. G:/Models oder /home/user/models", "ja": "フォルダ（例 G:/Models や /home/user/models）"},
    "ph_root_name": {"uk": "назва (необовʼязково)", "en": "name (optional)", "zh": "名称（可选）",
                     "hi": "नाम (वैकल्पिक)", "es": "nombre (opcional)", "fr": "nom (facultatif)",
                     "ar": "اسم (اختياري)", "pt": "nome (opcional)", "de": "Name (optional)", "ja": "名前（任意）"},
    "btn_root_add": {"uk": "Додати теку", "en": "Add folder", "zh": "添加文件夹", "hi": "फ़ोल्डर जोड़ें",
                     "es": "Añadir carpeta", "fr": "Ajouter un dossier", "ar": "إضافة مجلد",
                     "pt": "Adicionar pasta", "de": "Ordner hinzufügen", "ja": "フォルダを追加"},
    "err_path": {"uk": "теку не вдалося створити або відкрити", "en": "folder could not be created or opened",
                 "zh": "文件夹无法创建或打开", "hi": "फ़ोल्डर बनाना/खोलना नहीं मिला",
                 "es": "no se pudo crear o abrir la carpeta", "fr": "dossier impossible à créer ou ouvrir",
                 "ar": "تعذّر إنشاء المجلد أو فتحه", "pt": "não foi possível criar ou abrir a pasta",
                 "de": "Ordner konnte nicht angelegt oder geöffnet werden", "ja": "フォルダを作成/開けなかった"},
    "h2_search": {"uk": "Пошук", "en": "Search", "zh": "搜索", "hi": "खोज", "es": "Búsqueda",
                  "fr": "Recherche", "ar": "بحث", "pt": "Busca", "de": "Suche", "ja": "検索"},
    "ph_search": {"uk": "пошук .gguf по всіх коренях", "en": "search .gguf across all roots",
                  "zh": "在全部根目录搜索 .gguf", "hi": "सभी रूट्स में .gguf खोजें",
                  "es": "buscar .gguf en todas las raíces", "fr": "chercher .gguf dans toutes les racines",
                  "ar": "ابحث عن .gguf في كل الجذور", "pt": "buscar .gguf em todas as raízes",
                  "de": ".gguf in allen Wurzeln suchen", "ja": "全ルートから .gguf を検索"},
    "ph_search_hf": {"uk": "пошук на HuggingFace", "en": "search on HuggingFace", "zh": "在 HuggingFace 搜索",
                     "hi": "HuggingFace पर खोजें", "es": "buscar en HuggingFace", "fr": "chercher sur HuggingFace",
                     "ar": "ابحث في HuggingFace", "pt": "buscar no HuggingFace", "de": "auf HuggingFace suchen",
                     "ja": "HuggingFace を検索"},
    "btn_search": {"uk": "Знайти", "en": "Search", "zh": "搜索", "hi": "खोजें", "es": "Buscar",
                   "fr": "Rechercher", "ar": "بحث", "pt": "Buscar", "de": "Suchen", "ja": "検索"},
    "res_local_empty": {"uk": "нічого не знайдено по коренях", "en": "nothing found across roots",
                        "zh": "根目录中未找到", "hi": "रूट्स में कुछ नहीं मिला", "es": "nada encontrado en las raíces",
                        "fr": "rien trouvé dans les racines", "ar": "لم يُعثر على شيء في الجذور",
                        "pt": "nada encontrado nas raízes", "de": "nichts in den Wurzeln gefunden",
                        "ja": "ルート内に見つからなかった"},
    "res_hf_empty": {"uk": "нічого не знайдено на HuggingFace", "en": "nothing found on HuggingFace",
                     "zh": "HuggingFace 上未找到", "hi": "HuggingFace पर कुछ नहीं मिला",
                     "es": "nada encontrado en HuggingFace", "fr": "rien trouvé sur HuggingFace",
                     "ar": "لم يُعثر على شيء في HuggingFace", "pt": "nada encontrado no HuggingFace",
                     "de": "nichts auf HuggingFace gefunden", "ja": "HuggingFace に見つからなかった"},
    "th_model": {"uk": "Модель", "en": "Model", "zh": "模型", "hi": "मॉडल", "es": "Modelo",
                 "fr": "Modèle", "ar": "نموذج", "pt": "Modelo", "de": "Modell", "ja": "モデル"},
    "th_downloads": {"uk": "Завантажень", "en": "Downloads", "zh": "下载量", "hi": "डाउनलोड",
                     "es": "Descargas", "fr": "Téléchargements", "ar": "التنزيلات", "pt": "Downloads",
                     "de": "Downloads", "ja": "ダウンロード"},
    "th_likes": {"uk": "Вподобань", "en": "Likes", "zh": "点赞", "hi": "लाइक्स", "es": "Me gusta",
                 "fr": "J'aime", "ar": "الإعجابات", "pt": "Curtidas", "de": "Likes", "ja": "いいね"},
    "h2_files": {"uk": "Файли", "en": "Files", "zh": "文件", "hi": "फ़ाइलें", "es": "Archivos",
                 "fr": "Fichiers", "ar": "الملفات", "pt": "Arquivos", "de": "Dateien", "ja": "ファイル"},
    "th_date": {"uk": "Дата", "en": "Date", "zh": "日期", "hi": "दिनांक", "es": "Fecha", "fr": "Date",
                "ar": "التاريخ", "pt": "Data", "de": "Datum", "ja": "日付"},
    "empty_files": {"uk": "тут немає .gguf-файлів", "en": "no .gguf files here", "zh": "这里没有 .gguf 文件",
                    "hi": "यहाँ .gguf फ़ाइलें नहीं", "es": "aquí no hay .gguf", "fr": "aucun .gguf ici",
                    "ar": "لا توجد ملفات .gguf هنا", "pt": "não há .gguf aqui", "de": "keine .gguf hier",
                    "ja": ".gguf ファイルなし"},
    "btn_import": {"uk": "Імпорт", "en": "Import", "zh": "导入", "hi": "आयात", "es": "Importar",
                   "fr": "Importer", "ar": "استيراد", "pt": "Importar", "de": "Import", "ja": "インポート"},
    "ph_import_name": {"uk": "ім'я в Ollama", "en": "name in Ollama", "zh": "Ollama 中的名称",
                       "hi": "Ollama में नाम", "es": "nombre en Ollama", "fr": "nom dans Ollama",
                       "ar": "الاسم في Ollama", "pt": "nome no Ollama", "de": "Name in Ollama",
                       "ja": "Ollama での名前"},
    "btn_rename": {"uk": "Перейменувати", "en": "Rename", "zh": "重命名", "hi": "नाम बदलें",
                   "es": "Renombrar", "fr": "Renommer", "ar": "إعادة تسمية", "pt": "Renomear",
                   "de": "Umbenennen", "ja": "名前変更"},
    "ph_new_name": {"uk": "нове ім'я", "en": "new name", "zh": "新名称", "hi": "नया नाम",
                    "es": "nuevo nombre", "fr": "nouveau nom", "ar": "اسم جديد", "pt": "novo nome",
                    "de": "neuer Name", "ja": "新しい名前"},
    "btn_newdir": {"uk": "Нова тека", "en": "New folder", "zh": "新建文件夹", "hi": "नया फ़ोल्डर",
                   "es": "Nueva carpeta", "fr": "Nouveau dossier", "ar": "مجلد جديد",
                   "pt": "Nova pasta", "de": "Neuer Ordner", "ja": "新規フォルダ"},
    "ph_dir_name": {"uk": "ім'я теки", "en": "folder name", "zh": "文件夹名", "hi": "फ़ोल्डर नाम",
                    "es": "nombre de carpeta", "fr": "nom du dossier", "ar": "اسم المجلد",
                    "pt": "nome da pasta", "de": "Ordnername", "ja": "フォルダ名"},
    "h2_download": {"uk": "Завантажити за URL", "en": "Download by URL", "zh": "按 URL 下载",
                    "hi": "URL से डाउनलोड", "es": "Descargar por URL", "fr": "Télécharger par URL",
                    "ar": "تنزيل حسب URL", "pt": "Baixar por URL", "de": "Download per URL",
                    "ja": "URL からダウンロード"},
    "btn_download": {"uk": "Скачати", "en": "Download", "zh": "下载", "hi": "डाउनलोड", "es": "Descargar",
                     "fr": "Télécharger", "ar": "تنزيل", "pt": "Baixar", "de": "Herunterladen",
                     "ja": "ダウンロード"},
    "dest": {"uk": "Куди зберегти", "en": "Save to", "zh": "保存到", "hi": "कहाँ सहेजें",
             "es": "Guardar en", "fr": "Enregistrer dans", "ar": "الحفظ في", "pt": "Salvar em",
             "de": "Speichern unter", "ja": "保存先"},
    "h2_jobs": {"uk": "Задачі", "en": "Tasks", "zh": "任务", "hi": "कार्य", "es": "Tareas",
                "fr": "Tâches", "ar": "المهام", "pt": "Tarefas", "de": "Aufgaben", "ja": "タスク"},
    "h2_ollama": {"uk": "Моделі Ollama", "en": "Ollama models", "zh": "Ollama 模型", "hi": "Ollama मॉडल",
                  "es": "Modelos Ollama", "fr": "Modèles Ollama", "ar": "نماذج Ollama",
                  "pt": "Modelos Ollama", "de": "Ollama-Modelle", "ja": "Ollama モデル"},
    "hf_files": {"uk": "Файли репозиторію (.gguf)", "en": "Repository files (.gguf)",
                 "zh": "仓库文件 (.gguf)", "hi": "रेपॉसिटरी फ़ाइलें (.gguf)",
                 "es": "Archivos del repo (.gguf)", "fr": "Fichiers du dépôt (.gguf)",
                 "ar": "ملفات المستودع (.gguf)", "pt": "Arquivos do repo (.gguf)",
                 "de": "Repo-Dateien (.gguf)", "ja": "リポジトリのファイル (.gguf)"},
    "err_not_in_roots": {"uk": "шлях поза коренями", "en": "path outside roots", "zh": "路径在根目录之外",
                         "hi": "पथ रूट्स के बाहर", "es": "ruta fuera de las raíces",
                         "fr": "chemin hors des racines", "ar": "المسار خارج الجذور",
                         "pt": "caminho fora das raízes", "de": "Pfad außerhalb der Wurzeln",
                         "ja": "パスがルートの外"},
    "err_name": {"uk": "некоректне ім'я", "en": "invalid name", "zh": "名称无效", "hi": "अमान्य नाम",
                 "es": "nombre no válido", "fr": "nom invalide", "ar": "اسم غير صالح",
                 "pt": "nome inválido", "de": "ungültiger Name", "ja": "不正な名前"},
    "err_import": {"uk": "ollama create не вдався — див. аудит", "en": "ollama create failed — see audit",
                   "zh": "ollama create 失败——见审计", "hi": "ollama create विफल——ऑडिट देखें",
                   "es": "ollama create falló — ver auditoría", "fr": "ollama create a échoué — voir audit",
                   "ar": "فشل ollama create — راجع السجل", "pt": "ollama create falhou — ver auditoria",
                   "de": "ollama create fehlgeschlagen — siehe Audit", "ja": "ollama create 失敗——監査を参照"},
    "ollama_hint": {"uk": "Ваги імпортуються в Ollama тут; редагування Modelfile — у «Ковалі» і «Моделі».",
                    "en": "Weights are imported into Ollama here; Modelfile editing lives in «Forge» and «Models».",
                    "zh": "权重在这里导入 Ollama；Modelfile 编辑在«锻造炉»和«模型»。",
                    "hi": "वेट्स यहाँ Ollama में आयात होते हैं; Modelfile संपादन «फोर्ज» और «मॉडल्स» में।",
                    "es": "Los pesos se importan a Ollama aquí; la edición de Modelfile está en «Forja» y «Modelos».",
                    "fr": "Les poids sont importés dans Ollama ici ; l'édition Modelfile est dans « Forge » et « Modèles ».",
                    "ar": "تُستورد الأوزان إلى Ollama هنا؛ وتحرير Modelfile في «السندان» و«النماذج».",
                    "pt": "Os pesos são importados para o Ollama aqui; a edição de Modelfile está em «Forja» e «Modelos».",
                    "de": "Gewichte werden hier in Ollama importiert; Modelfile-Bearbeitung in «Schmiede» und «Modelle».",
                    "ja": "重みはここで Ollama にインポート；Modelfile 編集は«鍛冶場»と«モデル»。"},
})


# ---------- корені ----------
def _roots_raw():
    """Список коренів із storage_roots.json; дефолт — DATA/gguf (створюється)."""
    try:
        data = json.loads(ROOTS_FILE.read_text(encoding="utf-8"))
        out = []
        if isinstance(data, list):
            for it in data:
                if isinstance(it, dict) and str(it.get("path") or "").strip():
                    p = str(it["path"]).strip()
                    name = str(it.get("name") or "").strip() or Path(p).name or "root"
                    out.append({"name": name[:40], "path": p})
        if out:
            return out
    except (OSError, ValueError):
        pass
    GGUF_DIR.mkdir(parents=True, exist_ok=True)
    roots = [{"name": GGUF_DIR.name, "path": str(GGUF_DIR)}]
    write_json(ROOTS_FILE, roots)
    return roots


def _root_paths():
    return [Path(str(r["path"])).expanduser() for r in _roots_raw()]


def _save_roots(roots):
    write_json(ROOTS_FILE, roots)


def _under(p: Path, root: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _resolve_dir(dir_q: str):
    """Тека огляду: має лежати в одному з коренів; інакше — перший існуючий корінь."""
    roots = _root_paths()
    if dir_q:
        try:
            p = Path(dir_q).expanduser()
            rp = p.resolve()
        except (ValueError, OSError):
            rp = None
        if rp and rp.is_dir():
            for r in roots:
                if r.is_dir() and (rp == r.resolve() or _under(rp, r)):
                    return rp
    for r in roots:
        if r.is_dir():
            return r.resolve()
    GGUF_DIR.mkdir(parents=True, exist_ok=True)
    return GGUF_DIR


def _safe_file(file_q: str):
    """(Path|None, root|None): .gguf-файл усередині одного з коренів."""
    try:
        p = Path(file_q).expanduser().resolve()
    except (ValueError, OSError):
        return None, None
    if not p.is_file() or p.suffix.lower() != ".gguf":
        return None, None
    for r in _root_paths():
        if r.is_dir() and _under(p, r):
            return p, r.resolve()
    return None, None


def _search_local(q: str):
    """Рекурсивно по всіх коренях: імена .gguf, що містять q (без урахування регістру)."""
    q = (q or "").lower().strip()
    out = []
    if not q:
        return out
    for r in _root_paths():
        if not r.is_dir():
            continue
        for dirpath, _dirs, files in os.walk(r):
            for fn in files:
                if fn.lower().endswith(".gguf") and q in fn.lower():
                    fp = Path(dirpath) / fn
                    try:
                        sz = fp.stat().st_size
                    except OSError:
                        sz = 0
                    out.append({"path": fp, "root": r, "size": sz})
                    if len(out) >= SEARCH_CAP:
                        return out
    return out


# ---------- HuggingFace ----------
def _hf_json(url: str):
    try:
        req = _Req(url, headers={"User-Agent": "LocalHub"})
        with _urlopen(req, timeout=25) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None


def _hf_search(q: str):
    data = _hf_json("https://huggingface.co/api/models?search=" + quote(q)
                    + "&limit=10&sort=downloads&direction=-1")
    return data if isinstance(data, list) else []


def _hf_files(repo: str):
    data = _hf_json("https://huggingface.co/api/models/" + quote(repo) + "/tree/main?recursive=true")
    if not isinstance(data, list):
        return []
    return [it for it in data if isinstance(it, dict) and it.get("type") == "file"
            and str(it.get("path", "")).lower().endswith(".gguf")]


def _hf_url(repo: str, path: str) -> str:
    return f"https://huggingface.co/{repo}/resolve/main/{quote(path)}"


# ---------- задачі ----------
def _gc_jobs():
    now = time.time()
    for jid in [j for j, v in ST_JOBS.items()
                if v["status"] in ("done", "error") and now - v["t0"] > 3600]:
        ST_JOBS.pop(jid, None)
    done = sorted((j for j in ST_JOBS if ST_JOBS[j]["status"] in ("done", "error")),
                  key=lambda j: ST_JOBS[j]["t0"])
    for j in done[:max(0, len(ST_JOBS) - JOBS_KEEP)]:
        ST_JOBS.pop(j, None)


def _new_job(name: str) -> str:
    jid = uuid.uuid4().hex[:10]
    ST_JOBS[jid] = {"name": name, "status": _i18n.tr("models.job_starting"),
                    "done": 0, "total": 0, "err": "", "t0": time.time()}
    _gc_jobs()
    return jid


def _dl_worker(job_id: str, url: str, dest: Path, fname: str):
    """Скачування у <dest>/<fname> (.part + атомарний replace), прогрес у job."""
    job = ST_JOBS.get(job_id)
    if job is None:
        return
    part = dest / (fname + ".part")
    got = 0
    try:
        req = _Req(url, headers={"User-Agent": "LocalHub"})
        with _urlopen(req, timeout=300) as resp:
            total = 0
            cl = resp.headers.get("Content-Length")
            if cl:
                total = int(cl)
            job["total"] = total
            if total and total > GGUF_MAX:
                job["status"], job["err"] = "error", _i18n.tr("models.note_gguf_size")
                return
            with part.open("wb") as fh:
                while chunk := resp.read(GGUF_CHUNK):
                    fh.write(chunk)
                    got += len(chunk)
                    job["done"] = got
        part.replace(dest / fname)
        job["done"], job["status"] = got, "done"
    except Exception as ex:
        job["status"], job["err"] = "error", str(ex)[:300]
        try:
            part.unlink()
        except OSError:
            pass
    finally:
        _gc_jobs()


def _import_worker(job_id: str, name: str, path_str: str):
    job = ST_JOBS.get(job_id)
    if job is None:
        return
    try:
        ok = _gguf_ollama_create(Path(path_str), name, "", "")
        job["status"] = "done" if ok else "error"
        if not ok:
            job["err"] = _i18n.tr("storage.err_import")
    except Exception as ex:
        job["status"], job["err"] = "error", str(ex)[:300]
    finally:
        _gc_jobs()


POLL_JS = """
async function pollStorageJobs(){
  try{
    const r = await fetch('/storage/jobs');
    if(!r.ok) return;
    const d = await r.json();
    const ids = Object.keys(d.jobs);
    const box = document.getElementById('stjobs');
    if(!ids.length){ box.innerHTML = ''; box.style.display='none'; return; }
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
    box.style.display='';
    if(ids.some(k => d.jobs[k].status==='done' || d.jobs[k].status==='error'))
      setTimeout(()=>location.reload(), 4000);
  }catch(err){}
}
setInterval(pollStorageJobs, 2000); pollStorageJobs();
"""


def _dest_options(cur: Path) -> str:
    """<option>-и для поля «куди зберегти»: корені + поточна тека."""
    seen, out = set(), []
    for r in _root_paths():
        rp = str(r.resolve()) if r.is_dir() else ""
        if rp and rp not in seen:
            seen.add(rp)
            out.append(f"<option value='{e(rp)}'>{e(r.name)} — {e(rp)}</option>")
    cs = str(cur)
    if cs not in seen:
        out.append(f"<option value='{e(cs)}' selected>{e(cur.name)} ({e(cs)})</option>")
    return "".join(out)


# ---------- сторінка ----------
@router.get("/storage", response_class=HTMLResponse)
def storage_page(req: Request, dir: str = "", q: str = "", hf: str = "", hfq: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    tr = _i18n.tr
    cur = _resolve_dir(dir)
    roots = _roots_raw()
    err = req.query_params.get("err", "")
    err_map = {"path": tr("storage.err_path"), "name": tr("storage.err_name"),
               "roots": tr("storage.err_not_in_roots"), "import": tr("storage.err_import"),
               "exists": tr("models.err_dl_exists"), "url": tr("models.err_dl_url")}
    note = (f"<p class='err'>{e(err_map.get(err, err))}</p>" if err in err_map or err else "")

    # корені
    root_rows = ""
    for r in roots:
        rp = Path(r["path"])
        mark = "" if rp.is_dir() else f" <span class='badge'>{e(tr('storage.err_path'))}</span>"
        root_rows += (f"<tr><td><b>{e(r['name'])}</b></td><td class='mut'>{e(r['path'])}</td>"
                      f"<td>{mark}</td><td><form class='inline' method='post' action='/storage/root-del'>"
                      f"<input type='hidden' name='path' value='{e(r['path'])}'>"
                      f"<button class='danger'>{e(tr('ui.delete'))}</button></form></td></tr>")

    # пошук локально
    local_rows = ""
    if q:
        for it in _search_local(q):
            rel = ""
            try:
                rel = str(it["path"].resolve().relative_to(it["root"].resolve()))
            except (ValueError, OSError):
                rel = it["path"].name
            local_rows += (f"<tr><td><a href='/storage?dir={quote(str(it['path'].parent))}'>{e(rel)}</a></td>"
                           f"<td>{e(fmt_size(it['size']))}</td></tr>")
        if not local_rows:
            local_rows = f"<tr><td colspan='2' class='mut'>{e(tr('storage.res_local_empty'))}</td></tr>"

    # пошук HF
    hf_rows = ""
    if hfq:
        for m in _hf_search(hfq):
            mid = str(m.get("modelId") or m.get("id") or "")
            if not mid:
                continue
            hf_rows += (f"<tr><td><a href='/storage?hf={quote(mid)}'>{e(mid)}</a></td>"
                        f"<td>{e(str(m.get('downloads', '')))}</td>"
                        f"<td>{e(str(m.get('likes', '')))}</td></tr>")
        if not hf_rows:
            hf_rows = f"<tr><td colspan='3' class='mut'>{e(tr('storage.res_hf_empty'))}</td></tr>"

    # файли репозиторію HF
    hf_file_rows = ""
    if hf:
        files = _hf_files(hf)
        for f in files:
            fp = str(f.get("path", ""))
            sz = f.get("size") or 0
            hf_file_rows += (
                f"<tr><td>{e(fp)}</td><td>{e(fmt_size(int(sz)))}</td>"
                f"<td><form class='inline' method='post' action='/storage/download'>"
                f"<input type='hidden' name='url' value='{e(_hf_url(hf, fp))}'>"
                f"<input type='hidden' name='fname' value='{e(Path(fp).name[:120])}'>"
                f"<select name='dest'>{_dest_options(cur)}</select>"
                f"<button>{e(tr('storage.btn_download'))}</button></form></td></tr>")

    # огляд теки: пікатеки + .gguf
    dir_rows = ""
    try:
        for child in sorted(cur.iterdir(), key=lambda p: (p.is_file(), p.name.lower())):
            if child.is_dir():
                dir_rows += (f"<tr><td><a href='/storage?dir={quote(str(child))}'>[d] {e(child.name)}</a></td>"
                             f"<td colspan='3'></td></tr>")
            elif child.is_file() and child.suffix.lower() == ".gguf":
                try:
                    st = child.stat()
                    sz, mt = fmt_size(st.st_size), time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))
                except OSError:
                    sz, mt = "?", ""
                ps = e(str(child))
                dir_rows += (
                    f"<tr><td><b>{e(child.name)}</b></td><td>{e(sz)}</td><td>{e(mt)}</td><td>"
                    f"<form class='inline' method='post' action='/storage/import'>"
                    f"<input type='hidden' name='path' value='{ps}'>"
                    f"<input type='hidden' name='dir' value='{e(str(cur))}'>"
                    f"<input name='name' placeholder='{e(tr('storage.ph_import_name'))}'>"
                    f"<button>{e(tr('storage.btn_import'))}</button></form>"
                    f"<form class='inline' method='post' action='/storage/rename'>"
                    f"<input type='hidden' name='path' value='{ps}'>"
                    f"<input type='hidden' name='dir' value='{e(str(cur))}'>"
                    f"<input name='new' value='{e(child.name)}' placeholder='{e(tr('storage.ph_new_name'))}'>"
                    f"<button class='gray'>{e(tr('storage.btn_rename'))}</button></form>"
                    f"<form class='inline' method='post' action='/storage/delete'>"
                    f"<input type='hidden' name='path' value='{ps}'>"
                    f"<input type='hidden' name='dir' value='{e(str(cur))}'>"
                    f"<button class='danger'>{e(tr('ui.delete'))}</button></form>"
                    f"</td></tr>")
    except OSError:
        pass
    if not dir_rows:
        dir_rows = f"<tr><td colspan='4' class='mut'>{e(tr('storage.empty_files'))}</td></tr>"

    # навігація вгору
    up = ""
    try:
        parent = cur.parent
        if any(parent == r.resolve() or _under(parent, r) for r in _root_paths() if r.is_dir()):
            up = f"<p><a href='/storage?dir={quote(str(parent))}'>..</a></p>"
    except OSError:
        pass

    # моделі Ollama
    tags = (ollama_api("/api/tags") or {}).get("models") or []
    ollama_rows = ""
    for m in tags:
        nm = str(m.get("name", ""))
        ollama_rows += (f"<tr><td>{e(nm)}</td><td>{e(fmt_size(int(m.get('size') or 0)))}</td>"
                        f"<td class='mut'>{e(str(m.get('modified_at', ''))[:10])}</td></tr>")
    if not ollama_rows:
        ollama_rows = f"<tr><td colspan='3' class='mut'>{e(tr('models.opt_no_models'))}</td></tr>"

    dest_sel = _dest_options(cur)
    body = f"""{head(e(tr('nav.storage')), e(tr('storage.subtitle')))}{note}
<h2>{e(tr('storage.h2_roots'))}</h2>
<div class='card'><table><tr><th>{e(tr('storage.ph_root_name'))}</th><th>{e(tr('storage.ph_root_path'))}</th>
<th></th><th>{e(tr('ui.actions'))}</th></tr>{root_rows}</table>
<p class='mut' style='font-size:12px'>{e(tr('storage.roots_hint'))}</p>
<form method='post' action='/storage/root-add'>
<input name='path' placeholder='{e(tr('storage.ph_root_path'))}' required style='min-width:280px'>
<input name='name' placeholder='{e(tr('storage.ph_root_name'))}'>
<button>{e(tr('storage.btn_root_add'))}</button>
</form></div>

<h2>{e(tr('storage.h2_search'))}</h2>
<div class='card'>
<form method='get' action='/storage'>
<input type='hidden' name='dir' value='{e(str(cur))}'>
<input name='q' value='{e(q)}' placeholder='{e(tr('storage.ph_search'))}' style='min-width:260px'>
<button>{e(tr('storage.btn_search'))}</button>
</form>
{'<table><tr><th colspan="2">' + e(q) + '</th></tr>' + local_rows + '</table>' if q else ''}
<br><form method='get' action='/storage'>
<input type='hidden' name='dir' value='{e(str(cur))}'>
<input name='hfq' value='{e(hfq)}' placeholder='{e(tr('storage.ph_search_hf'))}' style='min-width:260px'>
<button>{e(tr('storage.btn_search'))}</button>
</form>
{'<table><tr><th>' + e(tr('storage.th_model')) + '</th><th>' + e(tr('storage.th_downloads')) + '</th><th>' + e(tr('storage.th_likes')) + '</th></tr>' + hf_rows + '</table>' if hfq else ''}
</div>
{'<h2>' + e(tr('storage.hf_files')) + ' — ' + e(hf) + '</h2><div class=' + chr(39) + 'card' + chr(39) + '><table>' + hf_file_rows + '</table></div>' if hf else ''}

<h2>{e(tr('storage.h2_files'))} — <span class='mut'>{e(str(cur))}</span></h2>
{up}
<div class='card'><table><tr><th>{e(tr('models.th_file'))}</th><th>{e(tr('models.th_size'))}</th>
<th>{e(tr('storage.th_date'))}</th><th>{e(tr('ui.actions'))}</th></tr>{dir_rows}</table>
<form method='post' action='/storage/newdir' style='margin-top:10px'>
<input type='hidden' name='dir' value='{e(str(cur))}'>
<input name='name' placeholder='{e(tr('storage.ph_dir_name'))}' required>
<button class='gray'>{e(tr('storage.btn_newdir'))}</button>
</form></div>

<h2>{e(tr('storage.h2_download'))}</h2>
<div class='card'><form method='post' action='/storage/download'>
<div class='row'>
<input name='url' placeholder='{e(tr('models.ph_gguf_url'))}' required style='min-width:300px'>
<input name='fname' placeholder='{e(tr('models.ph_gguf_filename'))}'>
</div><br>
{e(tr('storage.dest'))}: <select name='dest'>{dest_sel}</select>
&nbsp;<button>{e(tr('storage.btn_download'))}</button>
</form></div>

<h2>{e(tr('storage.h2_jobs'))}</h2>
<div class='card' id='stjobs' style='display:none'></div>

<h2>{e(tr('storage.h2_ollama'))}</h2>
<div class='card'><table><tr><th>{e(tr('storage.th_model'))}</th><th>{e(tr('models.th_size'))}</th>
<th>{e(tr('storage.th_date'))}</th></tr>{ollama_rows}</table>
<p class='mut' style='font-size:12px'>{e(tr('storage.ollama_hint'))}</p></div>
<script>{POLL_JS}</script>"""
    return page(tr("nav.storage"), body, active="/storage")


@router.get("/storage/jobs")
def storage_jobs(req: Request):
    if not session_ok(req):
        return JSONResponse({"jobs": {}}, status_code=401)
    return JSONResponse({"jobs": {k: {kk: vv for kk, vv in v.items() if kk != "t0"}
                                  for k, v in ST_JOBS.items()}})


# ---------- корені: дії ----------
@router.post("/storage/root-add")
def root_add(req: Request, path: str = Form(""), name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    p = Path((path or "").strip()).expanduser()
    if not str(p):
        return RedirectResponse("/storage?err=path", 303)
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        audit("storage_root_add_fail", str(p)[:160])
        return RedirectResponse("/storage?err=path", 303)
    rp = str(p.resolve())
    roots = _roots_raw()
    if any(str(Path(str(r["path"])).expanduser().resolve()) == p.resolve() or r["path"] == rp
           for r in roots):
        return RedirectResponse("/storage", 303)
    roots.append({"name": (name.strip() or p.name)[:40], "path": rp})
    _save_roots(roots)
    audit("storage_root_add", rp)
    return RedirectResponse("/storage", 303)


@router.post("/storage/root-del")
def root_del(req: Request, path: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    roots = _roots_raw()
    keep = [r for r in roots if r["path"] != (path or "").strip()
            and str(Path(r["path"]).expanduser()) != (path or "").strip()]
    if not keep:
        keep = roots          # останній корінь не видаляємо
    if len(keep) != len(roots):
        _save_roots(keep)
        audit("storage_root_del", (path or "")[:160])
    return RedirectResponse("/storage", 303)


# ---------- файли: дії ----------
def _back(cur: str) -> RedirectResponse:
    return RedirectResponse(f"/storage?dir={quote(cur or '')}", 303)


@router.post("/storage/download")
def storage_download(req: Request, url: str = Form(""), fname: str = Form(""),
                     dest: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        audit("storage_dl_reject", url[:100])
        return RedirectResponse(f"/storage?dir={quote(dest)}&err=url", 303)
    d = Path(dest).expanduser() if dest else GGUF_DIR
    if not d.is_dir():
        return RedirectResponse("/storage?err=roots", 303)
    fn = re.sub(r"[^\w.-]+", "_", fname.strip())[:120]
    if not (fn and fn.endswith(".gguf")):
        guess = re.sub(r"[^\w.-]+", "_", url.split("?", 1)[0].rsplit("/", 1)[-1])[:120]
        fn = guess if guess.endswith(".gguf") else "model.gguf"
    if (d / fn).is_file() or (d / (fn + ".part")).is_file():
        return RedirectResponse(f"/storage?dir={quote(str(d))}&err=exists", 303)
    jid = _new_job(fn)
    threading.Thread(target=_dl_worker, args=(jid, url, d, fn), daemon=True).start()
    audit("storage_dl_start", f"{fn} -> {d} <- {url[:120]}")
    return RedirectResponse(f"/storage?dir={quote(str(d))}", 303)


@router.post("/storage/import")
def storage_import(req: Request, path: str = Form(""), name: str = Form(""),
                   dir: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    fp, _root = _safe_file(path)
    safe_name = re.sub(r"[^\w./:-]+", "_", (name or "").strip())[:60]
    if fp is None or not safe_name or not MODEL_NAME_RE.match(safe_name):
        audit("storage_import_reject", f"{path[:100]} / {name[:40]}")
        return RedirectResponse(f"/storage?dir={quote(dir)}&err=name", 303)
    jid = _new_job(safe_name)
    threading.Thread(target=_import_worker, args=(jid, safe_name, str(fp)), daemon=True).start()
    audit("storage_import_start", f"{safe_name} <- {fp}")
    return _back(dir or str(fp.parent))


@router.post("/storage/rename")
def storage_rename(req: Request, path: str = Form(""), new: str = Form(""),
                   dir: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    fp, _root = _safe_file(path)
    if fp is None:
        return RedirectResponse("/storage?err=roots", 303)
    nn = re.sub(r"[^\w.-]+", "_", (new or "").strip())[:120]
    if not nn.endswith(".gguf"):
        nn += ".gguf"
    target = fp.parent / nn
    if target == fp:
        return _back(dir or str(fp.parent))
    if target.exists():
        return RedirectResponse(f"/storage?dir={quote(str(fp.parent))}&err=exists", 303)
    try:
        fp.rename(target)
    except OSError as ex:
        audit("storage_rename_fail", f"{fp} -> {target}: {ex}")
        return RedirectResponse(f"/storage?dir={quote(str(fp.parent))}&err=name", 303)
    audit("storage_rename", f"{fp.name} -> {target.name}")
    return _back(dir or str(fp.parent))


@router.post("/storage/delete")
def storage_delete(req: Request, path: str = Form(""), dir: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    fp, _root = _safe_file(path)
    if fp is not None:
        try:
            fp.unlink()
            audit("storage_delete", str(fp)[:160])
        except OSError:
            pass
    return _back(dir or (str(fp.parent) if fp else ""))


@router.post("/storage/newdir")
def storage_newdir(req: Request, name: str = Form(""), dir: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    nn = re.sub(r"[^\w.-]+", "_", (name or "").strip()).strip("._-")[:60]
    if not nn:
        return RedirectResponse(f"/storage?dir={quote(dir)}&err=name", 303)
    cur = _resolve_dir(dir)
    try:
        (cur / nn).mkdir(parents=True, exist_ok=True)
    except OSError:
        return RedirectResponse(f"/storage?dir={quote(str(cur))}&err=path", 303)
    audit("storage_newdir", str(cur / nn))
    return RedirectResponse(f"/storage?dir={quote(str(cur / nn))}", 303)
