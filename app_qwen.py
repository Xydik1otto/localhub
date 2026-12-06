#!/usr/bin/env python3
"""LocalHub v2 — панель «Qwen-агент»: локальна модель як повноцінний агент.

Блоки: (1) стан стеку (Ollama, моделі, API-шлюз); (2) модель агента та
каталог інструментів з детекцією доступності і запуском (ReAct-петля через
Ollama /api/chat із tools); (3) ключі для інтернету і системний промпт;
(4) майстер підключення зовнішніх агентів (Codex CLI, Claude Code,
OpenAI-клієнти) до проксі-шлюзу /v1. Стан: DATA/qwen_agent.json; історія
запусків: DATA/qwen_runs.jsonl. Залежності: лише stdlib + fastapi.
"""
import json
import re
import subprocess
import threading
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import i18n as _i18n
from common import (DATA, DATASETS_DIR, HOST_IP, audit, e, ollama_api,
                    ollama_models_cached, page, session_ok, set_ip,
                    tcp_up_cached)
from json_store import write_json

from app_apigw import GW_PORT, gw_running, load_keys
from app_models import dataset_examples

router = APIRouter()

STATE_FILE = DATA / "qwen_agent.json"
RUNS_FILE = DATA / "qwen_runs.jsonl"
MAX_STEPS = 4                 # максимум кроків інструментів на один запуск
AUTOPILOT_MAX_STEPS = 12      # бюджет кроків фонової автопілот-петлі
RUNS_KEEP = 200               # скільки записів історії тримати
JOBS_KEEP = 20                # скільки завершених автопілот-джобів тримати
TOOL_TIMEOUT = 240            # timeout одного виклику /api/chat, с

# Типовий системний промпт агента — дані (не UI), як SYS_PROMPT у app_rag:
# рішення власника лишити українською, міграції на i18n не підлягає.
AGENT_PROMPT_DEFAULT = "Ти — локальний агент на сервері користувача (модель Qwen4). Інструменти: now — час і дата сервера; shell — команда на сервері; http_get — завантажити текст URL; web_search — пошук DuckDuckGo; weather — погода містом (wttr.in). Використовуй інструменти, коли потрібні свіжі дані або дія на сервері; інакше відповідай сам. Відповідай стисло мовою користувача. Результат інструментів приходить ролиью tool — спирайся на нього і не вигадуй дані."

