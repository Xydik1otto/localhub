#!/usr/bin/env python3
"""LocalHub v2 — центральний хаб сповіщень (мультиканальний).

Канали: webhook / discord / ntfy / gotify / email_smtp.
Дані: DATA/notify_channels.json, лог: DATA/notify_log.jsonl (cap 5000).
Інші модулі: from app_notify import send_notify  (або NOTIFY_HOOK).
"""
import json, secrets, smtplib, threading, time
from datetime import datetime, timezone
from email.message import EmailMessage
from urllib.parse import quote
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from common import (DATA, audit, e, head, page, read_json_compat, session_ok,
                    set_ip)

# ---------- i18n: ключі модуля notify (реєстрація на рівні імпорту) ----------
_i18n.register("notify", {
    "sub": {"uk": "Мультиканальна відправка: webhook, Discord, ntfy, Gotify, Email (SMTP). send_notify(title, body) шле в усі увімкнені канали одразу.", "en": "Multi-channel delivery: webhook, Discord, ntfy, Gotify, Email (SMTP). send_notify(title, body) sends to all enabled channels at once.", "zh": "多渠道发送：webhook、Discord、ntfy、Gotify、电子邮件 (SMTP)。send_notify(title, body) 会同时发送到所有已启用的通道。", "hi": "मल्टी-चैनल डिलीवरी: webhook, Discord, ntfy, Gotify, ईमेल (SMTP)। send_notify(title, body) सभी सक्रिय चैनलों में एक साथ भेजता है।", "es": "Envío multicanal: webhook, Discord, ntfy, Gotify, correo (SMTP). send_notify(title, body) envía a todos los canales activados a la vez.", "fr": "Envoi multicanal : webhook, Discord, ntfy, Gotify, e-mail (SMTP). send_notify(title, body) envoie à tous les canaux activés d'un coup.", "ar": "إرسال متعدد القنوات: webhook وDiscord وntfy وGotify والبريد (SMTP). ترسل send_notify(title, body) إلى جميع القنوات المفعّلة مرة واحدة.", "pt": "Envio multicanal: webhook, Discord, ntfy, Gotify, e-mail (SMTP). send_notify(title, body) envia para todos os canais ativados de uma vez.", "de": "Multikanal-Versand: webhook, Discord, ntfy, Gotify, E-Mail (SMTP). send_notify(title, body) sendet an alle aktivierten Kanäle gleichzeitig.", "ja": "マルチチャネル送信：webhook、Discord、ntfy、Gotify、メール（SMTP）。send_notify(title, body) は有効なすべてのチャネルに同時に送信します。"},
    "note_created": {"uk": "<b>Канал створено.</b> Топік: <code>{topic}</code><br>1) У застосунку ntfy на телефоні: <b>+</b> -> Subscribe to topic -> <code>{topic}</code><br>2) Готово — push приде на телефон. Топік більше не показуватиметься повністю (лише маскований у списку каналів).", "en": "<b>Channel created.</b> Topic: <code>{topic}</code><br>1) In the ntfy app on your phone: <b>+</b> -> Subscribe to topic -> <code>{topic}</code><br>2) Done — the push arrives on your phone. The topic will no longer be shown in full (only masked in the channel list).", "zh": "<b>通道已创建。</b>主题：<code>{topic}</code><br>1) 在手机的 ntfy 应用中：<b>+</b> -> Subscribe to topic -> <code>{topic}</code><br>2) 完成——推送会到达手机。主题此后不再完整显示（在通道列表中只显示掩码）。", "hi": "<b>चैनल बन गया।</b> टॉपिक: <code>{topic}</code><br>1) फ़ोन पर ntfy ऐप में: <b>+</b> -> Subscribe to topic -> <code>{topic}</code><br>2) हो गया — पुश फ़ोन पर आ जाएगा। टॉपिक अब पूरा नहीं दिखेगा (चैनल सूची में केवल मास्क रूप में)।", "es": "<b>Canal creado.</b> Tema: <code>{topic}</code><br>1) En la app ntfy del teléfono: <b>+</b> -> Subscribe to topic -> <code>{topic}</code><br>2) Listo — el push llega al teléfono. El tema ya no se mostrará completo (solo enmascarado en la lista de canales).", "fr": "<b>Canal créé.</b> Topic : <code>{topic}</code><br>1) Dans l'appli ntfy sur le téléphone : <b>+</b> -> Subscribe to topic -> <code>{topic}</code><br>2) Voilà — le push arrive sur le téléphone. Le topic ne s'affichera plus en clair (seulement masqué dans la liste des canaux).", "ar": "<b>تم إنشاء القناة.</b> الموضوع: <code>{topic}</code><br>1) في تطبيق ntfy على الهاتف: <b>+</b> -> Subscribe to topic -> <code>{topic}</code><br>2) تم — سيصل الإشعار إلى الهاتف. لن يُعرض الموضوع كاملًا بعد الآن (فقط مقنّعًا في قائمة القنوات).", "pt": "<b>Canal criado.</b> Tópico: <code>{topic}</code><br>1) Na app ntfy no telefone: <b>+</b> -> Subscribe to topic -> <code>{topic}</code><br>2) Feito — o push chega ao telefone. O tópico deixará de ser mostrado por completo (apenas mascarado na lista de canais).", "de": "<b>Kanal erstellt.</b> Topic: <code>{topic}</code><br>1) In der ntfy-App auf dem Telefon: <b>+</b> -> Subscribe to topic -> <code>{topic}</code><br>2) Fertig — der Push kommt aufs Telefon. Das Topic wird nicht mehr vollständig angezeigt (nur maskiert in der Kanalliste).", "ja": "<b>チャネルを作成しました。</b>トピック：<code>{topic}</code><br>1) スマホの ntfy アプリで：<b>+</b> -> Subscribe to topic -> <code>{topic}</code><br>2) 完了——プッシュがスマホに届きます。トピックは今後完全には表示されません（チャネル一覧ではマスクのみ）。"},
    "flash_test_ok": {"uk": "Тестове повідомлення надіслано.", "en": "Test message sent.", "zh": "测试消息已发送。", "hi": "टेस्ट संदेश भेज दिया गया।", "es": "Mensaje de prueba enviado.", "fr": "Message de test envoyé.", "ar": "تم إرسال رسالة الاختبار.", "pt": "Mensagem de teste enviada.", "de": "Testnachricht gesendet.", "ja": "テストメッセージを送信しました。"},
    "flash_test_fail": {"uk": "Помилка тесту: {err}", "en": "Test error: {err}", "zh": "测试出错：{err}", "hi": "टेस्ट त्रुटि: {err}", "es": "Error de prueba: {err}", "fr": "Erreur de test : {err}", "ar": "خطأ في الاختبار: {err}", "pt": "Erro de teste: {err}", "de": "Testfehler: {err}", "ja": "テストエラー：{err}"},
    "flash_notfound": {"uk": "Канал не знайдено.", "en": "Channel not found.", "zh": "未找到通道。", "hi": "चैनल नहीं मिला।", "es": "Canal no encontrado.", "fr": "Canal introuvable.", "ar": "القناة غير موجودة.", "pt": "Canal não encontrado.", "de": "Kanal nicht gefunden.", "ja": "チャネルが見つかりません。"},
    "flash_max": {"uk": "Максимум {n} каналів.", "en": "Maximum {n} channels.", "zh": "最多 {n} 个通道。", "hi": "अधिकतम {n} चैनल।", "es": "Máximo {n} canales.", "fr": "Maximum : {n} canaux.", "ar": "الحد الأقصى {n} قناة.", "pt": "Máximo {n} canais.", "de": "Maximal {n} Kanäle.", "ja": "最大 {n} チャネルです。"},
    "flash_fmt": {"uk": "Заповни поля потрібні для цього типу каналу (URL / email + SMTP-сервер).", "en": "Fill in the fields required for this channel type (URL / email + SMTP server).", "zh": "请填写该通道类型所需的字段（URL / 电子邮件 + SMTP 服务器）。", "hi": "इस चैनल प्रकार के लिए ज़रूरी फ़ील्ड भरें (URL / ईमेल + SMTP सर्वर)।", "es": "Rellena los campos necesarios para este tipo de canal (URL / correo + servidor SMTP).", "fr": "Remplis les champs requis pour ce type de canal (URL / e-mail + serveur SMTP).", "ar": "املأ الحقول المطلوبة لنوع القناة هذا (URL / بريد + خادم SMTP).", "pt": "Preenche os campos necessários para este tipo de canal (URL / e-mail + servidor SMTP).", "de": "Fülle die für diesen Kanaltyp nötigen Felder aus (URL / E-Mail + SMTP-Server).", "ja": "このチャネル種別に必要な項目を入力してください（URL / メール + SMTPサーバー）。"},
    "st_on": {"uk": "увімкнений", "en": "enabled", "zh": "已启用", "hi": "सक्रिय", "es": "activado", "fr": "activé", "ar": "مُفعَّل", "pt": "ativado", "de": "aktiviert", "ja": "有効"},
    "st_off": {"uk": "вимкнений", "en": "disabled", "zh": "已停用", "hi": "निष्क्रिय", "es": "desactivado", "fr": "désactivé", "ar": "معطَّل", "pt": "desativado", "de": "deaktiviert", "ja": "無効"},
    "btn_test": {"uk": "Тест", "en": "Test", "zh": "测试", "hi": "टेस्ट", "es": "Probar", "fr": "Tester", "ar": "اختبار", "pt": "Testar", "de": "Test", "ja": "テスト"},
    "confirm_delete_channel": {"uk": "Видалити цей канал?", "en": "Delete this channel?", "zh": "删除此通道？", "hi": "यह चैनल हटाएँ?", "es": "¿Eliminar este canal?", "fr": "Supprimer ce canal ?", "ar": "حذف هذه القناة؟", "pt": "Eliminar este canal?", "de": "Diesen Kanal löschen?", "ja": "このチャネルを削除しますか？"},
    "empty_channels": {"uk": "Каналів ще немає — додай перший нижче (найпростіше — ntfy: безкоштовний push на телефон).", "en": "No channels yet — add the first one below (the simplest is ntfy: free push to your phone).", "zh": "还没有通道——在下方添加第一个（最简单的是 ntfy：免费推送到手机）。", "hi": "अभी कोई चैनल नहीं — नीचे पहला जोड़ें (सबसे आसान ntfy है: फ़ोन पर मुफ़्त पुश)।", "es": "Aún no hay canales: añade el primero abajo (lo más simple es ntfy: push gratuito al teléfono).", "fr": "Aucun canal pour l'instant — ajoute le premier ci-dessous (le plus simple : ntfy, push gratuit sur le téléphone).", "ar": "لا توجد قنوات بعد — أضف الأولى أدناه (الأسهل هو ntfy: إشعارات مجانية على الهاتف).", "pt": "Ainda não há canais — adiciona o primeiro abaixo (o mais simples é o ntfy: push gratuito para o telefone).", "de": "Noch keine Kanäle — füge unten den ersten hinzu (am einfachsten ntfy: kostenloses Push aufs Telefon).", "ja": "チャネルはまだありません。下で最初のものを追加してください（いちばん簡単なのは ntfy：スマホへの無料プッシュ）。"},
    "empty_stats": {"uk": "За 24 год відправок не було.", "en": "No sends in the last 24 h.", "zh": "过去 24 小时没有发送。", "hi": "पिछले 24 घंटों में कोई भेजा नहीं गया।", "es": "No hubo envíos en 24 h.", "fr": "Aucun envoi sur 24 h.", "ar": "لم تكن هناك إرسالات خلال 24 ساعة.", "pt": "Não houve envios nas últimas 24 h.", "de": "In den letzten 24 Std. wurde nichts gesendet.", "ja": "過去24時間の送信はありません。"},
    "empty_log": {"uk": "Лог порожній.", "en": "Log is empty.", "zh": "日志为空。", "hi": "लॉग खाली है।", "es": "El registro está vacío.", "fr": "Le journal est vide.", "ar": "السجل فارغ.", "pt": "O registo está vazio.", "de": "Log ist leer.", "ja": "ログは空です。"},
    "h_channels": {"uk": "Канали", "en": "Channels", "zh": "通道", "hi": "चैनल", "es": "Canales", "fr": "Canaux", "ar": "القنوات", "pt": "Canais", "de": "Kanäle", "ja": "チャネル"},
    "tip_channels": {"uk": "Кожне повідомлення йде в усі увімкнені канали одночасно. Кожен канал — окремий try з таймаутом 10 с, результат пишеться в notify_log.jsonl.", "en": "Every message goes to all enabled channels at once. Each channel gets its own try with a 10 s timeout; the result is written to notify_log.jsonl.", "zh": "每条消息会同时发送到所有已启用的通道。每个通道独立 try，超时 10 秒，结果写入 notify_log.jsonl。", "hi": "हर संदेश सभी सक्रिय चैनलों में एक साथ जाता है। हर चैनल का अपना try होता है (10 सेकंड टाइमआउट), परिणाम notify_log.jsonl में लिखा जाता है।", "es": "Cada mensaje va a todos los canales activados a la vez. Cada canal tiene su propio try con un tiempo de espera de 10 s; el resultado se escribe en notify_log.jsonl.", "fr": "Chaque message part vers tous les canaux activés en même temps. Chaque canal a son propre try avec un délai de 10 s ; le résultat est écrit dans notify_log.jsonl.", "ar": "تذهب كل رسالة إلى جميع القنوات المفعّلة في الوقت نفسه. لكل قناة try مستقل بمهلة 10 ثوانٍ، وتُكتب النتيجة في notify_log.jsonl.", "pt": "Cada mensagem vai para todos os canais ativados ao mesmo tempo. Cada canal tem o seu próprio try com timeout de 10 s; o resultado é escrito em notify_log.jsonl.", "de": "Jede Nachricht geht gleichzeitig an alle aktivierten Kanäle. Jeder Kanal bekommt ein eigenes try mit 10 s Timeout; das Ergebnis landet in notify_log.jsonl.", "ja": "各メッセージは有効な全チャネルに同時に送られます。チャネルごとに独立した try（タイムアウト10秒）で結果を notify_log.jsonl に書き込みます。"},
    "th_type": {"uk": "Тип", "en": "Type", "zh": "类型", "hi": "प्रकार", "es": "Tipo", "fr": "Type", "ar": "النوع", "pt": "Tipo", "de": "Typ", "ja": "種別"},
    "th_target": {"uk": "Ціль", "en": "Target", "zh": "目标", "hi": "लक्ष्य", "es": "Destino", "fr": "Cible", "ar": "الهدف", "pt": "Destino", "de": "Ziel", "ja": "ターゲット"},
    "th_state": {"uk": "Стан", "en": "State", "zh": "状态", "hi": "स्थिति", "es": "Estado", "fr": "État", "ar": "الحالة", "pt": "Estado", "de": "Status", "ja": "状態"},
    "th_24h": {"uk": "24 год", "en": "24 h", "zh": "24 小时", "hi": "24 घंटे", "es": "24 h", "fr": "24 h", "ar": "24 ساعة", "pt": "24 h", "de": "24 Std.", "ja": "24時間"},
    "th_last": {"uk": "Остання відправка", "en": "Last send", "zh": "上次发送", "hi": "अंतिम भेजा गया", "es": "Último envío", "fr": "Dernier envoi", "ar": "آخر إرسال", "pt": "Último envio", "de": "Letzter Versand", "ja": "最終送信"},
    "h_add": {"uk": "Додати канал", "en": "Add channel", "zh": "添加通道", "hi": "चैनल जोड़ें", "es": "Añadir canal", "fr": "Ajouter un canal", "ar": "إضافة قناة", "pt": "Adicionar canal", "de": "Kanal hinzufügen", "ja": "チャネルを追加"},
    "ph_name": {"uk": "Назва (напр. Телефон, Robota)", "en": "Name (e.g. Phone, Work)", "zh": "名称（例如 手机、公司）", "hi": "नाम (जैसे फ़ोन, ऑफ़िस)", "es": "Nombre (p. ej. Teléfono, Trabajo)", "fr": "Nom (ex. Téléphone, Travail)", "ar": "الاسم (مثال: الهاتف، العمل)", "pt": "Nome (ex. Telefone, Trabalho)", "de": "Name (z. B. Telefon, Arbeit)", "ja": "名前（例: 携帯、会社）"},
    "tip_url": {"uk": "webhook — будь-який URL, що приймає JSON; ntfy — https://ntfy.sh/mій-топік; gotify — https://сервер (token окремо)", "en": "webhook — any URL that accepts JSON; ntfy — https://ntfy.sh/my-topic; gotify — https://server (token separately)", "zh": "webhook — 任何接受 JSON 的 URL；ntfy — https://ntfy.sh/我的主题；gotify — https://服务器（token 单独）", "hi": "webhook — कोई भी URL जो JSON स्वीकारे; ntfy — https://ntfy.sh/मेरा-टॉपिक; gotify — https://सर्वर (token अलग से)", "es": "webhook — cualquier URL que acepte JSON; ntfy — https://ntfy.sh/mi-tema; gotify — https://servidor (token aparte)", "fr": "webhook — n'importe quelle URL qui accepte du JSON ; ntfy — https://ntfy.sh/mon-topic ; gotify — https://serveur (token à part)", "ar": "webhook — أي URL يقبل JSON؛ ntfy — https://ntfy.sh/موضوعي؛ gotify — https://خادم (token منفصل)", "pt": "webhook — qualquer URL que aceite JSON; ntfy — https://ntfy.sh/meu-tópico; gotify — https://servidor (token à parte)", "de": "webhook — ein beliebiger URL, der JSON annimmt; ntfy — https://ntfy.sh/mein-topic; gotify — https://server (token separat)", "ja": "webhook — JSON を受け付ける任意の URL；ntfy — https://ntfy.sh/自分のトピック；gotify — https://サーバー（トークンは別）"},
    "ph_token": {"uk": "Token (опційно для ntfy / обовʼязковий для Gotify)", "en": "Token (optional for ntfy / required for Gotify)", "zh": "Token（ntfy 可选 / Gotify 必填）", "hi": "टोकन (ntfy के लिए वैकल्पिक / Gotify के लिए आवश्यक)", "es": "Token (opcional para ntfy / obligatorio para Gotify)", "fr": "Token (optionnel pour ntfy / requis pour Gotify)", "ar": "Token (اختياري لـ ntfy / مطلوب لـ Gotify)", "pt": "Token (opcional para ntfy / obrigatório para Gotify)", "de": "Token (optional für ntfy / erforderlich für Gotify)", "ja": "トークン（ntfy では任意 / Gotify では必須）"},
    "ph_email_to": {"uk": "Кому (email_to)", "en": "To (email_to)", "zh": "收件人 (email_to)", "hi": "किसे (email_to)", "es": "Para (email_to)", "fr": "À (email_to)", "ar": "إلى (email_to)", "pt": "Para (email_to)", "de": "An (email_to)", "ja": "宛先 (email_to)"},
    "ph_smtp_host": {"uk": "SMTP-сервер (напр. smtp.gmail.com)", "en": "SMTP server (e.g. smtp.gmail.com)", "zh": "SMTP 服务器（例如 smtp.gmail.com）", "hi": "SMTP सर्वर (जैसे smtp.gmail.com)", "es": "Servidor SMTP (p. ej. smtp.gmail.com)", "fr": "Serveur SMTP (ex. smtp.gmail.com)", "ar": "خادم SMTP (مثال: smtp.gmail.com)", "pt": "Servidor SMTP (ex. smtp.gmail.com)", "de": "SMTP-Server (z. B. smtp.gmail.com)", "ja": "SMTPサーバー（例: smtp.gmail.com）"},
    "ph_smtp_port": {"uk": "Порт (587)", "en": "Port (587)", "zh": "端口 (587)", "hi": "पोर्ट (587)", "es": "Puerto (587)", "fr": "Port (587)", "ar": "المنفذ (587)", "pt": "Porta (587)", "de": "Port (587)", "ja": "ポート (587)"},
    "ph_smtp_user": {"uk": "SMTP-користувач (= адреса From)", "en": "SMTP user (= From address)", "zh": "SMTP 用户（= From 地址）", "hi": "SMTP यूज़र (= From पता)", "es": "Usuario SMTP (= dirección From)", "fr": "Utilisateur SMTP (= adresse From)", "ar": "مستخدم SMTP (= عنوان From)", "pt": "Utilizador SMTP (= endereço From)", "de": "SMTP-Benutzer (= Absenderadresse)", "ja": "SMTPユーザー（= Fromアドレス）"},
    "ph_smtp_pass": {"uk": "SMTP-пароль (опційно)", "en": "SMTP password (optional)", "zh": "SMTP 密码（可选）", "hi": "SMTP पासवर्ड (वैकल्पिक)", "es": "Contraseña SMTP (opcional)", "fr": "Mot de passe SMTP (optionnel)", "ar": "كلمة مرور SMTP (اختياري)", "pt": "Palavra-passe SMTP (opcional)", "de": "SMTP-Passwort (optional)", "ja": "SMTPパスワード（任意）"},
    "note_secret": {"uk": "Максимум {n}. Секрети зберігаються в JSON на сервері, на сторінці маскуються.", "en": "Maximum {n}. Secrets are stored in JSON on the server and masked on this page.", "zh": "最多 {n} 个。密钥以 JSON 形式存在服务器上，页面上只显示掩码。", "hi": "अधिकतम {n}। सीक्रेट सर्वर पर JSON में सहेजे जाते हैं, पेज पर मास्क होते हैं।", "es": "Máximo {n}. Los secretos se guardan en JSON en el servidor y se enmascaran en la página.", "fr": "Maximum {n}. Les secrets sont stockés en JSON sur le serveur et masqués sur la page.", "ar": "الحد الأقصى {n}. تُخزَّن الأسرار بصيغة JSON على الخادم وتُقنَّع في الصفحة.", "pt": "Máximo {n}. Os segredos são guardados em JSON no servidor e mascarados na página.", "de": "Maximum {n}. Geheimnisse werden als JSON auf dem Server gespeichert und auf der Seite maskiert.", "ja": "最大 {n}。シークレットはサーバー上の JSON に保存され、ページではマスク表示されます。"},
    "h_stats": {"uk": "Статистика за 24 год", "en": "24 h stats", "zh": "24 小时统计", "hi": "24 घंटे का आंकड़ा", "es": "Estadísticas de 24 h", "fr": "Statistiques 24 h", "ar": "إحصاءات 24 ساعة", "pt": "Estatísticas de 24 h", "de": "Statistik 24 Std.", "ja": "24時間の統計"},
    "h_log": {"uk": "Останні події логу", "en": "Recent log events", "zh": "最近的日志事件", "hi": "हाल के लॉग इवेंट", "es": "Últimos eventos del registro", "fr": "Derniers événements du journal", "ar": "أحدث أحداث السجل", "pt": "Últimos eventos do registo", "de": "Letzte Log-Ereignisse", "ja": "最新のログイベント"},
    "tip_log": {"uk": "DATA/notify_log.jsonl — до 5000 останніх записів {t, channel, ok, err}.", "en": "DATA/notify_log.jsonl — up to 5000 latest entries {t, channel, ok, err}.", "zh": "DATA/notify_log.jsonl — 最多 5000 条最新记录 {t, channel, ok, err}。", "hi": "DATA/notify_log.jsonl — नवीनतम 5000 प्रविष्टियाँ {t, channel, ok, err}।", "es": "DATA/notify_log.jsonl — hasta 5000 últimas entradas {t, channel, ok, err}.", "fr": "DATA/notify_log.jsonl — jusqu'à 5000 dernières entrées {t, channel, ok, err}.", "ar": "DATA/notify_log.jsonl — حتى 5000 سجل أخير {t, channel, ok, err}.", "pt": "DATA/notify_log.jsonl — até 5000 registos mais recentes {t, channel, ok, err}.", "de": "DATA/notify_log.jsonl — bis zu 5000 letzte Einträge {t, channel, ok, err}.", "ja": "DATA/notify_log.jsonl — 最新 5000 件までの記録 {t, channel, ok, err}。"},
    "th_time": {"uk": "Час (UTC)", "en": "Time (UTC)", "zh": "时间 (UTC)", "hi": "समय (UTC)", "es": "Hora (UTC)", "fr": "Heure (UTC)", "ar": "الوقت (UTC)", "pt": "Hora (UTC)", "de": "Zeit (UTC)", "ja": "時刻 (UTC)"},
    "th_channel": {"uk": "Канал", "en": "Channel", "zh": "通道", "hi": "चैनल", "es": "Canal", "fr": "Canal", "ar": "القناة", "pt": "Canal", "de": "Kanal", "ja": "チャネル"},
    "th_result": {"uk": "Результат", "en": "Result", "zh": "结果", "hi": "परिणाम", "es": "Resultado", "fr": "Résultat", "ar": "النتيجة", "pt": "Resultado", "de": "Ergebnis", "ja": "結果"},
    "h_wizard": {"uk": "Швидкий ntfy-майстер", "en": "Quick ntfy wizard", "zh": "ntfy 快速向导", "hi": "त्वरित ntfy विज़ार्ड", "es": "Asistente rápido de ntfy", "fr": "Assistant ntfy rapide", "ar": "معالج ntfy السريع", "pt": "Assistente rápido de ntfy", "de": "Schneller ntfy-Assistent", "ja": "ntfy クイックウィザード"},
    "tip_wizard_server": {"uk": "Публічний ntfy.sh або власний сервер (https://…). Топік згенерується випадково автоматично.", "en": "Public ntfy.sh or your own server (https://…). The topic is generated randomly, automatically.", "zh": "公共 ntfy.sh 或自建服务器（https://…）。主题会自动随机生成。", "hi": "सार्वजनिक ntfy.sh या अपना सर्वर (https://…)। टॉपिक स्वतः यादृच्छिक बनेगा।", "es": "ntfy.sh público o tu propio servidor (https://…). El tema se genera al azar automáticamente.", "fr": "ntfy.sh public ou votre propre serveur (https://…). Le topic est généré automatiquement au hasard.", "ar": "ntfy.sh العام أو خادمك الخاص (https://…). يُولَّد الموضوع عشوائيًا تلقائيًا.", "pt": "ntfy.sh público ou o teu próprio servidor (https://…). O tópico é gerado ao acaso automaticamente.", "de": "Öffentliches ntfy.sh oder eigener Server (https://…). Das Topic wird automatisch zufällig erzeugt.", "ja": "公開 ntfy.sh か自分のサーバー（https://…）。トピックは自動的にランダム生成されます。"},
    "btn_wizard": {"uk": "Створити приватний канал", "en": "Create private channel", "zh": "创建私有通道", "hi": "प्राइवेट चैनल बनाएं", "es": "Crear canal privado", "fr": "Créer un canal privé", "ar": "إنشاء قناة خاصة", "pt": "Criar canal privado", "de": "Privaten Kanal erstellen", "ja": "プライベートチャネルを作成"},
    "wizard_note": {"uk": "Топік згенерується випадково (lh-XXXXXXXXXX), канал одразу зʼявиться у списку. Підпишись на нього в застосунку ntfy — і push готовий.", "en": "The topic is generated randomly (lh-XXXXXXXXXX) and the channel appears in the list right away. Subscribe to it in the ntfy app — and push is ready.", "zh": "主题会随机生成（lh-XXXXXXXXXX），通道会立即出现在列表中。在 ntfy 应用里订阅它——推送就绪。", "hi": "टॉपिक यादृच्छिक बनेगा (lh-XXXXXXXXXX), चैनल तुरंत सूची में आ जाएगा। ntfy ऐप में उसे सब्सक्राइब करें — पुश तैयार।", "es": "El tema se genera al azar (lh-XXXXXXXXXX) y el canal aparece enseguida en la lista. Suscríbete a él en la app ntfy — y el push está listo.", "fr": "Le topic est généré au hasard (lh-XXXXXXXXXX) et le canal apparaît aussitôt dans la liste. Abonne-toi dessus dans l'appli ntfy — et le push est prêt.", "ar": "يُولَّد الموضوع عشوائيًا (lh-XXXXXXXXXX) وتظهر القناة في القائمة فورًا. اشترك فيه في تطبيق ntfy — والإشعارات جاهزة.", "pt": "O tópico é gerado ao acaso (lh-XXXXXXXXXX) e o canal aparece logo na lista. Subscreve-o na app ntfy — e o push está pronto.", "de": "Das Topic wird zufällig erzeugt (lh-XXXXXXXXXX), der Kanal erscheint sofort in der Liste. Abonniere ihn in der ntfy-App — und der Push ist fertig.", "ja": "トピックはランダムに生成され（lh-XXXXXXXXXX）、チャネルはすぐ一覧に現れます。ntfy アプリで購読すればプッシュの準備完了です。"},
    "h_howto": {"uk": "Як підключити ntfy на телефоні", "en": "How to connect ntfy on your phone", "zh": "如何在手机上连接 ntfy", "hi": "फ़ोन पर ntfy कैसे जोड़ें", "es": "Cómo conectar ntfy en el teléfono", "fr": "Comment connecter ntfy sur le téléphone", "ar": "كيفية ربط ntfy على الهاتف", "pt": "Como ligar o ntfy no telefone", "de": "So verbindest du ntfy auf dem Telefon", "ja": "スマホで ntfy を接続する方法"},
    "howto_1": {"uk": "Встанови застосунок <b>ntfy</b> (App Store / Google Play / F-Droid).", "en": "Install the <b>ntfy</b> app (App Store / Google Play / F-Droid).", "zh": "安装 <b>ntfy</b> 应用（App Store / Google Play / F-Droid）。", "hi": "<b>ntfy</b> ऐप इंस्टॉल करें (App Store / Google Play / F-Droid)।", "es": "Instala la app <b>ntfy</b> (App Store / Google Play / F-Droid).", "fr": "Installe l'appli <b>ntfy</b> (App Store / Google Play / F-Droid).", "ar": "ثبّت تطبيق <b>ntfy</b> (App Store / Google Play / F-Droid).", "pt": "Instala a app <b>ntfy</b> (App Store / Google Play / F-Droid).", "de": "Installiere die App <b>ntfy</b> (App Store / Google Play / F-Droid).", "ja": "<b>ntfy</b> アプリをインストールします（App Store / Google Play / F-Droid）。"},
    "howto_2": {"uk": "У застосунку натисни <b>+</b> -> «Subscribe to topic» і введи вигаданий топік, напр. <code>my-hub-7f3k</code> (чим довше і випадковіше — тим краще).", "en": "In the app tap <b>+</b> -> «Subscribe to topic» and enter a made-up topic, e.g. <code>my-hub-7f3k</code> (the longer and more random, the better).", "zh": "在应用里点 <b>+</b> ->「Subscribe to topic」，输入一个自拟的主题，例如 <code>my-hub-7f3k</code>（越长越随机越好）。", "hi": "ऐप में <b>+</b> -> «Subscribe to topic» दबाएँ और एक गढ़ा हुआ टॉपिक डालें, जैसे <code>my-hub-7f3k</code> (जितना लंबा और यादृच्छिक, उतना बेहतर)।", "es": "En la app pulsa <b>+</b> -> «Subscribe to topic» e introduce un tema inventado, p. ej. <code>my-hub-7f3k</code> (cuanto más largo y aleatorio, mejor).", "fr": "Dans l'appli, appuie sur <b>+</b> -> « Subscribe to topic » et entre un topic inventé, p. ex. <code>my-hub-7f3k</code> (plus c'est long et aléatoire, mieux c'est).", "ar": "في التطبيق اضغط <b>+</b> -> «Subscribe to topic» وأدخل موضوعًا من عندك، مثل <code>my-hub-7f3k</code> (كل ما كان أطول وأكثر عشوائية كان أفضل).", "pt": "Na app toca em <b>+</b> -> «Subscribe to topic» e introduz um tópico inventado, ex. <code>my-hub-7f3k</code> (quanto mais longo e aleatório, melhor).", "de": "Tippe in der App auf <b>+</b> -> „Subscribe to topic“ und gib einen ausgedachten Topic ein, z. B. <code>my-hub-7f3k</code> (je länger und zufälliger, desto besser).", "ja": "アプリで <b>+</b> ->「Subscribe to topic」を押し、自分で考えたトピックを入力します（例: <code>my-hub-7f3k</code>。長くてランダムなほど良い）。"},
    "howto_3": {"uk": "Додай тут канал типу <b>ntfy</b> з URL <code>https://ntfy.sh/my-hub-7f3k</code>.", "en": "Add a channel of type <b>ntfy</b> here with the URL <code>https://ntfy.sh/my-hub-7f3k</code>.", "zh": "在这里添加一个 <b>ntfy</b> 类型的通道，URL 为 <code>https://ntfy.sh/my-hub-7f3k</code>。", "hi": "यहाँ URL <code>https://ntfy.sh/my-hub-7f3k</code> के साथ <b>ntfy</b> प्रकार का चैनल जोड़ें।", "es": "Añade aquí un canal de tipo <b>ntfy</b> con la URL <code>https://ntfy.sh/my-hub-7f3k</code>.", "fr": "Ajoute ici un canal de type <b>ntfy</b> avec l'URL <code>https://ntfy.sh/my-hub-7f3k</code>.", "ar": "أضف هنا قناة من نوع <b>ntfy</b> بالعنوان <code>https://ntfy.sh/my-hub-7f3k</code>.", "pt": "Adiciona aqui um canal do tipo <b>ntfy</b> com o URL <code>https://ntfy.sh/my-hub-7f3k</code>.", "de": "Füge hier einen Kanal vom Typ <b>ntfy</b> mit der URL <code>https://ntfy.sh/my-hub-7f3k</code> hinzu.", "ja": "ここに URL <code>https://ntfy.sh/my-hub-7f3k</code> の <b>ntfy</b> 型チャネルを追加します。"},
    "howto_4": {"uk": "Готово: ntfy.sh — безкоштовний, push іде без власного сервера. Для приватності можна підняти self-hosted ntfy і вказати його URL.", "en": "Done: ntfy.sh is free, push works without your own server. For privacy you can run self-hosted ntfy and use its URL.", "zh": "完成：ntfy.sh 免费，无需自有服务器即可推送。为了隐私可以自建 ntfy 并填它的 URL。", "hi": "हो गया: ntfy.sh मुफ़्त है, अपना सर्वर ज़रूरी नहीं। निजता के लिए self-hosted ntfy चला सकते हैं और उसका URL दे सकते हैं।", "es": "Listo: ntfy.sh es gratuito, el push funciona sin servidor propio. Para privacidad puedes montar un ntfy self-hosted y poner su URL.", "fr": "Voilà : ntfy.sh est gratuit, le push marche sans serveur personnel. Pour la confidentialité, tu peux héberger ntfy toi-même et indiquer son URL.", "ar": "تم: خدمة ntfy.sh مجانية، والإشعارات تعمل دون خادم خاص. وللخصوصية يمكنك تشغيل ntfy على خادمك واستخدام عنوانه.", "pt": "Feito: o ntfy.sh é gratuito, o push funciona sem servidor próprio. Para privacidade podes alojar o ntfy tu mesmo e indicar o URL.", "de": "Fertig: ntfy.sh ist kostenlos, Push läuft ohne eigenen Server. Für Privatsphäre kannst du self-hosted ntfy aufsetzen und dessen URL angeben.", "ja": "以上です：ntfy.sh は無料で、自前サーバーなしでプッシュできます。プライバシーのため self-hosted ntfy を立ててその URL を指定しても構いません。"},
    "howto_topic_warn": {"uk": "Топік знати = мати доступ до сповіщень, тому не публікуй його.", "en": "Knowing the topic = having access to the notifications, so don't publish it.", "zh": "知道主题 = 能收到通知，所以别公开它。", "hi": "टॉपिक जानना = सूचनाओं तक पहुँच, इसलिए उसे पब्लिश न करें।", "es": "Saber el tema = tener acceso a las notificaciones, así que no lo publiques.", "fr": "Connaître le topic = avoir accès aux notifications, donc ne le publie pas.", "ar": "معرفة الموضوع = الوصول إلى الإشعارات، لذا لا تنشره.", "pt": "Saber o tópico = ter acesso às notificações, por isso não o publiques.", "de": "Wer den Topic kennt, hat Zugriff auf die Benachrichtigungen — veröffentliche ihn also nicht.", "ja": "トピックを知る＝通知にアクセスできるということ。公開しないでください。"},
    "err_unknown_type": {"uk": "невідомий тип каналу", "en": "unknown channel type", "zh": "未知通道类型", "hi": "अज्ञात चैनल प्रकार", "es": "tipo de canal desconocido", "fr": "type de canal inconnu", "ar": "نوع قناة غير معروف", "pt": "tipo de canal desconhecido", "de": "unbekannter Kanaltyp", "ja": "不明なチャネル種別"},
    "err_bad_server": {"uk": "URL сервера має починатися з http", "en": "Server URL must start with http", "zh": "服务器 URL 必须以 http 开头", "hi": "सर्वर URL http से शुरू होना चाहिए", "es": "La URL del servidor debe empezar por http", "fr": "L'URL du serveur doit commencer par http", "ar": "يجب أن يبدأ عنوان الخادم بـ http", "pt": "O URL do servidor tem de começar por http", "de": "Server-URL muss mit http beginnen", "ja": "サーバー URL は http で始まる必要があります"},
    "h_hooks": {"uk": "Хуки подій", "en": "Event hooks", "zh": "事件钩子", "hi": "इवेंट हुक", "es": "Ganchos de eventos", "fr": "Hooks d'événements", "ar": "خطافات الأحداث", "pt": "Ganchos de eventos", "de": "Ereignis-Hooks", "ja": "イベントフック"},
    "tip_hooks": {"uk": "Фоновий спостерігач перевіряє кожні 60 с: docker, диск, помилки генерацій, нова версія панелі. Поріг і пауза — тут; fire_event(event, **vars) доступний іншим модулям.", "en": "A background watcher checks every 60 s: docker, disk, generation errors, new panel version. Threshold and pause are set here; fire_event(event, **vars) is available to other modules.", "zh": "后台监视器每 60 秒检查一次：docker、磁盘、生成错误、面板新版本。阈值和暂停在这里设置；fire_event(event, **vars) 供其他模块调用。", "hi": "बैकग्राउंड वॉचर हर 60 सेकंड में जाँचता है: docker, डिस्क, जनरेशन त्रुटियाँ, पैनल का नया वर्ज़न। सीमा और विराम यहीं सेट होते हैं; fire_event(event, **vars) दूसरे मॉड्यूल के लिए उपलब्ध है।", "es": "Un vigilante en segundo plano comprueba cada 60 s: docker, disco, errores de generación, nueva versión del panel. Umbral y pausa se ajustan aquí; fire_event(event, **vars) está disponible para otros módulos.", "fr": "Un observateur en arrière-plan vérifie toutes les 60 s : docker, disque, erreurs de génération, nouvelle version du panneau. Seuil et pause se règlent ici ; fire_event(event, **vars) est accessible aux autres modules.", "ar": "يراقب المراقب الخلفي كل 60 ثانية: docker والقرص وأخطاء التوليد ونسخة جديدة من اللوحة. الحد والإيقاف يُضبطان هنا؛ وfire_event(event, **vars) متاح للوحدات الأخرى.", "pt": "Um observador em segundo plano verifica a cada 60 s: docker, disco, erros de geração, nova versão do painel. Limiar e pausa ajustam-se aqui; fire_event(event, **vars) está disponível para outros módulos.", "de": "Ein Hintergrund-Watcher prüft alle 60 s: docker, Festplatte, Generierungsfehler, neue Panel-Version. Schwelle und Pause stehen hier; fire_event(event, **vars) steht anderen Modulen zur Verfügung.", "ja": "バックグラウンドの監視が 60 秒ごとに確認します：docker、ディスク、生成エラー、パネルの新バージョン。しきい値と停止期間はここで設定。fire_event(event, **vars) は他モジュールから利用できます。"},
    "th_event": {"uk": "Подія", "en": "Event", "zh": "事件", "hi": "इवेंट", "es": "Evento", "fr": "Événement", "ar": "الحدث", "pt": "Evento", "de": "Ereignis", "ja": "イベント"},
    "th_threshold": {"uk": "Поріг", "en": "Threshold", "zh": "阈值", "hi": "सीमा", "es": "Umbral", "fr": "Seuil", "ar": "الحد", "pt": "Limiar", "de": "Schwellwert", "ja": "しきい値"},
    "th_debounce": {"uk": "Пауза (хв)", "en": "Pause (min)", "zh": "暂停 (分钟)", "hi": "विराम (मिनट)", "es": "Pausa (min)", "fr": "Pause (min)", "ar": "الإيقاف المؤقت (دقيقة)", "pt": "Pausa (min)", "de": "Pause (Min.)", "ja": "一時停止 (分)"},
    "btn_save_templates": {"uk": "Зберегти шаблони", "en": "Save templates", "zh": "保存模板", "hi": "टेम्पलेट सहेजें", "es": "Guardar plantillas", "fr": "Enregistrer les modèles", "ar": "حفظ القوالب", "pt": "Guardar modelos", "de": "Vorlagen speichern", "ja": "テンプレートを保存"},
    "hook_docker_down": {"uk": "Контейнер зупинився/впав", "en": "Container stopped/crashed", "zh": "容器已停止/崩溃", "hi": "कंटेनर रुक गया/गिर गया", "es": "Contenedor detenido/caído", "fr": "Conteneur arrêté/planté", "ar": "توقف الحاوية/انهار", "pt": "Contentor parado/caiu", "de": "Container gestoppt/abgestürzt", "ja": "コンテナが停止/クラッシュ"},
    "hook_docker_up": {"uk": "Контейнер знову запущений", "en": "Container running again", "zh": "容器恢复运行", "hi": "कंटेनर फिर चालू", "es": "Contenedor en marcha de nuevo", "fr": "Conteneur de nouveau en marche", "ar": "الحاوية تعمل من جديد", "pt": "Contentor outra vez em execução", "de": "Container läuft wieder", "ja": "コンテナが再び稼働"},
    "hook_disk_high": {"uk": "Диск заповнений понад поріг", "en": "Disk filled beyond threshold", "zh": "磁盘占用超过阈值", "hi": "डिस्क सीमा से अधिक भर गई", "es": "Disco lleno por encima del umbral", "fr": "Disque rempli au-delà du seuil", "ar": "امتلأ القرص فوق الحد", "pt": "Disco cheio acima do limiar", "de": "Festplatte über Schwellwert voll", "ja": "ディスクがしきい値を超えて満杯"},
    "hook_gen_error": {"uk": "Помилки генерації (HTTP 5xx від ollama)", "en": "Generation errors (HTTP 5xx from ollama)", "zh": "生成错误（ollama 返回 HTTP 5xx）", "hi": "जनरेशन त्रुटियाँ (ollama से HTTP 5xx)", "es": "Errores de generación (HTTP 5xx de ollama)", "fr": "Erreurs de génération (HTTP 5xx d'ollama)", "ar": "أخطاء التوليد (HTTP 5xx من ollama)", "pt": "Erros de geração (HTTP 5xx do ollama)", "de": "Generierungsfehler (HTTP 5xx von ollama)", "ja": "生成エラー（ollama の HTTP 5xx）"},
    "hook_update_available": {"uk": "Нова версія панелі", "en": "New panel version", "zh": "面板新版本", "hi": "पैनल का नया वर्ज़न", "es": "Nueva versión del panel", "fr": "Nouvelle version du panneau", "ar": "نسخة جديدة من اللوحة", "pt": "Nova versão do painel", "de": "Neue Panel-Version", "ja": "パネルの新バージョン"},
    "hook_dataset_done": {"uk": "Завантаження датасету завершилося", "en": "Dataset download finished", "zh": "数据集下载完成", "hi": "डेटासेट डाउनलोड पूरा हुआ", "es": "Descarga del conjunto de datos terminada", "fr": "Téléchargement du jeu de données terminé", "ar": "اكتمل تنزيل مجموعة البيانات", "pt": "Descarregamento do conjunto de dados concluído", "de": "Datensatz-Download abgeschlossen", "ja": "データセットのダウンロード完了"},
})

