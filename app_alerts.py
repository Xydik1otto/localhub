#!/usr/bin/env python3
"""LocalHub v2 — Telegram-сповіщення безпеки: КІЛЬКА цілей (бот+чат),
налаштування, тест, фон-моніторинг SSH з дедупом 30 хв."""
import json, re, secrets, threading, time
from pathlib import Path
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import i18n as _i18n
from common import (AUDIT_FILE, DATA, IS_LINUX, LAN_RE, audit, e, head, page,
                    run_cmd, session_ok, set_ip)

# ---------- i18n: ключі модуля alerts (реєстрація на рівні імпорту) ----------
_i18n.register("alerts", {
    "sub": {"uk": "Telegram-сповіщення про події безпеки. Можна додати кілька ботів/чатів — всі активні отримають повідомлення.",
            "en": "Telegram notifications about security events. You can add several bots/chats — all active ones receive the message.",
            "zh": "通过 Telegram 发送安全事件通知。可添加多个机器人/聊天，所有启用的目标都会收到消息。",
            "hi": "सुरक्षा घटनाओं के लिए Telegram सूचनाएँ। कई बॉट/चैट जोड़े जा सकते हैं — सभी सक्रिय को संदेश मिलेगा।",
            "es": "Notificaciones de seguridad por Telegram. Puedes añadir varios bots/chats: todos los activos recibirán el mensaje.",
            "fr": "Notifications de sécurité via Telegram. Vous pouvez ajouter plusieurs bots/conversations : tous les actifs recevront le message.",
            "ar": "إشعارات أمنية عبر تيليجرام. يمكن إضافة عدة بوتات/دردشات وستستقبل جميع القنوات النشطة الرسالة.",
            "pt": "Notificações de segurança por Telegram. Pode adicionar vários bots/conversas — todos os ativos receberão a mensagem.",
            "de": "Telegram-Sicherheitsbenachrichtigungen. Mehrere Bots/Chats sind möglich — alle aktiven erhalten die Nachricht.",
            "ja": "セキュリティイベントのTelegram通知。ボット/チャットは複数追加でき、有効なすべてにメッセージが送られます。"},
    "ev_failed_ssh": {"uk": "Невдалі входи SSH", "en": "Failed SSH logins",
                      "zh": "SSH 登录失败", "hi": "असफल SSH लॉगिन",
                      "es": "Inicios de sesión SSH fallidos", "fr": "Connexions SSH échouées",
                      "ar": "محاولات دخول SSH الفاشلة", "pt": "Inícios de sessão SSH falhados",
                      "de": "Fehlgeschlagene SSH-Anmeldungen", "ja": "SSHログイン失敗"},
    "ev_ban": {"uk": "Бани fail2ban", "en": "fail2ban bans",
               "zh": "fail2ban 封禁", "hi": "fail2ban बैन",
               "es": "Bloqueos de fail2ban", "fr": "Bannissements fail2ban",
               "ar": "حظر fail2ban", "pt": "Bloqueios do fail2ban",
               "de": "fail2ban-Banns", "ja": "fail2ban のBAN"},
    "ev_lockout": {"uk": "Блокування входу (LocalHub)", "en": "Login lockout (LocalHub)",
                   "zh": "登录锁定 (LocalHub)", "hi": "लॉगिन लॉकआउट (LocalHub)",
                   "es": "Bloqueo de inicio de sesión (LocalHub)", "fr": "Verrouillage de connexion (LocalHub)",
                   "ar": "قفل تسجيل الدخول (LocalHub)", "pt": "Bloqueio de início de sessão (LocalHub)",
                   "de": "Login-Sperre (LocalHub)", "ja": "ログインロック (LocalHub)"},
    "ev_external": {"uk": "Успішний вхід із зовнішнього IP", "en": "Successful login from an external IP",
                    "zh": "来自外部 IP 的成功登录", "hi": "बाहरी IP से सफल लॉगिन",
                    "es": "Inicio de sesión exitoso desde una IP externa", "fr": "Connexion réussie depuis une IP externe",
                    "ar": "دخول ناجح من عنوان IP خارجي", "pt": "Início de sessão bem-sucedido a partir de um IP externo",
                    "de": "Erfolgreiche Anmeldung von externer IP", "ja": "外部IPからのログイン成功"},
    "flash_fmt": {"uk": "Некоректний формат token (має бути 123456:ABC-DEF…) або chat_id (ціле число, можливо з мінусом).",
                  "en": "Invalid token format (must be 123456:ABC-DEF…) or chat_id (an integer, possibly negative).",
                  "zh": "token 格式不正确（应为 123456:ABC-DEF…）或 chat_id（整数，可为负数）。",
                  "hi": "token का फ़ॉर्मैट ग़लत है (123456:ABC-DEF… होना चाहिए) या chat_id (पूर्णांक, ऋणात्मक भी हो सकता है)।",
                  "es": "Formato de token no válido (debe ser 123456:ABC-DEF…) o chat_id (número entero, puede ser negativo).",
                  "fr": "Format de token incorrect (doit être 123456:ABC-DEF…) ou chat_id (nombre entier, éventuellement négatif).",
                  "ar": "تنسيق token غير صحيح (يجب أن يكون 123456:ABC-DEF…) أو chat_id (عدد صحيح، قد يكون سالبًا).",
                  "pt": "Formato de token inválido (deve ser 123456:ABC-DEF…) ou chat_id (número inteiro, pode ser negativo).",
                  "de": "Ungültiges Token-Format (muss 123456:ABC-DEF… sein) oder chat_id (ganze Zahl, ggf. negativ).",
                  "ja": "tokenの形式が不正です（123456:ABC-DEF…の形式）。またはchat_id（整数、負の値も可）。"},
    "flash_max": {"uk": "Максимум {n} цілей.", "en": "Maximum {n} targets.",
                  "zh": "最多 {n} 个目标。", "hi": "अधिकतम {n} टार्गेट।",
                  "es": "Máximo {n} objetivos.", "fr": "Maximum : {n} cibles.",
                  "ar": "الحد الأقصى {n} هدفًا.", "pt": "Máximo {n} alvos.",
                  "de": "Maximal {n} Ziele.", "ja": "最大 {n} ターゲットです。"},
    "flash_notfound": {"uk": "Ціль не знайдена.", "en": "Target not found.",
                       "zh": "未找到目标。", "hi": "टार्गेट नहीं मिला।",
                       "es": "Objetivo no encontrado.", "fr": "Cible introuvable.",
                       "ar": "الهدف غير موجود.", "pt": "Alvo não encontrado.",
                       "de": "Ziel nicht gefunden.", "ja": "ターゲットが見つかりません。"},
    "flash_test_ok": {"uk": "Тестове повідомлення надіслано — перевір Telegram.",
                      "en": "Test message sent — check Telegram.",
                      "zh": "测试消息已发送 — 请查看 Telegram。",
                      "hi": "टेस्ट संदेश भेज दिया गया — Telegram जाँचें।",
                      "es": "Mensaje de prueba enviado: revisa Telegram.",
                      "fr": "Message de test envoyé — vérifiez Telegram.",
                      "ar": "تم إرسال رسالة الاختبار — تحقق من تيليجرام.",
                      "pt": "Mensagem de teste enviada — verifique o Telegram.",
                      "de": "Testnachricht gesendet — prüfe Telegram.",
                      "ja": "テストメッセージを送信しました — Telegramを確認してください。"},
    "flash_test_fail": {"uk": "Помилка тесту: {msg}", "en": "Test error: {msg}",
                        "zh": "测试出错：{msg}", "hi": "टेस्ट त्रुटि: {msg}",
                        "es": "Error de prueba: {msg}", "fr": "Erreur de test : {msg}",
                        "ar": "خطأ في الاختبار: {msg}", "pt": "Erro de teste: {msg}",
                        "de": "Testfehler: {msg}", "ja": "テストエラー：{msg}"},
    "flash_os": {"uk": "SSH- та fail2ban-перевірки недоступні на цій ОС (потрібен Linux). Надсилання сповіщень і подія блокування входу працюють як зазвичай.",
                 "en": "SSH and fail2ban checks are unavailable on this OS (Linux required). Sending notifications and the login-lockout event work as usual.",
                 "zh": "此操作系统上无法进行 SSH 和 fail2ban 检查（需要 Linux）。通知发送和登录锁定事件照常工作。",
                 "hi": "इस OS पर SSH और fail2ban जाँचें उपलब्ध नहीं हैं (Linux आवश्यक)। सूचनाएँ भेजना और लॉगिन-लॉकआउट घटना सामान्य रूप से काम करती है।",
                 "es": "Las comprobaciones de SSH y fail2ban no están disponibles en este SO (se requiere Linux). El envío de notificaciones y el evento de bloqueo de inicio de sesión funcionan con normalidad.",
                 "fr": "Les vérifications SSH et fail2ban ne sont pas disponibles sur cet OS (Linux requis). L'envoi de notifications et l'événement de verrouillage de connexion fonctionnent normalement.",
                 "ar": "فحوصات SSH وfail2ban غير متاحة على هذا النظام (يلزم Linux). إرسال الإشعارات وحدث قفل تسجيل الدخول يعملان كالمعتاد.",
                 "pt": "As verificações de SSH e fail2ban não estão disponíveis neste SO (é preciso Linux). O envio de notificações e o evento de bloqueio de início de sessão funcionam como habitual.",
                 "de": "SSH- und fail2ban-Prüfungen sind auf diesem OS nicht verfügbar (Linux erforderlich). Das Senden von Benachrichtigungen und das Login-Sperre-Ereignis funktionieren wie gewohnt.",
                 "ja": "このOSではSSHとfail2banのチェックは利用できません（Linuxが必要）。通知の送信とログインロックのイベントは通常どおり動作します。"},
    "empty": {"uk": "Цілей ще немає — додай першу: бот від @BotFather + chat_id.",
              "en": "No targets yet — add the first one: a bot from @BotFather + chat_id.",
              "zh": "还没有目标 — 添加第一个：来自 @BotFather 的机器人 + chat_id。",
              "hi": "अभी कोई टार्गेट नहीं है — पहला जोड़ें: @BotFather से बॉट + chat_id।",
              "es": "Aún no hay objetivos: añade el primero, un bot de @BotFather + chat_id.",
              "fr": "Aucune cible pour l'instant — ajoutez la première : un bot de @BotFather + chat_id.",
              "ar": "لا توجد أهداف بعد — أضف الأولى: بوت من @BotFather + chat_id.",
              "pt": "Ainda não há alvos — adicione o primeiro: um bot do @BotFather + chat_id.",
              "de": "Noch keine Ziele — füge das erste hinzu: Bot von @BotFather + chat_id.",
              "ja": "ターゲットはまだありません — 最初の1つを追加してください：@BotFatherのボット + chat_id。"},
    "tok_none": {"uk": "не задано", "en": "not set", "zh": "未设置", "hi": "सेट नहीं है",
                 "es": "sin definir", "fr": "non défini", "ar": "غير محدد",
                 "pt": "não definido", "de": "nicht gesetzt", "ja": "未設定"},
    "st_on": {"uk": "увімкнена", "en": "enabled", "zh": "已启用", "hi": "सक्रिय",
              "es": "activada", "fr": "activée", "ar": "مُفعَّلة", "pt": "ativa",
              "de": "aktiv", "ja": "有効"},
    "st_off": {"uk": "вимкнена", "en": "disabled", "zh": "已停用", "hi": "निष्क्रिय",
               "es": "desactivada", "fr": "désactivée", "ar": "معطَّلة", "pt": "inativa",
               "de": "inaktiv", "ja": "無効"},
    "btn_test": {"uk": "Тест", "en": "Test", "zh": "测试", "hi": "टेस्ट",
                 "es": "Probar", "fr": "Tester", "ar": "اختبار", "pt": "Testar",
                 "de": "Test", "ja": "テスト"},
    "confirm_delete": {"uk": "Видалити цю ціль?", "en": "Delete this target?",
                       "zh": "删除此目标？", "hi": "यह टार्गेट हटाएँ?",
                       "es": "¿Eliminar este objetivo?", "fr": "Supprimer cette cible ?",
                       "ar": "حذف هذا الهدف؟", "pt": "Eliminar este alvo?",
                       "de": "Dieses Ziel löschen?", "ja": "このターゲットを削除しますか？"},
    "h_targets": {"uk": "Цілі (боти/чати)", "en": "Targets (bots/chats)",
                  "zh": "目标（机器人/聊天）", "hi": "टार्गेट (बॉट/चैट)",
                  "es": "Objetivos (bots/chats)", "fr": "Cibles (bots/conversations)",
                  "ar": "الأهداف (بوتات/دردشات)", "pt": "Alvos (bots/conversas)",
                  "de": "Ziele (Bots/Chats)", "ja": "ターゲット（ボット/チャット）"},
    "tip_targets": {"uk": "Кожна ціль — пара токен бота + chat_id. Повідомлення надсилаються всім активним одночасно.",
                    "en": "Each target is a bot token + chat_id pair. Messages go to all active ones at once.",
                    "zh": "每个目标是一对机器人 token + chat_id。消息同时发送给所有启用的目标。",
                    "hi": "हर टार्गेट बॉट token + chat_id का जोड़ा है। संदेश सभी सक्रिय को एक साथ भेजे जाते हैं।",
                    "es": "Cada objetivo es un par token de bot + chat_id. Los mensajes se envían a todos los activos a la vez.",
                    "fr": "Chaque cible est une paire token de bot + chat_id. Les messages sont envoyés à tous les actifs simultanément.",
                    "ar": "كل هدف هو زوج من رمز البوت + chat_id. تُرسل الرسائل إلى جميع النشطة في وقت واحد.",
                    "pt": "Cada alvo é um par token de bot + chat_id. As mensagens são enviadas a todos os ativos em simultâneo.",
                    "de": "Jedes Ziel ist ein Paar aus Bot-Token + chat_id. Nachrichten gehen gleichzeitig an alle aktiven.",
                    "ja": "各ターゲットはボットトークン＋chat_idのペアです。メッセージは有効な全ターゲットに同時に送られます。"},
    "th_token": {"uk": "Токен", "en": "Token", "zh": "令牌", "hi": "टोकन",
                 "es": "Token", "fr": "Token", "ar": "الرمز", "pt": "Token",
                 "de": "Token", "ja": "トークン"},
    "th_state": {"uk": "Стан", "en": "State", "zh": "状态", "hi": "स्थिति",
                 "es": "Estado", "fr": "État", "ar": "الحالة", "pt": "Estado",
                 "de": "Status", "ja": "状態"},
    "h_add": {"uk": "Додати ціль", "en": "Add a target", "zh": "添加目标",
              "hi": "टार्गेट जोड़ें", "es": "Añadir objetivo", "fr": "Ajouter une cible",
              "ar": "إضافة هدف", "pt": "Adicionar alvo", "de": "Ziel hinzufügen",
              "ja": "ターゲットを追加"},
    "ph_label": {"uk": "Назва (напр. Особистий, Робочий)", "en": "Name (e.g. Personal, Work)",
                 "zh": "名称（如 个人、工作）", "hi": "नाम (जैसे व्यक्तिगत, कार्य)",
                 "es": "Nombre (p. ej. Personal, Trabajo)", "fr": "Nom (p. ex. Personnel, Travail)",
                 "ar": "الاسم (مثل شخصي، عمل)", "pt": "Nome (p. ex. Pessoal, Trabalho)",
                 "de": "Name (z. B. Privat, Arbeit)", "ja": "名前（例：個人、仕事）"},
    "ph_chat_id": {"uk": "chat_id (напр. 123456789 або -100…)", "en": "chat_id (e.g. 123456789 or -100…)",
                   "zh": "chat_id（如 123456789 或 -100…）", "hi": "chat_id (जैसे 123456789 या -100…)",
                   "es": "chat_id (p. ej. 123456789 o -100…)", "fr": "chat_id (p. ex. 123456789 ou -100…)",
                   "ar": "chat_id (مثل 123456789 أو -100…)", "pt": "chat_id (p. ex. 123456789 ou -100…)",
                   "de": "chat_id (z. B. 123456789 oder -100…)", "ja": "chat_id（例：123456789 または -100…）"},
    "tip_token": {"uk": "Токен бота від @BotFather", "en": "Bot token from @BotFather",
                  "zh": "来自 @BotFather 的机器人 token", "hi": "@BotFather से बॉट token",
                  "es": "Token del bot de @BotFather", "fr": "Token du bot de @BotFather",
                  "ar": "رمز البوت من @BotFather", "pt": "Token do bot do @BotFather",
                  "de": "Bot-Token von @BotFather", "ja": "@BotFatherのボットトークン"},
    "tip_chat_id": {"uk": "ID чату: напиши боту повідомлення і подивись {url}",
                    "en": "Chat ID: message the bot, then check {url}",
                    "zh": "聊天 ID：给机器人发一条消息，然后查看 {url}",
                    "hi": "चैट आईडी: बॉट को संदेश भेजें, फिर {url} देखें",
                    "es": "ID del chat: escribe un mensaje al bot y mira {url}",
                    "fr": "ID de la conversation : écris un message au bot puis regarde {url}",
                    "ar": "معرف الدردشة: أرسل رسالة إلى البوت ثم تحقق من {url}",
                    "pt": "ID do chat: envia uma mensagem ao bot e vê {url}",
                    "de": "Chat-ID: schreib dem Bot eine Nachricht und sieh dir {url} an",
                    "ja": "チャットID：ボットにメッセージを送り、{url} を確認してください"},
    "note_max": {"uk": "Максимум {n} цілей. Токен зберігається лише на сервері, в панелі маскується.",
                 "en": "Maximum {n} targets. The token is stored only on the server and masked in the panel.",
                 "zh": "最多 {n} 个目标。token 仅保存在服务器上，面板中显示为掩码。",
                 "hi": "अधिकतम {n} टार्गेट। token केवल सर्वर पर सहेजा जाता है, पैनल में मास्क किया जाता है।",
                 "es": "Máximo {n} objetivos. El token se guarda solo en el servidor y se enmascara en el panel.",
                 "fr": "Maximum : {n} cibles. Le token est stocké uniquement sur le serveur et masqué dans le panneau.",
                 "ar": "الحد الأقصى {n} هدفًا. يُحفظ الرمز على الخادم فقط، ويُقنَّع في اللوحة.",
                 "pt": "Máximo {n} alvos. O token é guardado apenas no servidor e é mascarado no painel.",
                 "de": "Maximal {n} Ziele. Das Token wird nur auf dem Server gespeichert und im Panel maskiert.",
                 "ja": "最大 {n} ターゲット。トークンはサーバーにのみ保存され、パネル内ではマスク表示されます。"},
    "h_settings": {"uk": "Загальні налаштування", "en": "General settings",
                   "zh": "常规设置", "hi": "सामान्य सेटिंग्स",
                   "es": "Ajustes generales", "fr": "Réglages généraux",
                   "ar": "إعدادات عامة", "pt": "Configurações gerais",
                   "de": "Allgemeine Einstellungen", "ja": "一般設定"},
    "lbl_enable": {"uk": "Увімкнути моніторинг (перевірка кожні 60 с)",
                   "en": "Enable monitoring (check every 60 s)",
                   "zh": "启用监控（每 60 秒检查一次）",
                   "hi": "मॉनिटरिंग सक्षम करें (हर 60 सेकंड में जाँच)",
                   "es": "Activar la monitorización (comprobación cada 60 s)",
                   "fr": "Activer la surveillance (vérification toutes les 60 s)",
                   "ar": "تفعيل المراقبة (فحص كل 60 ثانية)",
                   "pt": "Ativar a monitorização (verificação a cada 60 s)",
                   "de": "Überwachung aktivieren (Prüfung alle 60 s)",
                   "ja": "モニタリングを有効化（60秒ごとにチェック）"},
    "h_test": {"uk": "Тест всіх активних цілей", "en": "Test all active targets",
               "zh": "测试所有启用的目标", "hi": "सभी सक्रिय टार्गेट का टेस्ट",
               "es": "Probar todos los objetivos activos", "fr": "Tester toutes les cibles actives",
               "ar": "اختبار جميع الأهداف النشطة", "pt": "Testar todos os alvos ativos",
               "de": "Alle aktiven Ziele testen", "ja": "有効な全ターゲットをテスト"},
    "btn_test_all": {"uk": "Тестове повідомлення всім", "en": "Test message to all",
                     "zh": "向所有目标发送测试消息", "hi": "सभी को टेस्ट संदेश",
                     "es": "Mensaje de prueba a todos", "fr": "Message de test à tous",
                     "ar": "رسالة اختبار للجميع", "pt": "Mensagem de teste para todos",
                     "de": "Testnachricht an alle", "ja": "全員にテストメッセージ"},
    "note_test": {"uk": "Надішле «LocalHub test» у всі активні чати.",
                  "en": "Sends «LocalHub test» to all active chats.",
                  "zh": "向所有启用的聊天发送「LocalHub test」。",
                  "hi": "सभी सक्रिय चैट में «LocalHub test» भेजेगा।",
                  "es": "Enviará «LocalHub test» a todos los chats activos.",
                  "fr": "Enverra « LocalHub test » dans toutes les conversations actives.",
                  "ar": "سيرسل «LocalHub test» إلى جميع الدردشات النشطة.",
                  "pt": "Enviará «LocalHub test» a todas as conversas ativas.",
                  "de": "Sendet „LocalHub test“ an alle aktiven Chats.",
                  "ja": "有効なすべてのチャットに「LocalHub test」を送信します。"},
    "h_state": {"uk": "Стан моніторингу", "en": "Monitoring status",
                "zh": "监控状态", "hi": "मॉनिटरिंग की स्थिति",
                "es": "Estado de la monitorización", "fr": "État de la surveillance",
                "ar": "حالة المراقبة", "pt": "Estado da monitorização",
                "de": "Überwachungsstatus", "ja": "モニタリングの状態"},
    "stat_monitor": {"uk": "Моніторинг", "en": "Monitoring", "zh": "监控",
                     "hi": "मॉनिटरिंग", "es": "Monitorización", "fr": "Surveillance",
                     "ar": "المراقبة", "pt": "Monitorização", "de": "Überwachung",
                     "ja": "モニタリング"},
    "stat_active": {"uk": "Активних цілей", "en": "Active targets", "zh": "启用的目标",
                    "hi": "सक्रिय टार्गेट", "es": "Objetivos activos", "fr": "Cibles actives",
                    "ar": "الأهداف النشطة", "pt": "Alvos ativos", "de": "Aktive Ziele",
                    "ja": "有効なターゲット"},
    "stat_active_val": {"uk": "{a} з {b}", "en": "{a} of {b}", "zh": "{a} / {b}",
                        "hi": "{a} / {b}", "es": "{a} de {b}", "fr": "{a} sur {b}",
                        "ar": "{a} من {b}", "pt": "{a} de {b}", "de": "{a} von {b}",
                        "ja": "{a} / {b}"},
    "stat_failed": {"uk": "Останній рівень failed (24 год)", "en": "Latest failed count (24 h)",
                    "zh": "最近 failed 级别（24 小时）", "hi": "नवीनतम failed स्तर (24 घं)",
                    "es": "Último nivel de failed (24 h)", "fr": "Dernier niveau failed (24 h)",
                    "ar": "آخر مستوى failed (24 ساعة)", "pt": "Último nível de failed (24 h)",
                    "de": "Letzter failed-Wert (24 Std.)", "ja": "直近のfailedレベル（24時間）"},
    "stat_bans": {"uk": "Відстежуваних банів", "en": "Tracked bans", "zh": "跟踪的封禁",
                  "hi": "ट्रैक किए गए बैन", "es": "Bloqueos rastreados", "fr": "Bannissements suivis",
                  "ar": "الحظر المتتبَّع", "pt": "Bloqueios monitorizados", "de": "Verfolgte Banns",
                  "ja": "追跡中のBAN"},
    "stat_ips": {"uk": "Топ зовнішніх IP", "en": "Top external IPs", "zh": "外部 IP 排名",
                 "hi": "शीर्ष बाहरी IP", "es": "IP externas principales", "fr": "IP externes principales",
                 "ar": "أفضل عناوين IP خارجية", "pt": "Principais IP externos", "de": "Top externe IPs",
                 "ja": "外部IPトップ"},
    "na_linux": {"uk": "недоступно (потрібен Linux)", "en": "unavailable (Linux required)",
                 "zh": "不可用（需要 Linux）", "hi": "उपलब्ध नहीं (Linux आवश्यक)",
                 "es": "no disponible (se requiere Linux)", "fr": "indisponible (Linux requis)",
                 "ar": "غير متاح (يلزم Linux)", "pt": "indisponível (é preciso Linux)",
                 "de": "nicht verfügbar (Linux erforderlich)", "ja": "利用不可（Linuxが必要）"},
    "stat_dedup": {"uk": "Дедуп повідомлень", "en": "Message dedup", "zh": "消息去重",
                   "hi": "संदेश डी-डुप", "es": "Duplicados de mensajes", "fr": "Dédoublonnage des messages",
                   "ar": "إزالة تكرار الرسائل", "pt": "Eliminação de duplicados de mensagens",
                   "de": "Nachrichten-Dedup", "ja": "メッセージの重複排除"},
    "dedup_val": {"uk": "30 хв на IP", "en": "30 min per IP", "zh": "每 IP 30 分钟",
                  "hi": "प्रति IP 30 मिनट", "es": "30 min por IP", "fr": "30 min par IP",
                  "ar": "30 دقيقة لكل IP", "pt": "30 min por IP", "de": "30 Min. pro IP",
                  "ja": "IPごとに30分"},
})

