#!/usr/bin/env python3
"""LocalHub v2 — повноцінний чат з локальними LLM (Ollama): NDJSON-стрімінг,
пресети системних промптів, історія розмов у JSON, бічна панель розмов."""
import json, re, threading, time, uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import (HTMLResponse, JSONResponse, RedirectResponse,
                               StreamingResponse)

from common import DATA, OLLAMA, audit, e, head, ollama_api, page, read_json_compat, session_ok, set_ip

import i18n as _i18n

_i18n.register('chat', {
    'unavailable_model': {'uk': '{model} (недоступна для чату)', 'en': '{model} (unavailable for chat)',
        'zh': '{model}（无法用于聊天）', 'hi': '{model} (चैट के लिए उपलब्ध नहीं)',
        'es': '{model} (no disponible para chat)', 'fr': '{model} (indisponible pour le chat)',
        'ar': '{model} (غير متاح للدردشة)', 'pt': '{model} (indisponível para chat)',
        'de': '{model} (für Chat nicht verfügbar)', 'ja': '{model}（チャットに利用できません）'},
    'no_chat_models': {'uk': 'Немає моделей із підтримкою чату', 'en': 'No chat-capable models',
        'zh': '没有支持聊天的模型', 'hi': 'चैट-सक्षम मॉडल नहीं हैं', 'es': 'No hay modelos compatibles con chat',
        'fr': 'Aucun modèle compatible avec le chat', 'ar': 'لا توجد نماذج تدعم الدردشة',
        'pt': 'Sem modelos compatíveis com chat', 'de': 'Keine chatfähigen Modelle', 'ja': 'チャット対応モデルがありません'},
    'owui': {'uk': 'Open WebUI — повний чат', 'en': 'Open WebUI — full chat',
        'zh': 'Open WebUI — 完整聊天', 'hi': 'Open WebUI — पूर्ण चैट', 'es': 'Open WebUI — chat completo',
        'fr': 'Open WebUI — chat complet', 'ar': 'Open WebUI — دردشة كاملة',
        'pt': 'Open WebUI — chat completo', 'de': 'Open WebUI — voller Chat', 'ja': 'Open WebUI — フルチャット'},
})
_CAP_CACHE = {}
_CAP_LOCK = threading.Lock()


def _can_chat(model):
    """Use Ollama capabilities; support older servers without that field."""
    name = model.get('name', '')
    key = (OLLAMA, name, model.get('digest'), model.get('modified_at'))
    with _CAP_LOCK:
        cached = _CAP_CACHE.get(key)
    if cached and time.monotonic() - cached[0] < 60:
        return cached[1]
    info = model
    if not isinstance(info.get('capabilities'), list):
        info = ollama_api('/api/show', 'POST', {'model': name}, timeout=2) or {}
    capabilities = info.get('capabilities')
    if isinstance(capabilities, list):
        supported = 'completion' in capabilities
    else:
        family = str((info.get('details') or model.get('details') or {}).get('family', '')).lower()
        pooling = any(str(k).endswith('.pooling_type') for k in (info.get('model_info') or {}))
        supported = not (pooling or 'bert' in family or re.search(r'embed|rerank', name, re.I))
    with _CAP_LOCK:
        if len(_CAP_CACHE) >= 512:
            _CAP_CACHE.clear()
        _CAP_CACHE[key] = (time.monotonic(), bool(supported))
    return bool(supported)


def chat_models():
    tags = ollama_api('/api/tags', timeout=2) or {}
    installed = [m for m in tags.get('models', []) if isinstance(m, dict) and m.get('name')]
    with ThreadPoolExecutor(max_workers=6) as pool:
        supported = list(pool.map(_can_chat, installed))
    eligible = [m for m, ok in zip(installed, supported) if ok]
    return [str(m['name']) for m in sorted(eligible, key=lambda m: (int(m.get('size') or 0), str(m['name'])))]