_i18n.register("qwen", {
    "sub": {"uk": "Локальна модель як агент: інструменти на сервері, запуск через Ollama /api/chat, підключення зовнішніх агентів через API-шлюз",
            "en": "Local model as an agent: server tools, runs via Ollama /api/chat, external agents connect through the API gateway",
            "zh": "本地模型即智能体：服务器工具、经 Ollama /api/chat 运行、外部智能体通过 API 网关连接",
            "hi": "लोकल मॉडल एजेंट के रूप में: सर्वर टूल्स, Ollama /api/chat से रन, बाहरी एजेंट API गेटवे से जुड़ते हैं",
            "es": "Modelo local como agente: herramientas en el servidor, ejecución vía Ollama /api/chat, agentes externos mediante el gateway API",
            "fr": "Modèle local en tant qu'agent : outils serveur, exécution via Ollama /api/chat, agents externes via la passerelle API",
            "ar": "النموذج المحلي كوكيل: أدوات على الخادم، تشغيل عبر Ollama /api/chat، والوكلاء الخارجيون عبر بوابة API",
            "pt": "Modelo local como agente: ferramentas no servidor, execução via Ollama /api/chat, agentes externos pelo gateway API",
            "de": "Lokales Modell als Agent: Server-Tools, Ausführung über Ollama /api/chat, externe Agenten über das API-Gateway",
            "ja": "ローカルモデルをエージェントとして：サーバーツール、Ollama /api/chat での実行、外部エージェントは API ゲートウェイ経由で接続"},
    "h2_stack": {"uk": "Стан стеку", "en": "Stack status", "zh": "栈状态", "hi": "स्टैक स्थिति",
                 "es": "Estado del stack", "fr": "État de la stack", "ar": "حالة الحزمة",
                 "pt": "Estado da stack", "de": "Stack-Status", "ja": "スタック状態"},
    "kv_ollama": {"uk": "Ollama", "en": "Ollama", "zh": "Ollama", "hi": "Ollama",
                  "es": "Ollama", "fr": "Ollama", "ar": "Ollama", "pt": "Ollama",
                  "de": "Ollama", "ja": "Ollama"},
    "kv_models": {"uk": "Моделі Qwen", "en": "Qwen models", "zh": "Qwen 模型", "hi": "Qwen मॉडल",
                  "es": "Modelos Qwen", "fr": "Modèles Qwen", "ar": "نماذج Qwen",
                  "pt": "Modelos Qwen", "de": "Qwen-Modelle", "ja": "Qwen モデル"},
    "kv_gateway": {"uk": "API-шлюз", "en": "API gateway", "zh": "API网关", "hi": "API गेटवे",
                   "es": "Gateway API", "fr": "Passerelle API", "ar": "بوابة API",
                   "pt": "Gateway de API", "de": "API-Gateway", "ja": "APIゲートウェイ"},
    "kv_keys": {"uk": "Ключі шлюзу", "en": "Gateway keys", "zh": "网关密钥", "hi": "गेटवे कुंजियाँ",
                "es": "Claves del gateway", "fr": "Clés de la passerelle", "ar": "مفاتيح البوابة",
                "pt": "Chaves do gateway", "de": "Gateway-Schlüssel", "ja": "ゲートウェイキー"},
    "st_up": {"uk": "працює", "en": "running", "zh": "运行中", "hi": "चालू", "es": "activo",
              "fr": "actif", "ar": "يعمل", "pt": "ativo", "de": "läuft", "ja": "稼働中"},
    "st_down": {"uk": "не працює", "en": "down", "zh": "停止", "hi": "बंद", "es": "caído",
                "fr": "hors service", "ar": "متوقف", "pt": "parado", "de": "aus", "ja": "停止"},
    "st_ready": {"uk": "готовий", "en": "ready", "zh": "可用", "hi": "तैयार", "es": "listo",
                 "fr": "prêt", "ar": "جاهز", "pt": "pronto", "de": "bereit", "ja": "利用可"},
    "st_need_net": {"uk": "потрібна мережа", "en": "needs network", "zh": "需要网络",
                    "hi": "नेटवर्क चाहिए", "es": "necesita red", "fr": "réseau requis",
                    "ar": "يحتاج شبكة", "pt": "precisa de rede", "de": "Netzwerk nötig",
                    "ja": "ネットワークが必要"},
    "req_server": {"uk": "сервер", "en": "server", "zh": "服务器", "hi": "सर्वर",
                   "es": "servidor", "fr": "serveur", "ar": "خادم", "pt": "servidor",
                   "de": "Server", "ja": "サーバー"},
    "req_net": {"uk": "мережа", "en": "network", "zh": "网络", "hi": "नेटवर्क", "es": "red",
                "fr": "réseau", "ar": "شبكة", "pt": "rede", "de": "Netz", "ja": "ネットワーク"},
    "note_ollama_old": {"uk": "Модель Qwen4 знайдено, але для неї потрібна Ollama не нижче 0.40.21 — оновіть Ollama.",
                        "en": "Qwen4 model found, but it needs Ollama 0.40.21 or newer — update Ollama.",
                        "zh": "找到 Qwen4 模型，但它需要 Ollama 0.40.21 或更新——请更新 Ollama。",
                        "hi": "Qwen4 मॉडल मिला, पर उसे Ollama 0.40.21+ चाहिए——Ollama अपडेट करें.",
                        "es": "Modelo Qwen4 encontrado, pero requiere Ollama 0.40.21 o posterior — actualízalo.",
                        "fr": "Modèle Qwen4 trouvé, mais il exige Ollama 0.40.21+ — mettez-le à jour.",
                        "ar": "تم العثور على نموذج Qwen4 لكنه يتطلب Ollama 0.40.21 أو أحدث——حدّثه.",
                        "pt": "Modelo Qwen4 encontrado, mas exige Ollama 0.40.21+ — atualize.",
                        "de": "Qwen4-Modell gefunden, benötigt aber Ollama 0.40.21+——aktualisiere Ollama.",
                        "ja": "Qwen4 モデルを検出。ただし Ollama 0.40.21 以上が必要——更新してください。"},
    "note_no_qwen": {"uk": "Моделей Qwen не знайдено — підтягніть ваги на сторінці «Моделі».",
                     "en": "No Qwen models found — pull the weights on the Models page.",
                     "zh": "未找到 Qwen 模型——请在「模型」页下载权重。",
                     "hi": "कोई Qwen मॉडल नहीं मिला——「मॉडल」पेज से वेट्स पुल करें.",
                     "es": "Sin modelos Qwen — descarga los pesos en la página Modelos.",
                     "fr": "Aucun modèle Qwen — récupérez les poids sur la page Modèles.",
                     "ar": "لا نماذج Qwen——نزّل الأوزان من صفحة النماذج.",
                     "pt": "Sem modelos Qwen — baixe os pesos na página Modelos.",
                     "de": "Keine Qwen-Modelle — Gewichte auf der Seite Modelle laden.",
                     "ja": "Qwen モデルなし——「モデル」ページから重みを取得。"},
    "note_no_gwkey": {"uk": "Ключів API-шлюзу немає — створіть ключ на сторінці «API-шлюз»; у фрагментах підставлено заглушку.",
                      "en": "No API gateway keys — create one on the API gateway page; snippets show a placeholder.",
                      "zh": "没有 API 网关密钥——在「API网关」页创建；片段中为占位符。",
                      "hi": "कोई API गेटवे कुंजी नहीं——गेटवे पेज पर बनाएँ; स्निपेट में प्लेसहोल्डर है.",
                      "es": "Sin claves del gateway — crea una en la página API gateway; los fragmentos llevan un marcador.",
                      "fr": "Aucune clé de passerelle — créez-en une sur la page Passerelle API ; les extraits montrent un substitut.",
                      "ar": "لا مفاتيح للبوابة——أنشئ مفتاحًا في صفحة البوابة؛ تظهر العناصر نائبة.",
                      "pt": "Sem chaves do gateway — crie uma na página Gateway API; os trechos mostram um placeholder.",
                      "de": "Keine Gateway-Schlüssel — auf der Seite API-Gateway erstellen; Snippets zeigen einen Platzhalter.",
                      "ja": "ゲートウェイキーなし——「APIゲートウェイ」ページで作成；スニペットはプレースホルダー。"},
    "note_no_keys": {"uk": "Ключі зовнішніх сервісів — нижче. Пошук і погода працюють і без ключів.",
                     "en": "External service keys — below. Search and weather work without keys too.",
                     "zh": "外部服务密钥——见下。搜索与天气无需密钥也可用。",
                     "hi": "बाहरी सेवा कुंजियाँ——नीचे. खोज और मौसम बिना कुंजी भी चलते हैं.",
                     "es": "Claves de servicios externos — abajo. Búsqueda y clima funcionan sin claves.",
                     "fr": "Clés de services externes — ci-dessous. Recherche et météo fonctionnent sans clé.",
                     "ar": "مفاتيح الخدمات الخارجية——أدناه. البحث والطقس يعملان دون مفاتيح.",
                     "pt": "Chaves de serviços externos — abaixo. Busca e clima funcionam sem chaves.",
                     "de": "Externe Service-Schlüssel — unten. Suche und Wetter laufen auch ohne.",
                     "ja": "外部サービスキー——下記。検索と天気はキーなしでも動作。"},
    "th_tool": {"uk": "Інструмент", "en": "Tool", "zh": "工具", "hi": "टूल", "es": "Herramienta",
                "fr": "Outil", "ar": "أداة", "pt": "Ferramenta", "de": "Tool", "ja": "ツール"},
    "th_desc": {"uk": "Опис", "en": "Description", "zh": "描述", "hi": "विवरण",
                "es": "Descripción", "fr": "Description", "ar": "الوصف",
                "pt": "Descrição", "de": "Beschreibung", "ja": "説明"},
    "th_need": {"uk": "Умова", "en": "Requirement", "zh": "条件", "hi": "आवश्यकता",
                "es": "Requisito", "fr": "Prérequis", "ar": "متطلب", "pt": "Requisito",
                "de": "Voraussetzung", "ja": "条件"},
    "th_status": {"uk": "Стан", "en": "Status", "zh": "状态", "hi": "स्थिति", "es": "Estado",
                  "fr": "État", "ar": "الحالة", "pt": "Status", "de": "Status", "ja": "状態"},
    "h2_runs": {"uk": "Історія запусків", "en": "Run history", "zh": "运行历史",
                "hi": "रन इतिहास", "es": "Historial de ejecuciones",
                "fr": "Historique des exécutions", "ar": "سجل التشغيل",
                "pt": "Histórico de execuções", "de": "Run-Verlauf", "ja": "実行履歴"},
    "h2_keys": {"uk": "Ключі для інтернету", "en": "Internet keys", "zh": "互联网密钥",
                "hi": "इंटरनेट कुंजियाँ", "es": "Claves de internet",
                "fr": "Clés internet", "ar": "مفاتيح الإنترنت",
                "pt": "Chaves de internet", "de": "Internetschlüssel",
                "ja": "インターネットキー"},
    "tool_now_d": {"uk": "Поточні дата й час на сервері",
                   "en": "Current date and time on the server",
                   "zh": "服务器当前日期和时间", "hi": "सर्वर पर वर्तमान दिनांक व समय",
                   "es": "Fecha y hora actuales del servidor",
                   "fr": "Date et heure actuelles du serveur",
                   "ar": "التاريخ والوقت الحاليين على الخادم",
                   "pt": "Data e hora atuais no servidor",
                   "de": "Aktuelles Datum und Uhrzeit auf dem Server",
                   "ja": "サーバーの日時情報"},
    "tool_shell_d": {"uk": "Виконує команду на сервері та повертає вивід",
                     "en": "Runs a command on the server and returns its output",
                     "zh": "在服务器上执行命令并返回输出", "hi": "सर्वर पर कमांड चलाता है और आउटपुट देता है",
                     "es": "Ejecuta un comando en el servidor y devuelve la salida",
                     "fr": "Exécute une commande sur le serveur et renvoie la sortie",
                     "ar": "يشغّل أمرًا على الخادم ويعيد الناتج",
                     "pt": "Executa um comando no servidor e retorna a saída",
                     "de": "Führt einen Befehl auf dem Server aus und gibt die Ausgabe zurück",
                     "ja": "サーバーでコマンドを実行し出力を返す"},
    "tool_http_d": {"uk": "Завантажує текст сторінки за URL",
                    "en": "Fetches the text of a page by URL",
                    "zh": "按 URL 抓取页面文本", "hi": "URL से पेज का टेक्स्ट लाता है",
                    "es": "Obtiene el texto de una página por URL",
                    "fr": "Récupère le texte d'une page par URL",
                    "ar": "يجلب نص صفحة حسب العنوان",
                    "pt": "Busca o texto de uma página por URL",
                    "de": "Lädt den Text einer Seite per URL",
                    "ja": "URL からページテキストを取得"},
    "tool_search_d": {"uk": "Пошук у мережі через DuckDuckGo (без ключа)",
                      "en": "Web search via DuckDuckGo (no key)",
                      "zh": "通过 DuckDuckGo 搜索（无需密钥）", "hi": "DuckDuckGo से खोज (बिना कुंजी)",
                      "es": "Búsqueda web vía DuckDuckGo (sin clave)",
                      "fr": "Recherche web via DuckDuckGo (sans clé)",
                      "ar": "بحث ويب عبر DuckDuckGo (بدون مفتاح)",
                      "pt": "Busca na web via DuckDuckGo (sem chave)",
                      "de": "Websuche über DuckDuckGo (ohne Schlüssel)",
                      "ja": "DuckDuckGo で検索（キー不要）"},
    "tool_weather_d": {"uk": "Погода містом через wttr.in (без ключа)",
                       "en": "City weather via wttr.in (no key)",
                       "zh": "城市天气（wttr.in，无需密钥）", "hi": "wttr.in से शहर का मौसम (बिना कुंजी)",
                       "es": "Clima por ciudad vía wttr.in (sin clave)",
                       "fr": "Météo d'une ville via wttr.in (sans clé)",
                       "ar": "طقس المدينة عبر wttr.in (بدون مفتاح)",
                       "pt": "Clima da cidade via wttr.in (sem chave)",
                       "de": "Stadtwetter über wttr.in (ohne Schlüssel)",
                       "ja": "wttr.in で都市の天気（キー不要）"},
    "lbl_model": {"uk": "Модель", "en": "Model", "zh": "模型", "hi": "मॉडल", "es": "Modelo",
                  "fr": "Modèle", "ar": "نموذج", "pt": "Modelo", "de": "Modell", "ja": "モデル"},
    "chk_tools": {"uk": "Інструменти", "en": "Tools", "zh": "工具", "hi": "टूल्स",
                  "es": "Herramientas", "fr": "Outils", "ar": "الأدوات", "pt": "Ferramentas",
                  "de": "Tools", "ja": "ツール"},
    "lbl_prompt": {"uk": "Запит до агента", "en": "Prompt to the agent", "zh": "给智能体的请求",
                   "hi": "एजेंट को प्रॉम्प्ट", "es": "Pregunta al agente",
                   "fr": "Requête à l'agent", "ar": "طلب إلى الوكيل",
                   "pt": "Pergunta ao agente", "de": "Agent-Aufforderung",
                   "ja": "エージェントへのプロンプト"},
    "ph_prompt": {"uk": "Напр.: яка папка на сервері зайняла найбільше місця?",
                  "en": "e.g. which folder on the server takes the most space?",
                  "zh": "例如：服务器上哪个目录占用空间最大？",
                  "hi": "जैसे: सर्वर पर कौन-सा फ़ोल्डर सबसे जगह लेता है?",
                  "es": "p. ej. ¿qué carpeta del servidor ocupa más espacio?",
                  "fr": "p. ex. : quel dossier du serveur prend le plus de place ?",
                  "ar": "مثال: أي مجلد على الخادم يشغل أكبر مساحة؟",
                  "pt": "ex.: qual pasta no servidor ocupa mais espaço?",
                  "de": "z. B. welcher Ordner auf dem Server belegt am meisten Platz?",
                  "ja": "例：サーバーで最も容量を使うフォルダは？"},
    "btn_run": {"uk": "Запустити", "en": "Run", "zh": "运行", "hi": "चलाएँ", "es": "Ejecutar",
                "fr": "Lancer", "ar": "تشغيل", "pt": "Executar", "de": "Starten", "ja": "実行"},
    "note_run_slow": {"uk": "Запуск синхронний — агент може думати кілька хвилин; кроки інструментів видно в трасуванні.",
                      "en": "Runs synchronously — the agent may think for minutes; tool steps appear in the trace.",
                      "zh": "同步运行——智能体可能思考数分钟；工具步骤显示在跟踪中。",
                      "hi": "सिंक्रोनस रन——एजेंट मिनटों तक सोच सकता है; टूल स्टेप ट्रेस में दिखते हैं.",
                      "es": "Ejecución síncrona: el agente puede pensar varios minutos; los pasos aparecen en la traza.",
                      "fr": "Exécution synchrone : l'agent peut réfléchir plusieurs minutes ; les étapes apparaissent dans la trace.",
                      "ar": "تشغيل متزامن——قد يفكر الوكيل دقائق؛ تظهر خطوات الأدوات في المسار.",
                      "pt": "Execução síncrona — o agente pode pensar por minutos; os passos aparecem no rastro.",
                      "de": "Synchrone Ausführung——der Agent kann Minuten brauchen; Toolschritte erscheinen in der Spur.",
                      "ja": "同期実行——エージェントが数分考えることも；ツールステップはトレースに表示。"},
    "th_when": {"uk": "Час", "en": "Time", "zh": "时间", "hi": "समय", "es": "Hora",
                "fr": "Heure", "ar": "الوقت", "pt": "Hora", "de": "Zeit", "ja": "時刻"},
    "th_q": {"uk": "Запит", "en": "Prompt", "zh": "请求", "hi": "प्रॉम्प्ट", "es": "Pregunta",
             "fr": "Requête", "ar": "الطلب", "pt": "Pergunta", "de": "Aufforderung", "ja": "プロンプト"},
    "th_a": {"uk": "Відповідь", "en": "Answer", "zh": "回答", "hi": "उत्तर", "es": "Respuesta",
             "fr": "Réponse", "ar": "الرد", "pt": "Resposta", "de": "Antwort", "ja": "回答"},
    "th_steps": {"uk": "Кроків", "en": "Steps", "zh": "步骤", "hi": "स्टेप", "es": "Pasos",
                 "fr": "Étapes", "ar": "خطوات", "pt": "Passos", "de": "Schritte", "ja": "ステップ"},
    "th_args": {"uk": "Аргументи", "en": "Arguments", "zh": "参数", "hi": "आर्ग्युमेंट",
                "es": "Argumentos", "fr": "Arguments", "ar": "الوسائط", "pt": "Argumentos",
                "de": "Argumente", "ja": "引数"},
    "th_result": {"uk": "Результат", "en": "Result", "zh": "结果", "hi": "परिणाम",
                  "es": "Resultado", "fr": "Résultat", "ar": "النتيجة", "pt": "Resultado",
                  "de": "Ergebnis", "ja": "結果"},
    "runs_empty": {"uk": "Запусків ще не було.", "en": "No runs yet.", "zh": "尚无运行记录。",
                   "hi": "अभी कोई रन नहीं.", "es": "Sin ejecuciones aún.",
                   "fr": "Aucune exécution pour l'instant.", "ar": "لا تشغيلات بعد.",
                   "pt": "Nenhuma execução ainda.", "de": "Noch keine Läufe.",
                   "ja": "まだ実行履歴なし."},
    "answer_lbl": {"uk": "Відповідь агента", "en": "Agent answer", "zh": "智能体回答",
                   "hi": "एजेंट उत्तर", "es": "Respuesta del agente",
                   "fr": "Réponse de l'agent", "ar": "رد الوكيل",
                   "pt": "Resposta do agente", "de": "Agent-Antwort", "ja": "エージェントの回答"},
    "trace_lbl": {"uk": "Трасування кроків", "en": "Step trace", "zh": "步骤跟踪",
                  "hi": "स्टेप ट्रेस", "es": "Traza de pasos", "fr": "Trace des étapes",
                  "ar": "مسار الخطوات", "pt": "Rastro de passos",
                  "de": "Schritt-Spur", "ja": "ステップトレース"},
    "lbl_kname": {"uk": "Назва сервісу", "en": "Service name", "zh": "服务名", "hi": "सेवा नाम",
                  "es": "Nombre del servicio", "fr": "Nom du service", "ar": "اسم الخدمة",
                  "pt": "Nome do serviço", "de": "Service-Name", "ja": "サービス名"},
    "lbl_kvalue": {"uk": "Значення", "en": "Value", "zh": "值", "hi": "मान", "es": "Valor",
                   "fr": "Valeur", "ar": "القيمة", "pt": "Valor", "de": "Wert", "ja": "値"},
    "btn_add_key": {"uk": "Додати ключ", "en": "Add key", "zh": "添加密钥", "hi": "कुंजी जोड़ें",
                    "es": "Añadir clave", "fr": "Ajouter une clé", "ar": "إضافة مفتاح",
                    "pt": "Adicionar chave", "de": "Schlüssel hinzufügen", "ja": "キーを追加"},
    "th_name": {"uk": "Сервіс", "en": "Service", "zh": "服务", "hi": "सेवा", "es": "Servicio",
                "fr": "Service", "ar": "الخدمة", "pt": "Serviço", "de": "Dienst", "ja": "サービス"},
    "note_key_saved": {"uk": "Ключ збережено.", "en": "Key saved.", "zh": "密钥已保存。",
                       "hi": "कुंजी सहेजी.", "es": "Clave guardada.",
                       "fr": "Clé enregistrée.", "ar": "حفظ المفتاح.",
                       "pt": "Chave salva.", "de": "Schlüssel gespeichert.", "ja": "キーを保存。"},
    "note_key_del": {"uk": "Ключ видалено.", "en": "Key deleted.", "zh": "密钥已删除。",
                     "hi": "कुंजी हटाई.", "es": "Clave eliminada.",
                     "fr": "Clé supprimée.", "ar": "حذف المفتاح.",
                     "pt": "Chave removida.", "de": "Schlüssel gelöscht.", "ja": "キーを削除。"},
    "lbl_agent_prompt": {"uk": "Системний промпт агента", "en": "Agent system prompt",
                         "zh": "智能体系统提示词", "hi": "एजेंट सिस्टम प्रॉम्प्ट",
                         "es": "Prompt de sistema del agente",
                         "fr": "Prompt système de l'agent", "ar": "موجه النظام للوكيل",
                         "pt": "Prompt de sistema do agente",
                         "de": "System-Prompt des Agenten", "ja": "エージェントのシステムプロンプト"},
    "btn_save": {"uk": "Зберегти", "en": "Save", "zh": "保存", "hi": "सहेजें", "es": "Guardar",
                 "fr": "Enregistrer", "ar": "حفظ", "pt": "Salvar", "de": "Speichern", "ja": "保存"},
    "note_model": {"uk": "Модель агента збережено.", "en": "Agent model saved.",
                   "zh": "已保存智能体模型。", "hi": "एजेंट मॉडल सहेजा.",
                   "es": "Modelo del agente guardado.",
                   "fr": "Modèle d'agent enregistré.", "ar": "حفظ نموذج الوكيل.",
                   "pt": "Modelo do agente salvo.", "de": "Agent-Modell gespeichert.",
                   "ja": "エージェントモデルを保存。"},
    "note_prompt": {"uk": "Системний промпт збережено.", "en": "System prompt saved.",
                    "zh": "已保存系统提示词。", "hi": "सिस्टम प्रॉम्प्ट सहेजा.",
                    "es": "Prompt de sistema guardado.",
                    "fr": "Prompt système enregistré.", "ar": "حفظ موجه النظام.",
                    "pt": "Prompt de sistema salvo.", "de": "System-Prompt gespeichert.",
                    "ja": "システムプロンプトを保存。"},
    "conn_p": {"uk": "Зовнішні агенти підключаються до того ж API-шлюзу, що й IDE: base URL + ключ + модель. Фрагменти підставляють вашу адресу, модель і перший чинний ключ шлюзу.",
               "en": "External agents connect to the same API gateway as IDEs: base URL + key + model. Snippets use your address, the model and the first active gateway key.",
               "zh": "外部智能体与 IDE 连接同一个 API 网关：base URL + 密钥 + 模型。片段使用你的地址、模型和第一个有效网关密钥。",
               "hi": "बाहरी एजेंट वही API गेटवे इस्तेमाल करते हैं: base URL + कुंजी + मॉडल. स्निपेट में आपका पता, मॉडल और पहली सक्रिय कुंजी है.",
               "es": "Los agentes externos usan el mismo gateway API que los IDE: URL base + clave + modelo. Los fragmentos incluyen tu dirección, el modelo y la primera clave activa.",
               "fr": "Les agents externes utilisent la même passerelle API que les IDE : URL de base + clé + modèle. Les extraits incluent votre adresse, le modèle et la première clé active.",
               "ar": "الوكلاء الخارجيون يستخدمون البوابة نفسها التي تستخدمها أدوات التطوير: عنوان أساسي + مفتاح + نموذج. تتضمن العناصر عنوانك والنموذج وأول مفتاح فعّال.",
               "pt": "Agentes externos usam o mesmo gateway API que as IDEs: URL base + chave + modelo. Os trechos incluem seu endereço, o modelo e a primeira chave ativa.",
               "de": "Externe Agenten nutzen dasselbe API-Gateway wie IDEs: Basis-URL + Schlüssel + Modell. Snippets enthalten deine Adresse, das Modell und den ersten aktiven Schlüssel.",
               "ja": "外部エージェントも IDE と同じ API ゲートウェイに接続：ベース URL + キー + モデル。スニペットはあなたのアドレス・モデル・最初の有効キーを含む。"},
    "conn_curl": {"uk": "curl / OpenAI-сумісний", "en": "curl / OpenAI-compatible",
                  "zh": "curl / OpenAI 兼容", "hi": "curl / OpenAI-संगत",
                  "es": "curl / compatible OpenAI", "fr": "curl / compatible OpenAI",
                  "ar": "curl / متوافق مع OpenAI", "pt": "curl / compatível com OpenAI",
                  "de": "curl / OpenAI-kompatibel", "ja": "curl / OpenAI 互換"},
    "conn_python": {"uk": "Python (openai SDK)", "en": "Python (openai SDK)",
                    "zh": "Python（openai SDK）", "hi": "Python (openai SDK)",
                    "es": "Python (SDK openai)", "fr": "Python (SDK openai)",
                    "ar": "بايثون (حزمة openai)", "pt": "Python (SDK openai)",
                    "de": "Python (openai-SDK)", "ja": "Python（openai SDK）"},
    "conn_codex": {"uk": "Codex CLI", "en": "Codex CLI", "zh": "Codex CLI", "hi": "Codex CLI",
                   "es": "Codex CLI", "fr": "Codex CLI", "ar": "Codex CLI", "pt": "Codex CLI",
                   "de": "Codex CLI", "ja": "Codex CLI"},
    "conn_claude": {"uk": "Claude Code", "en": "Claude Code", "zh": "Claude Code",
                    "hi": "Claude Code", "es": "Claude Code", "fr": "Claude Code",
                    "ar": "Claude Code", "pt": "Claude Code", "de": "Claude Code",
                    "ja": "Claude Code"},
    "err_ollama": {"uk": "Ollama не відповідає — перевірте, що сервіс запущений, і спробуйте ще раз.",
                   "en": "Ollama is not responding — check that the service is running and retry.",
                   "zh": "Ollama 无响应——检查服务是否运行后重试。",
                   "hi": "Ollama जवाब नहीं दे रहा——सर्विस जाँचें और फिर कोशिश करें.",
                   "es": "Ollama no responde — comprueba el servicio y reintenta.",
                   "fr": "Ollama ne répond pas — vérifiez le service et réessayez.",
                   "ar": "لا يستجيب Ollama——تحقق من تشغيل الخدمة وحاول مجددًا.",
                   "pt": "Ollama não responde — verifique o serviço e tente de novo.",
                   "de": "Ollama antwortet nicht — Dienst prüfen und erneut versuchen.",
                   "ja": "Ollama が応答なし——サービスを確認して再実行。"},
    "err_steps": {"uk": "Вичерпано кроки інструментів — модель не дала фінальної відповіді.",
                  "en": "Tool steps exhausted — the model gave no final answer.",
                  "zh": "工具步骤已用尽——模型未给出最终回答。",
                  "hi": "टूल स्टेप खत्म——मॉडल ने अंतिम उत्तर नहीं दिया.",
                  "es": "Pasos de herramienta agotados — el modelo no dio respuesta final.",
                  "fr": "Étapes d'outils épuisées — le modèle n'a pas donné de réponse finale.",
                  "ar": "نفدت خطوات الأدوات——لم يعطِ النموذج ردًا نهائيًا.",
                  "pt": "Passos de ferramentas esgotados — o modelo não deu resposta final.",
                  "de": "Toolschritte erschöpft — das Modell gab keine finale Antwort.",
                  "ja": "ツールステップを使い切り——最終回答なし。"},
    "err_no_model": {"uk": "Модель не вибрано — збережіть модель агента угорі або виберіть у формі запуску.",
                     "en": "No model selected — save the agent model above or pick one in the run form.",
                     "zh": "未选择模型——在上方保存智能体模型或在运行表单中选择。",
                     "hi": "मॉडल नहीं चुना——ऊपर मॉडल सहेजें या रन फ़ॉर्म में चुनें.",
                     "es": "Sin modelo — guarda el modelo del agente arriba o elige uno en el formulario.",
                     "fr": "Aucun modèle — enregistrez le modèle d'agent ci-dessus ou choisissez-en un dans le formulaire.",
                     "ar": "لم يُختَر نموذج——احفظ نموذج الوكيل أعلاه أو اختر من نموذج التشغيل.",
                     "pt": "Sem modelo — salve o modelo do agente acima ou escolha no formulário.",
                     "de": "Kein Modell gewählt——Agent-Modell oben speichern oder im Run-Formular wählen.",
                     "ja": "モデル未選択——上で保存するか実行フォームで選択。"},
    "err_no_prompt": {"uk": "Порожній запит — введіть текст.", "en": "Empty prompt — enter some text.",
                      "zh": "请求为空——请输入文本。", "hi": "खाली प्रॉम्प्ट——कुछ टेक्स्ट दें.",
                      "es": "Pregunta vacía — escribe un texto.",
                      "fr": "Requête vide — saisissez un texte.",
                      "ar": "طلب فارغ——أدخل نصًا.", "pt": "Pergunta vazia — digite um texto.",
                      "de": "Leere Aufforderung——Text eingeben.",
                      "ja": "プロンプトが空——テキストを入力。"},
    "err_bad_key": {"uk": "Некоректна назва ключа (літери, цифри, дефіс, крапка).",
                    "en": "Invalid key name (letters, digits, dash, dot).",
                    "zh": "密钥名无效（字母、数字、连字符、点）。",
                    "hi": "अमान्य कुंजी नाम (अक्षर, अंक, डैश, डॉट).",
                    "es": "Nombre de clave no válido (letras, dígitos, guion, punto).",
                    "fr": "Nom de clé invalide (lettres, chiffres, tiret, point).",
                    "ar": "اسم مفتاح غير صالح (حروف، أرقام، شرطة، نقطة).",
                    "pt": "Nome de chave inválido (letras, dígitos, traço, ponto).",
                    "de": "Ungültiger Schlüsselname (Buchstaben, Ziffern, Bindestrich, Punkt).",
                    "ja": "キー名が不正（英数字、ハイフン、ピリオド）。"},
    "tool_fetch_d": {"uk": "Текст веб-сторінки без HTML-тегів (лише https)",
                     "en": "Text of a web page without HTML tags (https only)",
                     "zh": "网页纯文本（去除 HTML 标签，仅 https）",
                     "hi": "वेब पेज का टेक्स्ट (HTML टैग हटाकर, केवल https)",
                     "es": "Texto de una página web sin etiquetas HTML (solo https)",
                     "fr": "Texte d'une page web sans balises HTML (https uniquement)",
                     "ar": "نص صفحة ويب دون وسوم HTML (https فقط)",
                     "pt": "Texto de uma página web sem tags HTML (apenas https)",
                     "de": "Text einer Webseite ohne HTML-Tags (nur https)",
                     "ja": "Webページのテキスト（HTMLタグ除去、https のみ）"},
    "tool_dataset_d": {"uk": "Записує датасет у DATASETS_DIR/<name>.jsonl",
                       "en": "Writes a dataset to DATASETS_DIR/<name>.jsonl",
                       "zh": "把数据集写入 DATASETS_DIR/<name>.jsonl",
                       "hi": "डेटासेट को DATASETS_DIR/<name>.jsonl में लिखता है",
                       "es": "Escribe un dataset en DATASETS_DIR/<name>.jsonl",
                       "fr": "Écrit un jeu de données dans DATASETS_DIR/<name>.jsonl",
                       "ar": "يكتب مجموعة بيانات في DATASETS_DIR/<name>.jsonl",
                       "pt": "Escreve um dataset em DATASETS_DIR/<name>.jsonl",
                       "de": "Schreibt einen Datensatz nach DATASETS_DIR/<name>.jsonl",
                       "ja": "データセットを DATASETS_DIR/<name>.jsonl に書き込む"},
    "tool_build_d": {"uk": "Створює модель з base та few-shot з датасету (ollama create)",
                     "en": "Creates a model from base with few-shot examples from a dataset (ollama create)",
                     "zh": "用 base 与数据集 few-shot 创建模型（ollama create）",
                     "hi": "base और डेटासेट few-shot से मॉडल बनाता है (ollama create)",
                     "es": "Crea un modelo desde base con few-shot del dataset (ollama create)",
                     "fr": "Crée un modèle depuis une base avec few-shot du jeu de données (ollama create)",
                     "ar": "ينشئ نموذجًا من الأساس مع أمثلة قليلة من مجموعة البيانات (ollama create)",
                     "pt": "Cria um modelo a partir de base com few-shot do dataset (ollama create)",
                     "de": "Erstellt ein Modell aus Basis mit Few-Shot aus einem Datensatz (ollama create)",
                     "ja": "base とデータセットの few-shot からモデル作成（ollama create）"},
    "tool_pull_d": {"uk": "Завантажує ваги моделі (ollama pull)",
                    "en": "Pulls model weights (ollama pull)",
                    "zh": "拉取模型权重（ollama pull）",
                    "hi": "मॉडल वेट्स पुल करता है (ollama pull)",
                    "es": "Descarga los pesos del modelo (ollama pull)",
                    "fr": "Télécharge les poids du modèle (ollama pull)",
                    "ar": "ينزّل أوزان النموذج (ollama pull)",
                    "pt": "Baixa os pesos do modelo (ollama pull)",
                    "de": "Lädt Modellgewichte (ollama pull)",
                    "ja": "モデルの重みを取得（ollama pull）"},
    "h2_autopilot": {"uk": "Автопілот", "en": "Autopilot", "zh": "自动驾驶",
                     "hi": "ऑटोपायलट", "es": "Autopiloto", "fr": "Autopilote",
                     "ar": "الطيار الآلي", "pt": "Autopiloto", "de": "Autopilot",
                     "ja": "autopilot（自動操縦）"},
    "lbl_goal": {"uk": "Ціль", "en": "Goal", "zh": "目标", "hi": "लक्ष्य",
                 "es": "Objetivo", "fr": "Objectif", "ar": "الهدف",
                 "pt": "Objetivo", "de": "Ziel", "ja": "目標"},
    "ph_goal": {"uk": "Напр.: зроби зведення про сервер і збережи його у файл",
                "en": "e.g. summarize the server state and save it to a file",
                "zh": "例如：总结服务器状态并保存为文件",
                "hi": "जैसे: सर्वर स्थिति का सारांश बनाकर फ़ाइल में सहेजें",
                "es": "p. ej. resume el estado del servidor y guárdalo en un archivo",
                "fr": "p. ex. : résume l'état du serveur et enregistre-le dans un fichier",
                "ar": "مثال: لخّل حالة الخادم واحفظها في ملف",
                "pt": "ex.: resuma o estado do servidor e salve num arquivo",
                "de": "z. B. fasse den Serverstatus zusammen und speichere sie in einer Datei",
                "ja": "例：サーバーの状態を要約してファイルに保存"},
    "chk_improve": {"uk": "Самопокращення", "en": "Self-improvement",
                    "zh": "自我改进", "hi": "स्व-सुधार", "es": "Mejora propia",
                    "fr": "Amélioration autonome", "ar": "تحسين ذاتي",
                    "pt": "Autoaperfeiçoamento", "de": "Selbstverbesserung",
                    "ja": "自己改善"},
    "improve_hint": {"uk": "Автопілот — фонова задача з бюджетом 12 кроків; з самопокращенням агент сам створює датасети і будує моделі, коли це допоможе цілі.",
                     "en": "Autopilot is a background job with a 12-step budget; with self-improvement the agent creates datasets and builds models on its own when it helps the goal.",
                     "zh": "自动驾驶是后台任务，预算 12 步；开启自我改进后，智能体会在有助于目标时自己创建数据集、构建模型。",
                     "hi": "ऑटोपायलट पृष्ठभूमि कार्य है, बजट 12 स्टेप; स्व-सुधार के साथ एजेंट लक्ष्य में मदद होने पर खुद डेटासेट बनाता और मॉडल तैयार करता है.",
                     "es": "El autopiloto es una tarea en segundo plano con presupuesto de 12 pasos; con mejora propia el agente crea datasets y construye modelos cuando ayuda al objetivo.",
                     "fr": "L'autopilote est une tâche d'arrière-plan avec un budget de 12 étapes ; avec l'amélioration autonome, l'agent crée des jeux de données et construit des modèles quand cela aide l'objectif.",
                     "ar": "الطيار الآلي مهمة في الخلفية بميزانية 12 خطوة؛ مع التحسين الذاتي ينشئ الوكيل مجموعات البيانات ويبني النماذج عندما يفيد ذلك الهدف.",
                     "pt": "O autopiloto é um trabalho em segundo plano com orçamento de 12 passos; com autoaperfeiçoamento o agente cria datasets e constrói modelos quando ajuda o objetivo.",
                     "de": "Autopilot ist ein Hintergrund-Job mit Budget von 12 Schritten; mit Selbstverbesserung erstellt der Agent Datensätze und baut Modelle, wenn es dem Ziel hilft.",
                     "ja": "autopilot はバックグラウンドジョブ（予算 12 ステップ）。自己改善が有効なら、目標に役立つとき自分でデータセット作成・モデル構築をする。"},
    "btn_start_ap": {"uk": "Запустити автопілот", "en": "Start autopilot",
                     "zh": "启动自动驾驶", "hi": "ऑटोपायलट शुरू करें",
                     "es": "Iniciar autopiloto", "fr": "Lancer l'autopilote",
                     "ar": "تشغيل الطيار الآلي", "pt": "Iniciar autopiloto",
                     "de": "Autopilot starten", "ja": "autopilot 開始"},
    "btn_stop": {"uk": "Стоп", "en": "Stop", "zh": "停止", "hi": "रोकें",
                 "es": "Parar", "fr": "Stopper", "ar": "إيقاف",
                 "pt": "Parar", "de": "Stopp", "ja": "停止"},
    "note_ap_started": {"uk": "Автопілот-джоб запущено у фоні.",
                        "en": "Autopilot job started in the background.",
                        "zh": "自动驾驶任务已在后台启动。",
                        "hi": "ऑटोपायलट कार्य पृष्ठभूमि में शुरू हुआ.",
                        "es": "Tarea de autopiloto iniciada en segundo plano.",
                        "fr": "Tâche d'autopilote lancée en arrière-plan.",
                        "ar": "بدأت مهمة الطيار الآلي في الخلفية.",
                        "pt": "Trabalho de autopiloto iniciado em segundo plano.",
                        "de": "Autopilot-Job im Hintergrund gestartet.",
                        "ja": "autopilot ジョブをバックグラウンドで開始。"},
    "note_ap_stop": {"uk": "Сигнал зупинки надіслано.", "en": "Stop signal sent.",
                     "zh": "已发送停止信号。", "hi": "रुकने का संकेत भेजा गया.",
                     "es": "Señal de parada enviada.", "fr": "Signal d'arrêt envoyé.",
                     "ar": "أُرسل إشارة الإيقاف.", "pt": "Sinal de parada enviado.",
                     "de": "Stoppsignal gesendet.", "ja": "停止信号を送信。"},
    "st_ap_budget": {"uk": "Бюджет кроків вичерпано без фінальної відповіді.",
                     "en": "Step budget exhausted without a final answer.",
                     "zh": "步数预算耗尽，未给出最终回答。",
                     "hi": "चरण बजट समाप्त, अंतिम उत्तर नहीं मिला.",
                     "es": "Presupuesto de pasos agotado sin respuesta final.",
                     "fr": "Budget d'étapes épuisé sans réponse finale.",
                     "ar": "نفدت ميزان الخطوات دون إجابة نهائية.",
                     "pt": "Orçamento de etapas esgotado sem resposta final.",
                     "de": "Schrittbudget erschöpft ohne finale Antwort.",
                     "ja": "ステップ予算を使い切り最終回答なし。"},
    "st_ap_running": {"uk": "виконується", "en": "running", "zh": "运行中",
                      "hi": "चल रहा है", "es": "en ejecución", "fr": "en cours",
                      "ar": "قيد التشغيل", "pt": "em execução", "de": "läuft",
                      "ja": "実行中"},
    "st_ap_done": {"uk": "завершено", "en": "done", "zh": "完成", "hi": "पूर्ण",
                   "es": "hecho", "fr": "terminé", "ar": "منجز",
                   "pt": "concluído", "de": "erledigt", "ja": "完了"},
    "st_ap_error": {"uk": "помилка", "en": "error", "zh": "错误", "hi": "त्रुटि",
                    "es": "error", "fr": "erreur", "ar": "خطأ", "pt": "erro",
                    "de": "Fehler", "ja": "エラー"},
    "st_ap_stopped": {"uk": "зупинено", "en": "stopped", "zh": "已停止",
                      "hi": "रुका", "es": "parado", "fr": "arrêté",
                      "ar": "متوقف", "pt": "parado", "de": "gestoppt",
                      "ja": "停止済み"},
    "th_job": {"uk": "Джоб", "en": "Job", "zh": "任务", "hi": "कार्य",
               "es": "Tarea", "fr": "Tâche", "ar": "مهمة", "pt": "Trabalho",
               "de": "Job", "ja": "ジョブ"},
    "ap_steps_lbl": {"uk": "Журнал кроків", "en": "Step log", "zh": "步骤日志",
                     "hi": "स्टेप लॉग", "es": "Registro de pasos",
                     "fr": "Journal des étapes", "ar": "سجل الخطوات",
                     "pt": "Registro de passos", "de": "Schritt-Log",
                     "ja": "ステップログ"},
    "err_no_goal": {"uk": "Ціль порожня — введіть ціль автопілота.",
                    "en": "Empty goal — enter the autopilot goal.",
                    "zh": "目标为空——请输入自动驾驶目标。",
                    "hi": "लक्ष्य खाली——ऑटोपायलट लक्ष्य दर्ज करें.",
                    "es": "Objetivo vacío — escribe el objetivo del autopiloto.",
                    "fr": "Objectif vide — saisissez l'objectif de l'autopilote.",
                    "ar": "الهدف فارغ — أدخل هدف الطيار الآلي.",
                    "pt": "Objetivo vazio — digite o objetivo do autopiloto.",
                    "de": "Leeres Ziel — Autopilot-Ziel eingeben.",
                    "ja": "目標が空——autopilot の目標を入力。"},
})