router = APIRouter()

CHANNELS_FILE = DATA / "notify_channels.json"
LOG_FILE = DATA / "notify_log.jsonl"
LOG_CAP = 5000
TYPES = ("webhook", "discord", "ntfy", "gotify", "email_smtp")
MAX_CHANNELS = 20
_lock = threading.Lock()


# ---------- зберігання ----------
def load_channels() -> dict:
    try:
        d = json.loads(read_json_compat(CHANNELS_FILE))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        d = {}
    chans = d.get("channels")
    if not isinstance(chans, list):
        chans = []
    for c in chans:
        c.setdefault("id", secrets.token_hex(4))
        c.setdefault("type", "webhook")
        c.setdefault("name", "")
        c.setdefault("url", "")
        c.setdefault("token", "")
        c.setdefault("email_to", "")
        c.setdefault("smtp_host", "")
        c.setdefault("smtp_port", 587)
        c.setdefault("smtp_user", "")
        c.setdefault("smtp_pass", "")
        c.setdefault("enabled", True)
        c.setdefault("created", _now())
    d["channels"] = chans
    return d


def save_channels(d: dict):
    with _lock:
        CHANNELS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_log() -> list:
    try:
        return LOG_FILE.read_text().splitlines()
    except OSError:
        return []


def _log(entry: dict):
    with _lock:
        try:
            with LOG_FILE.open("a") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            lines = LOG_FILE.read_text().splitlines()
            if len(lines) > LOG_CAP:
                LOG_FILE.write_text("\n".join(lines[-LOG_CAP:]) + "\n")
        except OSError:
            pass


