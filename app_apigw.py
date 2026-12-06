#!/usr/bin/env python3
"""LocalHub v2 — API-шлюз для Ollama: API-ключі, квоти (запитів/хв),
проксі на 127.0.0.1:11434 (OpenAI-сумісний), лог запитів; сторінка /apigw.

Шлюз — окремий FastAPI-міні-апп в daemon-thread з uvicorn на 127.0.0.1:11435
(назовні не стирчить; при потребі можна опублікувати через caddy).
"""
import hmac, json, secrets, threading, time
from datetime import datetime, timedelta, timezone
from urllib.request import Request as _Req, urlopen as _urlopen

import uvicorn
from fastapi import APIRouter, FastAPI, Form, Request
from fastapi.responses import (HTMLResponse, JSONResponse, RedirectResponse,
                               Response, StreamingResponse)

import i18n as _i18n
from common import DATA, HOST_IP, OLLAMA, audit, e, head, ollama_api, page, session_ok, set_ip, tcp_up

# ---------- i18n: ключі модуля apigw (реєстрація на рівні імпорту) ----------
_i18n.register("apigw", {
    "title": {"uk": "API-шлюз", "en": "API gateway", "zh": "API网关", "hi": "API गेटवे",
              "es": "Pasarela API", "fr": "Passerelle API", "ar": "بوابة API",
              "pt": "Gateway de API", "de": "API-Gateway", "ja": "APIゲートウェイ"},
    "sub": {"uk": "Ключі доступу до Ollama з квотами: видай ключ, обмеж моделі та rate, дивись використання.",
            "en": "Access keys for Ollama with quotas: issue a key, restrict models and rate, watch usage.",
            "zh": "Ollama 访问密钥与配额：签发密钥、限制模型和速率、查看使用情况。",
            "hi": "कोटा के साथ Ollama एक्सेस कुंजियाँ: कुंजी जारी करें, मॉडल और दर सीमित करें, उपयोग देखें।",
            "es": "Claves de acceso a Ollama con cuotas: emite una clave, restringe modelos y tasa, consulta el uso.",
            "fr": "Clés d'accès à Ollama avec quotas : émettez une clé, restreignez les modèles et le débit, consultez l'utilisation.",
            "ar": "مفاتيح وصول إلى Ollama مع حصص: أصدر مفتاحًا، وقيّد النماذج والمعدل، وشاهد الاستخدام.",
            "pt": "Chaves de acesso ao Ollama com quotas: emita uma chave, restrinja modelos e taxa, veja a utilização.",
            "de": "Zugriffsschlüssel für Ollama mit Kontingenten: Schlüssel ausstellen, Modelle und Rate begrenzen, Nutzung ansehen.",
            "ja": "Ollamaへのアクセスキーとクォータ：キーを発行し、モデルとレートを制限し、使用状況を確認します。"},
    "note_new": {
        "uk": "Ключ <b>{name}</b> створено. Повний ключ (запиши зараз — більше не покажемо):<br><code style='font-size:15px;user-select:all'>{key}</code> <span class='mut'>Зберігай його в безпечному місці.</span>",
        "en": "Key <b>{name}</b> created. Full key (write it down now — it will not be shown again):<br><code style='font-size:15px;user-select:all'>{key}</code> <span class='mut'>Keep it in a safe place.</span>",
        "zh": "密钥 <b>{name}</b> 已创建。完整密钥（现在记下来——之后不再显示）：<br><code style='font-size:15px;user-select:all'>{key}</code> <span class='mut'>请妥善保管。</span>",
        "hi": "कुंजी <b>{name}</b> बनाई गई। पूरी कुंजी (अभी नोट करें — दोबारा नहीं दिखाएँगे):<br><code style='font-size:15px;user-select:all'>{key}</code> <span class='mut'>इसे सुरक्षित स्थान पर रखें।</span>",
        "es": "Clave <b>{name}</b> creada. Clave completa (anótala ahora — no la volveremos a mostrar):<br><code style='font-size:15px;user-select:all'>{key}</code> <span class='mut'>Guárdala en un lugar seguro.</span>",
        "fr": "Clé <b>{name}</b> créée. Clé complète (notez-la maintenant — elle ne sera plus affichée) :<br><code style='font-size:15px;user-select:all'>{key}</code> <span class='mut'>Conservez-la en lieu sûr.</span>",
        "ar": "تم إنشاء المفتاح <b>{name}</b>. المفتاح الكامل (دوّنه الآن — لن يُعرض مجددًا):<br><code style='font-size:15px;user-select:all'>{key}</code> <span class='mut'>احتفظ به في مكان آمن.</span>",
        "pt": "Chave <b>{name}</b> criada. Chave completa (anote-a agora — não será mostrada novamente):<br><code style='font-size:15px;user-select:all'>{key}</code> <span class='mut'>Guarde-a num lugar seguro.</span>",
        "de": "Schlüssel <b>{name}</b> erstellt. Voller Schlüssel (jetzt notieren — er wird nicht mehr angezeigt):<br><code style='font-size:15px;user-select:all'>{key}</code> <span class='mut'>Bewahre ihn an einem sicheren Ort auf.</span>",
        "ja": "キー <b>{name}</b> を作成しました。完全なキー（今すぐ記録してください。再度は表示されません）：<br><code style='font-size:15px;user-select:all'>{key}</code> <span class='mut'>安全な場所に保管してください。</span>"},
    "note_show": {
        "uk": "Повний ключ <b>{name}</b> <span class='mut'>(не закривай вікно з третіми особами; передавай лише довіреним):</span><br><code style='font-size:15px;user-select:all'>{key}</code>",
        "en": "Full key <b>{name}</b> <span class='mut'>(don't leave the window open in front of third parties; share it only with people you trust):</span><br><code style='font-size:15px;user-select:all'>{key}</code>",
        "zh": "完整密钥 <b>{name}</b> <span class='mut'>（不要在有第三方在场时开着窗口；只传给可信的人）：</span><br><code style='font-size:15px;user-select:all'>{key}</code>",
        "hi": "पूरी कुंजी <b>{name}</b> <span class='mut'>(तीसरे व्यक्तियों के सामने विंडो खुली न रखें; केवल भरोसेमंद लोगों को दें):</span><br><code style='font-size:15px;user-select:all'>{key}</code>",
        "es": "Clave completa <b>{name}</b> <span class='mut'>(no dejes la ventana abierta ante terceros; compártela solo con personas de confianza):</span><br><code style='font-size:15px;user-select:all'>{key}</code>",
        "fr": "Clé complète <b>{name}</b> <span class='mut'>(ne laissez pas la fenêtre ouverte devant des tiers ; ne la transmettez qu'aux personnes de confiance) :</span><br><code style='font-size:15px;user-select:all'>{key}</code>",
        "ar": "المفتاح الكامل <b>{name}</b> <span class='mut'>(لا تترك النافذة مفتوحة أمام الآخرين؛ تمرّره إلى الموثوقين فقط):</span><br><code style='font-size:15px;user-select:all'>{key}</code>",
        "pt": "Chave completa <b>{name}</b> <span class='mut'>(não deixe a janela aberta perante terceiros; transmita-a apenas a pessoas de confiança):</span><br><code style='font-size:15px;user-select:all'>{key}</code>",
        "de": "Voller Schlüssel <b>{name}</b> <span class='mut'>(Fenster nicht vor Dritten offen lassen; nur an Vertrauenspersonen weitergeben):</span><br><code style='font-size:15px;user-select:all'>{key}</code>",
        "ja": "完全なキー <b>{name}</b> <span class='mut'>（第三者の前でウィンドウを開いたままにしないでください。信頼できる相手にだけ渡してください）：</span><br><code style='font-size:15px;user-select:all'>{key}</code>"},
    "st_on": {"uk": "працює на {port}", "en": "running on {port}", "zh": "运行于 {port}",
              "hi": "{port} पर चल रहा है", "es": "funcionando en {port}", "fr": "actif sur {port}",
              "ar": "يعمل على {port}", "pt": "a funcionar em {port}", "de": "läuft auf {port}",
              "ja": "{port} で稼働中"},
    "st_off": {"uk": "зупинено", "en": "stopped", "zh": "已停止", "hi": "रुका हुआ",
               "es": "detenido", "fr": "arrêté", "ar": "متوقف", "pt": "parado",
               "de": "gestoppt", "ja": "停止中"},
    "en_on": {"uk": "увімкнено", "en": "enabled", "zh": "已启用", "hi": "सक्रिय",
              "es": "activado", "fr": "activé", "ar": "مُفعَّل", "pt": "ativado",
              "de": "aktiviert", "ja": "有効"},
    "en_off": {"uk": "вимкнено", "en": "disabled", "zh": "已停用", "hi": "निष्क्रिय",
               "es": "desactivado", "fr": "désactivé", "ar": "معطَّل", "pt": "desativado",
               "de": "deaktiviert", "ja": "無効"},
    "btn_gw_on": {"uk": "Увімкнути шлюз", "en": "Enable gateway", "zh": "启用网关", "hi": "गेटवे चालू करें",
                  "es": "Activar pasarela", "fr": "Activer la passerelle", "ar": "تشغيل البوابة",
                  "pt": "Ativar o gateway", "de": "Gateway aktivieren", "ja": "ゲートウェイを有効化"},
    "btn_gw_off": {"uk": "Вимкнути шлюз", "en": "Disable gateway", "zh": "停用网关", "hi": "गेटवे बंद करें",
                   "es": "Desactivar pasarela", "fr": "Désactiver la passerelle", "ar": "إيقاف البوابة",
                   "pt": "Desativar o gateway", "de": "Gateway deaktivieren", "ja": "ゲートウェイを無効化"},
    "all_models": {"uk": "всі моделі", "en": "all models", "zh": "所有模型", "hi": "सभी मॉडल",
                   "es": "todos los modelos", "fr": "tous les modèles", "ar": "جميع النماذج",
                   "pt": "todos os modelos", "de": "alle Modelle", "ja": "すべてのモデル"},
    "rpm_none": {"uk": "без ліміту", "en": "no limit", "zh": "无限制", "hi": "कोई सीमा नहीं",
                 "es": "sin límite", "fr": "sans limite", "ar": "بلا حد", "pt": "sem limite",
                 "de": "kein Limit", "ja": "制限なし"},
    "rpm_unit": {"uk": "{n} /хв", "en": "{n} /min", "zh": "{n} /分", "hi": "{n} /मिनट",
                 "es": "{n} /min", "fr": "{n} /min", "ar": "{n} /دقيقة", "pt": "{n} /min",
                 "de": "{n} /Min.", "ja": "{n} /分"},
    "k_on": {"uk": "активний", "en": "active", "zh": "活跃", "hi": "सक्रिय",
             "es": "activo", "fr": "actif", "ar": "نشط", "pt": "ativo",
             "de": "aktiv", "ja": "アクティブ"},
    "k_off": {"uk": "вимкнений", "en": "disabled", "zh": "已停用", "hi": "निष्क्रिय",
              "es": "desactivado", "fr": "désactivé", "ar": "معطَّل", "pt": "desativado",
              "de": "deaktiviert", "ja": "無効"},
    "confirm_show": {"uk": "Показати повний ключ? Не передавай його стороннім.",
                     "en": "Show the full key? Do not pass it to outsiders.",
                     "zh": "显示完整密钥？不要传给外人。",
                     "hi": "पूरी कुंजी दिखाएँ? इसे अजनबियों को न दें।",
                     "es": "¿Mostrar la clave completa? No la pases a extraños.",
                     "fr": "Afficher la clé complète ? Ne la transmettez pas à des inconnus.",
                     "ar": "إظهار المفتاح الكامل؟ لا تمرّره إلى الغرباء.",
                     "pt": "Mostrar a chave completa? Não a passe a estranhos.",
                     "de": "Vollen Schlüssel anzeigen? Nicht an Fremde weitergeben.",
                     "ja": "完全なキーを表示しますか？他人に渡さないでください。"},
    "confirm_delete": {"uk": "Видалити ключ? Клієнти з ним отримають 401.",
                       "en": "Delete the key? Clients using it will get 401.",
                       "zh": "删除该密钥？使用它的客户端将收到 401。",
                       "hi": "कुंजी हटाएँ? इसका उपयोग करने वाले क्लाइंट को 401 मिलेगा।",
                       "es": "¿Eliminar la clave? Los clientes que la usen recibirán 401.",
                       "fr": "Supprimer la clé ? Les clients qui l'utilisent recevront 401.",
                       "ar": "حذف المفتاح؟ سيتلقى العملاء الذين يستخدمونه 401.",
                       "pt": "Eliminar a chave? Os clientes que a usarem receberão 401.",
                       "de": "Schlüssel löschen? Clients damit erhalten dann 401.",
                       "ja": "キーを削除しますか？このキーを使うクライアントは401を受け取ります。"},
    "empty": {"uk": "Ключів ще немає — створи перший нижче.",
              "en": "No keys yet — create the first one below.",
              "zh": "还没有密钥——在下方创建第一个。",
              "hi": "अभी कोई कुंजी नहीं — नीचे पहली बनाएँ।",
              "es": "Aún no hay claves — crea la primera abajo.",
              "fr": "Aucune clé pour l'instant — créez la première ci-dessous.",
              "ar": "لا توجد مفاتيح بعد — أنشئ أول مفتاح أدناه.",
              "pt": "Ainda não há chaves — crie a primeira abaixo.",
              "de": "Noch keine Schlüssel — erstelle unten den ersten.",
              "ja": "キーはまだありません。下で最初のキーを作成してください。"},
    "ollama_none": {
        "uk": "Ollama недоступна — список моделей порожній (порожній вибір = всі моделі)",
        "en": "Ollama unavailable — the model list is empty (empty selection = all models)",
        "zh": "Ollama 不可用——模型列表为空（不选 = 所有模型）",
        "hi": "Ollama अनुपलब्ध — मॉडल सूची खाली है (कुछ न चुनना = सभी मॉडल)",
        "es": "Ollama no disponible — la lista de modelos está vacía (selección vacía = todos los modelos)",
        "fr": "Ollama indisponible — la liste des modèles est vide (sélection vide = tous les modèles)",
        "ar": "Ollama غير متاح — قائمة النماذج فارغة (اختيار فارغ = جميع النماذج)",
        "pt": "Ollama indisponível — a lista de modelos está vazia (seleção vazia = todos os modelos)",
        "de": "Ollama nicht erreichbar — die Modellliste ist leer (leere Auswahl = alle Modelle)",
        "ja": "Ollama に接続できません。モデル一覧は空です（未選択 = すべてのモデル）"},
    "stats_empty": {"uk": "Немає запитів за 24 год.",
                    "en": "No requests in the last 24 h.",
                    "zh": "24 小时内没有请求。",
                    "hi": "पिछले 24 घंटों में कोई अनुरोध नहीं।",
                    "es": "No hay peticiones en las últimas 24 h.",
                    "fr": "Aucune requête au cours des dernières 24 h.",
                    "ar": "لا توجد طلبات خلال آخر 24 ساعة.",
                    "pt": "Sem pedidos nas últimas 24 h.",
                    "de": "Keine Anfragen in den letzten 24 Std.",
                    "ja": "過去24時間のリクエストはありません。"},
    "no_data": {"uk": "Немає даних.", "en": "No data.", "zh": "暂无数据。", "hi": "कोई डेटा नहीं।",
                "es": "Sin datos.", "fr": "Aucune donnée.", "ar": "لا توجد بيانات.",
                "pt": "Sem dados.", "de": "Keine Daten.", "ja": "データはありません。"},
    "usage_h2": {"uk": "Як використати", "en": "How to use", "zh": "如何使用", "hi": "कैसे उपयोग करें",
                 "es": "Cómo usarlo", "fr": "Comment l'utiliser", "ar": "كيفية الاستخدام",
                 "pt": "Como utilizar", "de": "So wird es verwendet", "ja": "使い方"},
    "usage_p1": {
        "uk": "Шлюз на <code>127.0.0.1:11435</code> — доступ з LAN через <code>http://{ip}:{gw}</code> (опційно опублікуй через caddy з TLS).",
        "en": "The gateway runs on <code>127.0.0.1:11435</code> — access from the LAN via <code>http://{ip}:{gw}</code> (optionally publish it through caddy with TLS).",
        "zh": "网关运行在 <code>127.0.0.1:11435</code>——通过 <code>http://{ip}:{gw}</code> 从局域网访问（可选：通过带 TLS 的 caddy 发布）。",
        "hi": "गेटवे <code>127.0.0.1:11435</code> पर चलता है — LAN से <code>http://{ip}:{gw}</code> के ज़रिए एक्सेस (चाहें तो TLS के साथ caddy से प्रकाशित करें)।",
        "es": "La pasarela corre en <code>127.0.0.1:11435</code> — acceso desde la LAN vía <code>http://{ip}:{gw}</code> (opcionalmente publícala mediante caddy con TLS).",
        "fr": "La passerelle tourne sur <code>127.0.0.1:11435</code> — accès depuis le LAN via <code>http://{ip}:{gw}</code> (publication facultative via caddy avec TLS).",
        "ar": "تعمل البوابة على <code>127.0.0.1:11435</code> — الوصول من الشبكة المحلية عبر <code>http://{ip}:{gw}</code> (يمكن اختيارًا نشرها عبر caddy مع TLS).",
        "pt": "O gateway corre em <code>127.0.0.1:11435</code> — acesso a partir da LAN via <code>http://{ip}:{gw}</code> (opcionalmente publique-o através do caddy com TLS).",
        "de": "Das Gateway läuft auf <code>127.0.0.1:11435</code> — Zugriff aus dem LAN über <code>http://{ip}:{gw}</code> (optional über caddy mit TLS veröffentlichen).",
        "ja": "ゲートウェイは <code>127.0.0.1:11435</code> で動作します。LAN からは <code>http://{ip}:{gw}</code> でアクセスできます（必要に応じて caddy と TLS で公開できます）。"},
    "usage_p2": {
        "uk": "Альтернативний заголовок: <code>X-API-Key: ***</code>. Ендпоінти <code>/v1/chat/completions</code>, <code>/v1/completions</code>, <code>/v1/models</code> — OpenAI-сумісні: підійдуть IDE-розширення (Continue, Cline, openai-cli) — base URL <code>http://{ip}:{gw}/v1</code>, API key — твій ключ. Також проксіюються нативні <code>/api/generate</code> та <code>/api/chat</code>.",
        "en": "Alternative header: <code>X-API-Key: ***</code>. Endpoints <code>/v1/chat/completions</code>, <code>/v1/completions</code>, <code>/v1/models</code> are OpenAI-compatible: IDE extensions fit (Continue, Cline, openai-cli) — base URL <code>http://{ip}:{gw}/v1</code>, the API key is yours. The native <code>/api/generate</code> and <code>/api/chat</code> are proxied as well.",
        "zh": "备用请求头：<code>X-API-Key: ***</code>。端点 <code>/v1/chat/completions</code>、<code>/v1/completions</code>、<code>/v1/models</code> 与 OpenAI 兼容：IDE 扩展（Continue、Cline、openai-cli）可直接使用——base URL <code>http://{ip}:{gw}/v1</code>，API key 用你的密钥。原生 <code>/api/generate</code> 和 <code>/api/chat</code> 也会被代理。",
        "hi": "वैकल्पिक हेडर: <code>X-API-Key: ***</code>। एंडपॉइंट <code>/v1/chat/completions</code>, <code>/v1/completions</code>, <code>/v1/models</code> OpenAI-संगत हैं: IDE एक्सटेंशन (Continue, Cline, openai-cli) चलेंगे — base URL <code>http://{ip}:{gw}/v1</code>, API key आपकी कुंजी। नेटिव <code>/api/generate</code> और <code>/api/chat</code> भी प्रॉक्सी होते हैं।",
        "es": "Cabecera alternativa: <code>X-API-Key: ***</code>. Los endpoints <code>/v1/chat/completions</code>, <code>/v1/completions</code>, <code>/v1/models</code> son compatibles con OpenAI: sirven las extensiones de IDE (Continue, Cline, openai-cli) — base URL <code>http://{ip}:{gw}/v1</code>, la API key es tu clave. También se hace proxy de las nativas <code>/api/generate</code> y <code>/api/chat</code>.",
        "fr": "En-tête alternatif : <code>X-API-Key: ***</code>. Les points de terminaison <code>/v1/chat/completions</code>, <code>/v1/completions</code>, <code>/v1/models</code> sont compatibles OpenAI : les extensions d'IDE conviennent (Continue, Cline, openai-cli) — base URL <code>http://{ip}:{gw}/v1</code>, l'API key est votre clé. Les <code>/api/generate</code> et <code>/api/chat</code> natifs sont également proxifiés.",
        "ar": "ترويسة بديلة: <code>X-API-Key: ***</code>. نقاط النهاية <code>/v1/chat/completions</code> و<code>/v1/completions</code> و<code>/v1/models</code> متوافقة مع OpenAI: تصلح إضافات IDE (Continue وCline وopenai-cli) — base URL <code>http://{ip}:{gw}/v1</code>، ومفتاح API هو مفتاحك. كما تُمرَّر <code>/api/generate</code> و<code>/api/chat</code> الأصلية عبر الوكيل.",
        "pt": "Cabeçalho alternativo: <code>X-API-Key: ***</code>. Os endpoints <code>/v1/chat/completions</code>, <code>/v1/completions</code>, <code>/v1/models</code> são compatíveis com OpenAI: servem as extensões de IDE (Continue, Cline, openai-cli) — base URL <code>http://{ip}:{gw}/v1</code>, a API key é a tua chave. Os <code>/api/generate</code> e <code>/api/chat</code> nativos também são encaminhados por proxy.",
        "de": "Alternativer Header: <code>X-API-Key: ***</code>. Die Endpunkte <code>/v1/chat/completions</code>, <code>/v1/completions</code>, <code>/v1/models</code> sind OpenAI-kompatibel: IDE-Erweiterungen passen (Continue, Cline, openai-cli) — base URL <code>http://{ip}:{gw}/v1</code>, der API-Schlüssel ist dein Schlüssel. Auch die nativen <code>/api/generate</code> und <code>/api/chat</code> werden durchgereicht.",
        "ja": "代替ヘッダー：<code>X-API-Key: ***</code>。エンドポイント <code>/v1/chat/completions</code>、<code>/v1/completions</code>、<code>/v1/models</code> は OpenAI 互換：IDE 拡張（Continue、Cline、openai-cli）がそのまま使えます。base URL は <code>http://{ip}:{gw}/v1</code>、API key はあなたのキー。ネイティブの <code>/api/generate</code> と <code>/api/chat</code> もプロキシされます。"},
    "h2_state": {"uk": "Стан шлюзу", "en": "Gateway status", "zh": "网关状态", "hi": "गेटवे की स्थिति",
                 "es": "Estado de la pasarela", "fr": "État de la passerelle", "ar": "حالة البوابة",
                 "pt": "Estado do gateway", "de": "Gateway-Status", "ja": "ゲートウェイの状態"},
    "listen": {"uk": "Слухає", "en": "Listens on", "zh": "监听", "hi": "सुन रहा है",
               "es": "Escucha en", "fr": "Écoute sur", "ar": "يستمع على", "pt": "Escuta em",
               "de": "Lauscht auf", "ja": "リッスン先"},
    "global_toggle": {"uk": "Глобальний перемикач", "en": "Global switch", "zh": "全局开关", "hi": "ग्लोबल स्विच",
                      "es": "Interruptor global", "fr": "Interrupteur global", "ar": "المفتاح العام",
                      "pt": "Interruptor global", "de": "Globaler Schalter", "ja": "グローバルスイッチ"},
    "note_gw": {"uk": "Шлюз слухає порт лише коли увімкнений; клієнти використовують Bearer-ключі.",
                "en": "The gateway listens on the port only while enabled; clients use Bearer keys.",
                "zh": "网关仅在启用时监听端口；客户端使用 Bearer 密钥。",
                "hi": "गेटवे केवल सक्रिय होने पर ही पोर्ट सुनता है; क्लाइंट Bearer कुंजियाँ उपयोग करते हैं।",
                "es": "La pasarela escucha el puerto solo cuando está activada; los clientes usan claves Bearer.",
                "fr": "La passerelle n'écoute le port que lorsqu'elle est activée ; les clients utilisent des clés Bearer.",
                "ar": "تستمع البوابة إلى المنفذ فقط أثناء التفعيل؛ ويستخدم العملاء مفاتيح Bearer.",
                "pt": "O gateway escuta a porta apenas enquanto estiver ativado; os clientes usam chaves Bearer.",
                "de": "Das Gateway lauscht auf dem Port nur, wenn es aktiviert ist; Clients verwenden Bearer-Schlüssel.",
                "ja": "ゲートウェイは有効な間だけポートで待ち受けます。クライアントは Bearer キーを使います。"},
    "h2_keys": {"uk": "Ключі", "en": "Keys", "zh": "密钥", "hi": "कुंजियाँ",
                "es": "Claves", "fr": "Clés", "ar": "المفاتيح", "pt": "Chaves",
                "de": "Schlüssel", "ja": "キー"},
    "details": {"uk": "деталі", "en": "details", "zh": "详情", "hi": "विवरण",
                "es": "detalles", "fr": "détails", "ar": "التفاصيل", "pt": "detalhes",
                "de": "Details", "ja": "詳細"},
    "tip_details": {"uk": "Повний ключ зберігається на сервері; у таблиці — лише префікс. Показ повного — за confirm.",
                    "en": "The full key is stored on the server; the table shows only the prefix. Full view — on confirm.",
                    "zh": "完整密钥保存在服务器上；表格中仅显示前缀。完整查看需先确认。",
                    "hi": "पूरी कुंजी सर्वर पर सहेजी जाती है; तालिका में केवल उपसर्ग। पूरा देखना — पुष्टि पर।",
                    "es": "La clave completa se guarda en el servidor; en la tabla solo el prefijo. Verla completa — tras confirmar.",
                    "fr": "La clé complète est stockée sur le serveur ; le tableau n'affiche que le préfixe. Affichage complet — sur confirmation.",
                    "ar": "يُحفظ المفتاح الكامل على الخادم؛ في الجدول البادئة فقط. العرض الكامل — بعد التأكيد.",
                    "pt": "A chave completa fica guardada no servidor; na tabela, apenas o prefixo. Mostrar a completa — após confirmação.",
                    "de": "Der volle Schlüssel liegt auf dem Server; in der Tabelle steht nur das Präfix. Vollansicht — nach Bestätigung.",
                    "ja": "完全なキーはサーバーに保存され、表には接頭辞のみ表示されます。完全表示は確認後に。"},
    "th_prefix": {"uk": "Префікс", "en": "Prefix", "zh": "前缀", "hi": "उपसर्ग",
                  "es": "Prefijo", "fr": "Préfixe", "ar": "البادئة", "pt": "Prefixo",
                  "de": "Präfix", "ja": "接頭辞"},
    "th_created": {"uk": "Створено", "en": "Created", "zh": "创建时间", "hi": "बनाया गया",
                   "es": "Creado", "fr": "Créé", "ar": "أُنشئ", "pt": "Criado",
                   "de": "Erstellt", "ja": "作成日時"},
    "th_limit": {"uk": "Ліміт", "en": "Limit", "zh": "限制", "hi": "सीमा",
                 "es": "Límite", "fr": "Limite", "ar": "الحد", "pt": "Limite",
                 "de": "Limit", "ja": "制限"},
    "th_models": {"uk": "Дозволені моделі", "en": "Allowed models", "zh": "允许的模型", "hi": "अनुमत मॉडल",
                  "es": "Modelos permitidos", "fr": "Modèles autorisés", "ar": "النماذج المسموح بها",
                  "pt": "Modelos permitidos", "de": "Erlaubte Modelle", "ja": "許可されたモデル"},
    "th_usage": {"uk": "Використань", "en": "Uses", "zh": "使用次数", "hi": "उपयोग",
                 "es": "Usos", "fr": "Utilisations", "ar": "مرات الاستخدام", "pt": "Utilizações",
                 "de": "Verwendungen", "ja": "使用回数"},
    "th_last": {"uk": "Останнє", "en": "Last used", "zh": "上次使用", "hi": "अंतिम उपयोग",
                "es": "Último uso", "fr": "Dernier usage", "ar": "آخر استخدام", "pt": "Última utilização",
                "de": "Zuletzt", "ja": "最終使用"},
    "th_state": {"uk": "Стан", "en": "Status", "zh": "状态", "hi": "स्थिति",
                 "es": "Estado", "fr": "État", "ar": "الحالة", "pt": "Estado",
                 "de": "Status", "ja": "状態"},
    "th_actions": {"uk": "Дії", "en": "Actions", "zh": "操作", "hi": "क्रियाएँ",
                   "es": "Acciones", "fr": "Actions", "ar": "الإجراءات", "pt": "Ações",
                   "de": "Aktionen", "ja": "操作"},
    "h2_add": {"uk": "Створити ключ", "en": "Create a key", "zh": "创建密钥", "hi": "कुंजी बनाएँ",
               "es": "Crear clave", "fr": "Créer une clé", "ar": "إنشاء مفتاح", "pt": "Criar chave",
               "de": "Schlüssel erstellen", "ja": "キーを作成"},
    "btn_add": {"uk": "Створити ключ", "en": "Create a key", "zh": "创建密钥", "hi": "कुंजी बनाएँ",
                "es": "Crear clave", "fr": "Créer une clé", "ar": "إنشاء مفتاح", "pt": "Criar chave",
                "de": "Schlüssel erstellen", "ja": "キーを作成"},
    "ph_name": {"uk": "Назва (напр. Ноутбук, IDE)", "en": "Name (e.g. Laptop, IDE)",
                "zh": "名称（如：笔记本电脑、IDE）", "hi": "नाम (जैसे लैपटॉप, IDE)",
                "es": "Nombre (p. ej. Portátil, IDE)", "fr": "Nom (p. ex. Portable, IDE)",
                "ar": "الاسم (مثل: حاسوب محمول، IDE)", "pt": "Nome (p. ex. Portátil, IDE)",
                "de": "Name (z. B. Laptop, IDE)", "ja": "名前（例：ノートPC、IDE）"},
    "ph_rpm": {"uk": "Запитів/хв (0 = без ліміту)", "en": "Requests/min (0 = no limit)",
               "zh": "请求数/分（0 = 无限制）", "hi": "अनुरोध/मिनट (0 = कोई सीमा नहीं)",
               "es": "Peticiones/min (0 = sin límite)", "fr": "Requêtes/min (0 = sans limite)",
               "ar": "طلبات/دقيقة (0 = بلا حد)", "pt": "Pedidos/min (0 = sem limite)",
               "de": "Anfragen/Min. (0 = kein Limit)", "ja": "リクエスト/分（0 = 無制限）"},
    "hint_select": {"uk": "Ctrl/Shift — вибір кількох; нічого не вибрано = всі моделі.",
                    "en": "Ctrl/Shift — multi-select; nothing selected = all models.",
                    "zh": "Ctrl/Shift——多选；未选 = 所有模型。",
                    "hi": "Ctrl/Shift — एकाधिक चयन; कुछ नहीं चुना = सभी मॉडल।",
                    "es": "Ctrl/Shift — selección múltiple; nada seleccionado = todos los modelos.",
                    "fr": "Ctrl/Shift — sélection multiple ; rien de sélectionné = tous les modèles.",
                    "ar": "Ctrl/Shift — تحديد متعدد؛ بلا تحديد = جميع النماذج.",
                    "pt": "Ctrl/Shift — seleção múltipla; nada selecionado = todos os modelos.",
                    "de": "Ctrl/Shift — Mehrfachauswahl; nichts ausgewählt = alle Modelle.",
                    "ja": "Ctrl/Shift — 複数選択。未選択 = すべてのモデル。"},
    "h2_usage": {"uk": "Використання за 24 год", "en": "Usage in the last 24 h", "zh": "24 小时使用情况",
                 "hi": "24 घंटों का उपयोग", "es": "Uso en las últimas 24 h", "fr": "Utilisation sur 24 h",
                 "ar": "الاستخدام خلال 24 ساعة", "pt": "Utilização nas últimas 24 h",
                 "de": "Nutzung der letzten 24 Std.", "ja": "過去24時間の使用状況"},
    "th_key": {"uk": "Ключ", "en": "Key", "zh": "密钥", "hi": "कुंजी",
               "es": "Clave", "fr": "Clé", "ar": "المفتاح", "pt": "Chave",
               "de": "Schlüssel", "ja": "キー"},
    "th_ok_err": {"uk": "OK / помилки", "en": "OK / errors", "zh": "成功 / 错误", "hi": "OK / त्रुटियाँ",
                  "es": "OK / errores", "fr": "OK / erreurs", "ar": "نجاح / أخطاء", "pt": "OK / erros",
                  "de": "OK / Fehler", "ja": "成功 / エラー"},
    "h2_top": {"uk": "Топ моделей", "en": "Top models", "zh": "热门模型", "hi": "शीर्ष मॉडल",
               "es": "Modelos principales", "fr": "Modèles les plus utilisés", "ar": "أفضل النماذج",
               "pt": "Modelos mais usados", "de": "Top-Modelle", "ja": "使用トップのモデル"},
})