# ---------- i18n: ключі модуля chat (реєстрація на рівні імпорту) ----------
# Не мігрується свідомо: системні промпти/назви DEFAULT_PRESETS (сіда
# chat_presets.json), текстові константи всередині <script>, значення
# {"error": ...} у JSON-відповідях, дефолтна назва «Розмова» в історії.
_i18n.register("chat", {
    "page": {"uk": "Чат", "en": "Chat", "zh": "聊天", "hi": "चैट",
             "es": "Chat", "fr": "Chat", "ar": "الدردشة", "pt": "Chat",
             "de": "Chat", "ja": "チャット"},
    "sub": {"uk": "Розмова з локальними моделями Ollama. Відповіді стрімляться в реальному часі.",
            "en": "Conversation with local Ollama models. Replies stream in real time.",
            "zh": "与本地 Ollama 模型对话。回复实时流式输出。",
            "hi": "स्थानीय Ollama मॉडलों से बातचीत। उत्तर वास्तविक समय में स्ट्रीम होते हैं।",
            "es": "Conversación con modelos locales de Ollama. Las respuestas llegan en tiempo real.",
            "fr": "Conversation avec des modèles Ollama locaux. Les réponses arrivent en temps réel.",
            "ar": "محادثة مع نماذج Ollama المحلية. تُبَث الردود في الوقت الفعلي.",
            "pt": "Conversa com modelos locais do Ollama. As respostas chegam em tempo real.",
            "de": "Gespräch mit lokalen Ollama-Modellen. Antworten werden in Echtzeit gestreamt.",
            "ja": "ローカルのOllamaモデルとの会話。応答はリアルタイムでストリーミングされます。"},
    "presets_page": {"uk": "Пресети чату", "en": "Chat presets", "zh": "聊天预设",
                     "hi": "चैट प्रीसेट", "es": "Preajustes de chat",
                     "fr": "Préréglages du chat", "ar": "إعدادات الدردشة المسبقة",
                     "pt": "Predefinições do chat", "de": "Chat-Presets",
                     "ja": "チャットプリセット"},
    "presets_sub": {"uk": "Готові профілі: системний промпт, модель і температура.",
                    "en": "Ready-made profiles: system prompt, model and temperature.",
                    "zh": "现成的配置文件：系统提示词、模型和温度。",
                    "hi": "तैयार प्रोफ़ाइल: सिस्टम प्रॉम्प्ट, मॉडल और तापमान।",
                    "es": "Perfiles listos: prompt del sistema, modelo y temperatura.",
                    "fr": "Profils prêts : prompt système, modèle et température.",
                    "ar": "ملفات تعريف جاهزة: موجه النظام، النموذج ودرجة الحرارة.",
                    "pt": "Perfis prontos: prompt de sistema, modelo e temperatura.",
                    "de": "Fertige Profile: System-Prompt, Modell und Temperatur.",
                    "ja": "すぐ使えるプロファイル：システムプロンプト、モデル、温度。"},
    "confirm_del_conv": {"uk": "Видалити цю розмову?", "en": "Delete this conversation?",
                         "zh": "删除此对话？", "hi": "यह बातचीत हटाएँ?",
                         "es": "¿Eliminar esta conversación?", "fr": "Supprimer cette conversation ?",
                         "ar": "حذف هذه المحادثة؟", "pt": "Eliminar esta conversa?",
                         "de": "Diese Unterhaltung löschen?", "ja": "この会話を削除しますか？"},
    "conv_count": {"uk": "Розмов: {n} / {max}", "en": "Conversations: {n} / {max}",
                   "zh": "对话：{n} / {max}", "hi": "बातचीत: {n} / {max}",
                   "es": "Conversaciones: {n} / {max}", "fr": "Conversations : {n} / {max}",
                   "ar": "المحادثات: {n} / {max}", "pt": "Conversas: {n} / {max}",
                   "de": "Unterhaltungen: {n} / {max}", "ja": "会話: {n} / {max}"},
    "empty_convs": {"uk": "Поки немає розмов.", "en": "No conversations yet.",
                    "zh": "还没有对话。", "hi": "अभी कोई बातचीत नहीं है।",
                    "es": "Aún no hay conversaciones.", "fr": "Pas encore de conversations.",
                    "ar": "لا توجد محادثات بعد.", "pt": "Ainda não há conversas.",
                    "de": "Noch keine Unterhaltungen.", "ja": "まだ会話はありません。"},
    "new_conv": {"uk": "＋ Нова розмова", "en": "＋ New conversation", "zh": "＋ 新对话",
                 "hi": "＋ नई बातचीत", "es": "＋ Nueva conversación",
                 "fr": "＋ Nouvelle conversation", "ar": "＋ محادثة جديدة",
                 "pt": "＋ Nova conversa", "de": "＋ Neue Unterhaltung",
                 "ja": "＋ 新しい会話"},
    "link_presets": {"uk": "Пресети", "en": "Presets", "zh": "预设", "hi": "प्रीसेट",
                     "es": "Preajustes", "fr": "Préréglages", "ar": "الإعدادات المسبقة",
                     "pt": "Predefinições", "de": "Presets", "ja": "プリセット"},
    "model_not_installed": {"uk": "{model} (не встановлена)", "en": "{model} (not installed)",
                            "zh": "{model}（未安装）", "hi": "{model} (इंस्टॉल नहीं है)",
                            "es": "{model} (no instalado)", "fr": "{model} (non installé)",
                            "ar": "{model} (غير مثبت)", "pt": "{model} (não instalado)",
                            "de": "{model} (nicht installiert)", "ja": "{model}（未インストール）"},
    "no_models": {"uk": "— немає моделей —", "en": "— no models —", "zh": "— 没有模型 —",
                  "hi": "— कोई मॉडल नहीं —", "es": "— no hay modelos —",
                  "fr": "— aucun modèle —", "ar": "— لا توجد نماذج —",
                  "pt": "— sem modelos —", "de": "— keine Modelle —",
                  "ja": "— モデルなし —"},
    "no_preset": {"uk": "— без пресету —", "en": "— no preset —", "zh": "— 无预设 —",
                  "hi": "— कोई प्रीसेट नहीं —", "es": "— sin preajuste —",
                  "fr": "— sans préréglage —", "ar": "— بدون إعداد مسبق —",
                  "pt": "— sem predefinição —", "de": "— ohne Preset —",
                  "ja": "— プリセットなし —"},
    "sys_label": {"uk": "Системний промпт:", "en": "System prompt:", "zh": "系统提示词：",
                  "hi": "सिस्टम प्रॉम्प्ट:", "es": "Prompt del sistema:",
                  "fr": "Prompt système :", "ar": "موجه النظام:",
                  "pt": "Prompt de sistema:", "de": "System-Prompt:",
                  "ja": "システムプロンプト："},
    "you": {"uk": "Ви", "en": "You", "zh": "你", "hi": "आप",
            "es": "Tú", "fr": "Vous", "ar": "أنت", "pt": "Você",
            "de": "Du", "ja": "あなた"},
    "assistant": {"uk": "Асистент", "en": "Assistant", "zh": "助手", "hi": "सहायक",
                  "es": "Asistente", "fr": "Assistant", "ar": "مساعد",
                  "pt": "Assistente", "de": "Assistent", "ja": "アシスタント"},
    "coder": {"uk": "Кодер", "en": "Coder", "zh": "编程助手", "hi": "कोडर",
              "es": "Programador", "fr": "Codeur", "ar": "مبرمج",
              "pt": "Programador", "de": "Coder", "ja": "コーダー"},
    "reviewer": {"uk": "Рев'юер", "en": "Reviewer", "zh": "评审助手", "hi": "समीक्षक",
                 "es": "Revisor", "fr": "Réviseur", "ar": "مراجع",
                 "pt": "Revisor", "de": "Reviewer", "ja": "レビュアー"},
    "translator": {"uk": "Перекладач", "en": "Translator", "zh": "翻译助手", "hi": "अनुवादक",
                   "es": "Traductor", "fr": "Traducteur", "ar": "مترجم",
                   "pt": "Tradutor", "de": "Übersetzer", "ja": "翻訳者"},
    "empty_start": {"uk": "Почніть розмову — повідомлення з'являться тут.",
                    "en": "Start a conversation — messages will appear here.",
                    "zh": "开始对话 — 消息将显示在这里。",
                    "hi": "बातचीत शुरू करें — संदेश यहाँ दिखाई देंगे।",
                    "es": "Comience la conversación — los mensajes aparecerán aquí.",
                    "fr": "Commencez la conversation — les messages apparaîtront ici.",
                    "ar": "ابدأ المحادثة — ستظهر الرسائل هنا.",
                    "pt": "Comece a conversa — as mensagens aparecerão aqui.",
                    "de": "Beginnen Sie eine Unterhaltung — Nachrichten erscheinen hier.",
                    "ja": "会話を始めましょう — メッセージはここに表示されます。"},
    "opened": {"uk": "Відкрито розмову «{title}» ·", "en": "Opened conversation «{title}» ·",
               "zh": "已打开对话「{title}」 ·", "hi": "बातचीत «{title}» खोली गई ·",
               "es": "Conversación abierta «{title}» ·", "fr": "Conversation ouverte « {title} » ·",
               "ar": "تم فتح المحادثة «{title}» ·", "pt": "Conversa aberta «{title}» ·",
               "de": "Unterhaltung „{title}“ geöffnet ·", "ja": "会話「{title}」を開きました ·"},
    "new_conv_link": {"uk": "Нова розмова", "en": "New conversation", "zh": "新对话",
                      "hi": "नई बातचीत", "es": "Nueva conversación",
                      "fr": "Nouvelle conversation", "ar": "محادثة جديدة",
                      "pt": "Nova conversa", "de": "Neue Unterhaltung",
                      "ja": "新しい会話"},
    "ph_title": {"uk": "Назва розмови (необовʼязково)", "en": "Conversation name (optional)",
                 "zh": "对话名称（可选）", "hi": "बातचीत का नाम (वैकल्पिक)",
                 "es": "Nombre de la conversación (opcional)",
                 "fr": "Nom de la conversation (facultatif)",
                 "ar": "اسم المحادثة (اختياري)", "pt": "Nome da conversa (opcional)",
                 "de": "Name der Unterhaltung (optional)", "ja": "会話名（任意）"},
    "ph_msg": {"uk": "Повідомлення… (Enter — надіслати, Shift+Enter — новий рядок)",
               "en": "Message… (Enter — send, Shift+Enter — new line)",
               "zh": "消息…（Enter — 发送，Shift+Enter — 换行）",
               "hi": "संदेश… (Enter — भेजें, Shift+Enter — नई पंक्ति)",
               "es": "Mensaje… (Enter — enviar, Shift+Enter — nueva línea)",
               "fr": "Message… (Entrée — envoyer, Maj+Entrée — nouvelle ligne)",
               "ar": "رسالة… (Enter — إرسال، Shift+Enter — سطر جديد)",
               "pt": "Mensagem… (Enter — enviar, Shift+Enter — nova linha)",
               "de": "Nachricht… (Enter — senden, Shift+Enter — neue Zeile)",
               "ja": "メッセージ…（Enter — 送信、Shift+Enter — 改行）"},
    "send": {"uk": "Надіслати", "en": "Send", "zh": "发送", "hi": "भेजें",
             "es": "Enviar", "fr": "Envoyer", "ar": "إرسال", "pt": "Enviar",
             "de": "Senden", "ja": "送信"},
    "hint_sys": {"uk": "Системний промпт обраного пресету додається першим повідомленням. Історія зберігається локально на сервері.",
                 "en": "The selected preset's system prompt is added as the first message. History is stored locally on the server.",
                 "zh": "所选预设的系统提示词将作为第一条消息添加。历史记录保存在服务器本地。",
                 "hi": "चुने गए प्रीसेट का सिस्टम प्रॉम्प्ट पहले संदेश के रूप में जोड़ा जाता है। इतिहास सर्वर पर स्थानीय रूप से सहेजा जाता है।",
                 "es": "El prompt del sistema del preajuste elegido se añade como primer mensaje. El historial se guarda localmente en el servidor.",
                 "fr": "Le prompt système du préréglage choisi est ajouté comme premier message. L'historique est stocké localement sur le serveur.",
                 "ar": "يُضاف موجه النظام للإعداد المسبق المختار كأول رسالة. يُحفظ السجل محليًا على الخادم.",
                 "pt": "O prompt de sistema da predefinição escolhida é adicionado como primeira mensagem. O histórico é guardado localmente no servidor.",
                 "de": "Der System-Prompt des gewählten Presets wird als erste Nachricht hinzugefügt. Der Verlauf wird lokal auf dem Server gespeichert.",
                 "ja": "選択したプリセットのシステムプロンプトが最初のメッセージとして追加されます。履歴はサーバー内にローカル保存されます。"},
    "untitled": {"uk": "Без назви", "en": "Untitled", "zh": "无标题", "hi": "शीर्षकहीन",
                 "es": "Sin título", "fr": "Sans titre", "ar": "بدون عنوان",
                 "pt": "Sem título", "de": "Ohne Titel", "ja": "無題"},
    "edit_preset": {"uk": "Редагувати пресет", "en": "Edit preset", "zh": "编辑预设",
                    "hi": "प्रीसेट संपादित करें", "es": "Editar preajuste",
                    "fr": "Modifier le préréglage", "ar": "تعديل الإعداد المسبق",
                    "pt": "Editar predefinição", "de": "Preset bearbeiten",
                    "ja": "プリセットを編集"},
    "new_preset": {"uk": "Новий пресет", "en": "New preset", "zh": "新建预设",
                   "hi": "नया प्रीसेट", "es": "Nuevo preajuste",
                   "fr": "Nouveau préréglage", "ar": "إعداد مسبق جديد",
                   "pt": "Nova predefinição", "de": "Neues Preset",
                   "ja": "新しいプリセット"},
    "ph_defmodel": {"uk": "Модель за замовчуванням (необовʼязково)",
                    "en": "Default model (optional)", "zh": "默认模型（可选）",
                    "hi": "डिफ़ॉल्ट मॉडल (वैकल्पिक)", "es": "Modelo por defecto (opcional)",
                    "fr": "Modèle par défaut (facultatif)", "ar": "النموذج الافتراضي (اختياري)",
                    "pt": "Modelo predefinido (opcional)", "de": "Standardmodell (optional)",
                    "ja": "デフォルトモデル（任意）"},
    "tip_temp": {"uk": "Температура 0–2 (менше — детермінованіше)",
                 "en": "Temperature 0–2 (lower — more deterministic)",
                 "zh": "温度 0–2（越低越确定）",
                 "hi": "तापमान 0–2 (कम — अधिक निश्चित)",
                 "es": "Temperatura 0–2 (menor — más determinista)",
                 "fr": "Température 0–2 (plus bas — plus déterministe)",
                 "ar": "درجة الحرارة 0–2 (أقل — أكثر تحديدًا)",
                 "pt": "Temperatura 0–2 (menor — mais determinístico)",
                 "de": "Temperatur 0–2 (niedriger — deterministischer)",
                 "ja": "温度 0–2（低いほど決定論的）"},
    "ph_sys": {"uk": "Системний промпт…", "en": "System prompt…", "zh": "系统提示词…",
               "hi": "सिस्टम प्रॉम्प्ट…", "es": "Prompt del sistema…",
               "fr": "Prompt système…", "ar": "موجه النظام…",
               "pt": "Prompt de sistema…", "de": "System-Prompt…",
               "ja": "システムプロンプト…"},
    "confirm_del_preset": {"uk": "Видалити цей пресет?", "en": "Delete this preset?",
                           "zh": "删除此预设？", "hi": "यह प्रीसेट हटाएँ?",
                           "es": "¿Eliminar este preajuste?", "fr": "Supprimer ce préréglage ?",
                           "ar": "حذف هذا الإعداد المسبق؟", "pt": "Eliminar esta predefinição?",
                           "de": "Dieses Preset löschen?", "ja": "このプリセットを削除しますか？"},
    "edit": {"uk": "Редагувати", "en": "Edit", "zh": "编辑", "hi": "संपादित करें",
             "es": "Editar", "fr": "Modifier", "ar": "تعديل", "pt": "Editar",
             "de": "Bearbeiten", "ja": "編集"},
    "th_model": {"uk": "Модель", "en": "Model", "zh": "模型", "hi": "मॉडल",
                 "es": "Modelo", "fr": "Modèle", "ar": "النموذج", "pt": "Modelo",
                 "de": "Modell", "ja": "モデル"},
    # JS-константи _CHAT_JS_TMPL (видимі користувачеві; підставляються
    # через _js_json у _chat_js_data, щоб не ламати JS-рядки лапками)
    "js_sys_label": {"uk": "Системний промпт: ", "en": "System prompt: ", "zh": "系统提示词：",
                     "hi": "सिस्टम प्रॉम्प्ट: ", "es": "Prompt de sistema: ", "fr": "Prompt système : ",
                     "ar": "موجه النظام: ", "pt": "Prompt de sistema: ", "de": "System-Prompt: ",
                     "ja": "システムプロンプト: "},
    "js_pick_model": {"uk": "Спочатку оберіть модель.", "en": "Pick a model first.",
                      "zh": "请先选择模型。", "hi": "पहले एक मॉडल चुनें।",
                      "es": "Elige primero un modelo.", "fr": "Choisissez d'abord un modèle.",
                      "ar": "اختر نموذجًا أولاً.", "pt": "Escolha primeiro um modelo.",
                      "de": "Wähle zuerst ein Modell.", "ja": "先にモデルを選択してください。"},
    "js_error_prefix": {"uk": "Помилка: ", "en": "Error: ", "zh": "错误：", "hi": "त्रुटि: ",
                        "es": "Error: ", "fr": "Erreur : ", "ar": "خطأ: ", "pt": "Erro: ",
                        "de": "Fehler: ", "ja": "エラー: "},
    "err_upstream": {"uk": "Помилка звернення до моделі. Спробуйте ще раз.",
                     "en": "Could not reach the model. Please try again.",
                     "zh": "无法连接模型，请重试。",
                     "hi": "मॉडल से संपर्क नहीं हो सका। कृपया पुनः प्रयास करें।",
                     "es": "No se pudo contactar el modelo. Inténtelo de nuevo.",
                     "fr": "Impossible de joindre le modèle. Veuillez réessayer.",
                     "ar": "تعذّر الاتصال بالنموذج. حاول مرة أخرى.",
                     "pt": "Não foi possível contactar o modelo. Tente novamente.",
                     "de": "Modell konnte nicht erreicht werden. Bitte versuchen Sie es erneut.",
                     "ja": "モデルに接続できませんでした。もう一度お試しください。"},
    "th_temp": {"uk": "Temp", "en": "Temp", "zh": "温度", "hi": "ताप",
                "es": "Temp", "fr": "Temp", "ar": "الحرارة", "pt": "Temp",
                "de": "Temp", "ja": "温度"},
    "th_sys": {"uk": "Системний промпт", "en": "System prompt", "zh": "系统提示词",
               "hi": "सिस्टम प्रॉम्प्ट", "es": "Prompt del sistema",
               "fr": "Prompt système", "ar": "موجه النظام",
               "pt": "Prompt de sistema", "de": "System-Prompt",
               "ja": "システムプロンプト"},
    "empty_presets": {"uk": "Пресетів немає — додайте перший.",
                      "en": "No presets yet — add the first one.",
                      "zh": "还没有预设 — 添加第一个。",
                      "hi": "अभी कोई प्रीसेट नहीं — पहला जोड़ें।",
                      "es": "Aún no hay preajustes — añada el primero.",
                      "fr": "Pas encore de préréglages — ajoutez le premier.",
                      "ar": "لا توجد إعدادات مسبقة — أضف الأول.",
                      "pt": "Ainda não há predefinições — adicione a primeira.",
                      "de": "Noch keine Presets — fügen Sie das erste hinzu.",
                      "ja": "プリセットはまだありません — 最初の1つを追加しましょう。"},
    "back_chat": {"uk": "До чату", "en": "Back to chat", "zh": "返回聊天", "hi": "चैट पर वापस",
                  "es": "Volver al chat", "fr": "Retour au chat", "ar": "العودة إلى الدردشة",
                  "pt": "Voltar ao chat", "de": "Zurück zum Chat", "ja": "チャットに戻る"},
    "h2_list": {"uk": "Список пресетів", "en": "Preset list", "zh": "预设列表",
                "hi": "प्रीसेट सूची", "es": "Lista de preajustes",
                "fr": "Liste des préréglages", "ar": "قائمة الإعدادات المسبقة",
                "pt": "Lista de predefinições", "de": "Preset-Liste",
                "ja": "プリセット一覧"},
})