def _mask(s: str) -> str:
    """Маска секрету на сторінці: перші 4 символи + ***."""
    s = s or ""
    return (s[:4] + "***") if len(s) > 4 else "***"


# ---------- HTTP-хелпер ----------
def _post(url: str, data: bytes, headers: dict, timeout: int = 10):
    req = _Req(url, data=data, headers=headers, method="POST")
    with _urlopen(req, timeout=timeout) as r:
        r.read()
    return True, "OK — надіслано"


# ---------- канали ----------
def _send_webhook(ch: dict, title: str, body: str):
    payload = {"title": title, "body": body, "ts": int(time.time())}
    return _post(ch["url"], json.dumps(payload).encode(),
                 {"Content-Type": "application/json"})


def _send_discord(ch: dict, title: str, body: str):
    payload = {"content": ("**" + title + "**\n" + body)[:2000]}
    return _post(ch["url"], json.dumps(payload).encode(),
                 {"Content-Type": "application/json"})


def _send_ntfy(ch: dict, title: str, body: str):
    url, headers = ch["url"], {}
    try:
        title.encode("ascii")
        headers["Title"] = title
    except UnicodeEncodeError:
        # не-ASCII у заголовку HTTP заборонено — ntfy приймає ?title=
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}title={quote(title)}"
    if ch.get("token"):
        headers["Authorization"] = "Bearer " + ch["token"]
    return _post(url, body.encode("utf-8"), headers)