# ============================== стан ==============================
def _state() -> dict:
    try:
        d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            d = {}
    except (OSError, ValueError):
        d = {}
    d.setdefault("model", "")
    d.setdefault("prompt", "")
    d.setdefault("keys", {})
    d.setdefault("improve", False)
    if not isinstance(d.get("keys"), dict):
        d["keys"] = {}
    return d


def _save_state(d: dict):
    write_json(STATE_FILE, d)


def _runs(n=8):
    try:
        lines = RUNS_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines[-n:]:
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    out.reverse()
    return out


_RUNS_LOCK = threading.Lock()


def _append_run(rec: dict):
    with _RUNS_LOCK:              # read-modify-write під замком (паралельні ран-потоки)
        try:
            lines = RUNS_FILE.read_text(encoding="utf-8").splitlines() \
                if RUNS_FILE.exists() else []
        except OSError:
            lines = []
        lines.append(json.dumps(rec, ensure_ascii=False))
        RUNS_FILE.write_text("\n".join(lines[-RUNS_KEEP:]) + "\n", encoding="utf-8")


# ============================== детекція ==========================
def _model_names():
    d = ollama_models_cached(ttl=10)
    if not isinstance(d, dict):
        return []
    return [str(m.get("name", "")) for m in (d.get("models") or []) if m.get("name")]