router = APIRouter()

PRESETS_FILE = DATA / "chat_presets.json"
HISTORY_FILE = DATA / "chat_history.json"
HISTORY_LIMIT = 200          # ліміт збережених розмов (найстаріші видаляються)
MAX_MSGS = 120               # ліміт повідомлень в одному запиті/розмові
MAX_CONTENT = 32000          # ліміт символів на повідомлення
_LOCK = threading.Lock()

# Машинний маркер помилки стріму: сирі технічні деталі (urlopen, WinError) йдуть
# лише в аудит-лог, а у бульбашку чату фронт підставляє локалізований текст.
_ERR_UPSTREAM = "upstream_unavailable"
_ERR_LINE = (json.dumps({"error": _ERR_UPSTREAM}, ensure_ascii=False) + "\n").encode()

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

_DEFAULT_PRESET_IDS = {p["id"] for p in DEFAULT_PRESETS}


def _preset_display_name(p):
    """Мітка пресета в UI: заводські дефолти — переклад; користувацькі — як збережено.

    Системні промпти і користувацькі назви НЕ перекладаються (дані користувача);
    перекладаються лише видимі мітки чотирьох заводських пресетів (audit: D4).
    """
    pid = p.get("id") if isinstance(p, dict) else None
    if pid and pid in _DEFAULT_PRESET_IDS:
        return _i18n.tr("chat." + str(pid)) or p.get("name", "")
    return p.get("name", "")