def _send_gotify(ch: dict, title: str, body: str):
    url = ch["url"].rstrip("/")
    if "/message" not in url:
        url += "/message"
    tok = ch.get("token") or ""
    if tok and "token=" not in url:
        url += ("&" if "?" in url else "?") + "token=" + quote(tok)
    payload = {"title": title, "message": body, "priority": 5}
    return _post(url, json.dumps(payload).encode(),
                 {"Content-Type": "application/json"})


def _send_email(ch: dict, title: str, body: str):
    host = (ch.get("smtp_host") or "").strip()
    to = (ch.get("email_to") or "").strip()
    if not host or not to:
        return False, "skip: SMTP не налаштовано (потрібні smtp_host і email_to)"
    user = (ch.get("smtp_user") or "").strip()
    try:
        port = int(ch.get("smtp_port") or 587)
    except (TypeError, ValueError):
        port = 587
    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = user or "localhub@localhost"
    msg["To"] = to
    msg.set_content(body)
    with smtplib.SMTP(host, port, timeout=10) as s:
        try:
            s.starttls()
        except smtplib.SMTPException:
            pass  # сервер без STARTTLS — шлемо як є
        if user and ch.get("smtp_pass"):
            s.login(user, ch["smtp_pass"])
        s.send_message(msg)
    return True, f"OK — лист надіслано на {to}"


