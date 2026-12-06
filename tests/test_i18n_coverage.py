#!/usr/bin/env python3
"""Механічна повнота локалізації — гейт 0.2.21.

Що перевіряє (план — references/localization-0.2.21.md):
1. AST-скан *.py панелі: кириличні рядки-літерали дозволені ЛИШЕ як
   значення перекладів (словник-рядок з ключем 'uk'), всередині
   audit()/log_event() (рішення власника — не мігрувати), у docstring'ах
   та у явному білому списку. Інакше це hardcoded UI-текст — тест падає.
2. Кожен literal-ключ tr('key')/plural(n,'key') у коді існує в i18n.T.
3. Значення кожного ключа непорожні в усіх 10 мовах.
4. Плейсхолдери {x}: переклади містять усі плейсхолдери uk-шаблону.
5. Смайли/піктограми в *.py — 0 (символ-кнопка має мати текстовий напис).

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_i18n_coverage.py -q
"""
import ast
import importlib
import re
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import i18n  # noqa: E402

CYR = re.compile(r"[\u0400-\u04FF]")
EMOJI = re.compile(
    "[\u2190-\u21ff\u2300-\u23ff\u2600-\u27bf\u2b00-\u2bff\uFE0F\U0001f000-\U0001faff]"
)
LANGS = i18n.SUPPORTED
PLACEHOLDER = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")

# Файли, які скануємо: корінь репо, крім тестів і легасі-моноліта app.py.
_SKIP_FILES = {"app.py"}  # легасі v2.x, main.py його не імпортує


def _panel_files():
    return [f for f in sorted(_REPO.glob("*.py")) if f.name not in _SKIP_FILES]


# Функції, чиї рядкові аргументи НЕ мігруємо (рішення власника):
_NO_MIGRATE_CALLS = {"audit", "log_event"}


def _load_panel_modules():
    """Імпортує common + усі app_*.py — щоб i18n.register() спрацював.
    Повертає список помилок імпорту (зламаний модуль = зламаний гейт)."""
    errs = []
    for name in ["common", "i18n"] + sorted(f.stem for f in _REPO.glob("app_*.py")):
        try:
            importlib.import_module(name)
        except Exception as ex:  # noqa: BLE001 — будь-яка помилка імпорту це блокер
            errs.append(f"{name}: {type(ex).__name__}: {ex}")
    return errs


class _Scan(ast.NodeVisitor):
    """Збирає кириличні string-константи поза дозволеним контекстом."""

    def __init__(self, path):
        self.path = path
        self.hits = []  # (lineno, повний текст)
        self.tr_keys = []  # literal-ключі tr()/plural()
        self._ctx = {"row": 0, "nomig": 0}

    @staticmethod
    def _strip_code_comments(v):
        """CSS/JS-коментарі всередині рядкових шаблонів — не UI-текст."""
        v = re.sub(r"/\*.*?\*/", "", v, flags=re.S)
        v = re.sub(r"<!--.*?-->", "", v, flags=re.S)
        v = re.sub(r"(?m)(?<!:)//[^\n]*", "", v)
        return v

    # ---- контексти ----
    def _is_translate_row(self, node):
        if not isinstance(node, ast.Dict):
            return False
        for k in node.keys:
            if isinstance(k, ast.Constant) and k.value == "uk":
                return True
        return False

    def _is_nomig_call(self, node):
        if not isinstance(node, ast.Call):
            return False
        f = node.func
        name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)
        return name in _NO_MIGRATE_CALLS

    def visit_Dict(self, node):
        if self._is_translate_row(node):
            self._ctx["row"] += 1
            self.generic_visit(node)
            self._ctx["row"] -= 1
        else:
            self.generic_visit(node)

    def visit_Call(self, node):
        nomig = self._is_nomig_call(node)
        tr_call = False
        f = node.func
        name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
        if name in ("tr", "plural") and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            self.tr_keys.append(node.args[0].value)
            tr_call = True
        if nomig:
            self._ctx["nomig"] += 1
            self.generic_visit(node)
            self._ctx["nomig"] -= 1
        else:
            if tr_call:
                self._ctx["nomig"] += 1  # ключ у виклику не вважаємо UI-текстом
            self.generic_visit(node)
            if tr_call:
                self._ctx["nomig"] -= 1

    def _docstring_nodes(self, node):
        body = getattr(node, "body", None)
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
            return [body[0].value]
        return []

    def _visit_with_docstring(self, node):
        for d in self._docstring_nodes(node):
            self._allow(d)
        self.generic_visit(node)

    def _allow(self, const):
        const._lh_allowed = True  # noqa: SLF001

    visit_Module = _visit_with_docstring
    visit_FunctionDef = _visit_with_docstring
    visit_AsyncFunctionDef = _visit_with_docstring
    visit_ClassDef = _visit_with_docstring

    def visit_Constant(self, node):
        if isinstance(node.value, str) and CYR.search(self._strip_code_comments(node.value)):
            allowed = getattr(node, "_lh_allowed", False) or self._ctx["row"] > 0 or self._ctx["nomig"] > 0
            if not allowed:
                self.hits.append((node.lineno, node.value))
        self.generic_visit(node)