CHAT_CSS = """
.chatwrap{display:flex;gap:14px;align-items:flex-start;flex-wrap:wrap}
.chatside{width:250px;flex-shrink:0}
.chatmain{flex:1;min-width:min(280px,100%)}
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
        lst = json.loads(read_json_compat(PRESETS_FILE))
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
    PRESETS_FILE.write_text(json.dumps(lst, ensure_ascii=False, indent=1), encoding="utf-8")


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
        lst = json.loads(read_json_compat(HISTORY_FILE))
        assert isinstance(lst, list)
    except Exception:
        return []
    out = []
    for c in lst:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        out.append({"id": str(c["id"])[:64],
                    "title": str(c.get("title") or _i18n.tr("chat.untitled"))[:80],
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
    HISTORY_FILE.write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")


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
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    presets = load_presets()
    if tab == "presets":
        return page(tr("chat.presets_page"), _presets_tab(presets, edit), "/chat")
    return page(tr("chat.page"), _chat_tab(req, presets, open), "/chat")


def _chat_tab(req, presets, open_id):
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    convs = load_history()
    conv = next((c for c in convs if c["id"] == open_id), None) if open_id else None
    models = chat_models()

    # --- бічна панель розмов ---
    items = ""
    for c in convs:
        title = c["title"]
        on = " convon" if conv and c["id"] == conv["id"] else ""
        short = title if len(title) <= 34 else title[:33] + "…"
        delbtn = (f"<form class='inline' method='post' action='/chat/delete' "
                  f"onsubmit=\"return confirm('{e(tr('chat.confirm_del_conv'))}')\">"
                  f"<input type='hidden' name='id' value='{e(c['id'])}'>"
                  f"<button class='danger' title='{e(tr('ui.delete'))}'>{e(tr('ui.delete'))}</button></form>")
        items += (f"<div class='convrow{on}'><a href='/chat?open={e(c['id'])}' "
                  f"title='{e(title)}'>{e(short)}</a>{delbtn}</div>")
    n_info = (f"<p class='mut' style='font-size:12px'>"
              f"{e(tr('chat.conv_count').format(n=len(convs), max=HISTORY_LIMIT))}</p>" if convs else "")
    empty = f"<p class='mut' style='font-size:12.5px'>{e(tr('chat.empty_convs'))}</p>"
    # Open WebUI: якщо контейнер живий — посилання на повноцінний чат поряд
    owui = ""
    try:
        from app_docker import containers_with_ports
        from common import HOST_IP as _OWUI_IP
        for _n, _p in containers_with_ports():
            if _n == "open-webui" and _p:
                owui = (f"<p style='margin:10px 0 0'><a href='http://{_OWUI_IP}:{_p}'"
                        f" target='_blank' rel='noopener'>{e(tr('chat.owui'))}</a></p>")
                break
    except Exception:
        pass
    sidebar = (f"<div class='card chatside'><a href='/chat' class='nav' "
               f"style='margin-bottom:10px'>{e(tr('chat.new_conv'))}</a>"
               f"{items or empty}{n_info}"
               f"<p style='margin:10px 0 0'><a href='/chat?tab=presets'>{e(tr('chat.link_presets'))}</a></p>"
               f"{owui}</div>")

    # --- селекти ---
    mopts = ""
    for m in models:
        sel = " selected" if conv and conv.get("model") == m else ""
        mopts += f"<option value='{e(m)}'{sel}>{e(m)}</option>"
    if conv and conv.get("model") and conv["model"] not in models:
        mopts += (f"<option value='' selected disabled>"
                  f"{e(tr('chat.unavailable_model').format(model=conv['model']))}</option>")
    if not mopts:
        mopts = f"<option value=''>{e(tr('chat.no_chat_models'))}</option>"
    popts = f"<option value=''>{e(tr('chat.no_preset'))}</option>"
    for p in presets:
        sel = " selected" if conv and conv.get("preset") == p["id"] else ""
        popts += f"<option value='{e(p['id'])}'{sel}>{e(_preset_display_name(p))}</option>"
    title_val = e(conv["title"]) if conv else ""

    msgs_html = ""
    sysnote = ""
    if conv:
        for m in conv["msgs"]:
            if m["role"] == "system":
                sysnote = (f"<div class='sysnote'><b>{e(tr('chat.sys_label'))}</b><br>{e(m['content'])}</div>")
            else:
                who = tr("chat.you") if m["role"] == "user" else (conv.get("model") or tr("chat.assistant"))
                msgs_html += _bubble(m["role"], m["content"], who)
    else:
        msgs_html = f"<p class='mut' id='chatph'>{e(tr('chat.empty_start'))}</p>"

    body = (head(tr("chat.page"), tr("chat.sub"))
            + (f"<div class='top-note'>{e(tr('chat.opened').format(title=conv['title']))} "
               f"<a href='/chat'>{e(tr('chat.new_conv_link'))}</a></div>" if conv else "")
            + f"<style>{CHAT_CSS}</style>"
            + f"<div class='chatwrap' style='margin-top:12px'>{sidebar}"
            + f"<div class='chatmain'>"
            + f"<div class='row' style='margin-bottom:10px'>"
            + f"<select id='model' style='min-width:210px'>{mopts}</select>"
            + f"<select id='preset' style='min-width:170px'>{popts}</select>"
            + f"<input id='title' placeholder='{e(tr('chat.ph_title'))}' maxlength='80' value='{title_val}' style='flex:1;min-width:160px'>"
            + f"</div><div id='sysbox'>{sysnote}</div>"
            + f"<div id='chatbox'>{msgs_html}</div>"
            + f"<form onsubmit='return false' style='display:flex;gap:8px;margin-top:10px;align-items:flex-end'>"
            + f"<textarea id='msginp' rows='3' placeholder='{e(tr('chat.ph_msg'))}' style='flex:1'></textarea>"
            + f"<button id='sendbtn' type='button'{' disabled' if not models else ''}>{e(tr('chat.send'))}</button></form>"
            + f"<p class='mut' style='font-size:12px;margin:8px 0 0'>{e(tr('chat.hint_sys'))}</p>"
            + f"</div></div>"
            + f"<script>{_chat_js_data(open_id if conv else '', conv['msgs'] if conv else [])}</script>")
    return body


_CHAT_JS_TMPL = r"""
const PRESETS = __PRESETS__;
let OPEN_ID = __OPEN_ID__;
const T_YOU = __JS_YOU__;
const T_BOT = __JS_BOT__;
const T_SYS = __JS_SYS__;
const T_PICK = __JS_PICK__;
const T_ERR = __JS_ERR__;
const T_UPSTREAM = __JS_UPSTREAM__;
let msgs = __MSGS__.filter(m => m.role !== 'system').map(m => ({role: m.role, content: m.content}));
const box = document.getElementById('chatbox');
const inp = document.getElementById('msginp');
const btn = document.getElementById('sendbtn');
const presel = document.getElementById('preset');
const modelsel = document.getElementById('model');
const titleinp = document.getElementById('title');
const sysbox = document.getElementById('sysbox');