def _net_up() -> bool:
    return bool(tcp_up_cached(443, 60, "api.duckduckgo.com"))


def _ver_tuple(v):
    try:
        # "0.40.21-rc1" -> (0, 40, 21): суфікс збірки/пре-релізу відрізаємо
        head = re.split(r"[-+]", str(v).strip(), maxsplit=1)[0]
        return tuple(int(x) for x in head.split(".")[:3])
    except ValueError:
        return ()


def _gw_keys():
    try:
        return [k for k in (load_keys().get("keys") or [])
                if k.get("enabled") and k.get("key")]
    except Exception:
        return []


# ============================== інструменти =======================
TOOLS = (
    {"id": "now", "need": "srv", "desc": "qwen.tool_now_d",
     "schema": {"type": "object", "properties": {}, "required": []}},
    {"id": "shell", "need": "srv", "desc": "qwen.tool_shell_d",
     "schema": {"type": "object",
                "properties": {"cmd": {"type": "string",
                                       "description": "shell command"}},
                "required": ["cmd"]}},
    {"id": "http_get", "need": "net", "desc": "qwen.tool_http_d",
     "schema": {"type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"]}},
    {"id": "web_search", "need": "net", "desc": "qwen.tool_search_d",
     "schema": {"type": "object",
                "properties": {"q": {"type": "string"}},
                "required": ["q"]}},
    {"id": "weather", "need": "net", "desc": "qwen.tool_weather_d",
     "schema": {"type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"]}},
    {"id": "fetch_page", "need": "net", "desc": "qwen.tool_fetch_d",
     "schema": {"type": "object",
                "properties": {"url": {"type": "string",
                                       "description": "https URL of a page"}},
                "required": ["url"]}},
    {"id": "create_dataset", "need": "srv", "desc": "qwen.tool_dataset_d",
     "schema": {"type": "object",
                "properties": {"name": {"type": "string",
                                        "description": "dataset file stem"},
                               "content": {"type": "string",
                                           "description": "JSONL rows or plain text"}},
                "required": ["name", "content"]}},
    {"id": "build_model", "need": "srv", "desc": "qwen.tool_build_d",
     "schema": {"type": "object",
                "properties": {"name": {"type": "string",
                                        "description": "new model name"},
                               "base": {"type": "string",
                                        "description": "base model (FROM)"},
                               "system": {"type": "string"},
                               "dataset": {"type": "string",
                                           "description": "optional dataset file stem for few-shot"}},
                "required": ["name", "base"]}},
    {"id": "pull_model", "need": "srv", "desc": "qwen.tool_pull_d",
     "schema": {"type": "object",
                "properties": {"name": {"type": "string",
                                        "description": "model to pull"}},
                "required": ["name"]}},
)
_EXEC = {}