router = APIRouter()

KEYS_FILE = DATA / "api_keys.json"
LOG_FILE = DATA / "apigw_log.jsonl"
GW_HOST, GW_PORT = "127.0.0.1", 11435
LOG_MAX = 10000
PROXY_PATHS = ("/v1/chat/completions", "/v1/completions", "/v1/messages",
               "/api/generate", "/api/chat")


def load_keys() -> dict:
    try:
        d = json.loads(KEYS_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        d = {}
    d.setdefault("enabled", False)
    keys = d.get("keys")
    if not isinstance(keys, list):
        keys = []
    for k in keys:
        k.setdefault("id", secrets.token_hex(4))
        k.setdefault("name", "")
        k.setdefault("key", "")
        k.setdefault("key_prefix", k.get("key", "")[:8])
        k.setdefault("created", "")
        k.setdefault("allowed_models", [])
        if not isinstance(k.get("allowed_models"), list):
            k["allowed_models"] = []
        k.setdefault("rpm_limit", 0)
        k.setdefault("enabled", True)
        k.setdefault("last_used", "")
        k.setdefault("usage_count", 0)
    d["keys"] = keys
    return d


def save_keys(d: dict):
    KEYS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1))


# ---------- лог запитів (jsonl, максимум LOG_MAX рядків) ----------
_log_lock = threading.Lock()
_log_count = [-1]