router = APIRouter()

ALERTS_FILE = DATA / "alerts.json"
STATE_FILE = DATA / "alerts_state.json"
TOKEN_RE = re.compile(r"^[0-9]+:[A-Za-z0-9_-]+$")
CHAT_RE = re.compile(r"^-?[0-9]+$")
DEDUP_SEC = 30 * 60
MONITOR_PERIOD = 60
MAX_TARGETS = 10

EVENT_LABELS = {
    "failed_ssh": "alerts.ev_failed_ssh",
    "ban": "alerts.ev_ban",
    "login_lockout": "alerts.ev_lockout",
    "external_session": "alerts.ev_external",
}
DEFAULT_EVENTS = {k: True for k in EVENT_LABELS}

_OK_RE = re.compile(r"Accepted \S+ for (\S+) from (\d+\.\d+\.\d+\.\d+)")
_BAN_IP_RE = re.compile(r"Ban\s+(\d+\.\d+\.\d+\.\d+)\s*$")


def _mask(token: str) -> str:
    return token[:6] + "…" + token[-4:] if len(token) > 12 else "•••"


def load_alerts() -> dict:
    """Міграція: старий одиночний tg_token/tg_chat_id -> targets[0]."""
    try:
        d = json.loads(ALERTS_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        d = {}
    targets = d.get("targets")
    if not isinstance(targets, list):
        targets = []
        if d.get("tg_token") and d.get("tg_chat_id"):
            targets.append({"id": secrets.token_hex(4), "label": "Основний",
                            "token": d["tg_token"], "chat_id": d["tg_chat_id"],
                            "enabled": True})
        d["targets"] = targets
    for t in targets:
        t.setdefault("id", secrets.token_hex(4))
        t.setdefault("label", "")
        t.setdefault("token", "")
        t.setdefault("chat_id", "")
        t.setdefault("enabled", True)
    d["targets"] = targets
    d.pop("tg_token", None)
    d.pop("tg_chat_id", None)
    ev = DEFAULT_EVENTS.copy()
    ev.update(d.get("events") or {})
    d["events"] = ev
    d.setdefault("enabled", False)
    return d


def save_alerts(d: dict):
    ALERTS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1))