function addMsg(role, text, who){
  const ph = document.getElementById('chatph');
  if(ph) ph.remove();
  const w = document.createElement('div');
  w.className = 'msg ' + (role === 'user' ? 'user' : 'bot');
  const wh = document.createElement('div'); wh.className = 'who';
  wh.textContent = who || (role === 'user' ? T_YOU : T_BOT);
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
    const b = document.createElement('b'); b.textContent = T_SYS;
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
  if(!model){ alert(T_PICK); return; }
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
    if(!resp.ok || !resp.body){
      if(resp.status===400){const detail=await resp.json();if(detail.error==='unsupported_model')throw new Error(T_PICK)}
      throw new Error('HTTP ' + resp.status);
    }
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
        if(obj.error){
          if(obj.error === 'upstream_unavailable'){
            const ue = new Error(T_UPSTREAM); ue.upstream = true; throw ue;
          }
          throw new Error(String(obj.error));
        }
        const t = obj.message && obj.message.content ? obj.message.content : '';
        if(t){ full += t; td.textContent += t; box.scrollTop = box.scrollHeight; }
      }
    }
  }catch(ex){
    td.textContent += (td.textContent ? '\n' : '') + (ex.upstream ? T_UPSTREAM : T_ERR + ex.message);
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


def _presets_for_js():
    """Пресети для JS: назви заводських дефолтів — перекладені (UI-мітки), решта як є."""
    out = []
    for p in load_presets():
        q = dict(p)
        q["name"] = _preset_display_name(p)
        out.append(q)
    return out


def _chat_js_data(open_id, msgs):
    js = _CHAT_JS_TMPL.replace("__PRESETS__", _js_json(_presets_for_js()))
    js = js.replace("__OPEN_ID__", _js_json(open_id or ""))
    js = js.replace("__MSGS__", _js_json(msgs if msgs else []))
    # видимі JS-повідомлення — перекладені (безпечний JSON -> валідні JS-рядки);
    # PRESETS/MSGS/промпти — користувацькі дані, НЕ перекладаються
    for name, key in (("YOU", "you"), ("BOT", "assistant"), ("SYS", "js_sys_label"),
                      ("PICK", "js_pick_model"), ("ERR", "js_error_prefix"),
                      ("UPSTREAM", "err_upstream")):
        js = js.replace("__JS_" + name + "__", _js_json(_i18n.tr("chat." + key)))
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
    if model not in chat_models():
        return JSONResponse({'error': 'unsupported_model'}, status_code=400)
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
                    if not line:
                        continue
                    try:  # фінальний рядок містить лічильники токенів
                        _d = json.loads(line)
                    except Exception:
                        _d = None
                    if isinstance(_d, dict) and _d.get("error"):
                        # помилка від Ollama: детал — в аудит, у бульбашку — маркер
                        audit("chat_upstream_error", str(_d["error"])[:300])
                        yield _ERR_LINE
                        continue
                    yield line + b"\n"
                    if isinstance(_d, dict) and _d.get("done"):
                        from app_usage import record_usage
                        record_usage(model, int(_d.get("prompt_eval_count", 0)),
                                     int(_d.get("eval_count", 0)))
        except Exception as ex:
            # транспортний збій: детал — в аудит, у бульбашку — маркер
            audit("chat_send_error", str(ex)[:300])
            yield _ERR_LINE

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
            hist = json.loads(read_json_compat(HISTORY_FILE))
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
            hist = json.loads(read_json_compat(HISTORY_FILE))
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
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    editing = next((p for p in presets if p["id"] == edit_id), None) if edit_id else None
    ev = lambda k: e(editing[k]) if editing else ""
    etemp = f"{editing['temp']:.1f}".rstrip("0").rstrip(".") if editing and editing["temp"] is not None else "0.7"
    cancel = f" <a href='/chat?tab=presets' style='margin-left:8px'>{e(tr('ui.cancel'))}</a>" if editing else ""
    form = (f"<div class='card'><h2 style='margin-top:0'>"
            f"{e(tr('chat.edit_preset') if editing else tr('chat.new_preset'))}</h2>"
            f"<form method='post' action='/chat/preset/save'>"
            f"<input type='hidden' name='id' value='{ev('id')}'>"
            f"<div class='row'><input name='name' placeholder='{e(tr('ui.name'))}' maxlength='60' required value='{ev('name')}' style='min-width:200px'>"
            f"<input name='model' placeholder='{e(tr('chat.ph_defmodel'))}' maxlength='120' value='{ev('model')}' style='min-width:220px'>"
            f"<input name='temp' type='number' step='0.1' min='0' max='2' placeholder='temp' value='{etemp}' data-tip='{e(tr('chat.tip_temp'))}' style='width:110px'>"
            f"</div><textarea name='system' rows='4' placeholder='{e(tr('chat.ph_sys'))}' style='margin-top:10px'>{ev('system')}</textarea>"
            f"<div style='margin-top:10px'><button>{e(tr('ui.save'))}</button>{cancel}</div></form></div>")
    rows = ""
    for p in presets:
        sys_prev = p["system"][:80] + ("…" if len(p["system"]) > 80 else "")
        delform = (f"<form class='inline' method='post' action='/chat/preset/delete' "
                   f"onsubmit=\"return confirm('{e(tr('chat.confirm_del_preset'))}')\">"
                   f"<input type='hidden' name='id' value='{e(p['id'])}'>"
                   f"<button class='danger'>{e(tr('ui.delete'))}</button></form>")
        rows += (f"<tr><td><b>{e(_preset_display_name(p))}</b></td><td>{e(p['model'] or '—')}</td>"
                 f"<td>{p['temp']}</td><td class='mut'>{e(sys_prev) or '—'}</td>"
                 f"<td><a href='/chat?tab=presets&edit={e(p['id'])}'>{e(tr('chat.edit'))}</a> {delform}</td></tr>")
    table = (f"<div class='card'><table><tr><th>{e(tr('ui.name'))}</th><th>{e(tr('chat.th_model'))}</th>"
             f"<th>{e(tr('chat.th_temp'))}</th><th>{e(tr('chat.th_sys'))}</th><th></th></tr>{rows}</table></div>"
             if rows else f"<p class='mut'>{e(tr('chat.empty_presets'))}</p>")
    return (head(tr("chat.presets_page"), tr("chat.presets_sub"))
            + f"<p style='margin:0 0 10px'><a href='/chat'>{e(tr('chat.back_chat'))}</a></p>" + form
            + f"<h2>{e(tr('chat.h2_list'))}</h2>" + table)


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