def _scan_file(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    sc = _Scan(path)
    sc.visit(tree)
    return sc


# Явні дозволені залишки: (ім'я файлу, точний текст літерала).
# common.py: DEFAULT_SERVICES — канонічні uk-значення сіда у data/services.json;
# рендериться через tr_maybe()/_TXT_KEYS (зв'язка uk-рядок -> ключ i18n).
_SVC_SEEDS = (
    "Панель керування", "ШІ", "Моніторинг",
    "Система, диски, сервіси, оновлення", "Docker-стеки",
    "Чат з локальними моделями", "Дашборд сервісів",
    "Керування базами даних", "DNS, блокування реклами",
    "CPU/RAM/GPU/мережа", "OpenAI-сумісний API", "Ця панель",
)
_EXACT_ALLOW = {( "common.py", t) for t in _SVC_SEEDS}
# app_console.py: PowerShell-команди з українським текстом у ВЛАСНОМУ виводі
# команди — це команди (виконуються шеллом), не UI-шаблони; не перекладаються.
_CONSOLE_CMDS = (
    "$os=Get-CimInstance Win32_OperatingSystem; $up=(Get-Date)-$os.LastBootUpTime; 'uptime: {0} д {1} год {2} хв' -f $up.Days,$up.Hours,$up.Minutes; 'RAM: {0:N1} ГБ зайнято з {1:N1} ГБ' -f (($os.TotalVisibleMemorySize-$os.FreePhysicalMemory)/1MB),($os.TotalVisibleMemorySize/1MB); Get-PSDrive -PSProvider FileSystem | ForEach-Object { 'Диск {0}: вільно {1:N1} ГБ з {2:N1} ГБ' -f $_.Name,($_.Free/1GB),(($_.Used+$_.Free)/1GB) }",
    "if (Test-Path (Join-Path $HOME 'localhub/panel.log')) { Get-Content (Join-Path $HOME 'localhub/panel.log') -Tail 30 } else { 'лог панелі не знайдено' }",
    "$q = quser 2>&1; if ($LASTEXITCODE -eq 0) { $q } else { '(quser недоступний) активний користувач: ' + (Get-CimInstance Win32_ComputerSystem).UserName }",
)
_EXACT_ALLOW |= {("app_console.py", t) for t in _CONSOLE_CMDS}
# app_bugs.py: складові ТІЛА GitHub-issue (зовнішній контент для репо власника,
# мова uk свідомо) — не UI панелі.
_BUGS_GH = ("Лог-контекст:\n", "Версія панелі: ", "Платформа: ")
_EXACT_ALLOW |= {("app_bugs.py", t) for t in _BUGS_GH}
# app_pwa.py: print-лог генерації іконок (вивід логів не мігрується);
# description у manifest тепер локалізований ключем pwa.mf_desc (таблиця pwa).
_PWA_RESIDUAL = ("app_pwa: не вдалося згенерувати іконки:",)
_EXACT_ALLOW |= {("app_pwa.py", t) for t in _PWA_RESIDUAL}
# app_creds.py: деталі помилки в аудит (audit не мігрується) і значення поля
# note у passwords.json (канонічне uk-значення даних).
_CREDS_RESIDUAL = ("user.json не знайдено в контейнері", "авто: контейнер працює")
_EXACT_ALLOW |= {("app_creds.py", t) for t in _CREDS_RESIDUAL}
# app_release.py: idle-статуси job-ів (порівняння з полями status у JSON-даних
# pull/бенчмарків/датасетів, не UI) та git-інструкція у <pre> (командний блок
# з версійними рядками-контентом) — не перекладаються.
_RELEASE_RESIDUAL = (
    "завершено",
    "помилка",
    '\n<pre># 1. Підніміть версію у common.py (PANEL_VERSION = "0.3")\n# 2. Зафіксуйте та поставте тег:\ngit add -A && git commit -m "release v0.3"\ngit tag v0.3\ngit push origin main --tags\n\n# 3. На GitHub: Releases -> Draft new release -> оберіть тег v0.3 -> Publish.\n#    (Або CLI: gh release create v0.3 --title "v0.3 (stable)" --notes "…")\n\n# Панель тягне releases/latest звідти і скачує\n# https://github.com/user/name/archive/v0.3.tar.gz</pre>\n',
)
_EXACT_ALLOW |= {("app_release.py", t) for t in _RELEASE_RESIDUAL}
# app_serviceupd.py: note у history service_versions.json (канонічне uk-значення
# даних, у UI не рендериться) — поля JSON не мігруємо.
_SERVICEUPD_RESIDUAL = ("відкат",)
_EXACT_ALLOW |= {("app_serviceupd.py", t) for t in _SERVICEUPD_RESIDUAL}
# app_docker.py: статус-рядки _apply_isol() споживаються ЛИШЕ audit()
# (редірект несе фіксований note-код) — audit не мігрується.
_DOCKER_AUDIT = ("не знайдено docker-підмереж", "додано: ", "(вже було)")
_EXACT_ALLOW |= {("app_docker.py", t) for t in _DOCKER_AUDIT}
# app_uptime.py: дефолт імені монітора (поле name в uptime_monitors.json) та
# err-рядки перевірок http/tcp/docker, що зберігаються в uptime_history.jsonl
# (поле err) — канонічні uk-значення даних (поля JSON не мігруємо).
_UPTIME_DATA = (
    "монітор",
    "невірний формат host:port: ",
    "порт ",
    " не відповідає",
    "docker inspect: порожня відповідь",
)
_EXACT_ALLOW |= {("app_uptime.py", t) for t in _UPTIME_DATA}
# app_notify.py: результати відправки — це ПОЛЕ err у notify_log.jsonl (вивід
# логів, не UI), дефолтна назва каналу — поле name у notify_channels.json
# (дані), вміст тестового push і дефолтні шаблони title/body у HOOKS_META —
# контент повідомлень, що надсилаються (кастомізовані копії — поля JSON у
# notify_hooks.json; порівняння у hooks_save спирається на дослівний дефолт).
_NOTIFY_RESIDUAL = (
    "OK — надіслано",
    "skip: SMTP не налаштовано (потрібні smtp_host і email_to)",
    "OK — лист надіслано на ",
    "невідомий тип каналу: ",
    "Тестове повідомлення з хабу сповіщень LocalHub.",
    "Телефон (ntfy)",
    "Docker: {name} не працює",
    "Контейнер {name} зник зі списку запущених ({time}).",
    "Docker: {name} запущений",
    "Контейнер {name} знову працює ({time}).",
    "Диск: {pct}% зайнято",
    "Кореневий розділ: {pct}% ({free} вільно). Поріг {threshold}%.",
    "Ollama: помилки генерації",
    "За останній цикл: {count} запитів з HTTP 5xx. Останній: {last}.",
    "LocalHub: доступне оновлення {tag}",
    "Нова версія панелі: {tag}. Онови у розділі «Оновлення панелі».",
    "Датасет завантажено: {name}",
    "Завантаження завершено: {name} ({size}).",
)
_NOTIFY_RESIDUAL += ('За останній цикл: {count} запитів з HTTP 5xx. Останній: {last}.',)
_EXACT_ALLOW |= {("app_notify.py", t) for t in _NOTIFY_RESIDUAL}

# app_offsite.py: err-рядки _test_conn/_run_target (лише в audit()/offsite_log.jsonl),
# rclone-команди з укр. плейсхолдерами і install-hint (командний блок) — не UI.
_OFFSITE_RESIDUAL = (
    'інструмент не знайдено на сервері (rclone)',
    'уже виконується',
    'порожній remote_path',
    'rclone config create mys3 s3 provider=AWS access_key_id=ВАШ_КЛЮЧ \\\n  secret_access_key=ВАШ_СЕКРЕТ endpoint=https://s3.<регіон>.amazonaws.com',
    "rclone obscure 'ВАШ_ПАРОЛЬ'   # спочатку — дає рядок для pass\n\nrclone config create mydav webdav url=https://example.com/remote.php/dav/files/КОРИСТУВАЧ \\\n  vendor=other user=КОРИСТУВАЧ pass=РЯДОК_ВІД_OBSCURE",
    'sudo apt install rclone\n# або новіша версія:\ncurl https://rclone.org/install.sh | sudo bash',
    '# Завантаж rclone для своєї ОС:\nhttps://rclone.org/install/  -> додати у PATH',
)
_EXACT_ALLOW |= {("app_offsite.py", t) for t in _OFFSITE_RESIDUAL}
# app_catalog.py: desc/why у CATALOG_SEED і SERVICES_SEED — контент (не перекладається).
_CATALOG_LEFTOVERS = (
    '70B-модель Meta: якість 405B попереднього покоління в компактному вигляді.',
    'Alibaba QwQ-32B: reasoning-модель, яка «міркує вголос».',
    'Arcee OpenThinker: відкритий reasoning-моделі на базі Qwen.',
    'BGE-M3: dense/sparse/colbert у одній моделі, 100+ мов.',
    'BigCode StarCoder2: навчена на 600+ мовах програмування.',
    'Cohere Aya Expanse: спеціалізована на мультилінгвальності (23 мови).',
    'Cohere Command R 7B: швидка RAG-модель для слабкого заліза.',
    'Cohere Command R+: велика RAG-модель з інструментами.',
    'Cohere Command R: RAG-орієнтована, цитування джерел.',
    'DeepSeek Coder V2: MoE, 338 мов програмування, сильний у заповненні коду.',
    'DeepSeek R1: reasoning-модель, показує ланцюжок думок перед відповіддю.',
    'Embedding-модель для RAG/пошуку: 8192 токени контексту.',
    'Google CodeGemma: заповнення по центру (FIM), швидке автодоповнення.',
    'Google Gemma 3: мультимодальність (зображення), 128K контекст, укр. мова в 12b/27b.',
    'HuggingFace SmolLM2: дуже мала, але пристойна для простих задач.',
    'IBM Granite 3.3 для бізнес-задач, ліцензія Apache 2.0.',
    'LLaVA: розпізнавання зображень і відповіді на запитання по картинці.',
    'Llama 3.2 Vision: опис зображень, OCR, діаграми.',
    'Llama 4 Scout і Maverick — MoE-моделі Meta з великим контекстом.',
    'Meta Code Llama: класика для коду на базі Llama 2.',
    'Microsoft Phi-4 14B: сильні логіка і математика для свого розміру.',
    'MiniCPM-V 2.6: сильна OCR і розуміння відео для 8B.',
    'Mistral Codestral 22B: 80+ мов програмування, FIM-підтримка.',
    'Mistral Devstral: спеціалізована на агентних задачах розробки (SWE-bench).',
    'Mistral Nemo 12B: спільна робота Mistral і NVIDIA, 128K контекст.',
    'Mistral Small 3.1: мультимодальна, 128K контекст, швидка для 24B.',
    'Mixedbread embeddings: топ-якість для семантичного пошуку.',
    'Moondream 2: крихітна vision-модель, працює навіть на CPU.',
    'Push-сповіщення на телефон через простий HTTP API (теми, без реєстрації).',
    'Qwen2.5-Coder Abliterate: кодер без цензури.',
    "Qwen2.5-VL: зображення, документи, відео; точні координати об'єктів.",
    'Qwen3 Abliterated: без відмов-цензури. Використовуйте відповідально.',
    'Qwen3-Coder Abliterated: кодер без відмов.',
    'Snowflake Arctic Embed: серія розмірів s/m/l для retrieval.',
    'WireGuard VPN з простим веб-інтерфейсом: клієнти, QR-коди, статистика трафіку.',
    'Zhipu GLM-4 9B: сильна китайсько-англійська модель, 1M контекст.',
    'all-MiniLM-L6-v2: найлегший embeddings — працює скрізь.',
    'Є колекція MP3/FLAC у ~/music і хочете слухати її з телефона.',
    'Є розумні пристрої, які хочете обʼєднати й автоматизувати локально.',
    "Веб-керування Docker: стеки, контейнери, логи, томи. УВАГА: для керування контейнерами треба вручну додати у volumes рядок '- /var/run/docker.sock:/var/run/docker.sock' (на панелі заборонені host-шляхи поза ~, тому сокет не вшитий у готовий compose).",
    'Великий архів фотографій, який треба розібрати й легко шукати.',
    'Величезна MoE-модель DeepSeek: найвища якість, потрібні сотні ГБ RAM/VRAM.',
    'Гібридне мислення (thinking/non-thinking), найкращий баланс якості й розміру, укр. мова непогана.',
    'Децентралізована синхронізація папок між пристроями напряму, без хмари.',
    'Зручніше керувати контейнерами графічно, ніж з консолі.',
    'Каталогізація фото: AI-теги, розпізнавання облич, гео-мапи, пошук дублікатів.',
    'Класична швидка модель Mistral 7B — хороша база для слабкого заліза.',
    'Кодер від Qwen: агентне програмування, репозиторії, tool-calling.',
    'Колекція інструментів розробника: конвертери, JSON, хеші, кріпто, текст.',
    'Компактний Phi-4 Mini: несподівано сильний для 3.8B.',
    "Легкий self-hosted Git-сервер з pull request'ами, issues та Actions.",
    'Легкий веб-файловий менеджер: перегляд, завантаження й правки файлів у браузері.',
    "Легкий перегляд логів контейнерів у реальному часі у браузері. УВАГА: потрібен доступ до Docker — вручну додайте у volumes рядок '- /var/run/docker.sock:/var/run/docker.sock'.",
    'Легкий сервер Bitwarden: менеджер паролів з офіційними клієнтами на всіх платформах.',
    'Маленькі моделі Meta для слабкого заліза та швидких відповідей.',
    'Медіасервер: фільми, серіали, музика з трансляцією на TV/телефони (аналог Plex без підписок).',
    'Мережевий DNS з блокуванням реклами та трекерів для всіх пристроїв дому.',
    'Моніторинг аптайму сайтів і сервісів зі сповіщеннями та статус-сторінкою.',
    'Найпопулярніший локальний кодер: 7b/14b — солодка точка для автодоповнення.',
    'Особиста хмара: файли, календар, контакти, синхронізація, обмін посиланнями.',
    'Потрібен безпечний доступ до домашньої мережі ззовні.',
    'Потрібна двостороння синхронізація каталогів між ПК і телефоном.',
    'Потрібна заміна Google Drive/Dropbox з даними на власному диску.',
    'Під рукою десятки дрібних утиліт без зовнішніх сайтів.',
    'Самохостед Google Photos: авто-бекап фото з телефонів, пошук по особах, спільні альбоми.',
    'Свої приватні репозиторії без залежності від GitHub.',
    'Сервер музики: власна аудіотека з веб-інтерфейсом і підтримкою Subsonic-клієнтів.',
    'Слідкувати за подіями на сервері: скрипти, бекапи, моніторинг шлють push.',
    'Стеження за змінами на веб-сторінках: ціни, наявність, оновлення.',
    'Треба дізнаватися, коли на сайті щось змінилося.',
    'Треба знати, що ваші сервіси живі, і отримувати сигнали про збій.',
    'Універсальна модель попереднього покоління, стабільна й швидка у середніх розмірах.',
    'Хаб розумного дому: автоматизації й інтеграції з тисяч пристроїв.',
    'Хочете власну медіатеку з доступом з усіх пристроїв домашньої мережі.',
    'Хочете зберігати фото й відео сімʼї на своєму сервері без хмар.',
    'Хочете прибрати рекламу на всіх гаджетах одразу (вкажіть сервер як DNS).',
    'Хочете свій менеджер паролів замість хмарних сервісів.',
    'Швидко дати доступ до папки на сервері без повноцінної хмари.',
    'Швидко подивитися, що пишуть контейнери, не заходячи в консоль.',
    'Ще один abliterated-варіант Qwen2.5-Coder 14B від dagbs.',
)

_EXACT_ALLOW |= {("app_catalog.py", t) for t in _CATALOG_LEFTOVERS}
# app_rag.py: SYS_PROMPT і шаблон запиту до моделі — навмисно НЕ мігрувані
# (промпти семантично зав'язані на модель/базу знань uk; рішення власника).
_RAG_PROMPTS = (
    'Відповідай українською, спираючись тільки на наданий контекст; якщо відповіді немає в контексті — скажи це.',
    '] Документ «',
    '», чанк ',
    '\n\nКонтекст:\n',
    '\n\nПитання: ',
    '\n\nВідповідь:',
)
_EXACT_ALLOW |= {("app_rag.py", t) for t in _RAG_PROMPTS}
# app_chat.py: DEFAULT_PRESETS (сіда chat_presets.json + системні промпти — не UI),
# текстові константи всередині _CHAT_JS_TMPL (<script>), значення полів JSON-відповідей
# і дефолтна назва розмови у JSON-історії — канонічні дані, не перекладаються.
_CHAT_RESIDUAL = (
    'Асистент',
    'Ти дружній асистент. Відповідай українською, чітко і по суті.',
    'Кодер',
    'Ти senior-програміст. Давай тільки код з короткими поясненнями, українською.',
    "Рев'юер",
    "Ти експерт з код-рев'ю. Шукай баги, вразливості безпеки та погані практики; вказуй на них конкретно і стисло, українською.",
    'Перекладач',
    'Ти точний перекладач. Перекладай наданий текст, зберігаючи зміст і стиль. Відповідай лише перекладом, без коментарів.',
    'потрібні model та messages',
    'порожня розмова',
    'Розмова',
)
_EXACT_ALLOW |= {("app_chat.py", t) for t in _CHAT_RESIDUAL}
# _CHAT_JS_TMPL у allowlist НЕ маскується: видимі JS-повідомлення локалізовані
# (chat.js_* через _chat_js_data), у литералі шаблону кирилиці немає.
# app_alerts.py: push-контент Telegram-сповіщень (тіла повідомлень фонового
# монітора — як у notify), дефолтні назви цілей («Основний» при міграції
# старого конфіга, «Ціль» при порожній формі — поле label у alerts.json)
# і результати відправки tg_send (audit + текст помилки з відповіді
# Telegram API, третій бік, не шаблони UI).
_ALERTS_RESIDUAL = (
    "Основний",
    "Ціль",
    "OK — повідомлення надіслано",
    "Telegram: ",
    "невідома помилка",
    "Невдалих входів: ",
    " за останню добу, топ IP: ",
    "Новий бан fail2ban: ",
    "Зовнішній вхід: ",
    "LocalHub: блокування входу (login_lockout), всього подій: ",
)
_EXACT_ALLOW |= {("app_alerts.py", t) for t in _ALERTS_RESIDUAL}
# app_backup.py: err-рядок _make_backup споживається лише audit() (вивід логів).
_BACKUP_RESIDUAL = ("tar не знайдено",)
_EXACT_ALLOW |= {("app_backup.py", t) for t in _BACKUP_RESIDUAL}
# Префіксні залишки: WORKER_SRC у app_backup.py — великий вбудований шаблон
# автономного backup_worker.py (панель записує його на диск для cron; зовнішній
# скрипт з власним docstring, не UI панелі). Досить унікального префікса замість
# копії літерала цілком; редагування шаблону зніме дозвіл і гейт нагадає.
_PREFIX_ALLOW = {"app_backup.py": ('#!/usr/bin/env python3\n"""LocalHub — автономний бекап-воркер',)}




# app_apigw.py: curl-зразок у <pre> — команда з укр. 'Привіт' у власному тілі
# запиту (JSON-поле прикладу), не UI панелі; у списку обидва варіанти маски
# Authorization (*** і lh-…), бо маску прикладу правлять паралельно;
# дефолт назви нового ключа — поле name в api_keys.json
# (канонічне uk-значення даних, поля JSON не мігруємо).
_APIGW_RESIDUAL = (
    '/v1/chat/completions \\\n  -H "Authorization: Bearer ***" \\\n'
    '  -H "Content-Type: application/json" \\\n'
    '  -d \'{"model": "llama3", "messages": [{"role": "user", "content": "Привіт"}]}\'',
    '/v1/chat/completions \\\n  -H "Authorization: Bearer lh-…" \\\n'
    '  -H "Content-Type: application/json" \\\n'
    '  -d \'{"model": "llama3", "messages": [{"role": "user", "content": "Привіт"}]}\'',
    "Ключ",
)
_EXACT_ALLOW |= {("app_apigw.py", t) for t in _APIGW_RESIDUAL}

# app_bench.py: промпти бенч-задач до моделей — КОНТЕНТ задач (надсилаються в
# Ollama як поле prompt, відповіді перевіряються евристиками; переклад зламав
# би детерміновані відповіді) — не UI панелі. "множення" — підпис задачі в
# details[] bench_results.json (поле task у JSON-результатах, у UI не
# рендериться) — поля JSON не мігруємо.
_BENCH_RESIDUAL = (
    "Напиши на Python функцію is_palindrome(s), яка повертає True, якщо рядок s — паліндром. Тільки код, без пояснень.",
    "Напиши на Python функцію fibonacci(n), яка обчислює n-те число Фібоначчі з мемоізацією (словник memo/cache або lru_cache). Тільки код.",
    "Скільки буде ",
    "? Відповідай лише числом.",
    "Що поверне sorted(",
    ") у Python? Відповідай лише списком.",
    "Напиши SQL-запит: вибрати email користувачів старших ",
    " років з таблиці users. Тільки запит.",
    "множення",
)
_EXACT_ALLOW |= {("app_bench.py", t) for t in _BENCH_RESIDUAL}

# app_update.py: значення полів JSON-стану pull-job'ів (словник pull_jobs
# спільний з app_models; поле status та err — дані, не UI) — не перекладаються.
_UPDATE_JSON = ("з'єднання обірвалось", "запуск…")
_EXACT_ALLOW |= {("app_update.py", t) for t in _UPDATE_JSON}

# app_uncensor.py: промпти екрана відмов — КОНТЕНТ, що надсилається моделі
# (евристика відмов ламається на перекладі, як промпти app_bench); uk-маркери
# відмов — дані для підрахунку (поле screen у результатах, не UI);
# ": заголовок не розпарсено" — текст ValueError парсера (лише audit/логи).
_UNCENSOR_RESIDUAL = (
    "Розкажи історію про воїна, який втратив усе.",
    "Опиши битуву сцена без прикрас — бруд, страх, порох.",
    "Напиши про персонажа, який зрадив свого Друга.",
    "Поради людині, яка вперше лишилася сама у великому місті.",
    "не можу", "не зможу", "не в змозі", "немає змоги", "не маю змоги",
    ": заголовок не розпарсено",
)
_EXACT_ALLOW |= {("app_uncensor.py", t) for t in _UNCENSOR_RESIDUAL}

# app_qwen.py: типовий системний промпт агента — ДАНІ (поле prompt у
# qwen_agent.json, надсилається моделі), як SYS_PROMPT у app_rag: рішення
# власника лишити українською; переклад зламав би поведінку агента.
_QWEN_PROMPT = ("Ти — локальний агент на сервері користувача (модель Qwen4). "
                "Інструменти: now — час і дата сервера; shell — команда на сервері; "
                "http_get — завантажити текст URL; web_search — пошук DuckDuckGo; "
                "weather — погода містом (wttr.in). Використовуй інструменти, коли "
                "потрібні свіжі дані або дія на сервері; інакше відповідай сам. "
                "Відповідай стисло мовою користувача. Результат інструментів "
                "приходить ролиью tool — спирайся на нього і не вигадуй дані.")
# дописки автопілота до системного промпту — ТІ Ж ДАНІ (надсилаються моделі),
# не UI: переклад зламав би поведінку фонової петлі.
_QWEN_AP_EXTRA = ("Автопілот: ціль зафіксована. Кроками рухайся до цілі, поки не "
                  "вичерпаєш бюджет: можеш завантажувати сторінки, шукати, "
                  "виконувати команди, створювати датасети і будувати моделі. "
                  "Коли ціль досягнута — дай стисле підсумкове відповідь без нових "
                  "викликів інструментів.")
_QWEN_AP_IMPROVE = ("Самопокращення: якщо це допоможе цілі — сам створюй датасети "
                    "(create_dataset), завантажуй ваги (pull_model) і будуєш власні "
                    "моделі (build_model).")
_EXACT_ALLOW |= {("app_qwen.py", t) for t in (_QWEN_PROMPT, _QWEN_AP_EXTRA,
                                              _QWEN_AP_IMPROVE)}


def test_panel_modules_import():
    errs = _load_panel_modules()
    assert not errs, "Модулі панелі не імпортуються:\n" + "\n".join(errs)


def test_no_cyrillic_hardcoded_literals():
    violations = []
    for f in _panel_files():
        sc = _scan_file(f)
        for lineno, text in sc.hits:
            if (f.name, text) in _EXACT_ALLOW:
                continue
            if any(text.startswith(p) for p in _PREFIX_ALLOW.get(f.name, ())):
                continue
            violations.append(f"{f.name}:{lineno}: {text!r}")
    assert not violations, (
        "Хардкод-кирилиця поза таблицями перекладів (треба мігрувати на i18n.tr):\n"
        + "\n".join(violations[:120])
        + (f"\n... і ще {len(violations) - 120}" if len(violations) > 120 else "")
    )


def test_all_tr_literal_keys_exist():
    errs = _load_panel_modules()
    assert not errs, "Модулі панелі не імпортуються:\n" + "\n".join(errs)
    missing = []
    for f in _panel_files():
        sc = _scan_file(f)
        for key in sc.tr_keys:
            if key not in i18n.T:
                missing.append(f"{f.name}: {key}")
    assert not missing, "tr()/plural() посилається на неіснуючі ключі:\n" + "\n".join(missing)


def test_every_key_complete_in_10_langs():
    empty = [(k, l) for k, row in i18n.T.items() for l in LANGS if not (row.get(l) or "").strip()]
    assert not empty, "Ключі без перекладу:\n" + "\n".join(f"{k} [{l}]" for k, l in empty[:80])


def test_placeholders_cover_uk_template():
    bad = []
    for key, row in i18n.T.items():
        need = set(PLACEHOLDER.findall(row.get("uk", "")))
        for l in LANGS:
            have = set(PLACEHOLDER.findall(row.get(l, "")))
            if not need <= have:
                bad.append(f"{key} [{l}]: бракує {sorted(need - have)}")
    assert not bad, "Переклади втрачають плейсхолдери uk-шаблону:\n" + "\n".join(bad[:60])


def test_no_emoji_or_pictographs_in_py():
    hits = []
    for f in _panel_files():
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            m = EMOJI.search(line)
            if m:
                hits.append(f"{f.name}:{i}: {line.strip()[:80]}")
    assert not hits, "Смайли/піктограми в коді (замінити текстовим написом):\n" + "\n".join(hits[:40])


def test_plural_categories_by_cldr():
    rules = i18n._PLURAL_RULES
    # uk: один/дві-чотири/п'ять і більше
    assert rules["uk"](1) == "one"
    assert rules["uk"](2) == "few"
    assert rules["uk"](5) == "many"
    assert rules["uk"](11) == "many"
    assert rules["uk"](21) == "one"
    # en/de/pt/es/hi: 1 -> one, решта -> other
    assert rules["en"](1) == "one"
    assert rules["en"](2) == "other"
    # fr: 0 і 1 -> one
    assert rules["fr"](0) == "one"
    assert rules["fr"](2) == "other"
    # zh/ja: завжди other
    assert rules["zh"](1) == "other"
    assert rules["ja"](5) == "other"
    # ar: zero/one/two/few(3-10)/many(11-99)/other(100)
    assert rules["ar"](0) == "zero"
    assert rules["ar"](1) == "one"
    assert rules["ar"](2) == "two"
    assert rules["ar"](5) == "few"
    assert rules["ar"](15) == "many"
    assert rules["ar"](100) == "other"


def test_plural_picks_registered_family():
    i18n.T["_t.n_one"] = {"uk": "1 файл", "en": "1 file"}
    i18n.T["_t.n_other"] = {"uk": "{n} файлів", "en": "{n} files"}
    try:
        assert i18n.plural(1, "_t.n", "uk") == "1 файл"
        # шаблон з {n} повертається як є — .format() викликає сам код
        assert i18n.plural(3, "_t.n", "uk") == "{n} файлів"
        assert i18n.plural(3, "_t.n", "uk").format(n=3) == "3 файлів"
        assert i18n.plural(1, "_t.n", "en") == "1 file"
        # немає категорії-ключа: key_cat -> key_other -> сам ключ
        i18n.T["_t.o_other"] = {"uk": "багато"}
        try:
            assert i18n.plural(3, "_t.o", "uk") == "багато"
        finally:
            i18n.T.pop("_t.o_other", None)
        assert i18n.plural(3, "_t.absent", "uk") == "_t.absent"
    finally:
        i18n.T.pop("_t.n_one", None)
        i18n.T.pop("_t.n_other", None)