def load_state() -> dict:
    try:
        d = json.loads(STATE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        d = {}
    d.setdefault("last_failed", 0)
    d.setdefault("last_bans", 0)
    d.setdefault("last_ok", [])
    d.setdefault("last_sent", {})
    d.setdefault("last_lockout", 0)
    return d


def save_state(d: dict):
    STATE_FILE.write_text(json.dumps(d, ensure_ascii=False))


def active_targets(cfg: dict) -> list:
    if not cfg.get("enabled"):
        return []
    return [t for t in cfg.get("targets", [])
            if t.get("enabled") and TOKEN_RE.match(t.get("token", ""))
            and CHAT_RE.match(t.get("chat_id", ""))]


# ---------- Telegram ----------
def tg_send(token: str, chat_id: str, text: str, timeout: int = 10):
    """POST https://api.telegram.org/bot{token}/sendMessage -> (ok, message)."""
    try:
        body = json.dumps({"chat_id": chat_id, "text": text[:4000]}).encode()
        req = _Req(f"https://api.telegram.org/bot{token}/sendMessage", data=body,
                   headers={"Content-Type": "application/json"}, method="POST")
        with _urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
        if d.get("ok"):
            return True, "OK — повідомлення надіслано"
        return False, f"Telegram: {d.get('description', 'невідома помилка')}"
    except Exception as ex:
        return False, str(ex)[:200]


def send_all(cfg: dict, text: str) -> list:
    """Надіслати текст у всі активні цілі. Повертає [(label, ok, msg), ...]."""
    results = []
    for t in active_targets(cfg):
        ok, msg = tg_send(t["token"], t["chat_id"], text)
        results.append((t.get("label") or _mask(t["token"]), ok, msg))
    return results


# ---------- джерела подій ----------
def _ssh_data():
    # journalctl є лише на Linux: на Windows/macOS SSH-статистика недоступна
    if not IS_LINUX:
        return None
    try:
        from app_admin import ssh_summary
        return ssh_summary()
    except Exception:
        return None


def _accepted_external() -> list:
    # journalctl — тільки Linux; на інших ОС зовнішніх входів не бачимо
    if not IS_LINUX:
        return []
    out = run_cmd(["journalctl", "-u", "ssh", "-u", "sshd", "--since", "-1 hour",
                   "--no-pager", "-o", "short"], timeout=20)
    evs = []
    for line in out.splitlines():
        if "Accepted" not in line:
            continue
        m = _OK_RE.search(line)
        if m and not LAN_RE.match(m.group(2)):
            evs.append((m.group(1), m.group(2)))
    return evs


def _ban_ips() -> list:
    # fail2ban/journalctl — лише Linux; на інших ОС перевірка недоступна
    if not IS_LINUX:
        return []
    ips = []
    out = run_cmd(["sudo", "-n", "fail2ban-client", "status", "sshd"], timeout=15)
    m = re.search(r"IP list:\s*(\S.*)", out)
    if m:
        ips = m.group(1).split()
    if not ips:
        log = run_cmd(["journalctl", "-u", "fail2ban", "--since", "-24 hours",
                       "--no-pager"], timeout=15)
        if not log:
            try:
                log = Path("/var/log/fail2ban.log").read_text(errors="replace")
            except OSError:
                log = ""
        for line in log.splitlines():
            m2 = _BAN_IP_RE.search(line)
            if m2:
                ips.append(m2.group(1))
    return list(dict.fromkeys(ips))


def _lockout_count() -> int:
    try:
        return AUDIT_FILE.read_text().count('"login_lockout"')
    except OSError:
        return 0


# ---------- фон-моніторинг ----------
def _dedup(state: dict, key: str, now: float) -> bool:
    if now - state["last_sent"].get(key, 0) < DEDUP_SEC:
        return False
    state["last_sent"][key] = now
    state["last_sent"] = {k: v for k, v in state["last_sent"].items()
                          if now - v < 24 * 3600}
    return True


def _monitor_once():
    cfg = load_alerts()
    if not active_targets(cfg):
        return
    ev = cfg.get("events") or DEFAULT_EVENTS
    s = _ssh_data()  # None на не-Linux: SSH/fail2ban події пропускаються
    state = load_state()
    now = time.time()
    changed = False

    def notify(text):
        for label, ok, msg in send_all(cfg, text):
            if not ok:
                audit("alerts_send_fail", f"{label}: {msg[:80]}")

    if s:
        # --- невдалі входи SSH (тільки Linux) ---
        failed = int(s.get("failed", 0))
        prev_failed = int(state.get("last_failed", 0))
        if failed < prev_failed:
            state["last_failed"] = failed
            changed = True
        elif failed > prev_failed and ev.get("failed_ssh"):
            ips = s.get("ips") or {}
            top = sorted(ips.items(), key=lambda kv: -kv[1])[:3]
            top_s = ", ".join(f"{ip} ({n})" for ip, n in top) or "—"
            key = "failed:" + (top[0][0] if top else "general")
            if _dedup(state, key, now):
                notify(f"Невдалих входів: {failed} за останню добу, топ IP: {top_s}")
                changed = True
            state["last_failed"] = failed
            changed = True

        # --- нові бани fail2ban (тільки Linux) ---
        ban_ips = _ban_ips()
        known_bans = set(state.get("known_bans", []))
        new_bans = [ip for ip in ban_ips if ip not in known_bans]
        if new_bans and ev.get("ban"):
            for ip in new_bans:
                if _dedup(state, "ban:" + ip, now):
                    notify(f"Новий бан fail2ban: {ip}")
                    changed = True
        if ban_ips or new_bans:
            state["known_bans"] = ban_ips
            state["last_bans"] = len(ban_ips)
            changed = True

        # --- успішний вхід із зовнішнього IP (тільки Linux) ---
        if ev.get("external_session"):
            seen = state.get("last_ok", [])
            for user, ip in _accepted_external():
                tag = f"{user}@{ip}"
                if tag not in seen and _dedup(state, "ok:" + ip, now):
                    notify(f"Зовнішній вхід: {tag}")
                    changed = True
                if tag not in seen:
                    seen.append(tag)
            state["last_ok"] = seen[-50:]

    # --- блокування входу в сам LocalHub (крос-платформенно, через аудит-файл) ---
    locks = _lockout_count()
    if locks > int(state.get("last_lockout", 0)) and ev.get("login_lockout"):
        if _dedup(state, "lockout", now):
            notify(f"LocalHub: блокування входу (login_lockout), всього подій: {locks}")
        state["last_lockout"] = locks
        changed = True
    elif locks < int(state.get("last_lockout", 0)):
        state["last_lockout"] = locks
        changed = True

    if changed:
        try:
            save_state(state)
        except OSError:
            pass


def _monitor():
    while True:
        time.sleep(MONITOR_PERIOD)
        try:
            _monitor_once()
        except Exception:
            pass


_monitor_started = [False]
if not _monitor_started[0]:
    _monitor_started[0] = True
    threading.Thread(target=_monitor, daemon=True).start()


# ---------- сторінка /alerts ----------
@router.get("/alerts", response_class=HTMLResponse)
def alerts_page(req: Request, err: str = "", test: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_alerts()
    state = load_state()

    note = ""
    if err == "fmt":
        note = f"<div class='top-note'>{_i18n.tr('alerts.flash_fmt')}</div>"
    elif err == "max":
        note = f"<div class='top-note'>{_i18n.tr('alerts.flash_max').format(n=MAX_TARGETS)}</div>"
    elif err == "notfound":
        note = f"<div class='top-note'>{_i18n.tr('alerts.flash_notfound')}</div>"
    if test:
        from urllib.parse import unquote as _uq
        if test == "ok":
            note += f"<div class='top-note'>{_i18n.tr('alerts.flash_test_ok')}</div>"
        elif test.startswith("fail:"):
            note += (f"<div class='top-note'>"
                     f"{_i18n.tr('alerts.flash_test_fail').format(msg=e(_uq(test[5:])))}</div>")
    if not IS_LINUX:
        # SSH/fail2ban-перевірки недоступні поза Linux; сповіщення працюють незалежно
        note += (f"<div class='top-note'><span class='mut'>"
                 f"{_i18n.tr('alerts.flash_os')}</span></div>")

    boxes = "".join(
        f"<label style='display:block;margin:4px 0'><input type='checkbox' name='{k}' "
        f"value='1'{' checked' if cfg['events'].get(k) else ''}> {_i18n.tr(v)}</label>"
        for k, v in EVENT_LABELS.items())

    rows = ""
    for i, t in enumerate(cfg.get("targets", [])):
        label = t.get("label") or "—"
        tok = _mask(t["token"]) if t.get("token") else _i18n.tr("alerts.tok_none")
        rows += (f"<tr><td><b>{e(label)}</b></td><td><code>{e(tok)}</code></td>"
                 f"<td><code>{e(t.get('chat_id', ''))}</code></td>"
                 f"<td><span class='badge {'ok' if t.get('enabled') else ''}'>"
                 f"{_i18n.tr('alerts.st_on') if t.get('enabled') else _i18n.tr('alerts.st_off')}</span></td>"
                 f"<td><form class='inline' method='post' action='/alerts/target/test'>"
                 f"<input type='hidden' name='idx' value='{i}'><button class='gray'>{_i18n.tr('alerts.btn_test')}</button></form> "
                 f"<form class='inline' method='post' action='/alerts/target/toggle'>"
                 f"<input type='hidden' name='idx' value='{i}'><button class='gray'>"
                 f"{_i18n.tr('ui.disable') if t.get('enabled') else _i18n.tr('ui.enable')}</button></form> "
                 f"<form class='inline' method='post' action='/alerts/target/delete' "
                 f"onsubmit=\\\"return confirm('{e(_i18n.tr('alerts.confirm_delete'))}')\\\">"
                 f"<input type='hidden' name='idx' value='{i}'><button class='danger'>{_i18n.tr('ui.delete')}</button></form></td></tr>")
    if not rows:
        rows = (f"<tr><td colspan='5' class='mut'>{_i18n.tr('alerts.empty')}"
                "</td></tr>")

    status = _i18n.tr('alerts.st_on') if cfg.get("enabled") else _i18n.tr('alerts.st_off')
    s = _ssh_data() or {}
    top = sorted((s.get("ips") or {}).items(), key=lambda kv: -kv[1])[:5]
    # SSH/fail2ban-джерела є лише на Linux — на інших ОС показуємо статус недоступності
    if IS_LINUX:
        stat_failed = (f"<div class='kv'><span>{_i18n.tr('alerts.stat_failed')}</span>"
                       f"<span>{e(state.get('last_failed', 0))}</span></div>")
        stat_bans = (f"<div class='kv'><span>{_i18n.tr('alerts.stat_bans')}</span>"
                     f"<span>{e(state.get('last_bans', 0))}</span></div>")
        stat_ips = (f"<div class='kv'><span>{_i18n.tr('alerts.stat_ips')}</span>"
                    f"<span class='mut'>{e(', '.join(ip for ip, _ in top) or '—')}</span></div>")
    else:
        _na = f"<span class='mut'>{_i18n.tr('alerts.na_linux')}</span>"
        stat_failed = f"<div class='kv'><span>{_i18n.tr('alerts.stat_failed')}</span>{_na}</div>"
        stat_bans = f"<div class='kv'><span>{_i18n.tr('alerts.stat_bans')}</span>{_na}</div>"
        stat_ips = f"<div class='kv'><span>{_i18n.tr('alerts.stat_ips')}</span>{_na}</div>"
    stat_rows = "".join([
        f"<div class='kv'><span>{_i18n.tr('alerts.stat_monitor')}</span><span class='badge {'ok' if cfg.get('enabled') else ''}'>{status}</span></div>",
        f"<div class='kv'><span>{_i18n.tr('alerts.stat_active')}</span><span>"
        f"{_i18n.tr('alerts.stat_active_val').format(a=len(active_targets(cfg)), b=len(cfg.get('targets', [])))}</span></div>",
        stat_failed,
        stat_bans,
        f"<div class='kv'><span>{_i18n.tr('alerts.stat_dedup')}</span><span class='mut'>{_i18n.tr('alerts.dedup_val')}</span></div>",
        stat_ips,
    ])

    body = f"""
{head(_i18n.tr('nav.alerts'), _i18n.tr('alerts.sub'))}
{note}
<h2>{_i18n.tr('alerts.h_targets')} <span class='mut' data-tip='{e(_i18n.tr('alerts.tip_targets'))}'>{e(_i18n.tr('ui.details'))}</span></h2>
<div class='card'>
<table><tr><th>{_i18n.tr('ui.name')}</th><th>{_i18n.tr('alerts.th_token')}</th><th>Chat ID</th><th>{_i18n.tr('alerts.th_state')}</th><th>{_i18n.tr('ui.actions')}</th></tr>{rows}</table>
<h2 style='margin-top:18px'>{_i18n.tr('alerts.h_add')}</h2>
<form method='post' action='/alerts/target/add'>
<div class='row'>
<input name='label' placeholder='{e(_i18n.tr('alerts.ph_label'))}' style='flex:1;min-width:180px'>
<input name='tg_token' placeholder='123456789:AA… bot token' style='flex:2;min-width:260px'
       data-tip='{e(_i18n.tr('alerts.tip_token'))}'>
<input name='tg_chat_id' placeholder='{e(_i18n.tr('alerts.ph_chat_id'))}' style='flex:1;min-width:180px'
       data-tip='{_i18n.tr('alerts.tip_chat_id').format(url='https://api.telegram.org/bot&lt;token&gt;/getUpdates')}'>
</div>
<br><button>{_i18n.tr('alerts.h_add')}</button>
<span class='mut' style='margin-left:12px'>{_i18n.tr('alerts.note_max').format(n=MAX_TARGETS)}</span>
</form></div>
<h2>{_i18n.tr('alerts.h_settings')}</h2>
<div class='card'>
<form method='post' action='/alerts/save'>
<label style='margin-right:14px'><input type='checkbox' name='enabled' value='1'{' checked' if cfg.get('enabled') else ''}> {_i18n.tr('alerts.lbl_enable')}</label>
<div style='margin-top:8px'>{boxes}</div>
<br><button>{_i18n.tr('ui.save')}</button>
</form></div>
<h2>{_i18n.tr('alerts.h_test')}</h2>
<div class='card'>
<form method='post' action='/alerts/test'>
<button class='gray'>{_i18n.tr('alerts.btn_test_all')}</button>
<span class='mut' style='margin-left:12px'>{_i18n.tr('alerts.note_test')}</span>
</form></div>
<h2>{_i18n.tr('alerts.h_state')}</h2>
<div class='card'>{stat_rows}</div>"""
    return page(_i18n.tr('nav.alerts'), body, active="/alerts")


@router.post("/alerts/save")
async def alerts_save(req: Request, enabled: str = Form(""),
                      failed_ssh: str = Form(""), ban: str = Form(""),
                      login_lockout: str = Form(""), external_session: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_alerts()
    cfg["enabled"] = enabled == "1"
    cfg["events"] = {"failed_ssh": failed_ssh == "1", "ban": ban == "1",
                     "login_lockout": login_lockout == "1",
                     "external_session": external_session == "1"}
    try:
        save_alerts(cfg)
    except OSError:
        return RedirectResponse("/alerts?err=save", 303)
    audit("alerts_save", f"enabled={cfg['enabled']}")
    return RedirectResponse("/alerts", 303)


@router.post("/alerts/target/add")
async def alerts_target_add(req: Request, label: str = Form(""),
                            tg_token: str = Form(""), tg_chat_id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    tg_token, tg_chat_id = tg_token.strip(), tg_chat_id.strip()
    if not TOKEN_RE.match(tg_token) or not CHAT_RE.match(tg_chat_id):
        audit("alerts_target_reject", f"token:{bool(tg_token)} chat:{tg_chat_id[:16]}")
        return RedirectResponse("/alerts?err=fmt", 303)
    cfg = load_alerts()
    if len(cfg["targets"]) >= MAX_TARGETS:
        return RedirectResponse("/alerts?err=max", 303)
    cfg["targets"].append({"id": secrets.token_hex(4),
                           "label": (label.strip() or "Ціль")[:30],
                           "token": tg_token, "chat_id": tg_chat_id, "enabled": True})
    try:
        save_alerts(cfg)
    except OSError:
        return RedirectResponse("/alerts?err=save", 303)
    audit("alerts_target_add", f"разом {len(cfg['targets'])}")
    return RedirectResponse("/alerts", 303)


def _get_target(cfg: dict, idx: int):
    if 0 <= idx < len(cfg["targets"]):
        return cfg["targets"][idx]
    return None


@router.post("/alerts/target/delete")
async def alerts_target_delete(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_alerts()
    t = _get_target(cfg, idx)
    if not t:
        return RedirectResponse("/alerts?err=notfound", 303)
    cfg["targets"].pop(idx)
    save_alerts(cfg)
    audit("alerts_target_delete", t.get("label", "")[:30])
    return RedirectResponse("/alerts", 303)


@router.post("/alerts/target/toggle")
async def alerts_target_toggle(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_alerts()
    t = _get_target(cfg, idx)
    if not t:
        return RedirectResponse("/alerts?err=notfound", 303)
    t["enabled"] = not t.get("enabled", True)
    save_alerts(cfg)
    audit("alerts_target_toggle", f"{t.get('label', '')[:30]} -> {t['enabled']}")
    return RedirectResponse("/alerts", 303)


@router.post("/alerts/target/test")
async def alerts_target_test(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_alerts()
    t = _get_target(cfg, idx)
    if not t:
        return RedirectResponse("/alerts?err=notfound", 303)
    if not TOKEN_RE.match(t.get("token", "")) or not CHAT_RE.match(t.get("chat_id", "")):
        return RedirectResponse("/alerts?err=fmt", 303)
    ok, msg = tg_send(t["token"], t["chat_id"], "LocalHub test", timeout=10)
    audit("alerts_test", f"{t.get('label', '')[:20]}: {'ok' if ok else msg[:80]}")
    if ok:
        return RedirectResponse("/alerts?test=ok", 303)
    from urllib.parse import quote
    return RedirectResponse(f"/alerts?test=fail:{quote(msg[:160])}", 303)


@router.post("/alerts/test")
async def alerts_test(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    cfg = load_alerts()
    if not active_targets(cfg):
        audit("alerts_test_reject", "немає активних цілей")
        return RedirectResponse("/alerts?err=notest", 303)
    results = send_all(cfg, "LocalHub test")
    ok_all = all(ok for _, ok, _ in results)
    audit("alerts_test", f"{sum(1 for _, o, _ in results if o)}/{len(results)} ok")
    if ok_all:
        return RedirectResponse("/alerts?test=ok", 303)
    from urllib.parse import quote
    fails = "; ".join(f"{label}: {msg}" for label, ok, msg in results if not ok)
    return RedirectResponse(f"/alerts?test=fail:{quote(fails[:160])}", 303)