_SENDERS = {"webhook": _send_webhook, "discord": _send_discord,
            "ntfy": _send_ntfy, "gotify": _send_gotify,
            "email_smtp": _send_email}


def _send_one(ch: dict, title: str, body: str):
    fn = _SENDERS.get(ch.get("type"))
    if fn is None:
        return False, f"невідомий тип каналу: {ch.get('type')}"
    try:
        return fn(ch, title, body)
    except Exception as ex:
        return False, str(ex)[:200]


def send_notify(title: str, body: str) -> list:
    """Синхронно шле у ВСІ enabled-канали; логує кожен результат. -> [(id, ok, err)]."""
    results = []
    for ch in load_channels()["channels"]:
        if not ch.get("enabled"):
            continue
        ok, err = _send_one(ch, title, body)
        _log({"t": _now(), "channel": ch["id"], "ok": ok, "err": err})
        results.append((ch["id"], ok, err))
    return results


NOTIFY_HOOK = send_notify


# ---------- лог: агрегати ----------
def _last_send(channels: list) -> dict:
    last = {}
    for line in _read_log():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        last[d.get("channel", "")] = d
    return {c["id"]: last[c["id"]] for c in channels if c["id"] in last}


def _stats24(channels: list) -> dict:
    cutoff = time.time() - 86400
    st = {c["id"]: [0, 0] for c in channels}  # [ok, fail]
    for line in _read_log():
        try:
            d = json.loads(line)
            ts = datetime.fromisoformat(d["t"]).timestamp()
        except (json.JSONDecodeError, KeyError, ValueError):
            continue
        if ts < cutoff or d.get("channel") not in st:
            continue
        st[d["channel"]][0 if d.get("ok") else 1] += 1
    return st