def _http_text(url, timeout=20, limit=4000):
    req = urllib.request.Request(url, headers={"User-Agent": "LocalHub-agent/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit * 4).decode("utf-8", "replace")[:limit]


def _tool_now(_args):
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _tool_shell(args):
    cmd = str((args or {}).get("cmd") or "").strip()[:500]
    if not cmd:
        return "no cmd"
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=30)
        out = ((r.stdout or "") + (r.stderr or "")).strip()
        return (out[:4000] if out else f"(rc={r.returncode})")
    except Exception as ex:
        return f"error: {ex}"[:300]


def _tool_http(args):
    url = str((args or {}).get("url") or "").strip()
    if not url:
        return "no url"
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return _http_text(url)


def _tool_search(args):
    q = str((args or {}).get("q") or "").strip()
    if not q:
        return "no query"
    u = ("https://api.duckduckgo.com/?q=" + urllib.parse.quote(q)
         + "&format=json&no_html=1&no_redirect=1")
    d = json.loads(_http_text(u, timeout=15, limit=24000))
    parts = []
    if isinstance(d, dict):
        if d.get("AbstractText"):
            parts.append(str(d["AbstractText"]))
        for t in (d.get("RelatedTopics") or [])[:5]:
            if isinstance(t, dict) and t.get("Text"):
                parts.append(str(t["Text"]))
            elif isinstance(t, list):
                for tt in t[:2]:
                    if isinstance(tt, dict) and tt.get("Text"):
                        parts.append(str(tt["Text"]))
    return "\n".join(parts)[:4000] or "no results"


def _tool_weather(args):
    city = str((args or {}).get("city") or "").strip()
    if not city:
        return "no city"
    u = "https://wttr.in/" + urllib.parse.quote(city) + "?format=j1"
    d = json.loads(_http_text(u, timeout=15, limit=60000))
    cc = ((d.get("current_condition") or [{}]) if isinstance(d, dict) else [{}])[0] or {}
    desc = ((cc.get("weatherDesc") or [{}]) or [{}])[0].get("value", "")
    return (f"{cc.get('localObsDateTime', '')}: {cc.get('temp_C', '?')}C "
            f"(feels {cc.get('FeelsLikeC', '?')}C), wind {cc.get('windspeedKmph', '?')} km/h"
            + (f", {desc}" if desc else ""))[:600]


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _tool_fetch(args):
    """fetch_page: текст сторінки без HTML-тегів, cap 4000 символів (https)."""
    url = str((args or {}).get("url") or "").strip()
    if not url:
        return "no url"
    if not url.startswith("https://"):
        return "https only"
    raw = _http_text(url, timeout=25, limit=16000)
    txt = _TAG_RE.sub(" ", raw)
    txt = _WS_RE.sub(" ", txt).strip()
    return txt[:4000] or "(empty page)"


def _tool_create_dataset(args):
    """create_dataset: пише DATASETS_DIR/<name>.jsonl; кожен рядок -> {"text": ...}
    (або як існуючі датасети, якщо рядок уже валідний JSON). Повертає шлях."""
    name = re.sub(r"[^\w.-]+", "-", str((args or {}).get("name") or "").strip())[:60].strip("-")
    content = str((args or {}).get("content") or "")
    if not name:
        return "no name"
    if not content.strip():
        return "no content"
    lines = []
    for ln in content.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            json.loads(ln)                    # вже валідний JSON — лишаємо як є
            lines.append(ln)
        except ValueError:
            lines.append(json.dumps({"text": ln}, ensure_ascii=False))
    path = DATASETS_DIR / f"{name}.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f"saved {path} ({len(lines)} rows)"


def _tool_build(args):
    """build_model: Modelfile (FROM base + SYSTEM + few-shot з датасету) -> ollama create."""
    name = re.sub(r"[^\w.-]+", "-", str((args or {}).get("name") or "").strip())[:40].strip("-")
    base = str((args or {}).get("base") or "").strip()[:80]
    if not name or not base:
        return "need name and base"
    system = str((args or {}).get("system") or "").strip()[:1500]
    dataset = re.sub(r"[^\w.-]+", "-", str((args or {}).get("dataset") or "").strip())[:60].strip("-")
    lines = [f"FROM {base}"]
    if system:
        lines.append(f'SYSTEM """{system.replace(chr(34) * 3, chr(39) * 3)}"""')
    if dataset:
        path = DATASETS_DIR / f"{dataset}.jsonl"
        if path.is_file():
            examples = dataset_examples(path.read_text(encoding="utf-8", errors="replace"))[:12]
            for user, assistant in examples:
                u = user[:1500].replace('"""', "'''")
                a = assistant[:2500].replace('"""', "'''")
                lines.append(f'MESSAGE user """{u}"""')
                lines.append(f'MESSAGE assistant """{a}"""')
    mf = DATA / f"modelfile_qwen_{name}.tmp"
    try:
        mf.write_text("\n".join(lines) + "\n", encoding="utf-8")
        proc = subprocess.run(["ollama", "create", name, "-f", str(mf)],
                              timeout=1800, capture_output=True, text=True)
        if proc.returncode == 0:
            return f"ok: created {name} from {base}"
        return f"fail: {(proc.stderr or proc.stdout or '')[-300:]}"
    except Exception as ex:
        return f"error: {ex}"[:300]
    finally:
        try:
            mf.unlink()
        except OSError:
            pass


def _tool_pull(args):
    """pull_model: ollama pull <name> з великим таймаутом."""
    name = str((args or {}).get("name") or "").strip()[:120]
    if not name:
        return "no name"
    try:
        proc = subprocess.run(["ollama", "pull", name],
                              timeout=3600, capture_output=True, text=True)
        if proc.returncode == 0:
            return f"ok: pulled {name}"
        return f"fail: {(proc.stderr or proc.stdout or '')[-300:]}"
    except Exception as ex:
        return f"error: {ex}"[:300]


_EXEC.update(now=_tool_now, shell=_tool_shell, http_get=_tool_http,
             web_search=_tool_search, weather=_tool_weather,
             fetch_page=_tool_fetch, create_dataset=_tool_create_dataset,
             build_model=_tool_build, pull_model=_tool_pull)


def _exec_tool(name, args):
    fn = _EXEC.get(name)
    if fn is None:
        return f"unknown tool: {name}"
    try:
        return fn(args if isinstance(args, dict) else {})
    except Exception as ex:
        return f"error: {ex}"[:300]


def _run_agent(model, prompt, sys_prompt, enabled):
    """ReAct-петля: (answer, trace, err_key). err_key порожній — успіх."""
    schemas = [{"type": "function",
                "function": {"name": t["id"], "description": _i18n.tr(t["desc"]),
                             "parameters": t["schema"]}}
               for t in TOOLS if t["id"] in enabled]
    messages = [{"role": "system", "content": sys_prompt},
                {"role": "user", "content": prompt}]
    trace = []
    for _step in range(MAX_STEPS):
        body = {"model": model, "messages": messages, "stream": False}
        if schemas:
            body["tools"] = schemas
        resp = ollama_api("/api/chat", "POST", body, timeout=TOOL_TIMEOUT)
        if resp is None:
            return "", trace, "ollama"
        msg = resp.get("message") or {}
        calls = msg.get("tool_calls") or []
        if not calls:
            return str(msg.get("content") or ""), trace, ""
        messages.append(msg)
        for c in calls:
            fn = c.get("function") or {}
            name = str(fn.get("name") or "")
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {"q": args} if name == "web_search" else {}
            res = _exec_tool(name, args if isinstance(args, dict) else {})
            trace.append({"tool": name,
                          "args": json.dumps(args, ensure_ascii=False)[:200],
                          "res": res[:400]})
            messages.append({"role": "tool", "content": res})
    return "", trace, "steps"


# ============================== автопілот ============================
# Інструкції до системного промпту фонової петлі — дані (не UI), як
# AGENT_PROMPT_DEFAULT: рішення власника лишити українською.
AP_PROMPT_EXTRA = ("Автопілот: ціль зафіксована. Кроками рухайся до цілі, "
                   "поки не вичерпаєш бюджет: можеш завантажувати сторінки, "
                   "шукати, виконувати команди, створювати датасети і будувати "
                   "моделі. Коли ціль досягнута — дай стисле підсумкове "
                   "відповідь без нових викликів інструментів.")
AP_IMPROVE_EXTRA = ("Самопокращення: якщо це допоможе цілі — сам створюй "
                    "датасети (create_dataset), завантажуй ваги (pull_model) "
                    "і будуєш власні моделі (build_model).")

# {job_id: {"id","goal","model","improve","status","steps","answer","err","t0","t_end","stop"}}
JOBS = {}
_JOBS_LOCK = threading.Lock()
_JOB_SEQ = [0]


def _ap_jobs_gc():
    """Тримаємо лише JOBS_KEEP завершених джобів (найновіші — за t_end)."""
    with _JOBS_LOCK:
        finished = [k for k, j in JOBS.items() if j.get("status") != "running"]
        finished.sort(key=lambda k: str(JOBS[k].get("t_end") or ""))
        excess = len(finished) - JOBS_KEEP
        for k in finished[:max(0, excess)]:
            JOBS.pop(k, None)


def _ap_sys_prompt(state_prompt, improve):
    base = (state_prompt or "").strip() or AGENT_PROMPT_DEFAULT
    return base + "\n\n" + AP_PROMPT_EXTRA + (("\n" + AP_IMPROVE_EXTRA) if improve else "")


def _ap_loop(job):
    """Фонова ReAct-петля автопілота: бюджет AUTOPILOT_MAX_STEPS кроків,
    step-log на кожен виклик інструменту, stop-прапорець перед кожним кроком."""
    schemas = [{"type": "function",
                "function": {"name": t["id"], "description": _i18n.tr(t["desc"]),
                             "parameters": t["schema"]}}
               for t in TOOLS]
    messages = [{"role": "system", "content": _ap_sys_prompt(job.get("sys_prompt"), job.get("improve"))},
                {"role": "user", "content": job["goal"]}]
    try:
        for step in range(1, AUTOPILOT_MAX_STEPS + 1):
            if job["stop"].is_set():
                job["status"] = "stopped"
                return
            body = {"model": job["model"], "messages": messages,
                    "stream": False, "tools": schemas}
            resp = ollama_api("/api/chat", "POST", body, timeout=TOOL_TIMEOUT)
            if resp is None:
                job["status"] = "error"
                job["err"] = "ollama"
                return
            msg = resp.get("message") or {}
            calls = msg.get("tool_calls") or []
            if not calls:
                job["answer"] = str(msg.get("content") or "")
                job["status"] = "done"
                return
            messages.append(msg)
            for c in calls:
                if job["stop"].is_set():
                    job["status"] = "stopped"
                    return
                fn = c.get("function") or {}
                name = str(fn.get("name") or "")
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                res = _exec_tool(name, args if isinstance(args, dict) else {})
                job["steps"].append({
                    "n": step, "tool": name,
                    "args": json.dumps(args, ensure_ascii=False)[:200],
                    "res": str(res)[:200],
                    "t": datetime.now().strftime("%H:%M:%S")})
                messages.append({"role": "tool", "content": res})
        job["status"] = "error"
        job["err"] = _i18n.tr("qwen.st_ap_budget")
    except Exception as ex:
        job["status"] = "error"
        job["err"] = str(ex)[:200]
    finally:
        job["t_end"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _append_run({"t": job["t_end"], "model": job["model"],
                     "q": job["goal"][:300],
                     "a": (job["answer"] or job["err"])[:600],
                     "steps": len(job["steps"])})
        audit("qwen_autopilot",
              f"{job['id']}: {job['status']}, {len(job['steps'])} steps")
        _ap_jobs_gc()


def _ap_job_json(job):
    """JSON-вигляд джобу для /qwen/jobs (без Event)."""
    return {k: v for k, v in job.items() if k != "stop"}


def _ap_jobs_html():
    """Server-render стану джобів (поллер /qwen/jobs перезапише той самий box)."""
    tr = _i18n.tr
    with _JOBS_LOCK:
        jobs = list(JOBS.values())
    rows = ""
    for j in jobs:
        st = j["status"]
        if st == "running":
            badge = f"<span class='mut'>{e(tr('qwen.st_ap_running'))}</span>"
        elif st == "done":
            badge = e(tr("qwen.st_ap_done"))
        elif st == "stopped":
            badge = e(tr("qwen.st_ap_stopped"))
        else:
            badge = f"{e(tr('qwen.st_ap_error'))} <span class='mut'>{e(str(j.get('err') or ''))}</span>"
        stop = ""
        if st == "running":
            stop = (f"<form method='post' action='/qwen/autopilot-stop' "
                    f"style='display:inline'><input type='hidden' name='id' "
                    f"value='{e(j['id'])}'><button class='danger'>"
                    f"{e(tr('qwen.btn_stop'))}</button></form>")
        rows += (f"<tr><td><code>{e(j['id'])}</code></td>"
                 f"<td>{e(str(j.get('goal') or '')[:120])}</td>"
                 f"<td>{badge}</td>"
                 f"<td>{len(j.get('steps') or [])} / {AUTOPILOT_MAX_STEPS}</td>"
                 f"<td>{stop}</td></tr>")
    if not rows:
        return ""
    return (f"<table><tr><th>{e(tr('qwen.th_job'))}</th>"
            f"<th>{e(tr('qwen.lbl_goal'))}</th>"
            f"<th>{e(tr('qwen.th_status'))}</th>"
            f"<th>{e(tr('qwen.th_steps'))}</th><th></th></tr>{rows}</table>")


AP_POLL_JS = """
(function(){
  var seen = {};
  function esc(s){ return String(s == null ? '' : s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
  async function pollQwen(){
    try{
      var r = await fetch('/qwen/jobs');
      if(!r.ok) return;
      var d = await r.json();
      var box = document.getElementById('qjobs');
      if(!box) return;
      var ids = Object.keys(d.jobs);
      var reload = false;
      var h = '';
      if(ids.length){
        h = '<table><tr><th>__TH_JOB__</th><th>__TH_GOAL__</th><th>__TH_STATUS__</th><th>__TH_STEPS__</th><th></th></tr>';
        for(var i=0;i<ids.length;i++){
          var j = d.jobs[ids[i]];
          var stt;
          if(j.status === 'running'){
            stt = '<span class="mut">__ST_RUNNING__</span>';
          } else if(j.status === 'done'){
            stt = '__ST_DONE__';
          } else if(j.status === 'stopped'){
            stt = '__ST_STOPPED__';
          } else {
            stt = '__ST_ERROR__ ' + esc(j.err);
          }
          var stopBtn = j.status === 'running'
            ? "<form method='post' action='/qwen/autopilot-stop' style='display:inline'><input type='hidden' name='id' value='" + esc(j.id) + "'><button>" + esc('__BTN_STOP__') + "</button></form>"
            : '';
          var steps = j.steps || [];
          var sl = '';
          if(steps.length){
            sl = '<details><summary>__STEPS_LBL__ (' + steps.length + ')</summary>'
               + '<table><tr><th>#</th><th>tool</th><th>args</th><th>res</th><th>t</th></tr>';
            for(var s2=0;s2<steps.length;s2++){
              var sp = steps[s2];
              sl += '<tr><td>' + esc(sp.n) + '</td><td><code>' + esc(sp.tool) + '</code></td><td>' + esc(sp.args) + '</td><td>' + esc(sp.res) + '</td><td>' + esc(sp.t) + '</td></tr>';
            }
            sl += '</table></details>';
          }
          var ans = j.answer ? '<details><summary>__ANS_LBL__</summary><pre>' + esc(j.answer) + '</pre></details>' : '';
          h += '<tr><td>' + esc(j.id) + '</td><td>' + esc(j.goal) + '</td><td>' + stt + '</td><td>' + steps.length + ' / __BUDGET__</td><td>' + stopBtn + '</td></tr>'
             + '<tr><td colspan="5">' + sl + ans + '</td></tr>';
          if(seen[j.id] && seen[j.id] !== j.status) reload = true;
          seen[j.id] = j.status;
        }
        h += '</table>';
      } else {
        h = '<p class="mut">__EMPTY__</p>';
      }
      box.innerHTML = h;
      if(reload) setTimeout(function(){ location.reload(); }, 700);
    }catch(e){}
  }
  pollQwen();
  setInterval(pollQwen, 2500);
})();
"""


def _ap_poll():
    tr = _i18n.tr
    return (AP_POLL_JS
            .replace("__TH_JOB__", tr("qwen.th_job"))
            .replace("__TH_GOAL__", tr("qwen.lbl_goal"))
            .replace("__TH_STATUS__", tr("qwen.th_status"))
            .replace("__TH_STEPS__", tr("qwen.th_steps"))
            .replace("__ST_RUNNING__", tr("qwen.st_ap_running"))
            .replace("__ST_DONE__", tr("qwen.st_ap_done"))
            .replace("__ST_STOPPED__", tr("qwen.st_ap_stopped"))
            .replace("__ST_ERROR__", tr("qwen.st_ap_error"))
            .replace("__BTN_STOP__", tr("qwen.btn_stop"))
            .replace("__STEPS_LBL__", tr("qwen.ap_steps_lbl"))
            .replace("__ANS_LBL__", tr("qwen.answer_lbl"))
            .replace("__BUDGET__", str(AUTOPILOT_MAX_STEPS))
            .replace("__EMPTY__", tr("qwen.runs_empty")))


# ============================== майстер ===========================
def _snippets(model, keyval):
    base = f"http://{HOST_IP}:{GW_PORT}"
    m = model or "(model)"
    k = keyval or "lh-..."
    curl = (
        f"curl {base}/v1/chat/completions \\\n"
        f'  -H "Authorization: Bearer {k}" \\\n'
        f'  -H "Content-Type: application/json" \\\n'
        f"""  -d '{{"model":"{m}","messages":[{{"role":"user","content":"hello"}}]}}'"""
    )
    python = (
        "from openai import OpenAI\n"
        f'client = OpenAI(base_url="{base}/v1", api_key="{k}")\n'
        f'r = client.chat.completions.create(model="{m}",\n'
        '    messages=[{"role": "user", "content": "hello"}])\n'
        "print(r.choices[0].message.content)"
    )
    codex = (
        "# ~/.codex/config.toml\n"
        f'model = "{m}"\n'
        'model_provider = "localhub"\n\n'
        "[model_providers.localhub]\n"
        'name = "LocalHub"\n'
        f'base_url = "{base}/v1"\n'
        'env_key = "LOCALHUB_API_KEY"\n\n'
        f"# cmd:  set LOCALHUB_API_KEY={k}\n"
        f"# bash: export LOCALHUB_API_KEY={k}\n"
        f'codex --model "{m}"'
    )
    claude = (
        "# cmd:\n"
        f"set ANTHROPIC_AUTH_TOKEN={k}\n"
        f"set ANTHROPIC_BASE_URL={base}\n"
        "# bash:\n"
        f"export ANTHROPIC_AUTH_TOKEN={k}\n"
        f"export ANTHROPIC_BASE_URL={base}\n"
        f'claude --model "{m}"'
    )
    return (("curl", curl), ("python", python), ("codex", codex), ("claude", claude))


# ============================== рендер ============================
def _note_from_query(q):
    def _val(key):
        # QueryParams.get() повертає str, dict-фикстури — список; підтримуємо обидва
        v = q.get(key)
        if v is None:
            return ""
        if isinstance(v, (list, tuple)):
            return str(v[0]) if v else ""
        return str(v)
    ok = _val("ok")
    err = _val("err")
    if ok:
        key = f"qwen.note_{ok}"
        txt = _i18n.tr(key)
        return f"<p class='mut'>{e(txt)}</p>" if txt != key else ""
    if err:
        key = f"qwen.err_{err}"
        txt = _i18n.tr(key)
        if txt == key:
            txt = err
        return f"<p class='mut' style='color:#f0d4d2'>{e(txt)}</p>"
    return ""


def _result_html(answer, trace):
    tr = _i18n.tr
    rows = "".join(
        f"<tr><td>{i + 1}</td><td><code>{e(t['tool'])}</code></td>"
        f"<td>{e(t['args'])}</td><td>{e(t['res'])}</td></tr>"
        for i, t in enumerate(trace))
    trace_tbl = ""
    if rows:
        trace_tbl = (f"<p class='mut' style='margin-top:10px'>{e(tr('qwen.trace_lbl'))}</p>"
                     f"<table><tr><th>#</th><th>{e(tr('qwen.th_tool'))}</th>"
                     f"<th>{e(tr('qwen.th_args'))}</th>"
                     f"<th>{e(tr('qwen.th_result'))}</th></tr>{rows}</table>")
    return (f"<div class='card'><p class='mut'>{e(tr('qwen.answer_lbl'))}</p>"
            f"<pre>{e(answer)}</pre>{trace_tbl}</div>")


def _render(note="", result_html=""):
    tr = _i18n.tr
    st = _state()
    models = _model_names()
    qwen_models = [m for m in models if "qwen" in m.lower()]
    tags_up = ollama_models_cached(ttl=10) is not None
    ver = ""
    if tags_up:
        ver = str((ollama_api("/api/version", timeout=4) or {}).get("version", ""))
    ollama_old = bool(qwen_models and ver and _ver_tuple(ver) < (0, 40, 21))

    # --- стан стеку ---
    def _badge(up):
        cls = "badge ok" if up else "badge bad"
        txt = tr("qwen.st_up") if up else tr("qwen.st_down")
        return f"<span class='{cls}'>{e(txt)}</span>"

    ver_html = f" <span class='mut'>{e(ver)}</span>" if ver else ""
    stack_rows = (
        f"<tr><td>{e(tr('qwen.kv_ollama'))}</td>"
        f"<td>{_badge(tags_up)}{ver_html}</td></tr>"
        f"<tr><td>{e(tr('qwen.kv_models'))}</td><td>{len(qwen_models)}"
        + (f" <span class='mut'>({e(', '.join(qwen_models[:3]))})</span>"
           if qwen_models else "") + "</td></tr>")
    gw_up = gw_running()
    stack_rows += (f"<tr><td>{e(tr('qwen.kv_gateway'))}</td>"
                   f"<td>{_badge(gw_up)} <a href='/apigw'>{e(tr('nav.apigw'))}</a></td></tr>")
    gkeys = _gw_keys()
    stack_rows += (f"<tr><td>{e(tr('qwen.kv_keys'))}</td>"
                   f"<td>{len(gkeys)} <a href='/apigw'>{e(tr('nav.apigw'))}</a></td></tr>")
    stack_note = ""
    if tags_up and not qwen_models:
        stack_note = f"<p class='mut'>{e(tr('qwen.note_no_qwen'))}</p>"
    elif ollama_old:
        stack_note = f"<p class='mut' style='color:#d8b866'>{e(tr('qwen.note_ollama_old'))}</p>"
    stack_card = (f"<div class='card'><table>{stack_rows}</table>{stack_note}</div>")

    # --- модель агента + запуск ---
    cur = str(st.get("model") or "")
    opts = "".join(f"<option value='{e(m)}'{' selected' if m == cur else ''}>{e(m)}</option>"
                   for m in models)
    if not opts:
        opts = f"<option value=''>{e(tr('qwen.note_no_qwen'))}</option>"
    model_card = (
        f"<div class='card'><form method='post' action='/qwen/model' "
        f"style='display:flex;gap:10px;flex-wrap:wrap;align-items:center'>"
        f"<label>{e(tr('qwen.lbl_model'))} <select name='model'>{opts}</select></label>"
        f"<button>{e(tr('qwen.btn_save'))}</button></form></div>")

    # --- інструменти ---
    net_up = _net_up()
    tool_rows = ""
    for t in TOOLS:
        need = tr("qwen.req_server") if t["need"] == "srv" else tr("qwen.req_net")
        if t["need"] == "srv" or net_up:
            status = f"<span class='badge ok'>{e(tr('qwen.st_ready'))}</span>"
        else:
            status = f"<span class='badge warn'>{e(tr('qwen.st_need_net'))}</span>"
        tool_rows += (f"<tr><td><code>{e(t['id'])}</code></td>"
                      f"<td>{e(tr(t['desc']))}</td><td>{e(need)}</td>"
                      f"<td>{status}</td></tr>")
    tools_card = (f"<div class='card'><table><tr><th>{e(tr('qwen.th_tool'))}</th>"
                  f"<th>{e(tr('qwen.th_desc'))}</th>"
                  f"<th>{e(tr('qwen.th_need'))}</th>"
                  f"<th>{e(tr('qwen.th_status'))}</th></tr>{tool_rows}</table></div>")

    # --- запуск ---
    tool_chks = "".join(
        f"<label style='display:flex;gap:6px;align-items:center'>"
        f"<input type='checkbox' name='tools' value='{e(t['id'])}' checked> "
        f"<code>{e(t['id'])}</code></label>" for t in TOOLS)
    run_card = (
        f"<div class='card'>"
        f"<form method='post' action='/qwen/run'>"
        f"<p>{e(tr('qwen.lbl_prompt'))}: <textarea name='prompt' rows='4' "
        f"style='width:100%' placeholder='{e(tr('qwen.ph_prompt'))}' required></textarea></p>"
        f"<p style='display:flex;gap:12px;flex-wrap:wrap;align-items:center'>"
        f"<label>{e(tr('qwen.lbl_model'))} <select name='model'>{opts}</select></label>"
        f"<span>{e(tr('qwen.chk_tools'))}:</span>{tool_chks}"
        f"<button>{e(tr('qwen.btn_run'))}</button></p>"
        f"</form>"
        f"<p class='mut' style='font-size:12px'>{e(tr('qwen.note_run_slow'))}</p></div>")

    # --- автопілот ---
    improve_on = bool(st.get("improve"))
    ap_card = (
        f"<div class='card'>"
        f"<p class='mut'>{e(tr('qwen.improve_hint'))}</p>"
        f"<form method='post' action='/qwen/autopilot'>"
        f"<p>{e(tr('qwen.lbl_goal'))}: <textarea name='goal' rows='3' "
        f"style='width:100%' required></textarea></p>"
        f"<p style='display:flex;gap:12px;flex-wrap:wrap;align-items:center'>"
        f"<label>{e(tr('qwen.lbl_model'))} <select name='model'>{opts}</select></label>"
        f"<label style='display:flex;gap:6px;align-items:center'>"
        f"<input type='checkbox' name='improve' value='1'"
        f"{' checked' if improve_on else ''}> {e(tr('qwen.chk_improve'))}</label>"
        f"<button>{e(tr('qwen.btn_start_ap'))}</button></p>"
        f"</form>"
        f"<div id='qjobs' style='margin-top:10px'>{_ap_jobs_html()}</div>"
        f"</div>")

    # --- історія ---
    runs = _runs()
    run_rows = "".join(
        f"<tr><td>{e(str(r.get('t', '')))}</td><td>{e(str(r.get('q', ''))[:120])}</td>"
        f"<td>{e(str(r.get('a', ''))[:200])}</td><td>{e(str(r.get('steps', '')))}</td></tr>"
        for r in runs)
    if not run_rows:
        run_rows = f"<tr><td colspan=4 class='mut'>{e(tr('qwen.runs_empty'))}</td></tr>"
    hist_card = (f"<div class='card'><table><tr><th>{e(tr('qwen.th_when'))}</th>"
                 f"<th>{e(tr('qwen.th_q'))}</th><th>{e(tr('qwen.th_a'))}</th>"
                 f"<th>{e(tr('qwen.th_steps'))}</th></tr>{run_rows}</table></div>")

    # --- ключі ---
    key_rows = ""
    for name in sorted((st.get("keys") or {})):
        val = str((st.get("keys") or {})[name])
        masked = val[:4] + "…" if len(val) > 4 else val
        key_rows += (f"<tr><td><code>{e(name)}</code></td><td><code>{e(masked)}</code></td>"
                     f"<td><form class='inline' method='post' action='/qwen/key/del'>"
                     f"<input type='hidden' name='kname' value='{e(name)}'>"
                     f"<button class='danger'>{e(tr('ui.delete'))}</button></form></td></tr>")
    if not key_rows:
        key_rows = f"<tr><td colspan=3 class='mut'>{e(tr('qwen.note_no_keys'))}</td></tr>"
    keys_card = (
        f"<div class='card'>"
        f"<form method='post' action='/qwen/key/add' "
        f"style='display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:10px'>"
        f"<input name='kname' placeholder='{e(tr('qwen.lbl_kname'))}' "
        f"pattern='[a-z0-9_.-]+' required style='width:180px'>"
        f"<input name='kvalue' placeholder='{e(tr('qwen.lbl_kvalue'))}' required "
        f"style='width:260px'>"
        f"<button>{e(tr('qwen.btn_add_key'))}</button></form>"
        f"<table><tr><th>{e(tr('qwen.th_name'))}</th><th>{e(tr('qwen.lbl_kvalue'))}</th>"
        f"<th></th></tr>{key_rows}</table></div>")

    # --- системний промпт ---
    prompt_card = (
        f"<div class='card'><form method='post' action='/qwen/prompt'>"
        f"<p>{e(tr('qwen.lbl_agent_prompt'))}:</p>"
        f"<textarea name='prompt' rows='6' style='width:100%'>{e(st.get('prompt') or AGENT_PROMPT_DEFAULT)}</textarea>"
        f"<p style='margin-top:10px'><button>{e(tr('qwen.btn_save'))}</button></p>"
        f"</form></div>")

    # --- майстер підключення ---
    gk = gkeys[0]["key"] if gkeys else ""
    snip_model = cur or (qwen_models[0] if qwen_models else "")
    snips = _snippets(snip_model, gk)
    conn_map = {"curl": "qwen.conn_curl", "python": "qwen.conn_python",
                "codex": "qwen.conn_codex", "claude": "qwen.conn_claude"}
    conn_cards = ""
    for (sid, body) in snips:
        conn_cards += (f"<p style='margin-top:12px'><b>{e(tr(conn_map[sid]))}</b></p>"
                       f"<pre>{e(body)}</pre>")
    conn_note = ""
    if not gkeys:
        conn_note = f"<p class='mut'>{e(tr('qwen.note_no_gwkey'))}</p>"
    conn_card = (f"<div class='card'><p>{e(tr('qwen.conn_p'))}</p>{conn_note}"
                 f"{conn_cards}</div>")

    body = f"""
{note}
<p class='mut'>{e(tr('qwen.sub'))}</p>
<h2>{e(tr('qwen.h2_stack'))}</h2>
{stack_card}
<h2>{e(tr('qwen.lbl_model'))}</h2>
{model_card}
<h2>{e(tr('qwen.th_tool'))}</h2>
{tools_card}
<h2>{e(tr('qwen.lbl_prompt'))}</h2>
{run_card}
{result_html}
<h2>{e(tr('qwen.h2_autopilot'))}</h2>
{ap_card}
<h2>{e(tr('qwen.h2_runs'))}</h2>
{hist_card}
<h2>{e(tr('qwen.h2_keys'))}</h2>
{keys_card}
<h2>{e(tr('qwen.lbl_agent_prompt'))}</h2>
{prompt_card}
<h2>{e(tr('qwen.conn_codex'))} / Claude / OpenAI</h2>
{conn_card}
<script>{_ap_poll()}</script>
"""
    return page(tr("nav.qwen"), body, active="/qwen")


@router.get("/qwen", response_class=HTMLResponse)
def qwen_page(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    return _render(note=_note_from_query(req.query_params))


@router.post("/qwen/model")
def qwen_set_model(req: Request, model: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    st = _state()
    st["model"] = model.strip()[:120]
    _save_state(st)
    audit("qwen_model_set", st["model"])
    return RedirectResponse("/qwen?ok=model", 303)


@router.post("/qwen/prompt")
def qwen_set_prompt(req: Request, prompt: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    st = _state()
    st["prompt"] = prompt.strip()[:4000]
    _save_state(st)
    audit("qwen_prompt_set", f"{len(st['prompt'])} chars")
    return RedirectResponse("/qwen?ok=prompt", 303)


@router.post("/qwen/key/add")
def qwen_key_add(req: Request, kname: str = Form(""), kvalue: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    name = re.sub(r"[^a-z0-9_.-]+", "-", kname.strip().lower())[:40].strip("-")
    if not name:
        return RedirectResponse("/qwen?err=bad_key", 303)
    st = _state()
    st["keys"][name] = kvalue.strip()[:200]
    _save_state(st)
    audit("qwen_key_add", name)
    return RedirectResponse("/qwen?ok=key_saved", 303)


@router.post("/qwen/key/del")
def qwen_key_del(req: Request, kname: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    st = _state()
    if (st.get("keys") or {}).pop(kname.strip(), None) is not None:
        _save_state(st)
        audit("qwen_key_del", kname.strip())
    return RedirectResponse("/qwen?ok=key_del", 303)


@router.post("/qwen/run", response_class=HTMLResponse)
def qwen_run(req: Request, prompt: str = Form(""), model: str = Form(""),
             tools: list[str] | None = Form(None)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    st = _state()
    model = (model or st.get("model") or "").strip()
    prompt = prompt.strip()[:2000]
    enabled = [t for t in (tools or []) if t in _EXEC]
    if not prompt:
        return RedirectResponse("/qwen?err=no_prompt", 303)
    if not model:
        return RedirectResponse("/qwen?err=no_model", 303)
    sys_prompt = (st.get("prompt") or "").strip() or AGENT_PROMPT_DEFAULT
    answer, trace, err = _run_agent(model, prompt, sys_prompt, enabled)
    if err and not trace:
        return RedirectResponse(f"/qwen?err={err}", 303)
    _append_run({"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "model": model, "q": prompt[:300], "a": (answer or "")[:600],
                 "steps": len(trace)})
    audit("qwen_run", f"{model}: {len(trace)} steps, {len(answer or '')} chars")
    note = ""
    if err:                      # часткова петля: показуємо і трасу, і помилку
        key = f"qwen.err_{err}"
        txt = _i18n.tr(key)
        note = ("<p class='mut' style='color:#f0d4d2'>"
                f"{e(txt if txt != key else err)}</p>")
    return _render(note=note, result_html=_result_html(answer, trace))


@router.get("/qwen/jobs")
def qwen_jobs(req: Request):
    if not session_ok(req):
        return JSONResponse({"jobs": {}}, status_code=401)
    with _JOBS_LOCK:
        return JSONResponse({"jobs": {k: _ap_job_json(v)
                                      for k, v in JOBS.items()}})


@router.post("/qwen/autopilot", response_class=HTMLResponse)
def qwen_autopilot(req: Request, goal: str = Form(""), model: str = Form(""),
                   improve: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    st = _state()
    model = (model or st.get("model") or "").strip()
    goal = goal.strip()[:2000]
    if not goal:
        return RedirectResponse("/qwen?err=no_goal", 303)
    if not model:
        return RedirectResponse("/qwen?err=no_model", 303)
    improve_on = bool(improve and improve != "0")
    st["improve"] = improve_on
    _save_state(st)
    with _JOBS_LOCK:
        _JOB_SEQ[0] += 1
        jid = f"ap{_JOB_SEQ[0]}"
        job = {"id": jid, "goal": goal, "model": model, "improve": improve_on,
               "sys_prompt": (st.get("prompt") or "").strip(),
               "status": "running", "steps": [], "answer": "", "err": "",
               "t0": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "t_end": "", "stop": threading.Event()}
        JOBS[jid] = job
    threading.Thread(target=_ap_loop, args=(job,), daemon=True).start()
    audit("qwen_autopilot_start", f"{jid}: {model}, goal={goal[:80]}")
    return RedirectResponse("/qwen?ok=ap_started", 303)


@router.post("/qwen/autopilot-stop", response_class=HTMLResponse)
def qwen_autopilot_stop(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    with _JOBS_LOCK:
        job = JOBS.get(id.strip())
        if job is not None:
            job["stop"].set()
    audit("qwen_autopilot_stop", id.strip()[:40])
    return RedirectResponse("/qwen?ok=ap_stop", 303)