def _log_lines() -> int:
    if _log_count[0] < 0:
        try:
            _log_count[0] = sum(1 for _ in LOG_FILE.open("r", errors="replace"))
        except OSError:
            _log_count[0] = 0
    return _log_count[0]


def apigw_log(key_prefix: str, model: str, ok: bool, status: int):
    rec = {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "key_prefix": key_prefix, "model": model or "-", "ok": bool(ok), "status": status}
    with _log_lock:
        try:
            with LOG_FILE.open("a") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            _log_count[0] += 1
            if _log_count[0] > LOG_MAX:
                lines = LOG_FILE.read_text(errors="replace").splitlines()[-LOG_MAX:]
                LOG_FILE.write_text("".join(ln + "\n" for ln in lines))
                _log_count[0] = len(lines)
        except OSError:
            pass


def read_log() -> list:
    try:
        out = []
        for ln in LOG_FILE.read_text(errors="replace").splitlines():
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
        return out
    except OSError:
        return []


# ---------- rate limit (in-memory, хвилинні вікна) ----------
_rl_lock = threading.Lock()
_rl = {}  # key_id -> {"win": minute_ts, "n": count}


def _rate_ok(key_id: str, rpm_limit: int) -> bool:
    if rpm_limit <= 0:
        return True
    win = int(time.time() // 60)
    with _rl_lock:
        st = _rl.get(key_id)
        if not st or st["win"] != win:
            st = {"win": win, "n": 0}
            _rl[key_id] = st
            if len(_rl) > 500:  # прибирання старих вікон (in-place, без rebind _rl)
                for kid in [kid for kid, v in _rl.items() if v["win"] < win - 2]:
                    _rl.pop(kid, None)
        if st["n"] >= rpm_limit:
            return False
        st["n"] += 1
        return True


# ---------- міні-апп шлюзу ----------
gw = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def _bearer(req: Request) -> str:
    tok = req.headers.get("x-api-key", "").strip()
    if not tok:
        auth = req.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            tok = auth[7:].strip()
    return tok


def _find_key(tok: str):
    cfg = load_keys()
    if not cfg.get("enabled"):
        return None, cfg
    for k in cfg["keys"]:
        if k.get("enabled") and k.get("key") and hmac.compare_digest(k["key"], tok):
            return k, cfg
    return None, cfg


def _touch_key(k: dict, cfg: dict):
    k["usage_count"] = int(k.get("usage_count", 0)) + 1
    k["last_used"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        save_keys(cfg)
    except OSError:
        pass


def _unauth():
    return JSONResponse({"error": "Invalid API key"}, status_code=401)


def _model_allowed(k: dict, model: str) -> bool:
    allowed = k.get("allowed_models") or []
    return not allowed or model in allowed


def _proxy(req: Request, path: str, body: bytes, stream: bool):
    headers = {"Content-Type": req.headers.get("content-type", "application/json")}
    if req.headers.get("accept"):
        headers["Accept"] = req.headers["accept"]
    if req.headers.get("anthropic-version"):
        headers["anthropic-version"] = req.headers["anthropic-version"]
    r = _Req(OLLAMA + path, data=body if body else None, method=req.method, headers=headers)
    resp = _urlopen(r, timeout=600)
    ctype = resp.headers.get("Content-Type", "application/json")
    if stream:
        def gen():
            try:
                while True:
                    chunk = resp.read(4096)
                    if not chunk:
                        break
                    yield chunk
            finally:
                resp.close()
        return StreamingResponse(gen(), status_code=resp.status, media_type=ctype)
    data = resp.read()
    resp.close()
    return Response(content=data, status_code=resp.status, media_type=ctype)


def _mk_post(path):
    async def handler(req: Request):
        body = await req.body()
        return _handle_sync(req, path, body)
    return handler


def _handle_sync(req: Request, path: str, body: bytes):
    model = ""
    try:
        model = (json.loads(body.decode("utf-8", "replace")) or {}).get("model", "") if body else ""
    except Exception:
        pass
    tok = _bearer(req)
    k, cfg = _find_key(tok) if tok else (None, load_keys())
    prefix = (k or {}).get("key_prefix", tok[:8] if tok else "-")
    if not k:
        apigw_log(prefix, model, False, 401)
        return _unauth()
    if model and not _model_allowed(k, model):
        apigw_log(prefix, model, False, 403)
        return JSONResponse({"error": "Model not allowed for this key"}, status_code=403)
    if not _rate_ok(k["id"], int(k.get("rpm_limit", 0) or 0)):
        apigw_log(prefix, model, False, 429)
        return JSONResponse({"error": "Rate limit exceeded (requests per minute)"}, status_code=429)
    _touch_key(k, cfg)
    stream = False
    try:
        stream = bool((json.loads(body.decode("utf-8", "replace")) or {}).get("stream")) if body else False
    except Exception:
        pass
    try:
        resp = _proxy(req, path, body, stream)
    except Exception as ex:
        apigw_log(prefix, model, False, 502)
        return JSONResponse({"error": f"Upstream error: {ex}"}, status_code=502)
    apigw_log(prefix, model, resp.status_code < 400, resp.status_code)
    try:  # токени: тільки з нестрімових відповідей Ollama (фінальний JSON)
        if not stream and resp.status_code < 400:
            _d = json.loads(resp.body.decode("utf-8", "replace"))
            from app_usage import record_usage
            record_usage(model, int(_d.get("prompt_eval_count", 0)),
                         int(_d.get("eval_count", 0)))
    except Exception:
        pass
    return resp


for _p in PROXY_PATHS:
    gw.post(_p)(_mk_post(_p))


@gw.get("/v1/models")
def gw_models(req: Request):
    tok = _bearer(req)
    k, cfg = _find_key(tok) if tok else (None, load_keys())
    prefix = (k or {}).get("key_prefix", tok[:8] if tok else "-")
    if not k:
        apigw_log(prefix, "", False, 401)
        return _unauth()
    _touch_key(k, cfg)
    try:
        resp = _proxy(req, "/v1/models", b"", False)
    except Exception as ex:
        apigw_log(prefix, "", False, 502)
        return JSONResponse({"error": f"Upstream error: {ex}"}, status_code=502)
    apigw_log(prefix, "", resp.status_code < 400, resp.status_code)
    return resp


# ---------- запуск/зупинка шлюзу ----------
_gw_state = {"server": None, "thread": None}
_gw_lock = threading.Lock()


def gw_running() -> bool:
    s = _gw_state["server"]
    return s is not None and not getattr(s, "should_exit", False)


def gw_start():
    with _gw_lock:
        if gw_running():
            return
        cfg = uvicorn.Config(gw, host=GW_HOST, port=GW_PORT, log_level="warning")
        server = uvicorn.Server(cfg)
        t = threading.Thread(target=server.run, daemon=True,
                             name="apigw-uvicorn")
        _gw_state["server"] = server
        _gw_state["thread"] = t
        t.start()


def gw_stop():
    with _gw_lock:
        s = _gw_state["server"]
        if s is not None:
            s.should_exit = True
        _gw_state["server"] = None
        _gw_state["thread"] = None


def ensure_gw():
    cfg = load_keys()
    if cfg.get("enabled") and not gw_running():
        gw_start()
    elif not cfg.get("enabled") and gw_running():
        gw_stop()


# ============================== сторінка /apigw ==============================
def _key_by_id(cfg: dict, kid: str):
    for k in cfg["keys"]:
        if k.get("id") == kid:
            return k
    return None


def _note(html_in: str) -> str:
    return f"<div class='top-note'>{html_in}</div>"


def _stats_24h():
    """(per-key[(prefix, ok, fail)], top_models[(model, n)]) за 24 год."""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    per_key, models = {}, {}
    for rec in read_log():
        t = str(rec.get("t", ""))
        if t < cutoff:
            continue
        p = str(rec.get("key_prefix", "-"))
        d = per_key.setdefault(p, {"ok": 0, "fail": 0})
        d["ok" if rec.get("ok") else "fail"] += 1
        m = str(rec.get("model", "-"))
        if m and m != "-":
            models[m] = models.get(m, 0) + 1
    keys = sorted(per_key.items(), key=lambda kv: -(kv[1]["ok"] + kv[1]["fail"]))
    top = sorted(models.items(), key=lambda kv: -kv[1])[:10]
    return keys, top


@router.get("/apigw", response_class=HTMLResponse)
def apigw_page(req: Request, new: str = "", show: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ensure_gw()
    cfg = load_keys()
    running = tcp_up(GW_PORT, host=GW_HOST)
    note = ""
    if new:
        k = _key_by_id(cfg, new)
        if k:
            # шаблон містить HTML — вставляємо сирим; динаміку екрануємо окремо
            note += _note(
                _i18n.tr('apigw.note_new').format(
                    name=e(k.get('name') or '—'), key=e(k['key'])))
    if show:
        k = _key_by_id(cfg, show)
        if k:
            note += _note(
                _i18n.tr('apigw.note_show').format(
                    name=e(k.get('name') or '—'), key=e(k['key'])))

    st_badge = (f"<span class='badge ok'>{e(_i18n.tr('apigw.st_on').format(port=GW_PORT))}</span>"
                if running
                else f"<span class='badge bad'>{e(_i18n.tr('apigw.st_off'))}</span>")
    en_badge = (f"<span class='badge ok'>{e(_i18n.tr('apigw.en_on'))}</span>" if cfg.get("enabled")
                else f"<span class='badge'>{e(_i18n.tr('apigw.en_off'))}</span>")
    toggle_btn = (e(_i18n.tr('apigw.btn_gw_off')) if cfg.get("enabled")
                  else e(_i18n.tr('apigw.btn_gw_on')))

    rows = ""
    for k in cfg["keys"]:
        allowed = ", ".join(k.get("allowed_models") or []) or _i18n.tr('apigw.all_models')
        rpm = k.get("rpm_limit", 0) or 0
        rpm_txt = (e(_i18n.tr('apigw.rpm_none')) if not rpm
                   else e(_i18n.tr('apigw.rpm_unit').format(n=rpm)))
        rows += (
            f"<tr><td><b>{e(k.get('name') or '—')}</b></td>"
            f"<td><code>{e(k.get('key_prefix', ''))}…</code></td>"
            f"<td class='mut'>{e((k.get('created') or '')[:16].replace('T', ' '))}</td>"
            f"<td>{rpm_txt}</td>"
            f"<td class='mut'>{e(allowed)}</td>"
            f"<td>{e(k.get('usage_count', 0))}</td>"
            f"<td class='mut'>{e((k.get('last_used') or '—')[:16].replace('T', ' '))}</td>"
            f"<td><span class='badge {'ok' if k.get('enabled') else ''}'>"
            f"{e(_i18n.tr('apigw.k_on') if k.get('enabled') else _i18n.tr('apigw.k_off'))}</span></td>"
            f"<td>"
            f"<form class='inline' method='post' action='/apigw/key/show' "
            f"onsubmit=\"return confirm('{e(_i18n.tr('apigw.confirm_show'))}')\">"
            f"<input type='hidden' name='id' value='{e(k['id'])}'><button class='gray'>{e(_i18n.tr('ui.show'))}</button></form> "
            f"<form class='inline' method='post' action='/apigw/key/toggle'>"
            f"<input type='hidden' name='id' value='{e(k['id'])}'><button class='gray'>"
            f"{e(_i18n.tr('ui.disable') if k.get('enabled') else _i18n.tr('ui.enable'))}</button></form> "
            f"<form class='inline' method='post' action='/apigw/key/delete' "
            f"onsubmit=\"return confirm('{e(_i18n.tr('apigw.confirm_delete'))}')\">"
            f"<input type='hidden' name='id' value='{e(k['id'])}'><button class='danger'>{e(_i18n.tr('ui.delete'))}</button></form>"
            f"</td></tr>")
    if not rows:
        rows = (f"<tr><td colspan='9' class='mut'>"
                f"{e(_i18n.tr('apigw.empty'))}</td></tr>")

    tags = ollama_api("/api/tags") or {}
    opts = "".join(f"<option value='{e(m.get('name', ''))}'>{e(m.get('name', ''))}</option>"
                   for m in tags.get("models", []))
    models_select = (f"<select name='models' multiple size='6' style='min-width:240px'>{opts}</select>"
                     if opts else f"<span class='mut'>{e(_i18n.tr('apigw.ollama_none'))}</span>")

    per_key, top_models = _stats_24h()
    names = {k.get("key_prefix", ""): k.get("name") or k.get("key_prefix", "") for k in cfg["keys"]}
    stat_rows = "".join(
        f"<tr><td><code>{e(p)}…</code> {e(names.get(p, p))}</td>"
        f"<td><span class='ok'>{d['ok']}</span> / <span class='err'>{d['fail']}</span></td></tr>"
        for p, d in per_key) or (f"<tr><td colspan='2' class='mut'>"
                                 f"{e(_i18n.tr('apigw.stats_empty'))}</td></tr>")
    model_rows = "".join(f"<div class='kv'><span>{e(m)}</span><span>{n}</span></div>"
                         for m, n in top_models) or f"<span class='mut'>{e(_i18n.tr('apigw.no_data'))}</span>"

    example = (f"curl http://{HOST_IP}:{GW_PORT}/v1/chat/completions \\\n"
               f"  -H \"Authorization: Bearer lh-…\" \\\n"
               f"  -H \"Content-Type: application/json\" \\\n"
               f"  -d '{{\"model\": \"llama3\", \"messages\": [{{\"role\": \"user\", \"content\": \"Привіт\"}}]}}'")
    usage = (
        f"<h2>{e(_i18n.tr('apigw.usage_h2'))}</h2><div class='card'>"
        # абзаци з HTML-тегами — сирими; змінні в .format вже екрановані
        f"<p>{_i18n.tr('apigw.usage_p1').format(ip=e(HOST_IP), gw=GW_PORT)}</p>"
        f"<pre>{e(example)}</pre>"
        f"<p class='mut'>{_i18n.tr('apigw.usage_p2').format(ip=e(HOST_IP), gw=GW_PORT)}</p></div>")

    body = f"""
{head(e(_i18n.tr('apigw.title')), e(_i18n.tr('apigw.sub')))}
{note}
<h2>{e(_i18n.tr('apigw.h2_state'))}</h2>
<div class='card'>
<div class='kv'><span>{e(_i18n.tr('apigw.listen'))}</span><span>{st_badge} <span class='mut'>· {GW_HOST}:{GW_PORT}</span></span></div>
<div class='kv'><span>{e(_i18n.tr('apigw.global_toggle'))}</span><span>{en_badge}</span></div>
<form method='post' action='/apigw/toggle' style='margin-top:10px'>
<button class='gray'>{toggle_btn}</button>
<span class='mut' style='margin-left:12px'>{e(_i18n.tr('apigw.note_gw'))}</span>
</form></div>
<h2>{e(_i18n.tr('apigw.h2_keys'))} <span class='mut' data-tip='{e(_i18n.tr('apigw.tip_details'))}'>{e(_i18n.tr('apigw.details'))}</span></h2>
<div class='card' style='overflow-x:auto'>
<table><tr><th>{e(_i18n.tr('ui.name'))}</th><th>{e(_i18n.tr('apigw.th_prefix'))}</th><th>{e(_i18n.tr('apigw.th_created'))}</th><th>{e(_i18n.tr('apigw.th_limit'))}</th><th>{e(_i18n.tr('apigw.th_models'))}</th>
<th>{e(_i18n.tr('apigw.th_usage'))}</th><th>{e(_i18n.tr('apigw.th_last'))}</th><th>{e(_i18n.tr('apigw.th_state'))}</th><th>{e(_i18n.tr('apigw.th_actions'))}</th></tr>{rows}</table></div>
<h2>{e(_i18n.tr('apigw.h2_add'))}</h2>
<div class='card'>
<form method='post' action='/apigw/key/add'>
<div class='row'>
<input name='name' placeholder='{e(_i18n.tr('apigw.ph_name'))}' style='flex:1;min-width:180px'>
<input name='rpm_limit' type='number' min='0' value='0' placeholder='{e(_i18n.tr('apigw.ph_rpm'))}' style='flex:1;min-width:180px'>
</div>
<div style='margin-top:10px'>{models_select}
<span class='mut' style='margin-left:10px'>{e(_i18n.tr('apigw.hint_select'))}</span></div>
<br><button>{e(_i18n.tr('apigw.btn_add'))}</button>
</form></div>
<h2>{e(_i18n.tr('apigw.h2_usage'))}</h2>
<div class='row'>
<div class='card stat'><table><tr><th>{e(_i18n.tr('apigw.th_key'))}</th><th>{e(_i18n.tr('apigw.th_ok_err'))}</th></tr>{stat_rows}</table></div>
<div class='card stat'><h2 style='margin-top:0'>{e(_i18n.tr('apigw.h2_top'))}</h2>{model_rows}</div>
</div>
{usage}"""
    return page(_i18n.tr('nav.apigw'), body, active="/apigw")


@router.post("/apigw/toggle")
def apigw_toggle(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_keys()
    cfg["enabled"] = not cfg.get("enabled")
    save_keys(cfg)
    ensure_gw()
    audit("apigw_toggle", f"enabled={cfg['enabled']}")
    return RedirectResponse("/apigw", 303)


@router.post("/apigw/key/add")
def apigw_key_add(req: Request, name: str = Form(""), rpm_limit: int = Form(0),
                   models: list[str] = Form([])):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_keys()
    key = "lh-" + secrets.token_urlsafe(24)
    rec = {"id": secrets.token_hex(4), "name": (name.strip() or "Ключ")[:40], "key": key,
           "key_prefix": key[:8], "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "allowed_models": [m for m in models if m][:40], "rpm_limit": max(0, int(rpm_limit or 0)),
           "enabled": True, "last_used": "", "usage_count": 0}
    cfg["keys"].append(rec)
    save_keys(cfg)
    audit("apigw_key_add", f"{rec['name']} prefix:{rec['key_prefix']} rpm:{rec['rpm_limit']} "
                           f"models:{len(rec['allowed_models'])}")
    return RedirectResponse(f"/apigw?new={rec['id']}", 303)


@router.post("/apigw/key/show")
def apigw_key_show(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_keys()
    k = _key_by_id(cfg, id)
    if not k:
        return RedirectResponse("/apigw", 303)
    audit("apigw_key_show", f"{k.get('name', '')[:30]} prefix:{k.get('key_prefix', '')}")
    return RedirectResponse(f"/apigw?show={k['id']}", 303)


@router.post("/apigw/key/toggle")
def apigw_key_toggle(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_keys()
    k = _key_by_id(cfg, id)
    if not k:
        return RedirectResponse("/apigw", 303)
    k["enabled"] = not k.get("enabled", True)
    save_keys(cfg)
    audit("apigw_key_toggle", f"{k.get('name', '')[:30]} -> {k['enabled']}")
    return RedirectResponse("/apigw", 303)


@router.post("/apigw/key/delete")
def apigw_key_delete(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_keys()
    k = _key_by_id(cfg, id)
    if not k:
        return RedirectResponse("/apigw", 303)
    cfg["keys"] = [x for x in cfg["keys"] if x.get("id") != id]
    save_keys(cfg)
    audit("apigw_key_delete", f"{k.get('name', '')[:30]} prefix:{k.get('key_prefix', '')}")
    return RedirectResponse("/apigw", 303)


# при імпорті: якщо шлюз був увімкнений — підняти його знову
try:
    if load_keys().get("enabled"):
        gw_start()
except Exception:
    pass