def _log_tail(n: int) -> list:
    out = []
    for line in reversed(_read_log()):
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
        if len(out) >= n:
            break
    return out


# ---------- сторінка ----------
def _target_html(ch: dict) -> str:
    t = ch["type"]
    if t == "email_smtp":
        port = ch.get("smtp_port") or 587
        return (f"{e(ch.get('smtp_host') or '—')}: {e(port)} -> "
                f"{e(ch.get('email_to') or '—')} · user {e(_mask(ch.get('smtp_user', '')))}")
    s = e(_mask(ch.get("url", "")))
    if t in ("ntfy", "gotify") and ch.get("token"):
        s += f" · token {e(_mask(ch['token']))}"
    if t == "email_smtp" and ch.get("smtp_pass"):
        s += f" · pass {e(_mask(ch['smtp_pass']))}"
    return s


_TYPE_LABEL = {"webhook": "Webhook", "discord": "Discord", "ntfy": "ntfy",
               "gotify": "Gotify", "email_smtp": "Email (SMTP)"}


@router.get("/notify", response_class=HTMLResponse)
def notify_page(req: Request, test: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    chans = load_channels()["channels"]
    last = _last_send(chans)
    stats = _stats24(chans)
    names = {c["id"]: (c.get("name") or c["id"]) for c in chans}

    note = ""
    topic = req.query_params.get("topic", "")
    if topic:
        note = (f"<div class='top-note'>"
                f"{_i18n.tr('notify.note_created').format(topic=e(topic))}</div>")
    if test:
        from urllib.parse import unquote as _uq
        if test == "ok":
            note = f"<div class='top-note'>{_i18n.tr('notify.flash_test_ok')}</div>"
        elif test.startswith("fail:"):
            note = (f"<div class='top-note'>"
                    f"{_i18n.tr('notify.flash_test_fail').format(err=e(_uq(test[5:])))}</div>")
        elif test == "notfound":
            note = f"<div class='top-note'>{_i18n.tr('notify.flash_notfound')}</div>"
        elif test == "max":
            note = (f"<div class='top-note'>"
                    f"{_i18n.tr('notify.flash_max').format(n=MAX_CHANNELS)}</div>")
        elif test == "fmt":
            note = f"<div class='top-note'>{_i18n.tr('notify.flash_fmt')}</div>"

    rows = ""
    for c in chans:
        st = last.get(c["id"])
        if st:
            ok = bool(st.get("ok"))
            last_cell = (f"<span class='{'ok' if ok else 'err'}'>{'ok' if ok else 'fail'}</span> "
                         f"<span class='mut'>{e(st.get('t', '')[11:16])} UTC "
                         f"{e((st.get('err') or '')[:60])}</span>")
        else:
            last_cell = "<span class='mut'>—</span>"
        s = stats.get(c["id"], [0, 0])
        stat_cell = f"<span class='ok'>{s[0]} ok</span> / <span class='err'>{s[1]} fail</span>"
        rows += (f"<tr><td><b>{e(_TYPE_LABEL.get(c['type'], c['type']))}</b></td>"
                 f"<td>{e(c.get('name') or '—')}</td>"
                 f"<td><code>{_target_html(c)}</code></td>"
                 f"<td><span class='badge {'ok' if c.get('enabled') else ''}'>"
                 f"{_i18n.tr('notify.st_on') if c.get('enabled') else _i18n.tr('notify.st_off')}</span></td>"
                 f"<td>{stat_cell}</td><td>{last_cell}</td>"
                 f"<td><form class='inline' method='post' action='/notify/test'>"
                 f"<input type='hidden' name='id' value='{e(c['id'])}'>"
                 f"<button class='gray'>{_i18n.tr('notify.btn_test')}</button></form> "
                 f"<form class='inline' method='post' action='/notify/toggle'>"
                 f"<input type='hidden' name='id' value='{e(c['id'])}'>"
                 f"<button class='gray'>{_i18n.tr('ui.disable') if c.get('enabled') else _i18n.tr('ui.enable')}</button></form> "
                 f"<form class='inline' method='post' action='/notify/delete' "
                 f"onsubmit=\"return confirm('{e(_i18n.tr('notify.confirm_delete_channel'))}')\">"
                 f"<input type='hidden' name='id' value='{e(c['id'])}'>"
                 f"<button class='danger'>{_i18n.tr('ui.delete')}</button></form></td></tr>")
    if not rows:
        rows = (f"<tr><td colspan='7' class='mut'>{_i18n.tr('notify.empty_channels')}"
                "</td></tr>")

    stat_rows = "".join(
        f"<div class='kv'><span>{e(names.get(cid, cid))}</span>"
        f"<span><span class='ok'>{v[0]} ok</span> / <span class='err'>{v[1]} fail</span></span></div>"
        for cid, v in stats.items()) or f"<span class='mut'>{_i18n.tr('notify.empty_stats')}</span>"

    log_rows = ""
    for d in _log_tail(30):
        ok = bool(d.get("ok"))
        log_rows += (f"<tr><td class='mut'>{e(str(d.get('t', ''))[11:19])}</td>"
                     f"<td>{e(names.get(d.get('channel'), d.get('channel', '—')))}</td>"
                     f"<td><span class='badge {'ok' if ok else 'bad'}'>{'ok' if ok else 'fail'}</span></td>"
                     f"<td class='mut'>{e(str(d.get('err') or ''))}</td></tr>")
    if not log_rows:
        log_rows = f"<tr><td colspan='4' class='mut'>{_i18n.tr('notify.empty_log')}</td></tr>"

    body = f"""
{head(_i18n.tr('nav.notify'), _i18n.tr('notify.sub'))}
{note}
<h2>{_i18n.tr('notify.h_channels')} <span class='mut' data-tip='{e(_i18n.tr('notify.tip_channels'))}'>{e(_i18n.tr('ui.details'))}</span></h2>
<div class='card'>
<table><tr><th>{_i18n.tr('notify.th_type')}</th><th>{_i18n.tr('ui.name')}</th><th>{_i18n.tr('notify.th_target')}</th><th>{_i18n.tr('notify.th_state')}</th><th>{_i18n.tr('notify.th_24h')}</th><th>{_i18n.tr('notify.th_last')}</th><th>{_i18n.tr('ui.actions')}</th></tr>{rows}</table>
</div>
<h2>{_i18n.tr('notify.h_add')}</h2>
<div class='card'>
<form method='post' action='/notify/add'>
<div class='row'>
<select name='type' id='nt-type' onchange='ntShow(this.value)' style='min-width:min(170px,100%)'>
<option value='webhook'>Webhook</option>
<option value='discord'>Discord</option>
<option value='ntfy'>ntfy</option>
<option value='gotify'>Gotify</option>
<option value='email_smtp'>Email (SMTP)</option>
</select>
<input name='name' placeholder='{e(_i18n.tr('notify.ph_name'))}' style='flex:1;min-width:min(180px,100%)'>
</div>
<div id='f-url' style='margin-top:8px'><input name='url' placeholder='URL (webhook / ntfy.sh/topic / gotify-URL)' style='width:100%'
 data-tip='{e(_i18n.tr('notify.tip_url'))}'></div>
<div id='f-token' style='margin-top:8px;display:none'><input name='token' placeholder='{e(_i18n.tr('notify.ph_token'))}' style='width:100%'></div>
<div id='f-email_to' style='margin-top:8px;display:none'><input name='email_to' placeholder='{e(_i18n.tr('notify.ph_email_to'))}' style='width:100%'></div>
<div id='f-smtp_host' style='margin-top:8px;display:none'><div class='row'>
<input name='smtp_host' placeholder='{e(_i18n.tr('notify.ph_smtp_host'))}' style='flex:2;min-width:min(200px,100%)'>
<input name='smtp_port' placeholder='{e(_i18n.tr('notify.ph_smtp_port'))}' style='flex:1;min-width:min(90px,100%)' value='587'>
</div></div>
<div id='f-smtp_user' style='margin-top:8px;display:none'><input name='smtp_user' placeholder='{e(_i18n.tr('notify.ph_smtp_user'))}' style='width:100%'></div>
<div id='f-smtp_pass' style='margin-top:8px;display:none'><input name='smtp_pass' type='password' placeholder='{e(_i18n.tr('notify.ph_smtp_pass'))}' style='width:100%'></div>
<br><button>{_i18n.tr('notify.h_add')}</button>
<span class='mut' style='margin-left:12px'>{e(_i18n.tr('notify.note_secret').format(n=MAX_CHANNELS))}</span>
</form>
</div>
<script>
function ntShow(t){{
var m={{webhook:['f-url'],discord:['f-url'],ntfy:['f-url','f-token'],gotify:['f-url','f-token'],
email_smtp:['f-email_to','f-smtp_host','f-smtp_port','f-smtp_user','f-smtp_pass']}};
['f-url','f-token','f-email_to','f-smtp_host','f-smtp_port','f-smtp_user','f-smtp_pass'].forEach(function(id){{
var el=document.getElementById(id); if(el) el.style.display=(m[t]||[]).indexOf(id)>=0?'':'none';}});
}}
ntShow(document.getElementById('nt-type').value);
</script>
<h2>{_i18n.tr('notify.h_stats')}</h2>
<div class='card'>{stat_rows}</div>
<h2>{_i18n.tr('notify.h_log')} <span class='mut' data-tip='{e(_i18n.tr('notify.tip_log'))}'>{e(_i18n.tr('ui.details'))}</span></h2>
<div class='card'>
<table><tr><th>{_i18n.tr('notify.th_time')}</th><th>{_i18n.tr('notify.th_channel')}</th><th>{_i18n.tr('notify.th_result')}</th><th>{_i18n.tr('ui.error')}</th></tr>{log_rows}</table>
</div>
{_hooks_html()}
<h2>{_i18n.tr('notify.h_wizard')}</h2>
<div class='card'><form method='post' action='/notify/wizard'>
<div class='row'>
<input name='server' value='https://ntfy.sh' maxlength='120' style='flex:1;min-width:min(200px,100%)' data-tip='{e(_i18n.tr('notify.tip_wizard_server'))}'>
<button>{_i18n.tr('notify.btn_wizard')}</button>
</div>
<p class='mut' style='margin:8px 0 0'>{e(_i18n.tr('notify.wizard_note'))}</p>
</form></div>
<h2>{_i18n.tr('notify.h_howto')}</h2>
<div class='card'>
<ol style='margin:4px 0 0;padding-left:20px;line-height:1.8'>
<li>{_i18n.tr('notify.howto_1')}</li>
<li>{_i18n.tr('notify.howto_2')}</li>
<li>{_i18n.tr('notify.howto_3')}</li>
<li>{e(_i18n.tr('notify.howto_4'))}</li>
</ol>
<span class='mut'>{e(_i18n.tr('notify.howto_topic_warn'))}</span>
</div>"""
    return page(_i18n.tr("nav.notify"), body, active="/notify")


# ---------- дії ----------
def _find(chans: list, cid: str):
    for c in chans:
        if c["id"] == cid:
            return c
    return None


@router.post("/notify/add")
async def notify_add(req: Request, type: str = Form(""), name: str = Form(""),
                     url: str = Form(""), token: str = Form(""),
                     email_to: str = Form(""), smtp_host: str = Form(""),
                     smtp_port: str = Form(""), smtp_user: str = Form(""),
                     smtp_pass: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    type = type.strip()
    if type not in TYPES:
        return RedirectResponse("/notify?test=fail:" + quote(_i18n.tr("notify.err_unknown_type")), 303)
    d = load_channels()
    if len(d["channels"]) >= MAX_CHANNELS:
        return RedirectResponse("/notify?test=max", 303)
    url, token = url.strip(), token.strip()
    email_to, smtp_host, smtp_user = email_to.strip(), smtp_host.strip(), smtp_user.strip()
    ok = True
    if type in ("webhook", "discord", "ntfy", "gotify") and not url.startswith("http"):
        ok = False
    if type == "gotify" and not token:
        ok = False
    if type == "email_smtp" and (not smtp_host or not email_to):
        ok = False
    if not ok:
        audit("notify_add_reject", type)
        return RedirectResponse("/notify?test=fmt", 303)
    try:
        port = int(smtp_port) if smtp_port.strip() else 587
    except ValueError:
        port = 587
    d["channels"].append({"id": secrets.token_hex(4), "type": type,
                          "name": (name.strip() or _TYPE_LABEL[type])[:40],
                          "url": url, "token": token, "email_to": email_to,
                          "smtp_host": smtp_host, "smtp_port": port,
                          "smtp_user": smtp_user, "smtp_pass": smtp_pass,
                          "enabled": True, "created": _now()})
    save_channels(d)
    audit("notify_add", f"{type}:{(name.strip() or type)[:30]}")
    return RedirectResponse("/notify", 303)


@router.post("/notify/toggle")
async def notify_toggle(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    d = load_channels()
    c = _find(d["channels"], id)
    if not c:
        return RedirectResponse("/notify?test=notfound", 303)
    c["enabled"] = not c.get("enabled", True)
    save_channels(d)
    audit("notify_toggle", f"{c.get('name', c['id'])[:30]} -> {c['enabled']}")
    return RedirectResponse("/notify", 303)


@router.post("/notify/delete")
async def notify_delete(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    d = load_channels()
    c = _find(d["channels"], id)
    if not c:
        return RedirectResponse("/notify?test=notfound", 303)
    d["channels"].remove(c)
    save_channels(d)
    audit("notify_delete", f"{c.get('type', '')}:{c.get('name', c['id'])[:30]}")
    return RedirectResponse("/notify", 303)


@router.post("/notify/test")
async def notify_test(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    d = load_channels()
    c = _find(d["channels"], id)
    if not c:
        return RedirectResponse("/notify?test=notfound", 303)
    ok, err = _send_one(c, "LocalHub test", "Тестове повідомлення з хабу сповіщень LocalHub.")
    _log({"t": _now(), "channel": c["id"], "ok": ok, "err": err})
    audit("notify_test", f"{c.get('name', c['id'])[:30]}: {'ok' if ok else err[:80]}")
    if ok:
        return RedirectResponse("/notify?test=ok", 303)
    return RedirectResponse("/notify?test=fail:" + quote(f"{c.get('name', c['id'])}: {err[:140]}"), 303)


# ---------- ntfy-майстер: приватний топік в один клік ----------
def _new_topic() -> str:
    return "lh-" + secrets.token_hex(5)   # 10 випадкових символів


@router.post("/notify/wizard")
async def notify_wizard(req: Request, server: str = Form("")):
    """Створює ntfy-канал з автоматично згенерованим випадковим топіком.
    Топік показуємо ОДИН раз у нотатці — далі він лише в маскованому вигляді."""
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    base = (server.strip() or "https://ntfy.sh").rstrip("/")
    if not base.startswith("http"):
        return RedirectResponse("/notify?test=fail:" + quote(_i18n.tr("notify.err_bad_server")), 303)
    topic = _new_topic()
    d = load_channels()
    if len(d["channels"]) >= MAX_CHANNELS:
        return RedirectResponse("/notify?test=max", 303)
    d["channels"].append({"id": secrets.token_hex(4), "type": "ntfy",
                          "name": "Телефон (ntfy)", "url": f"{base}/{topic}",
                          "token": "", "email_to": "", "smtp_host": "",
                          "smtp_port": 587, "smtp_user": "", "smtp_pass": "",
                          "enabled": True, "created": _now()})
    save_channels(d)
    audit("notify_wizard", "ntfy topic created")
    # топік у query — безпечено тим, що сторінка лише за сесією; показуємо один раз
    return RedirectResponse("/notify?topic=" + quote(topic), 303)


# ---------- хуки подій: авто-повідомлення ----------
HOOKS_FILE = DATA / "notify_hooks.json"
HOOK_STATE = DATA / "notify_hooks_state.json"

HOOKS_META = {
    "docker_down": {
                    "title": "Docker: {name} не працює",
                    "body": "Контейнер {name} зник зі списку запущених ({time}).",
                    "debounce_min": 30},
    "docker_up": {
                  "title": "Docker: {name} запущений",
                  "body": "Контейнер {name} знову працює ({time}).",
                  "debounce_min": 30},
    "disk_high": {
                  "title": "Диск: {pct}% зайнято",
                  "body": "Кореневий розділ: {pct}% ({free} вільно). Поріг {threshold}%.",
                  "debounce_min": 360, "threshold": 90},
    "gen_error": {
                  "title": "Ollama: помилки генерації",
                  "body": "За останній цикл: {count} запитів з HTTP 5xx. Останній: {last}.",
                  "debounce_min": 10},
    "update_available": {
                         "title": "LocalHub: доступне оновлення {tag}",
                         "body": "Нова версія панелі: {tag}. Онови у розділі «Оновлення панелі».",
                         "debounce_min": 1440},
    "dataset_done": {
                     "title": "Датасет завантажено: {name}",
                     "body": "Завантаження завершено: {name} ({size}).",
                     "debounce_min": 0},
}


def _load_hooks() -> dict:
    try:
        return json.loads(read_json_compat(HOOKS_FILE))
    except (OSError, ValueError):
        return {}


def _save_hooks(d: dict):
    HOOKS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def fire_event(event: str, **vars) -> int:
    """Публічний API: інші моделі викликають fire_event('dataset_done', name=...).
    Повертає кількість каналів, куди реально пішло повідомлення."""
    hooks = _load_hooks()
    meta = HOOKS_META.get(event)
    if meta is None:
        return 0
    conf = hooks.get(event, {})
    if conf.get("enabled") is False:
        return 0
    st = _load_state_js()
    now = time.time()
    last = st.get("last_fire", {}).get(event, 0)
    deb = conf.get("debounce_min", meta["debounce_min"]) * 60
    if deb and now - last < deb:
        return 0
    title = (conf.get("title") or meta["title"]).format(
        **{**{k: "—" for k in ("name", "pct", "free", "threshold", "count", "last", "tag", "size", "time")}, **vars})
    body = (conf.get("body") or meta["body"]).format(
        **{**{k: "—" for k in ("name", "pct", "free", "threshold", "count", "last", "tag", "size", "time")}, **vars})
    results = send_notify(title, body)
    st.setdefault("last_fire", {})[event] = now
    _save_state_js(st)
    return len([r for r in results if r[1]])


def _load_state_js() -> dict:
    try:
        return json.loads(read_json_compat(HOOK_STATE))
    except (OSError, ValueError):
        return {}


def _save_state_js(st: dict):
    HOOK_STATE.write_text(json.dumps(st), encoding="utf-8")


def _running_set() -> set:
    import subprocess as _sp
    try:
        r = _sp.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True,
                    text=True, timeout=20)
        return set((r.stdout or "").split())
    except Exception:
        return set()


def _disk_pct() -> tuple[int, str]:
    import shutil as _sh
    u = _sh.disk_usage("/")
    pct = int(u.used / u.total * 100)
    free = f"{u.free / 2**30:.0f} {_i18n.tr('unit.gb')}"
    return pct, free


def _watcher_once():
    st = _load_state_js()
    hooks = _load_hooks()
    now_s = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())

    # docker зникнення/повернення
    cur = _running_set()
    prev = st.get("docker_running")
    if prev is not None:
        for name in sorted(prev - cur):
            fire_event("docker_down", name=name, time=now_s)
        for name in sorted(cur - prev):
            if st.get("docker_known_down"):   # повідомляємо лише про раніше впалих
                fire_event("docker_up", name=name, time=now_s)
    st["docker_running"] = sorted(cur)
    st["docker_known_down"] = sorted((set(st.get("docker_known_down", [])) - cur) | (set(prev or []) - cur))

    # диск
    try:
        pct, free = _disk_pct()
        thr = int(hooks.get("disk_high", {}).get("threshold", HOOKS_META["disk_high"]["threshold"]))
        st["disk_pct"] = pct
        if pct >= thr:
            fire_event("disk_high", pct=pct, free=free, threshold=thr)
    except Exception:
        pass

    # помилки генерації: нові 5xx у genlog
    try:
        import app_genlog as _g
        recs = _g._read_records()
        n_seen = st.get("genlog_seen", 0)
        new = recs[n_seen:] if n_seen <= len(recs) else recs
        errs = [r for r in new if int(r.get("status", 0)) >= 500]
        if errs:
            fire_event("gen_error", count=len(errs),
                       last=f"{errs[-1].get('ts')} {errs[-1].get('path')} {errs[-1].get('status')}")
        st["genlog_seen"] = len(recs)
    except Exception:
        pass

    # оновлення панелі (тихо, 1 раз/24год через debounce)
    try:
        import app_release as _r
        repo = _r._load_settings().get("repo") or ""
        if repo:
            rel = _r._fetch_release(repo)
            tag = rel.get("tag_name", "")
            if tag and _r._is_newer(tag):
                fire_event("update_available", tag=tag)
    except Exception:
        pass

    _save_state_js(st)


_watcher_started = [False]
def _start_watcher():
    if _watcher_started[0]:
        return
    _watcher_started[0] = True
    def _loop():
        time.sleep(30)
        while True:
            try:
                _watcher_once()
            except Exception:
                pass
            time.sleep(60)
    threading.Thread(target=_loop, daemon=True).start()
_start_watcher()


def _hooks_html() -> str:
    hooks = _load_hooks()
    rows = ""
    for ev, meta in HOOKS_META.items():
        conf = hooks.get(ev, {})
        en = conf.get("enabled", True)
        thr = (f"<input name='threshold_{ev}' value='{e(conf.get('threshold', meta.get('threshold', '')))}' "
               f"style='width:70px'> " if "threshold" in meta else "")
        rows += (f"<tr><td><b>{e(_i18n.tr('notify.hook_' + ev))}</b><br><span class='mut'><code>{ev}</code></span></td>"
                 f"<td>{thr}</td>"
                 f"<td><input name='deb_{ev}' value='{e(conf.get('debounce_min', meta['debounce_min']))}' style='width:70px'></td>"
                 f"<td><form class='inline' method='post' action='/notify/hook/toggle'>"
                 f"<input type='hidden' name='event' value='{ev}'>"
                 f"<button class='gray'>{_i18n.tr('ui.disable') if en else _i18n.tr('ui.enable')}</button></form></td></tr>")
    tmpl = "".join(
        f"<div class='kv'><span><b>{e(_i18n.tr('notify.hook_' + ev))}</b> (<code>{ev}</code>)</span></div>"
        f"<div class='row'><input name='title_{ev}' value='{e(hooks.get(ev, {}).get('title', m['title']))}' style='flex:1;min-width:min(240px,100%)'>"
        f"<input name='body_{ev}' value='{e(hooks.get(ev, {}).get('body', m['body']))}' style='flex:2;min-width:min(320px,100%)'></div>"
        for ev, m in HOOKS_META.items())
    return (f"<h2>{_i18n.tr('notify.h_hooks')} <span class='mut' data-tip='{e(_i18n.tr('notify.tip_hooks'))}'>{e(_i18n.tr('ui.details'))}</span></h2>"
            f"<div class='card'><table><tr><th>{_i18n.tr('notify.th_event')}</th><th>{_i18n.tr('notify.th_threshold')}</th><th>{_i18n.tr('notify.th_debounce')}</th><th></th></tr>{rows}</table>"
            f"<form method='post' action='/notify/hooks/save'>{tmpl}"
            f"<br><button>{_i18n.tr('notify.btn_save_templates')}</button></form></div>")


@router.post("/notify/hook/toggle")
async def hook_toggle(req: Request, event: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if event not in HOOKS_META:
        return RedirectResponse("/notify?test=notfound", 303)
    hooks = _load_hooks()
    conf = hooks.get(event, {})
    conf["enabled"] = not conf.get("enabled", True)
    hooks[event] = conf
    _save_hooks(hooks)
    audit("notify_hook_toggle", f"{event} -> {conf['enabled']}")
    return RedirectResponse("/notify", 303)


@router.post("/notify/hooks/save")
async def hooks_save(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    form = await req.form()
    hooks = _load_hooks()
    for ev, meta in HOOKS_META.items():
        conf = hooks.setdefault(ev, {})
        # поріг (лише для подій, де він є)
        tv = form.get(f"threshold_{ev}")
        if tv is not None and str(tv).strip().isdigit():
            conf["threshold"] = max(10, min(99, int(str(tv))))
        dv = form.get(f"deb_{ev}")
        if dv is not None and str(dv).strip().isdigit():
            conf["debounce_min"] = max(0, min(10080, int(str(dv))))
        tt = str(form.get(f"title_{ev}") or "").strip()
        bb = str(form.get(f"body_{ev}") or "").strip()
        if tt and tt != meta["title"]:
            conf["title"] = tt[:120]
        elif "title" in conf and tt == meta["title"]:
            conf.pop("title", None)
        if bb and bb != meta["body"]:
            conf["body"] = bb[:300]
        elif "body" in conf and bb == meta["body"]:
            conf.pop("body", None)
    _save_hooks(hooks)
    audit("notify_hooks_save", "ok")
    return RedirectResponse("/notify", 303)
