#!/usr/bin/env python3
"""LocalHub v2 — адмін-модуль: безпека, сервіси, SSH-ключі, аудит, налаштування."""
import base64, hashlib, hmac, json, os, re, secrets, shutil, socket, struct, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

import common                       # IS_LINUX/PLATFORM_NAME — платформений гейт розділу безпеки
import i18n as _i18n
from common import (AUDIT_FILE, DATA, HOST_IP, KEYS_FILE, KEY_RE, LAN_RE, SSH_PORT,
                    audit, check_pw, e, get_services, head, load_auth, page,
                    read_json_compat, run_cmd, save_auth, save_services, session_ok,
                    set_ip, set_session, sign, tcp_up_cached)

# ---------- i18n: ключі модуля admin (реєстрація на рівні імпорту) ----------
# uk-значення — дослівні попередні hardcoded-рядки; команди в prot_*_cmd
# однакові для всіх мов (перекладається лише коментар-рядок у блоці).
_i18n.register("admin", {
    "h2_remote": {"uk": "Віддалений доступ", "en": "Remote access", "zh": "远程访问", "hi": "रिमोट एक्सेस", "es": "Acceso remoto", "fr": "Accès distant", "ar": "الوصول عن بُعد", "pt": "Acesso remoto", "de": "Zugriff von außen", "ja": "リモートアクセス"},
    "ra_intro": {"uk": "У LAN панель уже доступна за адресою {ip}:{port}. Ззовні — будь-який із цих варіантів:", "en": "On the LAN the panel is already at {ip}:{port}. From outside — pick one of these:", "zh": "LAN 内面板已在 {ip}:{port} 可用。外部访问任选其一：", "hi": "LAN में पैनल पहले से {ip}:{port} पर उपलब्ध है। बाहर से — इनमें से कोई एक चुनें:", "es": "En la LAN el panel ya está en {ip}:{port}. Desde fuera — elige uno:", "fr": "Sur le LAN, le panneau est déjà à {ip}:{port}. De l'extérieur — choisissez-en un :", "ar": "اللوحة متاحة في LAN على {ip}:{port}. من الخارج — اختر أحد هذه:", "pt": "Na LAN o painel já está em {ip}:{port}. De fora — escolha um:", "de": "Im LAN ist das Panel bereits unter {ip}:{port} erreichbar. Von außen — eine dieser Optionen:", "ja": "LAN 内ではパネルが {ip}:{port} で利用可能。外部からは次のいずれかを使う："},
    "ra_ts": {"uk": "— стабільна адреса без відкритих портів на роутері.", "en": "— a stable address without opening router ports.", "zh": "— 稳定地址，无需在路由器上开端口。", "hi": "— स्थायर पता, रूटर पर पोर्ट खोले बिना।", "es": "— una dirección estable sin abrir puertos en el router.", "fr": "— une adresse stable sans ouvrir de ports sur le routeur.", "ar": "— عنوان ثابت دون فتح منافذ على الراوتر.", "pt": "— um endereço estável sem abrir portas no roteador.", "de": "— eine stabile Adresse ohne offene Router-Ports.", "ja": "— ルーターでポート开放なしの安定したアドレス。"},
    "ra_cf": {"uk": "— публічний HTTPS-тунель без port-forward.", "en": "— a public HTTPS tunnel without port forwarding.", "zh": "— 公共 HTTPS 隧道，无需端口转发。", "hi": "— सार्वजनिक HTTPS टनल, पोर्ट फ़ॉरवर्डिंग के बिना।", "es": "— un túnel HTTPS público sin reenvío de puertos.", "fr": "— un tunnel HTTPS public sans redirection de ports.", "ar": "— نفق HTTPS عام دون تحويل المنافذ.", "pt": "— um túnel HTTPS público sem port forwarding.", "de": "— ein öffentlicher HTTPS-Tunnel ohne Portfreigabe.", "ja": "— ポート転送不要の公開 HTTPS トンネル。"},
    "ra_lan": {"uk": "Реверс-проксі в LAN", "en": "LAN reverse proxy", "zh": "LAN 反向代理", "hi": "LAN रिवर्स प्रॉक्सी", "es": "Proxy inverso en la LAN", "fr": "Proxy inverse sur le LAN", "ar": "وكيل عكسي في LAN", "pt": "Proxy reverso na LAN", "de": "Reverse-Proxy im LAN", "ja": "LAN リバースプロキシ"},
    "ra_lan_note": {"uk": "— caddy (сторінка «Прокси»): сервіси за одним доменом замість портів.", "en": "— caddy (the “Proxy” page): services behind one domain instead of ports.", "zh": "— caddy（「代理」页）：用一个域名管理各服务，代替端口。", "hi": "— caddy («Proxy» पेज): पोर्टों के बजाय एक डोमेन के पीछे सेवाएँ।", "es": "— caddy (página «Proxy»): servicios tras un dominio en vez de puertos.", "fr": "— caddy (page « Proxy ») : services derrière un domaine au lieu de ports.", "ar": "— caddy (صفحة «وكيل»): خدمات خلف نطاق واحد بدل المنافذ.", "pt": "— caddy (página «Proxy»): serviços atrás de um domínio em vez de portas.", "de": "— caddy (Seite „Proxy“): Dienste hinter einer Domain statt Ports.", "ja": "— caddy（「プロキシ」ページ）：ポートの代わりに1ドメインで各サービス。"},
    "plat_na_t":     {"uk": "Недоступно на цій платформі", "en": "Not available on this platform",
                      "zh": "此平台不可用", "hi": "इस प्लेटफ़ॉर्म पर उपलब्ध नहीं",
                      "es": "No disponible en esta plataforma", "fr": "Indisponible sur cette plateforme",
                      "ar": "غير متاح على هذه المنصة", "pt": "Indisponível nesta plataforma",
                      "de": "Auf dieser Plattform nicht verfügbar", "ja": "このプラットフォームでは利用できません"},
    "plat_na_b":     {"uk": ") — моніторинг безпеки використовує journalctl, ss, ufw і fail2ban, які є лише на Linux.</div>",
                      "en": ") — security monitoring uses journalctl, ss, ufw and fail2ban, which exist only on Linux.</div>",
                      "zh": ")——安全监控使用 journalctl、ss、ufw 和 fail2ban，它们仅存在于 Linux。</div>",
                      "hi": ") — सुरक्षा मॉनिटरिंग journalctl, ss, ufw और fail2ban का उपयोग करती है, जो केवल Linux पर हैं।</div>",
                      "es": ") — la monitorización de seguridad usa journalctl, ss, ufw y fail2ban, que solo existen en Linux.</div>",
                      "fr": ") — la surveillance de sécurité utilise journalctl, ss, ufw et fail2ban, qui n'existent que sous Linux.</div>",
                      "ar": ") — مراقبة الأمان تستخدم journalctl وss وufw وfail2ban، وهي متوفرة على Linux فقط.</div>",
                      "pt": ") — a monitoração de segurança usa journalctl, ss, ufw e fail2ban, que existem apenas no Linux.</div>",
                      "de": ") — die Sicherheitsüberwachung nutzt journalctl, ss, ufw und fail2ban, die es nur unter Linux gibt.</div>",
                      "ja": ") — セキュリティ監視は journalctl、ss、ufw、fail2ban を使用します。これらは Linux にしかありません。</div>"},
    "sec_sub":       {"uk": "Статистика SSH-атак, активні сесії та стан захисту за 24 години",
                      "en": "SSH attack stats, active sessions and protection status for the last 24 hours",
                      "zh": "过去 24 小时的 SSH 攻击统计、活动会话与防护状态",
                      "hi": "पिछले 24 घंटों में SSH हमलों के आँकड़े, सक्रिय सत्र और सुरक्षा की स्थिति",
                      "es": "Estadísticas de ataques SSH, sesiones activas y estado de protección en 24 horas",
                      "fr": "Statistiques des attaques SSH, sessions actives et état de la protection sur 24 heures",
                      "ar": "إحصاءات هجمات SSH والجلسات النشطة وحالة الحماية خلال 24 ساعة",
                      "pt": "Estatísticas de ataques SSH, sessões ativas e estado da proteção nas últimas 24 horas",
                      "de": "SSH-Angriffsstatistik, aktive Sitzungen und Schutzstatus der letzten 24 Stunden",
                      "ja": "SSH 攻撃の統計、アクティブなセッション、直近 24 時間の保護状態"},
    "st_fail":       {"uk": "Failed password / 24 год", "en": "Failed password / 24 h",
                      "zh": "密码失败 / 24 小时", "hi": "असफल पासवर्ड / 24 घंटे",
                      "es": "Contraseñas fallidas / 24 h", "fr": "Mots de passe échoués / 24 h",
                      "ar": "كلمات مرور فاشلة / 24 ساعة", "pt": "Palavras-passe falhadas / 24 h",
                      "de": "Fehlgeschlagene Passwörter / 24 Std.", "ja": "パスワード失敗 / 24時間"},
    "st_fail_tip":   {"uk": "Невдалі спроби входу за останні 24 години (Failed password, Invalid user, розірвані з'єднання).",
                      "en": "Failed sign-in attempts in the last 24 hours (Failed password, Invalid user, dropped connections).",
                      "zh": "最近 24 小时内的失败登录尝试（Failed password、Invalid user、被断开的连接）。",
                      "hi": "पिछले 24 घंटों में असफल लॉगिन प्रयास (Failed password, Invalid user, कटे कनेक्शन)।",
                      "es": "Intentos de inicio de sesión fallidos en las últimas 24 horas (Failed password, Invalid user, conexiones cortadas).",
                      "fr": "Tentatives de connexion échouées ces dernières 24 heures (Failed password, Invalid user, connexions interrompues).",
                      "ar": "محاولات دخول فاشلة خلال آخر 24 ساعة (Failed password، Invalid user، اتصالات مقطوعة).",
                      "pt": "Tentativas de início de sessão falhadas nas últimas 24 horas (Failed password, Invalid user, ligações interrompidas).",
                      "de": "Fehlgeschlagene Anmeldeversuche der letzten 24 Stunden (Failed password, Invalid user, abgebrochene Verbindungen).",
                      "ja": "直近 24 時間の失敗したログイン試行（Failed password、Invalid user、切断された接続）。"},
    "st_ok":         {"uk": "Успішних входів / 24 год", "en": "Successful sign-ins / 24 h",
                      "zh": "成功登录 / 24 小时", "hi": "सफल लॉगिन / 24 घंटे",
                      "es": "Inicios de sesión correctos / 24 h", "fr": "Connexions réussies / 24 h",
                      "ar": "عمليات دخول ناجحة / 24 ساعة", "pt": "Inícios de sessão bem-sucedidos / 24 h",
                      "de": "Erfolgreiche Anmeldungen / 24 Std.", "ja": "成功したログイン / 24時間"},
    "st_ok_tip":     {"uk": "Успішні входи (Accepted) за останні 24 години.",
                      "en": "Successful sign-ins (Accepted) in the last 24 hours.",
                      "zh": "最近 24 小时内的成功登录（Accepted）。",
                      "hi": "पिछले 24 घंटों में सफल लॉगिन (Accepted)।",
                      "es": "Inicios de sesión correctos (Accepted) en las últimas 24 horas.",
                      "fr": "Connexions réussies (Accepted) ces dernières 24 heures.",
                      "ar": "عمليات دخول ناجحة (Accepted) خلال آخر 24 ساعة.",
                      "pt": "Inícios de sessão bem-sucedidos (Accepted) nas últimas 24 horas.",
                      "de": "Erfolgreiche Anmeldungen (Accepted) der letzten 24 Stunden.",
                      "ja": "直近 24 時間の成功したログイン（Accepted）。"},
    "st_bans":       {"uk": "Банів fail2ban / 24 год", "en": "fail2ban bans / 24 h",
                      "zh": "fail2ban 封禁 / 24 小时", "hi": "fail2ban बैन / 24 घंटे",
                      "es": "Baneos de fail2ban / 24 h", "fr": "Bannissements fail2ban / 24 h",
                      "ar": "حظر fail2ban / 24 ساعة", "pt": "Bans do fail2ban / 24 h",
                      "de": "fail2ban-Banns / 24 Std.", "ja": "fail2ban のBan / 24時間"},
    "st_bans_tip":   {"uk": "Кількість 'Ban' у журналі fail2ban за 24 години.",
                      "en": "Number of 'Ban' entries in the fail2ban log over 24 hours.",
                      "zh": "24 小时内 fail2ban 日志中 'Ban' 的数量。",
                      "hi": "24 घंटों में fail2ban लॉग में 'Ban' की संख्या।",
                      "es": "Número de 'Ban' en el registro de fail2ban en 24 horas.",
                      "fr": "Nombre d'entrées « Ban » dans le journal fail2ban sur 24 heures.",
                      "ar": "عدد 'Ban' في سجل fail2ban خلال 24 ساعة.",
                      "pt": "Número de 'Ban' no registo do fail2ban em 24 horas.",
                      "de": "Anzahl der 'Ban'-Einträge im fail2ban-Log über 24 Stunden.",
                      "ja": "24 時間の fail2ban ログにある 'Ban' の件数。"},
    "ip_empty":      {"uk": "Зовнішніх спроб не зафіксовано", "en": "No external attempts recorded",
                      "zh": "未记录到外部尝试", "hi": "कोई बाहरी प्रयास दर्ज नहीं",
                      "es": "No se han registrado intentos externos", "fr": "Aucune tentative externe enregistrée",
                      "ar": "لم تُسجَّل أي محاولات خارجية", "pt": "Não foram registadas tentativas externas",
                      "de": "Keine externen Versuche aufgezeichnet", "ja": "外部からの試行は記録されていません"},
    "ip_h2":         {"uk": "Зовнішні IP зі спробами підбору", "en": "External IPs with brute-force attempts",
                      "zh": "有爆破尝试的外部 IP", "hi": "ब्रूट-फोर्स प्रयासों वाले बाहरी IP",
                      "es": "IP externas con intentos de fuerza bruta", "fr": "IP externes avec tentatives de force brute",
                      "ar": "عناوين IP خارجية بها محاولات تخمين", "pt": "IPs externos com tentativas de força bruta",
                      "de": "Externe IPs mit Brute-Force-Versuchen", "ja": "総当たり攻撃の試行があった外部 IP"},
    "top8":          {"uk": "топ-8", "en": "top-8", "zh": "前 8", "hi": "टॉप-8",
                      "es": "top-8", "fr": "top 8", "ar": "أفضل 8", "pt": "top-8",
                      "de": "Top-8", "ja": "トップ8"},
    "expanded":      {"uk": "розгорнуто", "en": "expanded", "zh": "已展开", "hi": "विस्तृत",
                      "es": "desplegado", "fr": "déplié", "ar": "موسّع", "pt": "expandido",
                      "de": "ausgeklappt", "ja": "展開済み"},
    "th_tries":      {"uk": "Спроб", "en": "Attempts", "zh": "尝试次数", "hi": "प्रयास",
                      "es": "Intentos", "fr": "Tentatives", "ar": "المحاولات", "pt": "Tentativas",
                      "de": "Versuche", "ja": "試行"},
    "th_level":      {"uk": "Рівень", "en": "Level", "zh": "级别", "hi": "स्तर",
                      "es": "Nivel", "fr": "Niveau", "ar": "المستوى", "pt": "Nível",
                      "de": "Stufe", "ja": "レベル"},
    "ses_empty":     {"uk": "Активних сесій немає", "en": "No active sessions",
                      "zh": "没有活动会话", "hi": "कोई सक्रिय सत्र नहीं",
                      "es": "No hay sesiones activas", "fr": "Aucune session active",
                      "ar": "لا توجد جلسات نشطة", "pt": "Sem sessões ativas",
                      "de": "Keine aktiven Sitzungen", "ja": "アクティブなセッションはありません"},
    "ses_tip":       {"uk": "Живі TCP-з'єднання з портом SSH ({port}) right now",
                      "en": "Live TCP connections to the SSH port ({port}) right now",
                      "zh": "当前连接 SSH 端口（{port}）的活跃 TCP 连接",
                      "hi": "इस समय SSH पोर्ट ({port}) पर सक्रिय TCP कनेक्शन",
                      "es": "Conexiones TCP activas al puerto SSH ({port}) ahora mismo",
                      "fr": "Connexions TCP actives vers le port SSH ({port}) en ce moment",
                      "ar": "اتصالات TCP نشطة إلى منفذ SSH ({port}) الآن",
                      "pt": "Ligações TCP ativas à porta SSH ({port}) neste momento",
                      "de": "Aktive TCP-Verbindungen zum SSH-Port ({port}) im Moment",
                      "ja": "現在 SSH ポート（{port}）への稼働中 TCP 接続"},
    "ses_h2":        {"uk": "Активні SSH-сесії зараз", "en": "Active SSH sessions right now",
                      "zh": "当前活跃的 SSH 会话", "hi": "इस समय सक्रिय SSH सत्र",
                      "es": "Sesiones SSH activas ahora mismo", "fr": "Sessions SSH actives en ce moment",
                      "ar": "جلسات SSH نشطة الآن", "pt": "Sessões SSH ativas neste momento",
                      "de": "Aktive SSH-Sitzungen im Moment", "ja": "現在アクティブな SSH セッション"},
    "ses_link":      {"uk": "історія входів", "en": "sign-in history", "zh": "登录历史",
                      "hi": "लॉगिन इतिहास", "es": "historial de accesos", "fr": "historique des connexions",
                      "ar": "سجل الدخول", "pt": "histórico de acessos", "de": "Anmeldeverlauf", "ja": "ログイン履歴"},
    "th_client_ip":  {"uk": "IP клієнта", "en": "Client IP", "zh": "客户端 IP", "hi": "क्लाइंट IP",
                      "es": "IP del cliente", "fr": "IP du client", "ar": "IP العميل", "pt": "IP do cliente",
                      "de": "Client-IP", "ja": "クライアント IP"},
    "th_type":       {"uk": "Тип", "en": "Type", "zh": "类型", "hi": "प्रकार",
                      "es": "Tipo", "fr": "Type", "ar": "النوع", "pt": "Tipo", "de": "Typ", "ja": "種類"},
    "ports_unknown_note": {"uk": "Незнайомі порти — перевірте, що це ваші сервіси.",
                           "en": "Unfamiliar ports — check that these are your services.",
                           "zh": "陌生端口——请确认这是你的服务。",
                           "hi": "अजनबी पोर्ट — जाँचें कि ये आपकी सेवाएँ हैं।",
                           "es": "Puertos desconocidos — compruebe que son sus servicios.",
                           "fr": "Ports inconnus — vérifiez qu'il s'agit bien de vos services.",
                           "ar": "منافذ غير مألوفة — تحقق من أنها خدماتك.",
                           "pt": "Portas desconhecidas — verifique se são os seus serviços.",
                           "de": "Unbekannte Ports — prüfen Sie, ob es Ihre Dienste sind.",
                           "ja": "見慣れないポート — 自分のサービスか確認してください。"},
    "ports_none":    {"uk": "Незнайомих портів не знайдено.", "en": "No unfamiliar ports found.",
                      "zh": "未发现陌生端口。", "hi": "कोई अजनबी पोर्ट नहीं मिला।",
                      "es": "No se han encontrado puertos desconocidos.", "fr": "Aucun port inconnu trouvé.",
                      "ar": "لم تُعثر على منافذ غير مألوفة.", "pt": "Nenhuma porta desconhecida encontrada.",
                      "de": "Keine unbekannten Ports gefunden.", "ja": "見慣れないポートは見つかりませんでした。"},
    "ports_tip":     {"uk": "ss -tln мінус відомі порти сервісів та системні (22, 11434, 53, 139, 445, 631)",
                      "en": "ss -tln minus known service ports and system ones (22, 11434, 53, 139, 445, 631)",
                      "zh": "ss -tln 减去已知服务端口和系统端口（22、11434、53、139、445、631）",
                      "hi": "ss -tln में से ज्ञात सेवा पोर्ट और सिस्टम पोर्ट (22, 11434, 53, 139, 445, 631) घटाकर",
                      "es": "ss -tln menos los puertos conocidos de servicios y del sistema (22, 11434, 53, 139, 445, 631)",
                      "fr": "ss -tln moins les ports connus des services et du système (22, 11434, 53, 139, 445, 631)",
                      "ar": "ss -tln مطروحًا منه منافذ الخدمات المعروفة والمنافذ النظامية (22، 11434، 53، 139، 445، 631)",
                      "pt": "ss -tln menos as portas conhecidas dos serviços e do sistema (22, 11434, 53, 139, 445, 631)",
                      "de": "ss -tln minus bekannte Dienst- und Systemports (22, 11434, 53, 139, 445, 631)",
                      "ja": "ss -tln から既知のサービスポートとシステムポート（22, 11434, 53, 139, 445, 631）を除いたもの"},
    "ports_h2":      {"uk": "Прослуховувані порти", "en": "Listening ports", "zh": "监听端口",
                      "hi": "सुनने वाले पोर्ट", "es": "Puertos en escucha", "fr": "Ports en écoute",
                      "ar": "المنافذ المستمعة", "pt": "Portas em escuta", "de": "Lauschende Ports", "ja": "リッスン中のポート"},
    "link_details":  {"uk": "детально", "en": "details", "zh": "详情", "hi": "विवरण",
                      "es": "detalle", "fr": "détails", "ar": "بالتفصيل", "pt": "detalhes",
                      "de": "Details", "ja": "詳細"},
    "static_f2b_tip": {"uk": "fail2ban активний і моніторить журнал sshd",
                       "en": "fail2ban is active and monitors the sshd log",
                       "zh": "fail2ban 处于活动状态并监控 sshd 日志",
                       "hi": "fail2ban सक्रिय है और sshd लॉग की निगरानी करता है",
                       "es": "fail2ban está activo y monitoriza el registro de sshd",
                       "fr": "fail2ban est actif et surveille le journal sshd",
                       "ar": "fail2ban نشط ويراقب سجل sshd",
                       "pt": "O fail2ban está ativo e monitoriza o registo do sshd",
                       "de": "fail2ban ist aktiv und überwacht das sshd-Log",
                       "ja": "fail2ban が有効で sshd ログを監視しています"},
    "static_ufw_tip": {"uk": "УПК: все вхідне заборонено за замовчуванням",
                       "en": "UFW: all incoming denied by default",
                       "zh": "UFW：默认拒绝所有入站流量",
                       "hi": "UFW: सभी इनकमिंग डिफ़ॉल्ट रूप से अस्वीकृत",
                       "es": "UFW: todo lo entrante denegado por defecto",
                       "fr": "UFW : tout trafic entrant refusé par défaut",
                       "ar": "UFW: كل الوارد مرفوض افتراضيًا",
                       "pt": "UFW: todo o tráfego de entrada negado por predefinição",
                       "de": "UFW: alles Eingehende standardmäßig verboten",
                       "ja": "UFW: 受信はすべてデフォルトで拒否"},
    "protect_h2":    {"uk": "Захист", "en": "Protection", "zh": "防护", "hi": "सुरक्षा",
                      "es": "Protección", "fr": "Protection", "ar": "الحماية", "pt": "Proteção",
                      "de": "Schutz", "ja": "保護"},
    "link_methods":  {"uk": "методи захисту", "en": "protection methods", "zh": "防护方法",
                      "hi": "सुरक्षा उपाय", "es": "métodos de protección", "fr": "méthodes de protection",
                      "ar": "طرق الحماية", "pt": "métodos de proteção", "de": "Schutzmethoden", "ja": "保護方法"},
    "suspect_note":  {"uk": "При підозрілій активності: подивіться <code>fail2ban-client status sshd</code>, заблокуйте адреси через <code>sudo ufw deny from &lt;IP&gt;</code>, змініть порт SSH або тимчасово вимкніть доступ ззовні.",
                      "en": "On suspicious activity: check <code>fail2ban-client status sshd</code>, block addresses via <code>sudo ufw deny from &lt;IP&gt;</code>, change the SSH port or temporarily disable external access.",
                      "zh": "发现可疑活动时：查看 <code>fail2ban-client status sshd</code>，通过 <code>sudo ufw deny from &lt;IP&gt;</code> 封锁地址，更改 SSH 端口或暂时关闭外部访问。",
                      "hi": "संदिग्ध गतिविधि पर: <code>fail2ban-client status sshd</code> देखें, <code>sudo ufw deny from &lt;IP&gt;</code> से पते ब्लॉक करें, SSH पोर्ट बदलें या बाहरी एक्सेस अस्थायी रूप से बंद करें।",
                      "es": "Ante actividad sospechosa: consulte <code>fail2ban-client status sshd</code>, bloquee direcciones con <code>sudo ufw deny from &lt;IP&gt;</code>, cambie el puerto SSH o desactive temporalmente el acceso externo.",
                      "fr": "En cas d'activité suspecte : consultez <code>fail2ban-client status sshd</code>, bloquez les adresses via <code>sudo ufw deny from &lt;IP&gt;</code>, changez le port SSH ou désactivez temporairement l'accès externe.",
                      "ar": "عند نشاط مريب: تحقق من <code>fail2ban-client status sshd</code>، واحظر العناوين عبر <code>sudo ufw deny from &lt;IP&gt;</code>، أو غيّر منفذ SSH أو أوقف الوصول الخارجي مؤقتًا.",
                      "pt": "Perante atividade suspeita: veja <code>fail2ban-client status sshd</code>, bloqueie endereços via <code>sudo ufw deny from &lt;IP&gt;</code>, mude a porta SSH ou desative temporariamente o acesso externo.",
                      "de": "Bei verdächtiger Aktivität: <code>fail2ban-client status sshd</code> prüfen, Adressen über <code>sudo ufw deny from &lt;IP&gt;</code> sperren, den SSH-Port ändern oder den externen Zugang vorübergehend deaktivieren.",
                      "ja": "不審なアクティビティ時：<code>fail2ban-client status sshd</code> を確認し、<code>sudo ufw deny from &lt;IP&gt;</code> でアドレスをブロック、SSH ポートを変更するか外部アクセスを一時的に無効にしてください。"},
    "badge_ext":     {"uk": "ЗОВНІШНІЙ", "en": "EXTERNAL", "zh": "外部", "hi": "बाहरी",
                      "es": "EXTERNA", "fr": "EXTERNE", "ar": "خارجي", "pt": "EXTERNO",
                      "de": "EXTERN", "ja": "外部"},
    "svc_bad_form":  {"uk": "Перевірте поля: назва, URL і порт 1–65535.",
                      "en": "Check the fields: name, URL and port 1–65535.",
                      "zh": "请检查字段：名称、URL 和端口 1–65535。",
                      "hi": "फ़ील्ड जाँचें: नाम, URL और पोर्ट 1–65535।",
                      "es": "Revise los campos: nombre, URL y puerto 1–65535.",
                      "fr": "Vérifiez les champs : nom, URL et port 1–65535.",
                      "ar": "تحقق من الحقول: الاسم وURL والمنفذ 1–65535.",
                      "pt": "Verifique os campos: nome, URL e porta 1–65535.",
                      "de": "Felder prüfen: Name, URL und Port 1–65535.",
                      "ja": "フィールドを確認してください：名前、URL、ポート 1–65535。"},
    "tip_toggle_off": {"uk": "Вимкнути у списку і моніторингу", "en": "Disable in the list and monitoring",
                       "zh": "在列表和监控中停用", "hi": "सूची और मॉनिटरिंग में अक्षम करें",
                       "es": "Desactivar en la lista y la monitorización", "fr": "Désactiver dans la liste et la supervision",
                       "ar": "تعطيل في القائمة والمراقبة", "pt": "Desativar na lista e na monitorização",
                       "de": "In Liste und Überwachung deaktivieren", "ja": "一覧と監視から無効化"},
    "tip_toggle_on": {"uk": "Знову перевіряти і показувати", "en": "Check and show again",
                      "zh": "重新检查并显示", "hi": "फिर से जाँचें और दिखाएँ",
                      "es": "Volver a comprobar y mostrar", "fr": "Revérifier et afficher à nouveau",
                      "ar": "التحقق والعرض من جديد", "pt": "Verificar e mostrar novamente",
                      "de": "Wieder prüfen und anzeigen", "ja": "再びチェックして表示"},
    "tip_svc_delete": {"uk": "Видалити сервіс зі списку", "en": "Remove the service from the list",
                       "zh": "从列表中删除该服务", "hi": "सूची से सेवा हटाएँ",
                       "es": "Eliminar el servicio de la lista", "fr": "Supprimer le service de la liste",
                       "ar": "إزالة الخدمة من القائمة", "pt": "Remover o serviço da lista",
                       "de": "Dienst aus der Liste entfernen", "ja": "一覧からサービスを削除"},
    "confirm_svc_delete": {"uk": "Видалити цей сервіс зі списку?", "en": "Remove this service from the list?",
                           "zh": "从列表中删除此服务？", "hi": "इस सेवा को सूची से हटाएँ?",
                           "es": "¿Eliminar este servicio de la lista?", "fr": "Supprimer ce service de la liste ?",
                           "ar": "إزالة هذه الخدمة من القائمة؟", "pt": "Remover este serviço da lista?",
                           "de": "Diesen Dienst aus der Liste entfernen?", "ja": "このサービスを一覧から削除しますか？"},
    "svc_empty":     {"uk": "Список порожній", "en": "List is empty", "zh": "列表为空",
                      "hi": "सूची खाली है", "es": "La lista está vacía", "fr": "La liste est vide",
                      "ar": "القائمة فارغة", "pt": "A lista está vazia", "de": "Liste ist leer", "ja": "リストは空です"},
    "ph_svc_name":   {"uk": "Назва (до 40 симв.)", "en": "Name (up to 40 chars)",
                      "zh": "名称（最多 40 字符）", "hi": "नाम (अधिकतम 40 वर्ण)",
                      "es": "Nombre (hasta 40 caracteres)", "fr": "Nom (jusqu'à 40 caractères)",
                      "ar": "الاسم (حتى 40 حرفًا)", "pt": "Nome (até 40 caracteres)",
                      "de": "Name (bis 40 Zeichen)", "ja": "名前（最大40文字）"},
    "ph_svc_group":  {"uk": "Група (до 30 симв.)", "en": "Group (up to 30 chars)",
                      "zh": "分组（最多 30 字符）", "hi": "समूह (अधिकतम 30 वर्ण)",
                      "es": "Grupo (hasta 30 caracteres)", "fr": "Groupe (jusqu'à 30 caractères)",
                      "ar": "المجموعة (حتى 30 حرفًا)", "pt": "Grupo (até 30 caracteres)",
                      "de": "Gruppe (bis 30 Zeichen)", "ja": "グループ（最大30文字）"},
    "ph_svc_url":    {"uk": "URL http://…", "en": "URL http://…", "zh": "URL http://…",
                      "hi": "URL http://…", "es": "URL http://…", "fr": "URL http://…",
                      "ar": "URL http://…", "pt": "URL http://…", "de": "URL http://…", "ja": "URL http://…"},
    "ph_svc_desc":   {"uk": "Опис (до 100 симв.)", "en": "Description (up to 100 chars)",
                      "zh": "描述（最多 100 字符）", "hi": "विवरण (अधिकतम 100 वर्ण)",
                      "es": "Descripción (hasta 100 caracteres)", "fr": "Description (jusqu'à 100 caractères)",
                      "ar": "الوصف (حتى 100 حرفًا)", "pt": "Descrição (até 100 caracteres)",
                      "de": "Beschreibung (bis 100 Zeichen)", "ja": "説明（最大100文字）"},
    "btn_svc_add":   {"uk": "Додати сервіс", "en": "Add service", "zh": "添加服务", "hi": "सेवा जोड़ें",
                      "es": "Añadir servicio", "fr": "Ajouter un service", "ar": "إضافة خدمة",
                      "pt": "Adicionar serviço", "de": "Dienst hinzufügen", "ja": "サービスを追加"},
    "svc_sub":       {"uk": "Ярлики на локальні сервіси сервера; стан перевіряється TCP-пінгом порту",
                      "en": "Shortcuts to the server's local services; status is checked with a TCP port ping",
                      "zh": "本地服务的快捷方式；状态通过 TCP 端口 ping 检查",
                      "hi": "सर्वर की लोकल सेवाओं के शॉर्टकट; स्थिति TCP पोर्ट पिंग से जाँची जाती है",
                      "es": "Atajos a los servicios locales del servidor; el estado se comprueba con un ping TCP al puerto",
                      "fr": "Raccourcis vers les services locaux du serveur ; l'état est vérifié par un ping TCP du port",
                      "ar": "اختصارات إلى الخدمات المحلية للخادم؛ تُفحص الحالة بـ TCP ping للمنفذ",
                      "pt": "Atalhos para os serviços locais do servidor; o estado é verificado com um ping TCP à porta",
                      "de": "Verknüpfungen zu den lokalen Diensten des Servers; der Status wird per TCP-Port-Ping geprüft",
                      "ja": "サーバーのローカルサービスへのショートカット。状態は TCP ポート ping で確認します"},
    "tip_dot":       {"uk": "Зелений — порт відповідає, червоний — ні", "en": "Green — the port responds, red — it doesn't",
                      "zh": "绿色 — 端口有响应，红色 — 无响应", "hi": "हरा — पोर्ट जवाब देता है, लाल — नहीं",
                      "es": "Verde — el puerto responde, rojo — no", "fr": "Vert — le port répond, rouge — non",
                      "ar": "أخضر — المنفذ يستجيب، أحمر — لا", "pt": "Verde — a porta responde, vermelho — não",
                      "de": "Grün — der Port antwortet, rot — nicht", "ja": "緑 — ポートは応答あり、赤 — なし"},
    "th_service":    {"uk": "Сервіс", "en": "Service", "zh": "服务", "hi": "सेवा",
                      "es": "Servicio", "fr": "Service", "ar": "الخدمة", "pt": "Serviço",
                      "de": "Dienst", "ja": "サービス"},
    "th_group":      {"uk": "Група", "en": "Group", "zh": "分组", "hi": "समूह",
                      "es": "Grupo", "fr": "Groupe", "ar": "المجموعة", "pt": "Grupo",
                      "de": "Gruppe", "ja": "グループ"},
    "th_url_desc":   {"uk": "URL / опис", "en": "URL / description", "zh": "URL / 描述",
                      "hi": "URL / विवरण", "es": "URL / descripción", "fr": "URL / description",
                      "ar": "URL / الوصف", "pt": "URL / descrição", "de": "URL / Beschreibung", "ja": "URL / 説明"},
    "th_port":       {"uk": "Порт", "en": "Port", "zh": "端口", "hi": "पोर्ट",
                      "es": "Puerto", "fr": "Port", "ar": "المنفذ", "pt": "Porta",
                      "de": "Port", "ja": "ポート"},
    "svc_group_other": {"uk": "Інше", "en": "Other", "zh": "其他", "hi": "अन्य",
                        "es": "Otro", "fr": "Autre", "ar": "أخرى", "pt": "Outro",
                        "de": "Sonstige", "ja": "その他"},
    "tip_key_delete": {"uk": "Видалення ключа з authorized_keys", "en": "Removes the key from authorized_keys",
                       "zh": "从 authorized_keys 中删除密钥", "hi": "authorized_keys से कुंजी हटाना",
                       "es": "Elimina la clave de authorized_keys", "fr": "Supprime la clé de authorized_keys",
                       "ar": "يحذف المفتاح من authorized_keys", "pt": "Remove a chave de authorized_keys",
                       "de": "Entfernt den Schlüssel aus authorized_keys", "ja": "authorized_keys から鍵を削除します"},
    "confirm_key_delete": {"uk": "Видалити ключ? Якщо це останній ключ — ви втратите доступ до сервера по SSH!",
                           "en": "Delete the key? If this is the last key, you will lose SSH access to the server!",
                           "zh": "删除密钥？如果这是最后一把密钥，你将失去通过 SSH 访问服务器的权限！",
                           "hi": "कुंजी हटाएँ? यदि यह अंतिम कुंजी है — आप SSH से सर्वर एक्सेस खो देंगे!",
                           "es": "¿Eliminar la clave? Si es la última clave, ¡perderá el acceso al servidor por SSH!",
                           "fr": "Supprimer la clé ? Si c'est la dernière clé, vous perdrez l'accès SSH au serveur !",
                           "ar": "حذف المفتاح؟ إذا كان هذا آخر مفتاح — ستفقد الوصول إلى الخادم عبر SSH!",
                           "pt": "Eliminar a chave? Se for a última chave, perderá o acesso ao servidor por SSH!",
                           "de": "Schlüssel löschen? Wenn dies der letzte Schlüssel ist, verlieren Sie den SSH-Zugriff auf den Server!",
                           "ja": "鍵を削除しますか？最後の鍵の場合、サーバーへの SSH アクセスを失います！"},
    "keys_empty":    {"uk": "Ключів немає", "en": "No keys", "zh": "没有密钥", "hi": "कोई कुंजी नहीं",
                      "es": "No hay claves", "fr": "Aucune clé", "ar": "لا توجد مفاتيح",
                      "pt": "Sem chaves", "de": "Keine Schlüssel", "ja": "鍵はありません"},
    "btn_key_add":   {"uk": "Додати ключ", "en": "Add key", "zh": "添加密钥", "hi": "कुंजी जोड़ें",
                      "es": "Añadir clave", "fr": "Ajouter une clé", "ar": "إضافة مفتاح",
                      "pt": "Adicionar chave", "de": "Schlüssel hinzufügen", "ja": "鍵を追加"},
    "keys_note_a":   {"uk": "Вставте <b>публічний</b> ключ целиком — одним рядком, як у <code>~/.ssh/id_*.pub</code>.\nКлюч дописується у <code>",
                      "en": "Paste the <b>public</b> key in full — one line, as in <code>~/.ssh/id_*.pub</code>.\nThe key is appended to <code>",
                      "zh": "请完整粘贴<b>公钥</b>——一行，与 <code>~/.ssh/id_*.pub</code> 中一样。\n密钥会追加到 <code>",
                      "hi": "पूरी <b>सार्वजनिक</b> कुंजी एक ही पंक्ति में पेस्ट करें — जैसे <code>~/.ssh/id_*.pub</code> में है।\nकुंजी जुड़ती है <code>",
                      "es": "Pegue la clave <b>pública</b> completa — en una línea, como en <code>~/.ssh/id_*.pub</code>.\nLa clave se añade a <code>",
                      "fr": "Collez la clé <b>publique</b> entière — sur une ligne, comme dans <code>~/.ssh/id_*.pub</code>.\nLa clé est ajoutée à <code>",
                      "ar": "الصق المفتاح <b>العام</b> كاملًا — في سطر واحد، كما في <code>~/.ssh/id_*.pub</code>.\nيُضاف المفتاح إلى <code>",
                      "pt": "Cole a chave <b>pública</b> inteira — numa linha, como em <code>~/.ssh/id_*.pub</code>.\nA chave é acrescentada a <code>",
                      "de": "Fügen Sie den <b>öffentlichen</b> Schlüssel vollständig ein — in einer Zeile, wie in <code>~/.ssh/id_*.pub</code>.\nDer Schlüssel wird an <code>",
                      "ja": "<b>公開鍵</b>を 1 行でそのまま貼り付けてください（<code>~/.ssh/id_*.pub</code> と同じ形式）。\n鍵は <code>"},
    "keys_note_b":   {"uk": "</code>. Приватний ключ (.key) сюди не вставляти!",
                      "en": "</code>. Do not paste a private key (.key) here!",
                      "zh": "</code>。私钥（.key）不要粘贴到这里！",
                      "hi": "</code> में। निजी कुंजी (.key) यहाँ न डालें!",
                      "es": "</code>. ¡No pegue aquí una clave privada (.key)!",
                      "fr": "</code>. Ne collez pas ici une clé privée (.key) !",
                      "ar": "</code>. لا تلصق المفتاح الخاص (.key) هنا!",
                      "pt": "</code>. Não cole aqui uma chave privada (.key)!",
                      "de": "</code> angehängt. Hier keinen privaten Schlüssel (.key) einfügen!",
                      "ja": "</code> に追記されます。秘密鍵（.key）はここに貼らないでください！"},
    "keys_sub":      {"uk": "Вміст authorized_keys ({n} ключів) — доступ до сервера по SSH",
                      "en": "Contents of authorized_keys ({n} keys) — SSH access to the server",
                      "zh": "authorized_keys 的内容（{n} 把密钥）——通过 SSH 访问服务器",
                      "hi": "authorized_keys की सामग्री ({n} कुंजियाँ) — SSH से सर्वर एक्सेस",
                      "es": "Contenido de authorized_keys ({n} claves) — acceso al servidor por SSH",
                      "fr": "Contenu de authorized_keys ({n} clés) — accès SSH au serveur",
                      "ar": "محتوى authorized_keys ({n} مفتاحًا) — الوصول إلى الخادم عبر SSH",
                      "pt": "Conteúdo de authorized_keys ({n} chaves) — acesso ao servidor por SSH",
                      "de": "Inhalt von authorized_keys ({n} Schlüssel) — SSH-Zugriff auf den Server",
                      "ja": "authorized_keys の内容（{n} 本の鍵）— サーバーへの SSH アクセス"},
    "th_fingerprint": {"uk": "Відбиток", "en": "Fingerprint", "zh": "指纹", "hi": "फिंगरप्रिंट",
                       "es": "Huella", "fr": "Empreinte", "ar": "البصمة", "pt": "Impressão digital",
                       "de": "Fingerprint", "ja": "フィンガープリント"},
    "th_comment":    {"uk": "Коментар", "en": "Comment", "zh": "备注", "hi": "टिप्पणी",
                      "es": "Comentario", "fr": "Commentaire", "ar": "تعليق", "pt": "Comentário",
                      "de": "Kommentar", "ja": "コメント"},
    "audit_empty":   {"uk": "Журнал порожній", "en": "Log is empty", "zh": "日志为空",
                      "hi": "लॉग खाली है", "es": "El registro está vacío", "fr": "Le journal est vide",
                      "ar": "السجل فارغ", "pt": "O registo está vazio", "de": "Log ist leer", "ja": "ログは空です"},
    "audit_sub":     {"uk": "Останні 150 подій (нові зверху, час UTC) — входи, зміни ключів, сервісів і пароля",
                      "en": "Last 150 events (newest on top, UTC time) — sign-ins, key, service and password changes",
                      "zh": "最近 150 条事件（新的在上，UTC 时间）——登录、密钥、服务和密码变更",
                      "hi": "अंतिम 150 घटनाएँ (नई ऊपर, UTC समय) — लॉगिन, कुंजी, सेवा और पासवर्ड परिवर्तन",
                      "es": "Últimos 150 eventos (nuevos arriba, hora UTC) — accesos, cambios de claves, servicios y contraseña",
                      "fr": "150 derniers événements (nouveaux en haut, heure UTC) — connexions, changements de clés, services et mot de passe",
                      "ar": "آخر 150 حدثًا (الجديد في الأعلى، بتوقيت UTC) — عمليات الدخول وتغييرات المفاتيح والخدمات وكلمة المرور",
                      "pt": "Últimos 150 eventos (novos no topo, hora UTC) — acessos, alterações de chaves, serviços e palavra-passe",
                      "de": "Letzte 150 Ereignisse (neue oben, UTC-Zeit) — Anmeldungen, Änderungen an Schlüsseln, Diensten und Passwort",
                      "ja": "直近 150 件のイベント（新しい順、UTC 時刻）— ログイン、鍵・サービス・パスワードの変更"},
    "th_time":       {"uk": "Час", "en": "Time", "zh": "时间", "hi": "समय",
                      "es": "Hora", "fr": "Heure", "ar": "الوقت", "pt": "Hora",
                      "de": "Zeit", "ja": "時刻"},
    "th_date":       {"uk": "Дата", "en": "Date", "zh": "日期", "hi": "तारीख",
                      "es": "Fecha", "fr": "Date", "ar": "التاريخ", "pt": "Data",
                      "de": "Datum", "ja": "日付"},
    "th_action":     {"uk": "Дія", "en": "Action", "zh": "操作", "hi": "कार्रवाई",
                      "es": "Acción", "fr": "Action", "ar": "الإجراء", "pt": "Ação",
                      "de": "Aktion", "ja": "操作"},
    "th_details":    {"uk": "Деталі", "en": "Details", "zh": "详情", "hi": "विवरण",
                      "es": "Detalles", "fr": "Détails", "ar": "التفاصيل", "pt": "Detalhes",
                      "de": "Details", "ja": "詳細"},
})

# налаштування, drill-down безпеки, методи захисту, 2FA
_i18n.register("admin", {
    "pw_changed":    {"uk": "Пароль змінено.", "en": "Password changed.", "zh": "密码已更改。",
                      "hi": "पासवर्ड बदल गया।", "es": "Contraseña cambiada.", "fr": "Mot de passe modifié.",
                      "ar": "تم تغيير كلمة المرور.", "pt": "Palavra-passe alterada.",
                      "de": "Passwort geändert.", "ja": "パスワードを変更しました。"},
    "pw_err":        {"uk": "Помилка: поточний пароль невірний, нові паролі не збігаються або коротші за 8 символів.",
                      "en": "Error: the current password is wrong, the new passwords don't match or are shorter than 8 characters.",
                      "zh": "错误：当前密码不正确、两次新密码不一致或不足 8 个字符。",
                      "hi": "त्रुटि: वर्तमान पासवर्ड गलत है, नए पासवर्ड मेल नहीं खाते या 8 वर्णों से छोटे हैं।",
                      "es": "Error: la contraseña actual es incorrecta, las nuevas no coinciden o tienen menos de 8 caracteres.",
                      "fr": "Erreur : le mot de passe actuel est incorrect, les nouveaux ne correspondent pas ou font moins de 8 caractères.",
                      "ar": "خطأ: كلمة المرور الحالية غير صحيحة، أو كلمات المرور الجديدة غير متطابقة أو أقصر من 8 أحرف.",
                      "pt": "Erro: a palavra-passe atual está errada, as novas não coincidem ou têm menos de 8 caracteres.",
                      "de": "Fehler: Das aktuelle Passwort ist falsch, die neuen stimmen nicht überein oder sind kürzer als 8 Zeichen.",
                      "ja": "エラー：現在のパスワードが違う、新しいパスワードが一致しない、または 8 文字未満です。"},
    "ph_cur_pw":     {"uk": "Поточний пароль", "en": "Current password", "zh": "当前密码",
                      "hi": "वर्तमान पासवर्ड", "es": "Contraseña actual", "fr": "Mot de passe actuel",
                      "ar": "كلمة المرور الحالية", "pt": "Palavra-passe atual",
                      "de": "Aktuelles Passwort", "ja": "現在のパスワード"},
    "ph_new_pw":     {"uk": "Новий пароль (мін. 8)", "en": "New password (min. 8)",
                      "zh": "新密码（至少 8 位）", "hi": "नया पासवर्ड (न्यूनतम 8)",
                      "es": "Nueva contraseña (mín. 8)", "fr": "Nouveau mot de passe (min. 8)",
                      "ar": "كلمة مرور جديدة (8 على الأقل)", "pt": "Nova palavra-passe (mín. 8)",
                      "de": "Neues Passwort (min. 8)", "ja": "新しいパスワード（最低8文字）"},
    "ph_new_pw2":    {"uk": "Повторіть новий пароль", "en": "Repeat the new password", "zh": "重复新密码",
                      "hi": "नया पासवर्ड दोहराएँ", "es": "Repita la nueva contraseña",
                      "fr": "Répétez le nouveau mot de passe", "ar": "أعد كلمة المرور الجديدة",
                      "pt": "Repita a nova palavra-passe", "de": "Neues Passwort wiederholen", "ja": "新しいパスワードを再入力"},
    "btn_change_pw": {"uk": "Змінити пароль", "en": "Change password", "zh": "更改密码", "hi": "पासवर्ड बदलें",
                      "es": "Cambiar contraseña", "fr": "Changer le mot de passe", "ar": "تغيير كلمة المرور",
                      "pt": "Alterar palavra-passe", "de": "Passwort ändern", "ja": "パスワードを変更"},
    "lockout_saved": {"uk": "Налаштування блокування збережено.", "en": "Lockout settings saved.",
                      "zh": "锁定设置已保存。", "hi": "लॉकआउट सेटिंग्स सेव हो गईं।",
                      "es": "Ajustes de bloqueo guardados.", "fr": "Paramètres de verrouillage enregistrés.",
                      "ar": "تم حفظ إعدادات الحظر.", "pt": "Definições de bloqueio guardadas.",
                      "de": "Sperr-Einstellungen gespeichert.", "ja": "ロックアウト設定を保存しました。"},
    "lockout_err":   {"uk": "Некоректні значення блокування (3–10 спроб, 5–120 хв).",
                      "en": "Invalid lockout values (3–10 attempts, 5–120 min).",
                      "zh": "锁定值无效（3–10 次尝试，5–120 分钟）。",
                      "hi": "लॉकआउट मान अमान्य हैं (3–10 प्रयास, 5–120 मिनट)।",
                      "es": "Valores de bloqueo no válidos (3–10 intentos, 5–120 min).",
                      "fr": "Valeurs de verrouillage invalides (3–10 tentatives, 5–120 min).",
                      "ar": "قيم حظر غير صالحة (3–10 محاولات، 5–120 دقيقة).",
                      "pt": "Valores de bloqueio inválidos (3–10 tentativas, 5–120 min).",
                      "de": "Ungültige Sperrwerte (3–10 Versuche, 5–120 Min.).",
                      "ja": "ロックアウト値が不正です（3–10 回の試行、5–120 分）。"},
    "state":         {"uk": "Стан", "en": "State", "zh": "状态", "hi": "स्थिति",
                      "es": "Estado", "fr": "État", "ar": "الحالة", "pt": "Estado",
                      "de": "Status", "ja": "状態"},
    "tfa_on":        {"uk": "увімкнено", "en": "enabled", "zh": "已启用", "hi": "सक्रिय",
                      "es": "activado", "fr": "activé", "ar": "مُفعّل", "pt": "ativado",
                      "de": "aktiviert", "ja": "有効"},
    "tfa_login_l":   {"uk": "Вхід", "en": "Sign-in", "zh": "登录", "hi": "लॉगिन",
                      "es": "Acceso", "fr": "Connexion", "ar": "الدخول", "pt": "Entrada",
                      "de": "Anmeldung", "ja": "ログイン"},
    "tfa_login_d":   {"uk": "пароль + 6-значний код (або recovery-код)",
                      "en": "password + 6-digit code (or a recovery code)",
                      "zh": "密码 + 6 位代码（或恢复代码）",
                      "hi": "पासवर्ड + 6-अंकीय कोड (या रिकवरी कोड)",
                      "es": "contraseña + código de 6 dígitos (o código de recuperación)",
                      "fr": "mot de passe + code à 6 chiffres (ou code de récupération)",
                      "ar": "كلمة المرور + رمز من 6 أرقام (أو رمز استرداد)",
                      "pt": "palavra-passe + código de 6 dígitos (ou código de recuperação)",
                      "de": "Passwort + 6-stelliger Code (oder Wiederherstellungscode)",
                      "ja": "パスワード + 6桁のコード（またはリカバリーコード）"},
    "tfa_pending":   {"uk": "Налаштування 2FA розпочато, але код ще не підтверджено.",
                      "en": "2FA setup has started, but the code is not confirmed yet.",
                      "zh": "2FA 设置已开始，但代码尚未确认。",
                      "hi": "2FA सेटअप शुरू हुआ है, लेकिन कोड अभी पुष्टि नहीं हुई।",
                      "es": "La configuración de 2FA ha empezado, pero el código aún no está confirmado.",
                      "fr": "La configuration 2FA a commencé, mais le code n'est pas encore confirmé.",
                      "ar": "بدأ إعداد المصادقة الثنائية، لكن الرمز لم يُؤكد بعد.",
                      "pt": "A configuração da 2FA começou, mas o código ainda não foi confirmado.",
                      "de": "Die 2FA-Einrichtung hat begonnen, aber der Code ist noch nicht bestätigt.",
                      "ja": "2FA の設定は開始済みですが、コードはまだ確認されていません。"},
    "tfa_continue":  {"uk": "Продовжити налаштування", "en": "Continue setup", "zh": "继续设置",
                      "hi": "सेटअप जारी रखें", "es": "Continuar la configuración", "fr": "Continuer la configuration",
                      "ar": "متابعة الإعداد", "pt": "Continuar a configuração", "de": "Einrichtung fortsetzen", "ja": "設定を続ける"},
    "btn_2fa_enable": {"uk": "Увімкнути 2FA", "en": "Enable 2FA", "zh": "启用 2FA", "hi": "2FA चालू करें",
                       "es": "Activar 2FA", "fr": "Activer la 2FA", "ar": "تفعيل المصادقة الثنائية",
                       "pt": "Ativar 2FA", "de": "2FA aktivieren", "ja": "2FA を有効化"},
    "tip_2fa_start": {"uk": "Google Authenticator / Aegis: після пароля потрібен одноразовий 6-значний код TOTP",
                      "en": "Google Authenticator / Aegis: after the password, a one-time 6-digit TOTP code is required",
                      "zh": "Google Authenticator / Aegis：密码之后还需要一次性的 6 位 TOTP 代码",
                      "hi": "Google Authenticator / Aegis: पासवर्ड के बाद एक बार का 6-अंकीय TOTP कोड चाहिए",
                      "es": "Google Authenticator / Aegis: tras la contraseña se necesita un código TOTP de 6 dígitos de un solo uso",
                      "fr": "Google Authenticator / Aegis : après le mot de passe, un code TOTP à 6 chiffres à usage unique est requis",
                      "ar": "Google Authenticator / Aegis: بعد كلمة المرور يلزم رمز TOTP من 6 أرقام يُستخدم مرة واحدة",
                      "pt": "Google Authenticator / Aegis: após a palavra-passe é necessário um código TOTP de 6 dígitos de utilização única",
                      "de": "Google Authenticator / Aegis: nach dem Passwort ist ein einmaliger 6-stelliger TOTP-Code nötig",
                      "ja": "Google Authenticator / Aegis：パスワードの後に使い捨ての 6 桁 TOTP コードが必要です"},
    "tfa_start_d":   {"uk": "пароль + одноразовий 6-значний код", "en": "password + a one-time 6-digit code",
                      "zh": "密码 + 一次性 6 位代码", "hi": "पासवर्ड + एक बार का 6-अंकीय कोड",
                      "es": "contraseña + código de 6 dígitos de un solo uso",
                      "fr": "mot de passe + code à 6 chiffres à usage unique",
                      "ar": "كلمة المرور + رمز من 6 أرقام يُستخدم مرة واحدة",
                      "pt": "palavra-passe + código de 6 dígitos de utilização única",
                      "de": "Passwort + einmaliger 6-stelliger Code", "ja": "パスワード + 使い捨ての 6 桁コード"},
    "ip_unknown":    {"uk": "неможливо визначити", "en": "cannot determine", "zh": "无法确定",
                      "hi": "पता नहीं लगा सकते", "es": "no se puede determinar", "fr": "impossible à déterminer",
                      "ar": "يتعذر تحديده", "pt": "não é possível determinar", "de": "nicht ermittelbar", "ja": "判定できません"},
    "tip_ext_ip":    {"uk": "Адреса, за якою сервер видно з інтернету",
                      "en": "The address at which the server is visible from the internet",
                      "zh": "服务器在互联网上可见的地址",
                      "hi": "वह पता जिससे सर्वर इंटरनेट से दिखता है",
                      "es": "La dirección por la que el servidor es visible desde internet",
                      "fr": "L'adresse sous laquelle le serveur est visible depuis Internet",
                      "ar": "العنوان الذي يظهر به الخادم من الإنترنت",
                      "pt": "O endereço pelo qual o servidor é visível a partir da internet",
                      "de": "Die Adresse, unter der der Server aus dem Internet sichtbar ist",
                      "ja": "インターネットから見えるサーバーのアドレス"},
    "l_ext_ip":      {"uk": "Зовнішня IP", "en": "External IP", "zh": "外部 IP", "hi": "बाहरी IP",
                      "es": "IP externa", "fr": "IP externe", "ar": "IP الخارجي", "pt": "IP externo",
                      "de": "Externe IP", "ja": "外部 IP"},
    "tip_lan_ip":    {"uk": "Адреса у локальній мережі", "en": "Address in the local network",
                      "zh": "局域网中的地址", "hi": "लोकल नेटवर्क में पता",
                      "es": "Dirección en la red local", "fr": "Adresse sur le réseau local",
                      "ar": "العنوان في الشبكة المحلية", "pt": "Endereço na rede local",
                      "de": "Adresse im lokalen Netzwerk", "ja": "ローカルネットワーク上のアドレス"},
    "tip_max_fails": {"uk": "Скільки невдалих спроб підряд перед блокуванням (3–10)",
                      "en": "How many failed attempts in a row before lockout (3–10)",
                      "zh": "锁定前连续失败尝试次数（3–10）",
                      "hi": "लॉक से पहले लगातार कितने असफल प्रयास (3–10)",
                      "es": "Cuántos intentos fallidos seguidos antes del bloqueo (3–10)",
                      "fr": "Combien de tentatives échouées d'affilée avant verrouillage (3–10)",
                      "ar": "كم محاولة فاشلة متتالية قبل الحظر (3–10)",
                      "pt": "Quantas tentativas falhadas seguidas antes do bloqueio (3–10)",
                      "de": "Wie viele fehlgeschlagene Versuche hintereinander vor der Sperre (3–10)",
                      "ja": "ロックまでの連続失敗回数（3–10）"},
    "tip_lockout_min": {"uk": "На скільки хвилин блокується вхід (5–120)",
                        "en": "For how many minutes sign-in is locked (5–120)",
                        "zh": "登录被锁定的分钟数（5–120）",
                        "hi": "कितने मिनट के लिए लॉगिन बंद रहेगा (5–120)",
                        "es": "Durante cuántos minutos se bloquea el acceso (5–120)",
                        "fr": "Pendant combien de minutes la connexion est verrouillée (5–120)",
                        "ar": "لعدد كم من الدقائق يُحظر الدخول (5–120)",
                        "pt": "Durante quantos minutos o acesso fica bloqueado (5–120)",
                        "de": "Für wie viele Minuten die Anmeldung gesperrt wird (5–120)",
                        "ja": "ログインが何分ロックされるか（5–120）"},
    "lockout_now":   {"uk": "Зараз: {fl} невдалих -> {ls} хв блокування.",
                      "en": "Now: {fl} failed -> {ls} min lockout.",
                      "zh": "当前：{fl} 次失败 -> 锁定 {ls} 分钟。",
                      "hi": "अभी: {fl} असफल -> {ls} मिनट लॉक।",
                      "es": "Ahora: {fl} fallidos -> {ls} min de bloqueo.",
                      "fr": "Actuellement : {fl} échecs -> {ls} min de verrouillage.",
                      "ar": "الآن: {fl} فاشلة -> {ls} دقيقة حظر.",
                      "pt": "Agora: {fl} falhadas -> {ls} min de bloqueio.",
                      "de": "Aktuell: {fl} fehlgeschlagen -> {ls} Min. Sperre.",
                      "ja": "現在：{fl} 回失敗 -> {ls} 分ロック。"},
    "tip_your_ip":   {"uk": "Адреса, з якої ви зараз зайшли", "en": "The address you are signed in from right now",
                      "zh": "你当前登录所用的地址", "hi": "वह पता जिससे आप अभी लॉगिन हुए हैं",
                      "es": "La dirección desde la que ha entrado ahora", "fr": "L'adresse depuis laquelle vous êtes connecté",
                      "ar": "العنوان الذي دخلت منه الآن", "pt": "O endereço de onde entrou agora",
                      "de": "Die Adresse, von der aus Sie gerade angemeldet sind", "ja": "今ログインしているアドレス"},
    "l_your_ip":     {"uk": "Ваш IP", "en": "Your IP", "zh": "你的 IP", "hi": "आपका IP",
                      "es": "Su IP", "fr": "Votre IP", "ar": "IP الخاص بك", "pt": "O seu IP",
                      "de": "Ihre IP", "ja": "あなたの IP"},
    "l_session_len": {"uk": "Тривалість сесії", "en": "Session duration", "zh": "会话时长",
                      "hi": "सत्र की अवधि", "es": "Duración de la sesión", "fr": "Durée de la session",
                      "ar": "مدة الجلسة", "pt": "Duração da sessão", "de": "Sitzungsdauer", "ja": "セッション期間"},
    "session_12h":   {"uk": "12 годин", "en": "12 hours", "zh": "12 小时", "hi": "12 घंटे",
                      "es": "12 horas", "fr": "12 heures", "ar": "12 ساعة", "pt": "12 horas",
                      "de": "12 Stunden", "ja": "12時間"},
    "tip_lockout_info": {"uk": "Після цієї кількості невдалих спроб вхід блокується",
                         "en": "After this number of failed attempts, sign-in is locked",
                         "zh": "达到此次数的失败尝试后，登录将被锁定",
                         "hi": "इतने असफल प्रयासों के बाद लॉगिन बंद हो जाता है",
                         "es": "Tras este número de intentos fallidos, el acceso se bloquea",
                         "fr": "Après ce nombre de tentatives échouées, la connexion est verrouillée",
                         "ar": "بعد هذا العدد من المحاولات الفاشلة يُحظر الدخول",
                         "pt": "Após este número de tentativas falhadas, o acesso é bloqueado",
                         "de": "Nach dieser Anzahl fehlgeschlagener Versuche wird die Anmeldung gesperrt",
                         "ja": "この回数の失敗でログインがロックされます"},
    "l_lockout":     {"uk": "Блокування входу", "en": "Sign-in lockout", "zh": "登录锁定",
                      "hi": "लॉगिन लॉक", "es": "Bloqueo de acceso", "fr": "Verrouillage de la connexion",
                      "ar": "حظر الدخول", "pt": "Bloqueio de acesso", "de": "Anmeldesperre", "ja": "ログインロック"},
    "lockout_short": {"uk": "{fl} невдалих -> {ls} хв", "en": "{fl} failed -> {ls} min",
                      "zh": "{fl} 次失败 -> {ls} 分钟", "hi": "{fl} असफल -> {ls} मिनट",
                      "es": "{fl} fallidos -> {ls} min", "fr": "{fl} échecs -> {ls} min",
                      "ar": "{fl} فاشلة -> {ls} دقيقة", "pt": "{fl} falhadas -> {ls} min",
                      "de": "{fl} fehlgeschlagen -> {ls} Min.", "ja": "{fl} 回失敗 -> {ls} 分"},
    "set_sub":       {"uk": "Пароль, 2FA, мережа та блокування входу", "en": "Password, 2FA, network and sign-in lockout",
                      "zh": "密码、2FA、网络与登录锁定", "hi": "पासवर्ड, 2FA, नेटवर्क और लॉगिन लॉक",
                      "es": "Contraseña, 2FA, red y bloqueo de acceso",
                      "fr": "Mot de passe, 2FA, réseau et verrouillage de la connexion",
                      "ar": "كلمة المرور والمصادقة الثنائية والشبكة وحظر الدخول",
                      "pt": "Palavra-passe, 2FA, rede e bloqueio de acesso",
                      "de": "Passwort, 2FA, Netzwerk und Anmeldesperre", "ja": "パスワード、2FA、ネットワーク、ログインロック"},
    "h2_pw":         {"uk": "Зміна пароля", "en": "Change password", "zh": "更改密码", "hi": "पासवर्ड बदलें",
                      "es": "Cambio de contraseña", "fr": "Changement de mot de passe",
                      "ar": "تغيير كلمة المرور", "pt": "Alteração de palavra-passe",
                      "de": "Passwort ändern", "ja": "パスワード変更"},
    "h2_2fa":        {"uk": "Двофакторна автентифікація (TOTP)", "en": "Two-factor authentication (TOTP)",
                      "zh": "双因子认证（TOTP）", "hi": "दो-कारक प्रमाणीकरण (TOTP)",
                      "es": "Autenticación en dos pasos (TOTP)", "fr": "Authentification à deux facteurs (TOTP)",
                      "ar": "المصادقة الثنائية (TOTP)", "pt": "Autenticação de dois fatores (TOTP)",
                      "de": "Zwei-Faktor-Authentifizierung (TOTP)", "ja": "二要素認証（TOTP）"},
    "h2_net":        {"uk": "Мережа", "en": "Network", "zh": "网络", "hi": "नेटवर्क",
                      "es": "Red", "fr": "Réseau", "ar": "الشبكة", "pt": "Rede",
                      "de": "Netzwerk", "ja": "ネットワーク"},
    "h2_info":       {"uk": "Інформація", "en": "Information", "zh": "信息", "hi": "जानकारी",
                      "es": "Información", "fr": "Informations", "ar": "معلومات", "pt": "Informação",
                      "de": "Information", "ja": "情報"},
    "h2_session":    {"uk": "Сесія", "en": "Session", "zh": "会话", "hi": "सत्र",
                      "es": "Sesión", "fr": "Session", "ar": "الجلسة", "pt": "Sessão",
                      "de": "Sitzung", "ja": "セッション"},
    "session_end_note": {"uk": "Завершити поточну сесію на цій панелі", "en": "End the current session on this panel",
                         "zh": "结束此面板上的当前会话", "hi": "इस पैनल पर वर्तमान सत्र समाप्त करें",
                         "es": "Terminar la sesión actual en este panel",
                         "fr": "Terminer la session en cours sur ce panneau",
                         "ar": "إنهاء الجلسة الحالية على هذه اللوحة",
                         "pt": "Terminar a sessão atual neste painel",
                         "de": "Die aktuelle Sitzung in diesem Panel beenden",
                         "ja": "このパネルの現在のセッションを終了する"},
    "dfailed_title": {"uk": "Невдалі входи", "en": "Failed sign-ins", "zh": "失败的登录", "hi": "असफल लॉगिन",
                      "es": "Accesos fallidos", "fr": "Connexions échouées", "ar": "محاولات دخول فاشلة",
                      "pt": "Acessos falhados", "de": "Fehlgeschlagene Anmeldungen", "ja": "失敗したログイン"},
    "dfailed_sub":   {"uk": "Події sshd за 24 години: Failed password / Invalid user / розірвані з'єднання",
                      "en": "sshd events over 24 hours: Failed password / Invalid user / dropped connections",
                      "zh": "24 小时内的 sshd 事件：Failed password / Invalid user / 被断开的连接",
                      "hi": "24 घंटों की sshd घटनाएँ: Failed password / Invalid user / कटे कनेक्शन",
                      "es": "Eventos de sshd en 24 horas: Failed password / Invalid user / conexiones cortadas",
                      "fr": "Événements sshd sur 24 heures : Failed password / Invalid user / connexions interrompues",
                      "ar": "أحداث sshd خلال 24 ساعة: Failed password / Invalid user / اتصالات مقطوعة",
                      "pt": "Eventos do sshd em 24 horas: Failed password / Invalid user / ligações interrompidas",
                      "de": "sshd-Ereignisse über 24 Stunden: Failed password / Invalid user / abgebrochene Verbindungen",
                      "ja": "24 時間の sshd イベント：Failed password / Invalid user / 切断された接続"},
    "back_security": {"uk": "Назад до «Безпека»", "en": "Back to «Security»", "zh": "返回「安全」",
                      "hi": "«सुरक्षा» पर वापस", "es": "Volver a «Seguridad»", "fr": "Retour à « Sécurité »",
                      "ar": "العودة إلى «الأمان»", "pt": "Voltar a «Segurança»",
                      "de": "Zurück zu „Sicherheit“", "ja": "「セキュリティ」に戻る"},
    "banned_ok":     {"uk": " забанено через UFW.", "en": " banned via UFW.", "zh": " 已通过 UFW 封禁。",
                      "hi": " UFW से बैन किया गया।", "es": " baneado mediante UFW.", "fr": " banni via UFW.",
                      "ar": " تم حظره عبر UFW.", "pt": " banido via UFW.", "de": " über UFW gesperrt.",
                      "ja": " UFW でBanしました。"},
    "err_sudo_ban":  {"uk": "Безпарольний sudo недоступний — забаньте вручну: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>",
                      "en": "Passwordless sudo unavailable — ban manually: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>",
                      "zh": "无密码 sudo 不可用——请手动封禁：<code>sudo ufw insert 1 deny from &lt;IP&gt;</code>",
                      "hi": "बिना-पासवर्ड sudo उपलब्ध नहीं — मैन्युअल रूप से बैन करें: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>",
                      "es": "El sudo sin contraseña no está disponible — banee manualmente: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>",
                      "fr": "Le sudo sans mot de passe est indisponible — bannissez manuellement : <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>",
                      "ar": "sudo بلا كلمة مرور غير متاح — احظر يدويًا: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>",
                      "pt": "O sudo sem palavra-passe não está disponível — banir manualmente: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>",
                      "de": "Passwortloses sudo nicht verfügbar — manuell sperren: <code>sudo ufw insert 1 deny from &lt;IP&gt;</code>",
                      "ja": "パスワードなし sudo が使えません — 手動でBanしてください：<code>sudo ufw insert 1 deny from &lt;IP&gt;</code>"},
    "err_ip":        {"uk": "Некоректний IP.", "en": "Invalid IP.", "zh": "IP 无效。", "hi": "अमान्य IP।",
                      "es": "IP no válida.", "fr": "IP invalide.", "ar": "IP غير صالح.", "pt": "IP inválido.",
                      "de": "Ungültige IP.", "ja": "IP が不正です。"},
    "btn_ban":       {"uk": "Забанити назавжди", "en": "Ban permanently", "zh": "永久封禁",
                      "hi": "स्थायी रूप से बैन करें", "es": "Banear permanentemente", "fr": "Bannir définitivement",
                      "ar": "حظر دائم", "pt": "Banir permanentemente", "de": "Dauerhaft sperren", "ja": "永久にBan"},
    "tip_pw_col":    {"uk": "Пароль зустрічається у журналі лише при дебазі MySQL/PAM",
                      "en": "The password appears in the log only during MySQL/PAM debugging",
                      "zh": "仅在进行 MySQL/PAM 调试时日志中才会出现密码",
                      "hi": "केवल MySQL/PAM डीबग करते समय लॉग में पासवर्ड दिखता है",
                      "es": "La contraseña solo aparece en el registro durante la depuración de MySQL/PAM",
                      "fr": "Le mot de passe n'apparaît dans le journal que lors d'un débogage MySQL/PAM",
                      "ar": "تظهر كلمة المرور في السجل فقط أثناء تنقيح MySQL/PAM",
                      "pt": "A palavra-passe só aparece no registo durante a depuração de MySQL/PAM",
                      "de": "Das Passwort taucht im Log nur beim Debuggen von MySQL/PAM auf",
                      "ja": "パスワードがログに現れるのは MySQL/PAM のデバッグ時のみです"},
    "dfailed_empty": {"uk": "Невдалих спроб не зафіксовано", "en": "No failed attempts recorded",
                      "zh": "未记录到失败尝试", "hi": "कोई असफल प्रयास दर्ज नहीं",
                      "es": "No se han registrado intentos fallidos", "fr": "Aucune tentative échouée enregistrée",
                      "ar": "لم تُسجَّل أي محاولات فاشلة", "pt": "Não foram registadas tentativas falhadas",
                      "de": "Keine fehlgeschlagenen Versuche aufgezeichnet", "ja": "失敗した試行は記録されていません"},
    "agg_empty":     {"uk": "Зовнішніх агресорів немає", "en": "No external attackers", "zh": "没有外部攻击者",
                      "hi": "कोई बाहरी हमलावर नहीं", "es": "No hay atacantes externos", "fr": "Aucun attaquant externe",
                      "ar": "لا يوجد مهاجمون خارجيون", "pt": "Sem atacantes externos",
                      "de": "Keine externen Angreifer", "ja": "外部からの攻撃者はいません"},
    "h2_agg":        {"uk": "Агрегація за IP", "en": "Aggregation by IP", "zh": "按 IP 聚合",
                      "hi": "IP के अनुसार समूहन", "es": "Agregación por IP", "fr": "Agrégation par IP",
                      "ar": "تجميع حسب IP", "pt": "Agregação por IP", "de": "Aggregation nach IP", "ja": "IP ごとの集計"},
    "th_first":      {"uk": "Перша", "en": "First", "zh": "首次", "hi": "पहली",
                      "es": "Primera", "fr": "Première", "ar": "الأولى", "pt": "Primeira",
                      "de": "Erste", "ja": "初回"},
    "th_last":       {"uk": "Остання", "en": "Last", "zh": "末次", "hi": "अंतिम",
                      "es": "Última", "fr": "Dernière", "ar": "الأخيرة", "pt": "Última",
                      "de": "Letzte", "ja": "最終"},
    "h2_last150":    {"uk": "Останні 150 подій", "en": "Last 150 events", "zh": "最近 150 条事件",
                      "hi": "अंतिम 150 घटनाएँ", "es": "Últimos 150 eventos", "fr": "150 derniers événements",
                      "ar": "آخر 150 حدثًا", "pt": "Últimos 150 eventos", "de": "Letzte 150 Ereignisse",
                      "ja": "直近 150 件のイベント"},
    "th_event":      {"uk": "Подія", "en": "Event", "zh": "事件", "hi": "घटना",
                      "es": "Evento", "fr": "Événement", "ar": "الحدث", "pt": "Evento",
                      "de": "Ereignis", "ja": "イベント"},
    "dbans_title":   {"uk": "Бани fail2ban", "en": "fail2ban bans", "zh": "fail2ban 封禁", "hi": "fail2ban बैन",
                      "es": "Baneos de fail2ban", "fr": "Bannissements fail2ban", "ar": "حظر fail2ban",
                      "pt": "Bans do fail2ban", "de": "fail2ban-Banns", "ja": "fail2ban のBan"},
    "dbans_sub":     {"uk": "Поточні заблоковані IP у jail sshd та розбан",
                      "en": "Currently blocked IPs in the sshd jail and unban",
                      "zh": "sshd jail 中当前被封锁的 IP 与解封",
                      "hi": "sshd jail में वर्तमान ब्लॉक किए गए IP और अनबैन",
                      "es": "IP actualmente bloqueadas en la jail sshd y desbaneo",
                      "fr": "IP actuellement bannies dans la jail sshd et débannissement",
                      "ar": "عناوين IP المحظورة حاليًا في jail sshd وإلغاء الحظر",
                      "pt": "IPs atualmente bloqueados na jail sshd e desbanir",
                      "de": "Derzeit gesperrte IPs in der sshd-Jail und Entsperrung",
                      "ja": "sshd jail で現在ブロックされている IP と解除"},
    "unbanned_ok":   {"uk": " розбанено.", "en": " unbanned.", "zh": " 已解封。", "hi": " अनबैन किया गया।",
                      "es": " desbaneada.", "fr": " débannie.", "ar": " أُلغي الحظر.", "pt": " desbanido.",
                      "de": " entsperrt.", "ja": " 解除しました。"},
    "err_sudo_unban": {"uk": "Безпарольний sudo недоступний — розбаніть вручну: <code>sudo fail2ban-client set sshd unbanip &lt;IP&gt;</code>",
                       "en": "Passwordless sudo unavailable — unban manually: <code>sudo fail2ban-client set sshd unbanip &lt;IP&gt;</code>",
                       "zh": "无密码 sudo 不可用——请手动解封：<code>sudo fail2ban-client set sshd unbanip &lt;IP&gt;</code>",
                       "hi": "बिना-पासवर्ड sudo उपलब्ध नहीं — मैन्युअल रूप से अनबैन करें: <code>sudo fail2ban-client set sshd unbanip &lt;IP&gt;</code>",
                       "es": "El sudo sin contraseña no está disponible — desbanee manualmente: <code>sudo fail2ban-client set sshd unbanip &lt;IP&gt;</code>",
                       "fr": "Le sudo sans mot de passe est indisponible — débannissez manuellement : <code>sudo fail2ban-client set sshd unbanip &lt;IP&gt;</code>",
                       "ar": "sudo بلا كلمة مرور غير متاح — ألغِ الحظر يدويًا: <code>sudo fail2ban-client set sshd unbanip &lt;IP&gt;</code>",
                       "pt": "O sudo sem palavra-passe não está disponível — desbanir manualmente: <code>sudo fail2ban-client set sshd unbanip &lt;IP&gt;</code>",
                       "de": "Passwortloses sudo nicht verfügbar — manuell entsperren: <code>sudo fail2ban-client set sshd unbanip &lt;IP&gt;</code>",
                       "ja": "パスワードなし sudo が使えません — 手動で解除してください：<code>sudo fail2ban-client set sshd unbanip &lt;IP&gt;</code>"},
    "err_ip_jail":   {"uk": "Некоректний IP або jail.", "en": "Invalid IP or jail.", "zh": "IP 或 jail 无效。",
                      "hi": "अमान्य IP या jail।", "es": "IP o jail no válidos.", "fr": "IP ou jail invalide.",
                      "ar": "IP أو jail غير صالح.", "pt": "IP ou jail inválido.", "de": "Ungültige IP oder Jail.",
                      "ja": "IP または jail が不正です。"},
    "btn_unban":     {"uk": "Розбанити", "en": "Unban", "zh": "解封", "hi": "अनबैन करें",
                      "es": "Desbanear", "fr": "Débannir", "ar": "إلغاء الحظر", "pt": "Desbanir",
                      "de": "Entsperren", "ja": "解除"},
    "manual":        {"uk": "вручну", "en": "manually", "zh": "手动", "hi": "मैन्युअल",
                      "es": "manualmente", "fr": "manuellement", "ar": "يدويًا", "pt": "manualmente",
                      "de": "manuell", "ja": "手動"},
    "dbans_empty":   {"uk": "Активних банів немає", "en": "No active bans", "zh": "没有生效的封禁",
                      "hi": "कोई सक्रिय बैन नहीं", "es": "No hay baneos activos", "fr": "Aucun bannissement actif",
                      "ar": "لا توجد عمليات حظر نشطة", "pt": "Sem bans ativos", "de": "Keine aktiven Banns",
                      "ja": "有効なBanはありません"},
    "no_sudo_no_log": {"uk": "Безпарольний sudo недоступний і журнал /var/log/fail2ban.log не читається. Дізнатися бан неможливо — перевірте права або налаштуйте NOPASSWD для fail2ban-client.",
                       "en": "Passwordless sudo is unavailable and the /var/log/fail2ban.log log is not readable. Bans cannot be determined — check the permissions or set up NOPASSWD for fail2ban-client.",
                       "zh": "无密码 sudo 不可用且 /var/log/fail2ban.log 日志不可读。无法获知封禁——请检查权限或为 fail2ban-client 配置 NOPASSWD。",
                       "hi": "बिना-पासवर्ड sudo उपलब्ध नहीं और /var/log/fail2ban.log लॉग पढ़ा नहीं जा सकता। बैन पता करना असंभव है — अनुमतियाँ जाँचें या fail2ban-client के लिए NOPASSWD सेट करें।",
                       "es": "El sudo sin contraseña no está disponible y el registro /var/log/fail2ban.log no se puede leer. No se pueden saber los baneos — revise los permisos o configure NOPASSWD para fail2ban-client.",
                       "fr": "Le sudo sans mot de passe est indisponible et le journal /var/log/fail2ban.log est illisible. Impossible de connaître les bans — vérifiez les droits ou configurez NOPASSWD pour fail2ban-client.",
                       "ar": "sudo بلا كلمة مرور غير متاح وسجل /var/log/fail2ban.log غير قابل للقراءة. لا يمكن معرفة الحظر — تحقق من الأذونات أو إعداد NOPASSWD لـ fail2ban-client.",
                       "pt": "O sudo sem palavra-passe não está disponível e o registo /var/log/fail2ban.log não pode ser lido. Não é possível saber os bans — verifique as permissões ou configure NOPASSWD para o fail2ban-client.",
                       "de": "Passwortloses sudo ist nicht verfügbar und das Log /var/log/fail2ban.log ist nicht lesbar. Banns lassen sich nicht ermitteln — Rechte prüfen oder NOPASSWD für fail2ban-client einrichten.",
                       "ja": "パスワードなし sudo が使えず、/var/log/fail2ban.log も読めません。Ban を把握できません — 権限を確認するか fail2ban-client に NOPASSWD を設定してください。"},
    "tip_log_stale": {"uk": "Список з журналу може містити IP, які вже розбанені",
                      "en": "The list from the log may contain IPs that are already unbanned",
                      "zh": "日志中的列表可能包含已解封的 IP",
                      "hi": "लॉग से ली गई सूची में पहले से अनबैन किए गए IP हो सकते हैं",
                      "es": "La lista del registro puede contener IP ya desbaneadas",
                      "fr": "La liste du journal peut contenir des IP déjà débannies",
                      "ar": "قد تحتوي القائمة من السجل على عناوين IP أُلغي حظرها بالفعل",
                      "pt": "A lista do registo pode conter IPs já desbanidos",
                      "de": "Die Liste aus dem Log kann bereits entsperrte IPs enthalten",
                      "ja": "ログのリストには既に解除済みの IP が含まれることがあります"},
    "log_data_note": {"uk": "Дані з журналу fail2ban (client без sudo недоступний).",
                      "en": "Data from the fail2ban log (client unavailable without sudo).",
                      "zh": "数据来自 fail2ban 日志（无 sudo 时 client 不可用）。",
                      "hi": "fail2ban लॉग से डेटा (sudo के बिना client उपलब्ध नहीं)।",
                      "es": "Datos del registro de fail2ban (client no disponible sin sudo).",
                      "fr": "Données du journal fail2ban (client indisponible sans sudo).",
                      "ar": "بيانات من سجل fail2ban (العميل غير متاح بدون sudo).",
                      "pt": "Dados do registo do fail2ban (client indisponível sem sudo).",
                      "de": "Daten aus dem fail2ban-Log (client ohne sudo nicht verfügbar).",
                      "ja": "fail2ban ログからのデータ（sudo なしでは client を使えません）。"},
    "th_ban_time":   {"uk": "Час бану", "en": "Ban time", "zh": "封禁时间", "hi": "बैन का समय",
                      "es": "Hora del baneo", "fr": "Heure du ban", "ar": "وقت الحظر", "pt": "Hora do ban",
                      "de": "Ban-Zeit", "ja": "Ban時刻"},
    "dok_title":     {"uk": "Успішні входи", "en": "Successful sign-ins", "zh": "成功的登录", "hi": "सफल लॉगिन",
                      "es": "Accesos correctos", "fr": "Connexions réussies", "ar": "عمليات دخول ناجحة",
                      "pt": "Acessos bem-sucedidos", "de": "Erfolgreiche Anmeldungen", "ja": "成功したログイン"},
    "dok_sub":       {"uk": "Accepted-події sshd за 24 години: хто, звідки і яким методом",
                      "en": "Accepted sshd events over 24 hours: who, from where and by which method",
                      "zh": "24 小时内的 sshd Accepted 事件：谁、从哪里、用什么方式",
                      "hi": "24 घंटों की Accepted sshd घटनाएँ: कौन, कहाँ से और किस विधि से",
                      "es": "Eventos Accepted de sshd en 24 horas: quién, desde dónde y con qué método",
                      "fr": "Événements Accepted de sshd sur 24 heures : qui, d'où et par quelle méthode",
                      "ar": "أحداث sshd الناجحة خلال 24 ساعة: من، ومن أين وبأي طريقة",
                      "pt": "Eventos Accepted do sshd em 24 horas: quem, de onde e por qual método",
                      "de": "Accepted-Ereignisse von sshd über 24 Stunden: wer, von wo und mit welcher Methode",
                      "ja": "24 時間の sshd Accepted イベント：誰が、どこから、どの方法で"},
    "dok_empty":     {"uk": "Успішних входів за 24 години немає", "en": "No successful sign-ins in 24 hours",
                      "zh": "24 小时内没有成功的登录", "hi": "24 घंटों में कोई सफल लॉगिन नहीं",
                      "es": "No hay accesos correctos en 24 horas", "fr": "Aucune connexion réussie en 24 heures",
                      "ar": "لا عمليات دخول ناجحة خلال 24 ساعة", "pt": "Sem acessos bem-sucedidos em 24 horas",
                      "de": "Keine erfolgreichen Anmeldungen in 24 Stunden", "ja": "24 時間以内の成功したログインはありません"},
    "th_method":     {"uk": "Метод", "en": "Method", "zh": "方式", "hi": "विधि",
                      "es": "Método", "fr": "Méthode", "ar": "الطريقة", "pt": "Método",
                      "de": "Methode", "ja": "方式"},
    "th_source":     {"uk": "Джерело", "en": "Source", "zh": "来源", "hi": "स्रोत",
                      "es": "Origen", "fr": "Source", "ar": "المصدر", "pt": "Origem",
                      "de": "Quelle", "ja": "ソース"},
    "dports_sub":    {"uk": "ss -tlnp: адреса, процес, відомий сервіс, активні з'єднання",
                      "en": "ss -tlnp: address, process, known service, active connections",
                      "zh": "ss -tlnp：地址、进程、已知服务、活动连接",
                      "hi": "ss -tlnp: पता, प्रक्रिया, ज्ञात सेवा, सक्रिय कनेक्शन",
                      "es": "ss -tlnp: dirección, proceso, servicio conocido, conexiones activas",
                      "fr": "ss -tlnp : adresse, processus, service connu, connexions actives",
                      "ar": "ss -tlnp: العنوان والعملية والخدمة المعروفة والاتصالات النشطة",
                      "pt": "ss -tlnp: endereço, processo, serviço conhecido, ligações ativas",
                      "de": "ss -tlnp: Adresse, Prozess, bekannter Dienst, aktive Verbindungen",
                      "ja": "ss -tlnp：アドレス、プロセス、既知のサービス、アクティブな接続"},
    "dports_page":   {"uk": "Порти", "en": "Ports", "zh": "端口", "hi": "पोर्ट",
                      "es": "Puertos", "fr": "Ports", "ar": "المنافذ", "pt": "Portas",
                      "de": "Ports", "ja": "ポート"},
    "scan_lbl":      {"uk": "Сканування: ", "en": "Scan: ", "zh": "扫描：", "hi": "स्कैन: ",
                      "es": "Escaneo: ", "fr": "Scan : ", "ar": "الفحص: ", "pt": "Scan: ",
                      "de": "Scan: ", "ja": "スキャン："},
    "unknown_svc":   {"uk": "невідомий", "en": "unknown", "zh": "未知", "hi": "अज्ञात",
                      "es": "desconocido", "fr": "inconnu", "ar": "غير معروف", "pt": "desconhecido",
                      "de": "unbekannt", "ja": "不明"},
    "tip_scan":      {"uk": "nc -zv localhost {port} на сервері", "en": "nc -zv localhost {port} on the server",
                      "zh": "在服务器上执行 nc -zv localhost {port}", "hi": "सर्वर पर nc -zv localhost {port}",
                      "es": "nc -zv localhost {port} en el servidor", "fr": "nc -zv localhost {port} sur le serveur",
                      "ar": "nc -zv localhost {port} على الخادم", "pt": "nc -zv localhost {port} no servidor",
                      "de": "nc -zv localhost {port} auf dem Server", "ja": "サーバー上で nc -zv localhost {port}"},
    "btn_scan":      {"uk": "Сканувати", "en": "Scan", "zh": "扫描", "hi": "स्कैन करें",
                      "es": "Escanear", "fr": "Scanner", "ar": "فحص", "pt": "Analisar",
                      "de": "Scannen", "ja": "スキャン"},
    "dports_empty":  {"uk": "Прослуховуваних портів не знайдено", "en": "No listening ports found",
                      "zh": "未发现监听端口", "hi": "कोई सुनने वाला पोर्ट नहीं मिला",
                      "es": "No se han encontrado puertos en escucha", "fr": "Aucun port en écoute trouvé",
                      "ar": "لم تُعثر على منافذ مستمعة", "pt": "Nenhuma porta em escuta encontrada",
                      "de": "Keine lauschenden Ports gefunden", "ja": "リッスン中のポートは見つかりませんでした"},
    "filter_port":   {"uk": "Фільтр: порт ", "en": "Filter: port ", "zh": "筛选：端口 ",
                      "hi": "फ़िल्टर: पोर्ट ", "es": "Filtro: puerto ", "fr": "Filtre : port ",
                      "ar": "التصفية: المنفذ ", "pt": "Filtro: porta ", "de": "Filter: Port ",
                      "ja": "フィルター：ポート "},
    "show_all":      {"uk": "Показати всі", "en": "Show all", "zh": "显示全部", "hi": "सभी दिखाएँ",
                      "es": "Mostrar todos", "fr": "Tout afficher", "ar": "عرض الكل", "pt": "Mostrar todos",
                      "de": "Alle anzeigen", "ja": "すべて表示"},
    "th_addr":       {"uk": "Адреса", "en": "Address", "zh": "地址", "hi": "पता",
                      "es": "Dirección", "fr": "Adresse", "ar": "العنوان", "pt": "Endereço",
                      "de": "Adresse", "ja": "アドレス"},
    "th_conns":      {"uk": "З'єднань зараз", "en": "Connections now", "zh": "当前连接数",
                      "hi": "अभी कनेक्शन", "es": "Conexiones ahora", "fr": "Connexions actuelles",
                      "ar": "الاتصالات الآن", "pt": "Ligações agora", "de": "Verbindungen jetzt", "ja": "現在の接続数"},
    "ports_footer":  {"uk": "ss без sudo показує процеси лише власних з'єднань — «—» означає системний процес.",
                      "en": "Without sudo, ss shows processes only for its own connections — «—» means a system process.",
                      "zh": "无 sudo 时 ss 只显示自身连接的进程——«—» 表示系统进程。",
                      "hi": "sudo के बिना ss केवल अपने कनेक्शनों की प्रक्रियाएँ दिखाता है — «—» का मतलब सिस्टम प्रक्रिया है।",
                      "es": "Sin sudo, ss solo muestra procesos de sus propias conexiones — «—» significa un proceso del sistema.",
                      "fr": "Sans sudo, ss n'affiche les processus que pour ses propres connexions — «—» signifie un processus système.",
                      "ar": "بدون sudo يُظهر ss العمليات لاتصالاته فقط — «—» تعني عملية نظام.",
                      "pt": "Sem sudo, o ss mostra processos apenas das suas próprias ligações — «—» significa um processo de sistema.",
                      "de": "Ohne sudo zeigt ss Prozesse nur für eigene Verbindungen — «—» bedeutet ein Systemprozess.",
                      "ja": "sudo なしの ss は自分自身の接続のプロセスしか表示しません — «—» はシステムプロセスを意味します。"},
    "scan_no_reply": {"uk": "nc: порт {port} не відповів або nc недоступний",
                      "en": "nc: port {port} did not respond or nc is unavailable",
                      "zh": "nc：端口 {port} 无响应或 nc 不可用",
                      "hi": "nc: पोर्ट {port} ने जवाब नहीं दिया या nc उपलब्ध नहीं",
                      "es": "nc: el puerto {port} no respondió o nc no está disponible",
                      "fr": "nc : le port {port} n'a pas répondu ou nc est indisponible",
                      "ar": "nc: المنفذ {port} لم يستجب أو nc غير متاح",
                      "pt": "nc: a porta {port} não respondeu ou o nc está indisponível",
                      "de": "nc: Port {port} hat nicht geantwortet oder nc ist nicht verfügbar",
                      "ja": "nc：ポート {port} が応答しないか nc を利用できません"},
    "prot_auto_updates_l": {"uk": "Автооновлення (unattended-upgrades)", "en": "Auto-updates (unattended-upgrades)",
                            "zh": "自动更新（unattended-upgrades）", "hi": "ऑटो-अपडेट (unattended-upgrades)",
                            "es": "Autoactualizaciones (unattended-upgrades)",
                            "fr": "Mises à jour automatiques (unattended-upgrades)",
                            "ar": "تحديثات تلقائية (unattended-upgrades)",
                            "pt": "Atualizações automáticas (unattended-upgrades)",
                            "de": "Auto-Updates (unattended-upgrades)", "ja": "自動更新（unattended-upgrades）"},
    "prot_auto_updates_tip": {"uk": "Автоматичні security-оновлення пакетів щодня, без вашої участі.",
                              "en": "Automatic security package updates daily, without your involvement.",
                              "zh": "每天自动进行安全包更新，无需你参与。",
                              "hi": "हर दिन पैकेजों के सुरक्षा अपडेट स्वचालित — आपकी भागीदारी के बिना।",
                              "es": "Actualizaciones automáticas de seguridad de paquetes a diario, sin su intervención.",
                              "fr": "Mises à jour de sécurité automatiques des paquets chaque jour, sans votre intervention.",
                              "ar": "تحديثات أمنية تلقائية للحزم يوميًا، دون تدخلك.",
                              "pt": "Atualizações automáticas de segurança dos pacotes diariamente, sem a sua intervenção.",
                              "de": "Automatische Sicherheits-Updates der Pakete täglich, ohne Ihr Zutun.",
                              "ja": "セキュリティ更新パッケージを毎日自動で適用。あなたの操作は不要です。"},
    "prot_auto_updates_cmd": {"uk": "sudo apt install unattended-upgrades\nsudo dpkg-reconfigure --priority=low unattended-upgrades\nsudo systemctl enable --now unattended-upgrades",
                              "en": "sudo apt install unattended-upgrades\nsudo dpkg-reconfigure --priority=low unattended-upgrades\nsudo systemctl enable --now unattended-upgrades",
                              "zh": "sudo apt install unattended-upgrades\nsudo dpkg-reconfigure --priority=low unattended-upgrades\nsudo systemctl enable --now unattended-upgrades",
                              "hi": "sudo apt install unattended-upgrades\nsudo dpkg-reconfigure --priority=low unattended-upgrades\nsudo systemctl enable --now unattended-upgrades",
                              "es": "sudo apt install unattended-upgrades\nsudo dpkg-reconfigure --priority=low unattended-upgrades\nsudo systemctl enable --now unattended-upgrades",
                              "fr": "sudo apt install unattended-upgrades\nsudo dpkg-reconfigure --priority=low unattended-upgrades\nsudo systemctl enable --now unattended-upgrades",
                              "ar": "sudo apt install unattended-upgrades\nsudo dpkg-reconfigure --priority=low unattended-upgrades\nsudo systemctl enable --now unattended-upgrades",
                              "pt": "sudo apt install unattended-upgrades\nsudo dpkg-reconfigure --priority=low unattended-upgrades\nsudo systemctl enable --now unattended-upgrades",
                              "de": "sudo apt install unattended-upgrades\nsudo dpkg-reconfigure --priority=low unattended-upgrades\nsudo systemctl enable --now unattended-upgrades",
                              "ja": "sudo apt install unattended-upgrades\nsudo dpkg-reconfigure --priority=low unattended-upgrades\nsudo systemctl enable --now unattended-upgrades"},
    "prot_apparmor_l": {"uk": "AppArmor", "en": "AppArmor", "zh": "AppArmor", "hi": "AppArmor",
                        "es": "AppArmor", "fr": "AppArmor", "ar": "AppArmor", "pt": "AppArmor",
                        "de": "AppArmor", "ja": "AppArmor"},
    "prot_apparmor_tip": {"uk": "Мандатний контроль доступу для програм: обмежує шкоду від скомпромісованого сервісу.",
                          "en": "Mandatory access control for programs: limits the damage from a compromised service.",
                          "zh": "程序的强制访问控制：限制被攻陷服务造成的损害。",
                          "hi": "प्रोग्रामों के लिए अनिवार्य एक्सेस नियंत्रण: समझौता की गई सेवा से नुकसान सीमित करता है।",
                          "es": "Control de acceso obligatorio para programas: limita el daño de un servicio comprometido.",
                          "fr": "Contrôle d'accès obligatoire pour les programmes : limite les dégâts d'un service compromis.",
                          "ar": "تحكم إلزامي في الوصول للبرامج: يحد من الضرر الناتج عن خدمة مخترقة.",
                          "pt": "Controlo de acesso obrigatório para programas: limita o dano de um serviço comprometido.",
                          "de": "Mandatory Access Control für Programme: begrenzt den Schaden eines kompromittierten Dienstes.",
                          "ja": "プログラムへの強制アクセス制御：侵害されたサービスによる被害を限定します。"},
    "prot_apparmor_cmd": {"uk": "sudo apt install apparmor apparmor-utils\nsudo systemctl enable --now apparmor\nsudo aa-status",
                          "en": "sudo apt install apparmor apparmor-utils\nsudo systemctl enable --now apparmor\nsudo aa-status",
                          "zh": "sudo apt install apparmor apparmor-utils\nsudo systemctl enable --now apparmor\nsudo aa-status",
                          "hi": "sudo apt install apparmor apparmor-utils\nsudo systemctl enable --now apparmor\nsudo aa-status",
                          "es": "sudo apt install apparmor apparmor-utils\nsudo systemctl enable --now apparmor\nsudo aa-status",
                          "fr": "sudo apt install apparmor apparmor-utils\nsudo systemctl enable --now apparmor\nsudo aa-status",
                          "ar": "sudo apt install apparmor apparmor-utils\nsudo systemctl enable --now apparmor\nsudo aa-status",
                          "pt": "sudo apt install apparmor apparmor-utils\nsudo systemctl enable --now apparmor\nsudo aa-status",
                          "de": "sudo apt install apparmor apparmor-utils\nsudo systemctl enable --now apparmor\nsudo aa-status",
                          "ja": "sudo apt install apparmor apparmor-utils\nsudo systemctl enable --now apparmor\nsudo aa-status"},
    "prot_antivirus_l": {"uk": "Антивірус (ClamAV)", "en": "Antivirus (ClamAV)", "zh": "杀毒（ClamAV）",
                         "hi": "एंटीवायरस (ClamAV)", "es": "Antivirus (ClamAV)", "fr": "Antivirus (ClamAV)",
                         "ar": "مضاد فيروسات (ClamAV)", "pt": "Antivírus (ClamAV)", "de": "Virenschutz (ClamAV)",
                         "ja": "アンチウイルス（ClamAV）"},
    "prot_antivirus_tip": {"uk": "Періодичне сканування файлів, які завантажуються на сервер.",
                           "en": "Periodic scanning of files uploaded to the server.",
                           "zh": "定期扫描上传到服务器的文件。",
                           "hi": "सर्वर पर अपलोड हुई फ़ाइलों का आवधिक स्कैन।",
                           "es": "Escaneo periódico de los archivos que se suben al servidor.",
                           "fr": "Analyse périodique des fichiers téléversés sur le serveur.",
                           "ar": "فحص دوري للملفات التي تُرفع إلى الخادم.",
                           "pt": "Análise periódica dos ficheiros carregados para o servidor.",
                           "de": "Regelmäßige Prüfung der auf den Server geladenen Dateien.",
                           "ja": "サーバーにアップロードされるファイルを定期的にスキャンします。"},
    "prot_antivirus_cmd": {"uk": "sudo apt install clamav clamav-daemon\nsudo freshclam\nsudo systemctl enable --now clamav-freshclam\n# разовий скан:\nsudo clamscan -r --bell -i /home",
                           "en": "sudo apt install clamav clamav-daemon\nsudo freshclam\nsudo systemctl enable --now clamav-freshclam\n# one-off scan:\nsudo clamscan -r --bell -i /home",
                           "zh": "sudo apt install clamav clamav-daemon\nsudo freshclam\nsudo systemctl enable --now clamav-freshclam\n# 单次扫描：\nsudo clamscan -r --bell -i /home",
                           "hi": "sudo apt install clamav clamav-daemon\nsudo freshclam\nsudo systemctl enable --now clamav-freshclam\n# एक बार का स्कैन:\nsudo clamscan -r --bell -i /home",
                           "es": "sudo apt install clamav clamav-daemon\nsudo freshclam\nsudo systemctl enable --now clamav-freshclam\n# escaneo puntual:\nsudo clamscan -r --bell -i /home",
                           "fr": "sudo apt install clamav clamav-daemon\nsudo freshclam\nsudo systemctl enable --now clamav-freshclam\n# scan ponctuel :\nsudo clamscan -r --bell -i /home",
                           "ar": "sudo apt install clamav clamav-daemon\nsudo freshclam\nsudo systemctl enable --now clamav-freshclam\n# فحص لمرة واحدة:\nsudo clamscan -r --bell -i /home",
                           "pt": "sudo apt install clamav clamav-daemon\nsudo freshclam\nsudo systemctl enable --now clamav-freshclam\n# análise pontual:\nsudo clamscan -r --bell -i /home",
                           "de": "sudo apt install clamav clamav-daemon\nsudo freshclam\nsudo systemctl enable --now clamav-freshclam\n# einmaliger Scan:\nsudo clamscan -r --bell -i /home",
                           "ja": "sudo apt install clamav clamav-daemon\nsudo freshclam\nsudo systemctl enable --now clamav-freshclam\n# 単発スキャン：\nsudo clamscan -r --bell -i /home"},
    "prot_rkhunter_l": {"uk": "Перевірка rootkit (rkhunter)", "en": "Rootkit check (rkhunter)",
                        "zh": "Rootkit 检查（rkhunter）", "hi": "रूटकिट जाँच (rkhunter)",
                        "es": "Comprobación de rootkits (rkhunter)", "fr": "Détection de rootkits (rkhunter)",
                        "ar": "فحص الروتكِت (rkhunter)", "pt": "Verificação de rootkits (rkhunter)",
                        "de": "Rootkit-Prüfung (rkhunter)", "ja": "ルートキット検査（rkhunter）"},
    "prot_rkhunter_tip": {"uk": "Шукає ознаки rootkit'ів і бекдорів у системі.",
                          "en": "Looks for signs of rootkits and backdoors in the system.",
                          "zh": "在系统中查找 rootkit 和后门的痕迹。",
                          "hi": "सिस्टम में रूटकिट और बैकडोर के संकेत खोजता है।",
                          "es": "Busca indicios de rootkits y puertas traseras en el sistema.",
                          "fr": "Recherche des traces de rootkits et de portes dérobées dans le système.",
                          "ar": "يبحث عن علامات الروتكِت والأبواب الخلفية في النظام.",
                          "pt": "Procura sinais de rootkits e portas traseiras no sistema.",
                          "de": "Sucht nach Spuren von Rootkits und Hintertüren im System.",
                          "ja": "システム内の rootkit やバックドアの兆候を探します。"},
    "prot_rkhunter_cmd": {"uk": "sudo apt install rkhunter\nsudo rkhunter --update\nsudo rkhunter --propupd\nsudo rkhunter --check --sk",
                          "en": "sudo apt install rkhunter\nsudo rkhunter --update\nsudo rkhunter --propupd\nsudo rkhunter --check --sk",
                          "zh": "sudo apt install rkhunter\nsudo rkhunter --update\nsudo rkhunter --propupd\nsudo rkhunter --check --sk",
                          "hi": "sudo apt install rkhunter\nsudo rkhunter --update\nsudo rkhunter --propupd\nsudo rkhunter --check --sk",
                          "es": "sudo apt install rkhunter\nsudo rkhunter --update\nsudo rkhunter --propupd\nsudo rkhunter --check --sk",
                          "fr": "sudo apt install rkhunter\nsudo rkhunter --update\nsudo rkhunter --propupd\nsudo rkhunter --check --sk",
                          "ar": "sudo apt install rkhunter\nsudo rkhunter --update\nsudo rkhunter --propupd\nsudo rkhunter --check --sk",
                          "pt": "sudo apt install rkhunter\nsudo rkhunter --update\nsudo rkhunter --propupd\nsudo rkhunter --check --sk",
                          "de": "sudo apt install rkhunter\nsudo rkhunter --update\nsudo rkhunter --propupd\nsudo rkhunter --check --sk",
                          "ja": "sudo apt install rkhunter\nsudo rkhunter --update\nsudo rkhunter --propupd\nsudo rkhunter --check --sk"},
    "prot_auditd_l": {"uk": "auditd", "en": "auditd", "zh": "auditd", "hi": "auditd",
                      "es": "auditd", "fr": "auditd", "ar": "auditd", "pt": "auditd",
                      "de": "auditd", "ja": "auditd"},
    "prot_auditd_tip": {"uk": "Журналювання системних подій: входи, зміни файлів, виклики.",
                        "en": "Logging of system events: sign-ins, file changes, calls.",
                        "zh": "记录系统事件：登录、文件变更、调用。",
                        "hi": "सिस्टम घटनाओं का लॉग: लॉगिन, फ़ाइल परिवर्तन, कॉल।",
                        "es": "Registro de eventos del sistema: accesos, cambios de archivos, llamadas.",
                        "fr": "Journalisation des événements système : connexions, modifications de fichiers, appels.",
                        "ar": "تسجيل أحداث النظام: عمليات الدخول وتغييرات الملفات والاستدعاءات.",
                        "pt": "Registo de eventos do sistema: acessos, alterações de ficheiros, chamadas.",
                        "de": "Protokollierung von Systemereignissen: Anmeldungen, Dateiänderungen, Aufrufe.",
                        "ja": "システムイベントの記録：ログイン、ファイル変更、呼び出し。"},
    "prot_auditd_cmd": {"uk": "sudo apt install auditd\nsudo systemctl enable --now auditd\nsudo ausearch -k sshd",
                        "en": "sudo apt install auditd\nsudo systemctl enable --now auditd\nsudo ausearch -k sshd",
                        "zh": "sudo apt install auditd\nsudo systemctl enable --now auditd\nsudo ausearch -k sshd",
                        "hi": "sudo apt install auditd\nsudo systemctl enable --now auditd\nsudo ausearch -k sshd",
                        "es": "sudo apt install auditd\nsudo systemctl enable --now auditd\nsudo ausearch -k sshd",
                        "fr": "sudo apt install auditd\nsudo systemctl enable --now auditd\nsudo ausearch -k sshd",
                        "ar": "sudo apt install auditd\nsudo systemctl enable --now auditd\nsudo ausearch -k sshd",
                        "pt": "sudo apt install auditd\nsudo systemctl enable --now auditd\nsudo ausearch -k sshd",
                        "de": "sudo apt install auditd\nsudo systemctl enable --now auditd\nsudo ausearch -k sshd",
                        "ja": "sudo apt install auditd\nsudo systemctl enable --now auditd\nsudo ausearch -k sshd"},
    "prot_portknock_l": {"uk": "Port-knocking (knockd)", "en": "Port-knocking (knockd)",
                         "zh": "Port-knocking (knockd)", "hi": "Port-knocking (knockd)",
                         "es": "Port-knocking (knockd)", "fr": "Port-knocking (knockd)",
                         "ar": "Port-knocking (knockd)", "pt": "Port-knocking (knockd)",
                         "de": "Port-Knocking (knockd)", "ja": "Port-knocking（knockd）"},
    "prot_portknock_tip": {"uk": "SSH-порт відкривається лише після правильної послідовності «стуків».",
                           "en": "The SSH port opens only after the correct sequence of «knocks».",
                           "zh": "SSH 端口只有在敲击序列正确后才会打开。",
                           "hi": "SSH पोर्ट केवल सही «नॉक» क्रम के बाद खुलता है।",
                           "es": "El puerto SSH solo se abre tras la secuencia correcta de «golpes».",
                           "fr": "Le port SSH ne s'ouvre qu'après la bonne séquence de « coups ».",
                           "ar": "منفذ SSH لا يفتح إلا بعد تسلسل «الطرقات» الصحيح.",
                           "pt": "A porta SSH só abre após a sequência correta de «tocas».",
                           "de": "Der SSH-Port öffnet sich erst nach der richtigen Folge von „Klopfzeichen“.",
                           "ja": "SSH ポートは正しい「ノック」の順序の後でのみ開きます。"},
    "prot_portknock_cmd": {"uk": "sudo apt install knockd\n# у /etc/knockd.conf задайте послідовність портів і дію ufw allow:\nsudo nano /etc/knockd.conf\nsudo systemctl enable --now knockd",
                           "en": "sudo apt install knockd\n# in /etc/knockd.conf set the port sequence and the ufw allow action:\nsudo nano /etc/knockd.conf\nsudo systemctl enable --now knockd",
                           "zh": "sudo apt install knockd\n# 在 /etc/knockd.conf 中设置端口序列和 ufw allow 动作：\nsudo nano /etc/knockd.conf\nsudo systemctl enable --now knockd",
                           "hi": "sudo apt install knockd\n# /etc/knockd.conf में पोर्ट क्रम और ufw allow क्रिया तय करें:\nsudo nano /etc/knockd.conf\nsudo systemctl enable --now knockd",
                           "es": "sudo apt install knockd\n# en /etc/knockd.conf defina la secuencia de puertos y la acción ufw allow:\nsudo nano /etc/knockd.conf\nsudo systemctl enable --now knockd",
                           "fr": "sudo apt install knockd\n# dans /etc/knockd.conf définissez la séquence de ports et l'action ufw allow :\nsudo nano /etc/knockd.conf\nsudo systemctl enable --now knockd",
                           "ar": "sudo apt install knockd\n# في /etc/knockd.conf حدد تسلسل المنافذ وإجراء ufw allow:\nsudo nano /etc/knockd.conf\nsudo systemctl enable --now knockd",
                           "pt": "sudo apt install knockd\n# em /etc/knockd.conf defina a sequência de portas e a ação ufw allow:\nsudo nano /etc/knockd.conf\nsudo systemctl enable --now knockd",
                           "de": "sudo apt install knockd\n# in /etc/knockd.conf Portfolge und die ufw-allow-Aktion festlegen:\nsudo nano /etc/knockd.conf\nsudo systemctl enable --now knockd",
                           "ja": "sudo apt install knockd\n# /etc/knockd.conf でポート順序と ufw allow の動作を指定：\nsudo nano /etc/knockd.conf\nsudo systemctl enable --now knockd"},
    "state_saved":   {"uk": "Стан збережено.", "en": "State saved.", "zh": "状态已保存。",
                      "hi": "स्थिति सेव हो गई।", "es": "Estado guardado.", "fr": "État enregistré.",
                      "ar": "تم حفظ الحالة.", "pt": "Estado guardado.", "de": "Status gespeichert.",
                      "ja": "状態を保存しました。"},
    "ufw_unknown":   {"uk": "невідомо (нема sudo)", "en": "unknown (no sudo)", "zh": "未知（无 sudo）",
                      "hi": "अज्ञात (sudo नहीं)", "es": "desconocido (sin sudo)", "fr": "inconnu (pas de sudo)",
                      "ar": "غير معروف (لا sudo)", "pt": "desconhecido (sem sudo)",
                      "de": "unbekannt (kein sudo)", "ja": "不明（sudo なし）"},
    "tip_f2b":       {"uk": "Демон, який автоматично банить IP за підбір пароля",
                      "en": "A daemon that automatically bans IPs for password brute-forcing",
                      "zh": "自动封禁密码爆破 IP 的守护进程",
                      "hi": "पासवर्ड ब्रूट-फोर्स पर IP को स्वतः बैन करने वाला डेमन",
                      "es": "Un demonio que banea automáticamente las IP por fuerza bruta de contraseñas",
                      "fr": "Un démon qui bannit automatiquement les IP pour tentative de mot de passe",
                      "ar": "دايمون يحظر تلقائيًا عناوين IP بسبب تخمين كلمات المرور",
                      "pt": "Um daemon que banir automaticamente IPs por força bruta de palavras-passe",
                      "de": "Ein Daemon, der IPs bei Passwort-Brute-Force automatisch sperrt",
                      "ja": "パスワード総当たりの IP を自動でBanするデーモン"},
    "f2b_off":       {"uk": "не активний", "en": "not active", "zh": "未运行", "hi": "सक्रिय नहीं",
                      "es": "no activo", "fr": "inactif", "ar": "غير نشط", "pt": "inativo",
                      "de": "nicht aktiv", "ja": "非アクティブ"},
    "tip_ufw":       {"uk": "Мережевий фільтр: все вхідне заборонено за замовчуванням",
                      "en": "Packet filter: all incoming denied by default",
                      "zh": "网络过滤器：默认拒绝所有入站流量",
                      "hi": "नेटवर्क फ़िल्टर: सभी इनकमिंग डिफ़ॉल्ट रूप से अस्वीकृत",
                      "es": "Filtro de red: todo lo entrante denegado por defecto",
                      "fr": "Filtre réseau : tout le trafic entrant est refusé par défaut",
                      "ar": "مرشح الشبكة: كل الوارد مرفوض افتراضيًا",
                      "pt": "Filtro de rede: todo o tráfego de entrada negado por predefinição",
                      "de": "Paketfilter: alles Eingehende standardmäßig verboten",
                      "ja": "パケットフィルター：受信はすべてデフォルトで拒否"},
    "tip_ssh_port":  {"uk": "Нестандартний порт зменшує шум від ботів", "en": "A non-standard port reduces bot noise",
                      "zh": "非标准端口可减少机器人扫描的干扰", "hi": "गैर-मानक पोर्ट बॉट्स का शोर घटाता है",
                      "es": "Un puerto no estándar reduce el ruido de los bots", "fr": "Un port non standard réduit le bruit des robots",
                      "ar": "المنفذ غير القياسي يقلل ضجيج البوتات", "pt": "Uma porta não padrão reduz o ruído dos bots",
                      "de": "Ein nicht standardmäßiger Port verringert den Bot-Lärm", "ja": "非標準ポートはボットのノイズを減らします"},
    "l_ssh_port":    {"uk": "SSH порт", "en": "SSH port", "zh": "SSH 端口", "hi": "SSH पोर्ट",
                      "es": "Puerto SSH", "fr": "Port SSH", "ar": "منفذ SSH", "pt": "Porta SSH",
                      "de": "SSH-Port", "ja": "SSH ポート"},
    "tip_root_login": {"uk": "Краще prohibit-password: root лише по ключу, не по паролю",
                       "en": "Better prohibit-password: root only via key, not by password",
                       "zh": "建议 prohibit-password：root 仅凭密钥，不凭密码",
                       "hi": "बेहतर है prohibit-password: root केवल कुंजी से, पासवर्ड से नहीं",
                       "es": "Mejor prohibit-password: root solo con clave, no con contraseña",
                       "fr": "Mieux : prohibit-password — root uniquement par clé, pas par mot de passe",
                       "ar": "الأفضل prohibit-password: root بالمفتاح فقط، لا بكلمة المرور",
                       "pt": "Melhor prohibit-password: root apenas por chave, não por palavra-passe",
                       "de": "Besser prohibit-password: root nur per Schlüssel, nicht per Passwort",
                       "ja": "推奨は prohibit-password：root は鍵のみで、パスワードでは不可"},
    "st_applied":    {"uk": "застосовано", "en": "applied", "zh": "已应用", "hi": "लागू",
                      "es": "aplicado", "fr": "appliqué", "ar": "مُطبَّق", "pt": "aplicado",
                      "de": "angewendet", "ja": "適用済み"},
    "st_skipped":    {"uk": "пропущено", "en": "skipped", "zh": "已跳过", "hi": "छोड़ा गया",
                      "es": "omitido", "fr": "ignoré", "ar": "تم تخطيه", "pt": "ignorado",
                      "de": "übersprungen", "ja": "スキップ済み"},
    "st_detected":   {"uk": "в системі", "en": "in the system", "zh": "系统中已有", "hi": "सिस्टम में है",
                      "es": "en el sistema", "fr": "présent dans le système", "ar": "موجود في النظام",
                      "pt": "no sistema", "de": "im System vorhanden", "ja": "システムにあり"},
    "st_undetected": {"uk": "не виявлено", "en": "not detected", "zh": "未检出", "hi": "नहीं मिला",
                      "es": "no detectado", "fr": "non détecté", "ar": "لم يُكتشف", "pt": "não detetado",
                      "de": "nicht erkannt", "ja": "未検出"},
    "btn_mark_applied": {"uk": "Застосовано", "en": "Applied", "zh": "已应用", "hi": "लागू किया",
                         "es": "Aplicado", "fr": "Appliqué", "ar": "مُطبَّق", "pt": "Aplicado",
                         "de": "Angewendet", "ja": "適用済み"},
    "tip_mark_applied": {"uk": "Позначити: я застосував це вручну", "en": "Mark: I applied this manually",
                         "zh": "标记：我已手动应用", "hi": "चिह्नित करें: मैंने इसे मैन्युअल रूप से लागू किया",
                         "es": "Marcar: lo he aplicado manualmente", "fr": "Marquer : je l'ai appliqué manuellement",
                         "ar": "وضع علامة: طبّقته يدويًا", "pt": "Marcar: apliquei isto manualmente",
                         "de": "Markieren: habe ich manuell angewendet", "ja": "記録：手動で適用済み"},
    "btn_skip":      {"uk": "Пропустити", "en": "Skip", "zh": "跳过", "hi": "छोड़ें",
                      "es": "Omitir", "fr": "Ignorer", "ar": "تخطٍ", "pt": "Ignorar",
                      "de": "Überspringen", "ja": "スキップ"},
    "tip_mark_skip": {"uk": "Позначити: пропускаю", "en": "Mark: skipping", "zh": "标记：跳过",
                      "hi": "चिह्नित करें: छोड़ रहा हूँ", "es": "Marcar: lo omito", "fr": "Marquer : j'ignore",
                      "ar": "وضع علامة: أتخطاه", "pt": "Marcar: estou a ignorar", "de": "Markieren: überspringe ich",
                      "ja": "記録：スキップ"},
    "howto":         {"uk": "Інструкція", "en": "Instructions", "zh": "操作说明", "hi": "निर्देश",
                      "es": "Instrucciones", "fr": "Instructions", "ar": "التعليمات", "pt": "Instruções",
                      "de": "Anleitung", "ja": "手順"},
    "howto_note":    {"uk": "Скопіюйте sudo-команди та виконайте самі у SSH-сесії.",
                      "en": "Copy the sudo commands and run them yourself in an SSH session.",
                      "zh": "复制 sudo 命令，然后在 SSH 会话中自行执行。",
                      "hi": "sudo कमांड कॉपी करें और SSH सत्र में स्वयं चलाएँ।",
                      "es": "Copie los comandos sudo y ejecútelos usted mismo en una sesión SSH.",
                      "fr": "Copiez les commandes sudo et exécutez-les vous-même dans une session SSH.",
                      "ar": "انسخ أوامر sudo ونفّذها بنفسك في جلسة SSH.",
                      "pt": "Copie os comandos sudo e execute-os você mesmo numa sessão SSH.",
                      "de": "Kopieren Sie die sudo-Befehle und führen Sie sie selbst in einer SSH-Sitzung aus.",
                      "ja": "sudo コマンドをコピーし、SSH セッションでご自身で実行してください。"},
    "h2_current":    {"uk": "Поточний стан", "en": "Current state", "zh": "当前状态", "hi": "वर्तमान स्थिति",
                      "es": "Estado actual", "fr": "État actuel", "ar": "الحالة الحالية", "pt": "Estado atual",
                      "de": "Aktueller Status", "ja": "現在の状態"},
    "h2_reco":       {"uk": "Рекомендовані додаткові заходи", "en": "Recommended extra measures",
                      "zh": "建议的额外措施", "hi": "अनुशंसित अतिरिक्त उपाय",
                      "es": "Medidas adicionales recomendadas", "fr": "Mesures supplémentaires recommandées",
                      "ar": "إجراءات إضافية موصى بها", "pt": "Medidas adicionais recomendadas",
                      "de": "Empfohlene zusätzliche Maßnahmen", "ja": "推奨される追加対策"},
    "th_measure":    {"uk": "Захід", "en": "Measure", "zh": "措施", "hi": "उपाय",
                      "es": "Medida", "fr": "Mesure", "ar": "الإجراء", "pt": "Medida",
                      "de": "Maßnahme", "ja": "対策"},
    "th_mark":       {"uk": "Відмітка", "en": "Mark", "zh": "标记", "hi": "चिह्न",
                      "es": "Marca", "fr": "Marque", "ar": "العلامة", "pt": "Marca",
                      "de": "Markierung", "ja": "マーク"},
    "dprot_title":   {"uk": "Методи захисту", "en": "Protection methods", "zh": "防护方法",
                      "hi": "सुरक्षा उपाय", "es": "Métodos de protección", "fr": "Méthodes de protection",
                      "ar": "طرق الحماية", "pt": "Métodos de proteção", "de": "Schutzmethoden", "ja": "保護方法"},
    "dprot_sub":     {"uk": "Поточний стан захисту сервера та чекліст додаткових заходів",
                      "en": "Current protection state of the server and a checklist of extra measures",
                      "zh": "服务器防护的当前状态及额外措施清单",
                      "hi": "सर्वर की सुरक्षा की वर्तमान स्थिति और अतिरिक्त उपायों की चेकलिस्ट",
                      "es": "Estado actual de la protección del servidor y lista de medidas adicionales",
                      "fr": "État actuel de la protection du serveur et liste de contrôle des mesures supplémentaires",
                      "ar": "الحالة الحالية لحماية الخادم وقائمة إجراءات إضافية",
                      "pt": "Estado atual da proteção do servidor e lista de verificação de medidas adicionais",
                      "de": "Aktueller Schutzstatus des Servers und Checkliste zusätzlicher Maßnahmen",
                      "ja": "サーバー保護の現在の状態と追加対策のチェックリスト"},
    "qr_na":         {"uk": "QR-код недоступний (CDN недосяжний). Введіть секрет вручну:",
                      "en": "QR code unavailable (CDN unreachable). Enter the secret manually:",
                      "zh": "二维码不可用（CDN 不可达）。请手动输入密钥：",
                      "hi": "QR कोड उपलब्ध नहीं (CDN अनुपलब्ध)। सीक्रेट मैन्युअल रूप से दर्ज करें:",
                      "es": "Código QR no disponible (CDN inaccesible). Introduzca el secreto manualmente:",
                      "fr": "Code QR indisponible (CDN inaccessible). Saisissez le secret manuellement :",
                      "ar": "رمز QR غير متاح (CDN غير قابل للوصول). أدخل السر يدويًا:",
                      "pt": "Código QR indisponível (CDN inacessível). Introduza o segredo manualmente:",
                      "de": "QR-Code nicht verfügbar (CDN nicht erreichbar). Secret manuell eingeben:",
                      "ja": "QR コードを利用できません（CDN に到達できません）。シークレットを手動で入力してください："},
    "totp_params":   {"uk": "Тип: TOTP · Алгоритм: SHA1 · Цифр: 6 · Період: 30 с",
                      "en": "Type: TOTP · Algorithm: SHA1 · Digits: 6 · Period: 30 s",
                      "zh": "类型：TOTP · 算法：SHA1 · 位数：6 · 周期：30 秒",
                      "hi": "प्रकार: TOTP · एल्गोरिथम: SHA1 · अंक: 6 · अवधि: 30 सेकंड",
                      "es": "Tipo: TOTP · Algoritmo: SHA1 · Dígitos: 6 · Periodo: 30 s",
                      "fr": "Type : TOTP · Algorithme : SHA1 · Chiffres : 6 · Période : 30 s",
                      "ar": "النوع: TOTP · الخوارزمية: SHA1 · الأرقام: 6 · الفترة: 30 ث",
                      "pt": "Tipo: TOTP · Algoritmo: SHA1 · Dígitos: 6 · Período: 30 s",
                      "de": "Typ: TOTP · Algorithmus: SHA1 · Stellen: 6 · Periode: 30 s",
                      "ja": "種類：TOTP · アルゴリズム：SHA1 · 桁数：6 · 周期：30秒"},
    "code_err":      {"uk": "Невірний код — перевірте час на телефоні та спробуйте ще раз.",
                      "en": "Wrong code — check the time on your phone and try again.",
                      "zh": "代码错误——请检查手机时间后重试。",
                      "hi": "गलत कोड — फ़ोन का समय जाँचें और फिर कोशिश करें।",
                      "es": "Código incorrecto — compruebe la hora del teléfono e inténtelo de nuevo.",
                      "fr": "Code erroné — vérifiez l'heure du téléphone et réessayez.",
                      "ar": "رمز خاطئ — تحقق من وقت الهاتف وحاول مجددًا.",
                      "pt": "Código errado — verifique a hora no telefone e tente de novo.",
                      "de": "Falscher Code — Uhrzeit am Telefon prüfen und erneut versuchen.",
                      "ja": "コードが違います — 携帯の時計を確認して再試行してください。"},
    "tfa_setup_title": {"uk": "Увімкнення 2FA", "en": "Enabling 2FA", "zh": "启用 2FA", "hi": "2FA चालू करना",
                        "es": "Activación de 2FA", "fr": "Activation de la 2FA",
                        "ar": "تفعيل المصادقة الثنائية", "pt": "Ativação da 2FA",
                        "de": "2FA aktivieren", "ja": "2FA の有効化"},
    "tfa_setup_sub": {"uk": "Крок 1: відскануйте QR-код у Google Authenticator або Aegis · Крок 2: введіть 6-значний код",
                      "en": "Step 1: scan the QR code in Google Authenticator or Aegis · Step 2: enter the 6-digit code",
                      "zh": "步骤 1：在 Google Authenticator 或 Aegis 中扫描二维码 · 步骤 2：输入 6 位代码",
                      "hi": "चरण 1: Google Authenticator या Aegis में QR कोड स्कैन करें · चरण 2: 6-अंकीय कोड दर्ज करें",
                      "es": "Paso 1: escanee el código QR en Google Authenticator o Aegis · Paso 2: introduzca el código de 6 dígitos",
                      "fr": "Étape 1 : scannez le code QR dans Google Authenticator ou Aegis · Étape 2 : saisissez le code à 6 chiffres",
                      "ar": "الخطوة 1: امسح رمز QR في Google Authenticator أو Aegis · الخطوة 2: أدخل الرمز من 6 أرقام",
                      "pt": "Passo 1: leia o código QR no Google Authenticator ou Aegis · Passo 2: introduza o código de 6 dígitos",
                      "de": "Schritt 1: QR-Code in Google Authenticator oder Aegis scannen · Schritt 2: den 6-stelligen Code eingeben",
                      "ja": "手順 1：Google Authenticator または Aegis で QR コードをスキャン · 手順 2：6 桁のコードを入力"},
    "ph_code":       {"uk": "6-значний код", "en": "6-digit code", "zh": "6 位代码", "hi": "6-अंकीय कोड",
                      "es": "código de 6 dígitos", "fr": "code à 6 chiffres", "ar": "رمز من 6 أرقام",
                      "pt": "código de 6 dígitos", "de": "6-stelliger Code", "ja": "6桁のコード"},
    "back_settings": {"uk": "Назад до «Налаштування»", "en": "Back to «Settings»", "zh": "返回「设置」",
                      "hi": "«सेटिंग्स» पर वापस", "es": "Volver a «Ajustes»", "fr": "Retour à « Paramètres »",
                      "ar": "العودة إلى «الإعدادات»", "pt": "Voltar a «Definições»",
                      "de": "Zurück zu „Einstellungen“", "ja": "「設定」に戻る"},
    "code_lbl":      {"uk": "код", "en": "code", "zh": "代码", "hi": "कोड",
                      "es": "código", "fr": "code", "ar": "الرمز", "pt": "código",
                      "de": "Code", "ja": "コード"},
    "reco_title":    {"uk": "Recovery-коди 2FA", "en": "2FA recovery codes", "zh": "2FA 恢复代码",
                      "hi": "2FA रिकवरी कोड", "es": "Códigos de recuperación 2FA", "fr": "Codes de récupération 2FA",
                      "ar": "رموز استرداد المصادقة الثنائية", "pt": "Códigos de recuperação 2FA",
                      "de": "2FA-Wiederherstellungscodes", "ja": "2FA リカバリーコード"},
    "reco_sub":      {"uk": "8 одноразових кодів — єдиний спосіб увійти, якщо застосунок з TOTP втрачено",
                      "en": "8 one-time codes — the only way to sign in if the TOTP app is lost",
                      "zh": "8 个一次性代码——TOTP 应用丢失时的唯一登录方式",
                      "hi": "8 एक-बार के कोड — TOTP ऐप खोने पर लॉगिन का एकमात्र तरीका",
                      "es": "8 códigos de un solo uso — la única forma de entrar si se pierde la app con TOTP",
                      "fr": "8 codes à usage unique — le seul moyen de se connecter si l'appli TOTP est perdue",
                      "ar": "8 رموز تُستخدم مرة واحدة — الطريقة الوحيدة للدخول إذا فُقد تطبيق TOTP",
                      "pt": "8 códigos de utilização única — a única forma de entrar se a app com TOTP se perder",
                      "de": "8 Einmal-Codes — der einzige Weg, sich anzumelden, wenn die TOTP-App verloren geht",
                      "ja": "使い捨てコード 8 個 — TOTP アプリを紛失した場合の唯一のログイン手段"},
    "reco_warn":     {"uk": "Запишіть їх зараз — після виходу зі сторінки вони більше НЕ відобразяться (зберігаються лише у вигляді хешів).",
                      "en": "Write them down now — after leaving this page they will NOT be shown again (only hashes are stored).",
                      "zh": "请立即记下——离开本页后将不再显示（只保存哈希）。",
                      "hi": "अभी नोट कर लें — इस पेज से निकलने के बाद ये फिर नहीं दिखेंगे (केवल हैश सहेजे जाते हैं)।",
                      "es": "Anótelos ahora — al salir de la página ya NO se mostrarán (solo se guardan como hashes).",
                      "fr": "Notez-les maintenant — après avoir quitté la page, ils ne s'afficheront PLUS (seuls les hachages sont conservés).",
                      "ar": "دوّنها الآن — بعد مغادرة الصفحة لن تظهر مجددًا (تُحفظ كتجزئات فقط).",
                      "pt": "Anote-os agora — depois de sair da página NÃO voltarão a aparecer (só ficam guardados como hashes).",
                      "de": "Notieren Sie sie jetzt — nach dem Verlassen der Seite erscheinen sie NICHT mehr (gespeichert werden nur Hashes).",
                      "ja": "今すぐ書き留めてください — このページを離れると二度と表示されません（保存されるのはハッシュだけです）。"},
    "btn_saved_back": {"uk": "Збережено, назад", "en": "Saved, back", "zh": "已保存，返回",
                       "hi": "सेव हो गया, वापस", "es": "Guardado, volver", "fr": "Enregistré, retour",
                       "ar": "تم الحفظ، رجوع", "pt": "Guardado, voltar", "de": "Gespeichert, zurück",
                       "ja": "保存しました、戻る"},
    "reco_page":     {"uk": "Recovery-коди", "en": "Recovery codes", "zh": "恢复代码", "hi": "रिकवरी कोड",
                      "es": "Códigos de recuperación", "fr": "Codes de récupération", "ar": "رموز الاسترداد",
                      "pt": "Códigos de recuperação", "de": "Wiederherstellungscodes", "ja": "リカバリーコード"},
    "code_err2":     {"uk": "Невірний код. Спробуйте ще раз.", "en": "Wrong code. Try again.",
                      "zh": "代码错误。请重试。", "hi": "गलत कोड। फिर कोशिश करें।",
                      "es": "Código incorrecto. Inténtelo de nuevo.", "fr": "Code erroné. Réessayez.",
                      "ar": "رمز خاطئ. حاول مجددًا.", "pt": "Código errado. Tente novamente.",
                      "de": "Falscher Code. Erneut versuchen.", "ja": "コードが違います。もう一度お試しください。"},
    "tfa_sub":       {"uk": "Двофакторна автентифікація", "en": "Two-factor authentication",
                      "zh": "双因子认证", "hi": "दो-कारक प्रमाणीकरण",
                      "es": "Autenticación en dos pasos", "fr": "Authentification à deux facteurs",
                      "ar": "المصادقة الثنائية", "pt": "Autenticação de dois fatores",
                      "de": "Zwei-Faktor-Authentifizierung", "ja": "二要素認証"},
    "ph_code_rec":   {"uk": "6-значний код або recovery-код", "en": "6-digit code or a recovery code",
                      "zh": "6 位代码或恢复代码", "hi": "6-अंकीय कोड या रिकवरी कोड",
                      "es": "código de 6 dígitos o código de recuperación",
                      "fr": "code à 6 chiffres ou code de récupération",
                      "ar": "رمز من 6 أرقام أو رمز استرداد",
                      "pt": "código de 6 dígitos ou código de recuperação",
                      "de": "6-stelliger Code oder Wiederherstellungscode",
                      "ja": "6桁のコードまたはリカバリーコード"},
    "tfa_login_note": {"uk": "Код з Google Authenticator / Aegis або один із 8 recovery-кодів.",
                       "en": "The code from Google Authenticator / Aegis or one of the 8 recovery codes.",
                       "zh": "来自 Google Authenticator / Aegis 的代码，或 8 个恢复代码之一。",
                       "hi": "Google Authenticator / Aegis का कोड या 8 रिकवरी कोडों में से एक।",
                       "es": "El código de Google Authenticator / Aegis o uno de los 8 códigos de recuperación.",
                       "fr": "Le code de Google Authenticator / Aegis ou l'un des 8 codes de récupération.",
                       "ar": "الرمز من Google Authenticator / Aegis أو أحد رموز الاسترداد الثمانية.",
                       "pt": "O código do Google Authenticator / Aegis ou um dos 8 códigos de recuperação.",
                       "de": "Der Code aus Google Authenticator / Aegis oder einer der 8 Wiederherstellungscodes.",
                       "ja": "Google Authenticator / Aegis のコード、または 8 個のリカバリーコードのいずれか。"},
    "tfa_locked":    {"uk": "Забагато невдалих спроб. Увійдіть знову, щоб спробувати пізніше.",
                      "en": "Too many failed attempts. Sign in again to try again later.",
                      "zh": "失败次数过多。请重新登录后再试。",
                      "hi": "बहुत अधिक असफल प्रयास। पुनः लॉग इन करके बाद में प्रयास करें।",
                      "es": "Demasiados intentos fallidos. Inicie sesión de nuevo para volver a intentarlo.",
                      "fr": "Trop de tentatives échouées. Reconnectez-vous pour réessayer.",
                      "ar": "محاولات فاشلة كثيرة. سجّل الدخول مجددًا للمحاولة لاحقًا.",
                      "pt": "Demasiadas tentativas falhadas. Inicie sessão novamente para voltar a tentar.",
                      "de": "Zu viele fehlgeschlagene Versuche. Zum erneuten Versuchen bitte neu anmelden.",
                      "ja": "失敗が多すぎます。後でもう一度試すには、再度ログインしてください。"},
})

# дрібні заголовки/кнопки, яких немає серед спільних ui.* (uk дослівно зі старих рядків)
_i18n.register("admin", {
    "th_user":       {"uk": "Користувач", "en": "User", "zh": "用户", "hi": "उपयोगकर्ता",
                      "es": "Usuario", "fr": "Utilisateur", "ar": "المستخدم", "pt": "Utilizador",
                      "de": "Benutzer", "ja": "ユーザー"},
    "th_password":   {"uk": "Пароль", "en": "Password", "zh": "密码", "hi": "पासवर्ड",
                      "es": "Contraseña", "fr": "Mot de passe", "ar": "كلمة المرور",
                      "pt": "Palavra-passe", "de": "Passwort", "ja": "パスワード"},
    "th_process":    {"uk": "Процес", "en": "Process", "zh": "进程", "hi": "प्रक्रिया",
                      "es": "Proceso", "fr": "Processus", "ar": "العملية", "pt": "Processo",
                      "de": "Prozess", "ja": "プロセス"},
    "ph_port":       {"uk": "Порт", "en": "Port", "zh": "端口", "hi": "पोर्ट",
                      "es": "Puerto", "fr": "Port", "ar": "المنفذ", "pt": "Porta",
                      "de": "Port", "ja": "ポート"},
    "btn_on":        {"uk": "Увімкнути", "en": "Enable", "zh": "启用", "hi": "चालू करें",
                      "es": "Activar", "fr": "Activer", "ar": "تفعيل", "pt": "Ativar",
                      "de": "Aktivieren", "ja": "有効化"},
    "btn_off":       {"uk": "Вимкнути", "en": "Disable", "zh": "停用", "hi": "बंद करें",
                      "es": "Desactivar", "fr": "Désactiver", "ar": "تعطيل", "pt": "Desativar",
                      "de": "Deaktivieren", "ja": "無効化"},
    "reco_item":     {"uk": "код {n}", "en": "code {n}", "zh": "代码 {n}", "hi": "कोड {n}",
                      "es": "código {n}", "fr": "code {n}", "ar": "الرمز {n}",
                      "pt": "código {n}", "de": "Code {n}", "ja": "コード {n}"},
    "btn_logout":    {"uk": "Вийти", "en": "Sign out", "zh": "退出", "hi": "साइन आउट",
                      "es": "Salir", "fr": "Se déconnecter", "ar": "تسجيل الخروج",
                      "pt": "Terminar sessão", "de": "Abmelden", "ja": "ログアウト"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

IP_RE = re.compile(r"\b(\d+\.\d+\.\d+\.\d+)\b")
KNOWN_PORTS = {22, 11434, 53, 139, 445, 631}


# ---------- платформений гейт: розвідка безпеки працює лише на Linux ----------
def _plat_ok() -> bool:
    """journalctl/ss/ufw/fail2ban є тільки на Linux — на інших ОС розділ «Безпека» не працює."""
    return common.IS_LINUX


def _plat_note() -> str:
    """Акуратний блок «недоступно» замість порожніх таблиць/помилок на не-Linux платформах."""
    return (f"<div class='top-note'><b>{_i18n.tr('admin.plat_na_t')}</b> ({e(common.PLATFORM_NAME)}"
            + _i18n.tr("admin.plat_na_b"))


# ---------- SSH security summary (використовується також дашбордом) ----------
def ssh_summary() -> dict:
    """Статистика SSH за 24 години: failed/ok, бани fail2ban, зовнішні IP."""
    if not _plat_ok():   # не Linux: journalctl відсутній — нулі, щоб дашборд/алерти не падали
        return {"failed": 0, "ok": 0, "bans": 0, "ips": {}}
    out = run_cmd(["journalctl", "-u", "ssh", "-u", "sshd", "--since", "-24 hours",
                   "--no-pager", "-o", "short"], timeout=20)
    failed = ok = 0
    ips: dict = {}
    for line in out.splitlines():
        is_fail = ("Failed password" in line or "Invalid user" in line
                   or "Connection closed by authenticating" in line)
        if is_fail:
            failed += 1
        elif "Accepted" in line:
            ok += 1
        if is_fail:
            for m in IP_RE.finditer(line):
                ip = m.group(1)
                if not LAN_RE.match(ip):
                    ips[ip] = ips.get(ip, 0) + 1
    bans = run_cmd(["journalctl", "-u", "fail2ban", "--since", "-24 hours",
                    "--no-pager"], timeout=20).count("Ban")
    return {"failed": failed, "ok": ok, "bans": bans, "ips": ips}


def _ip_badge(n: int) -> str:
    if n >= 50: return "bad"
    if n >= 10: return "warn"
    return "ok"


def _stat(label: str, value, cls: str, tip: str = "", href: str = "") -> str:
    t = f" data-tip='{e(tip)}' data-href='{e(href)}'" if tip else ""
    inner = (f"<div class='card stat'{t}><div class='v {cls}'>{value}</div>"
             f"<div class='l'>{label}</div></div>")
    if href:
        return f"<a href='{e(href)}' style='text-decoration:none;color:inherit;flex:1;display:block'>{inner}</a>"
    return inner


# ---------- Безпека ----------
@router.get("/security", response_class=HTMLResponse)
def security(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    if not _plat_ok():   # не Linux: акуратне повідомлення замість порожніх таблиць
        body = (head(e(tr("nav.security")), e(tr("admin.sec_sub")))
                + _plat_note())
        return page(tr("nav.security"), body, "/security")
    s = ssh_summary()

    failed_cls = "ok" if s["failed"] == 0 else "warn"
    bans_cls = "ok" if s["bans"] == 0 else "warn"
    stats = "<div class='row'>" + "".join([
        _stat(tr("admin.st_fail"), s["failed"], failed_cls,
              tr("admin.st_fail_tip"),
              "/security/detail/failed"),
        _stat(tr("admin.st_ok"), s["ok"], "ok",
              tr("admin.st_ok_tip"),
              "/security/detail/success"),
        _stat(tr("admin.st_bans"), s["bans"], bans_cls,
              tr("admin.st_bans_tip"),
              "/security/detail/bans"),
    ]) + "</div>"

    ip_rows = ""
    top = sorted(s["ips"].items(), key=lambda kv: -kv[1])[:8]
    for ip, n in top:
        ip_rows += (f"<tr><td><code>{e(ip)}</code></td><td>{n}</td>"
                    f"<td><span class='badge {_ip_badge(n)}'>{n}</span></td></tr>")
    if not ip_rows:
        ip_rows = f"<tr><td colspan='3' class='mut'>{e(tr('admin.ip_empty'))}</td></tr>"
    ip_table = (f"<h2>{e(tr('admin.ip_h2'))} <span class='badge'>{e(tr('admin.top8'))}</span> "
                f"<a href='/security/detail/failed' style='font-size:12.5px'>{e(tr('admin.expanded'))}</a></h2>"
                f"<div class='card'><table><tr><th>IP</th><th>{e(tr('admin.th_tries'))}</th><th>{e(tr('admin.th_level'))}</th></tr>"
                f"{ip_rows}</table></div>")

    # Активні SSH-сесії
    out = run_cmd(["ss", "-tn", f"sport = :{SSH_PORT}"])
    seen: dict = {}
    for line in out.splitlines()[1:]:
        p = line.split()
        if len(p) < 5 or ":" not in p[-1]:
            continue
        ip = p[-1].rsplit(":", 1)[0].strip("[]")
        if not ip or IP_RE.match(ip) is None:
            continue
        seen[ip] = True
    ses_rows = ""
    for ip in sorted(seen):
        if LAN_RE.match(ip):
            ses_rows += (f"<tr><td><code>{e(ip)}</code></td>"
                         f"<td><span class='badge ok'>LAN</span></td></tr>")
        else:
            ses_rows += (f"<tr><td><code>{e(ip)}</code></td>"
                         f"<td><span class='badge bad'>{e(tr('admin.badge_ext'))}</span></td></tr>")
    if not ses_rows:
        ses_rows = f"<tr><td colspan='2' class='mut'>{e(tr('admin.ses_empty'))}</td></tr>"
    ses = (f"<h2 data-tip='{e(tr('admin.ses_tip').format(port=SSH_PORT))}'>"
           f"{e(tr('admin.ses_h2'))} "
           f"<a href='/security/detail/success' style='font-size:12.5px'>{e(tr('admin.ses_link'))}</a></h2>"
           f"<div class='card'><table><tr><th>{e(tr('admin.th_client_ip'))}</th><th>{e(tr('admin.th_type'))}</th></tr>"
           f"{ses_rows}</table></div>")

    # Прослуховувані порти
    out = run_cmd(["ss", "-tln"])
    known = {svc.get("port") for svc in get_services()} | KNOWN_PORTS
    ports: set = set()
    for line in out.splitlines()[1:]:
        p = line.split()
        if len(p) < 4 or ":" not in p[3]:
            continue
        try:
            ports.add(int(p[3].rsplit(":", 1)[1]))
        except ValueError:
            continue
    unknown = sorted(ports - known)
    if unknown:
        up_list = " ".join(f"<span class='badge warn'>{p}</span>" for p in unknown)
        ports_html = f"<p>{up_list}</p><p class='mut'>{e(tr('admin.ports_unknown_note'))}</p>"
    else:
        ports_html = f"<p class='ok'>{e(tr('admin.ports_none'))}</p>"
    ports_block = (f"<h2 data-tip='{e(tr('admin.ports_tip'))}'>"
                   f"{e(tr('admin.ports_h2'))} <a href='/security/detail/ports' style='font-size:12.5px'>{e(tr('admin.link_details'))}</a></h2>"
                   f"<div class='card'>{ports_html}</div>")

    statics = "<div class='card'>" + "".join([
        f"<div class='kv'><span data-tip='{e(tr('admin.static_f2b_tip'))}'>fail2ban</span>"
        "<span class='badge ok'>active</span></div>",
        f"<div class='kv'><span data-tip='{e(tr('admin.static_ufw_tip'))}'>UFW</span>"
        "<span class='badge ok'>default deny</span></div>",
    ]) + "</div>"

    body = (head(e(tr("nav.security")), e(tr("admin.sec_sub")))
            + stats + ip_table + ses + ports_block
            + f"<h2>{e(tr('admin.protect_h2'))} <a href='/security/detail/protect' style='font-size:12.5px'>{e(tr('admin.link_methods'))}</a></h2>" + statics
            + "<div class='top-note'>" + tr("admin.suspect_note") + "</div>")
    return page(tr("nav.security"), body, "/security")


# ---------- Сервіси ----------
@router.get("/services", response_class=HTMLResponse)
def services(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    err = "?err=1" if req.url.query and "err=1" in req.url.query else ""
    banner = (f"<p class='err'>{e(tr('admin.svc_bad_form'))}</p>"
              if err else "")
    svcs = get_services()
    # проби портів паралельно з TTL-кешем — так само, як на дашборді
    _ports = [svc.get("port", 0) for svc in svcs]
    with ThreadPoolExecutor(max_workers=8) as _ex:
        _ups = dict(zip(_ports, _ex.map(tcp_up_cached, _ports)))
    rows = ""
    for i, svc in enumerate(svcs):
        up = _ups[svc.get("port", 0)]
        enabled = svc.get("enabled", True)
        if not enabled:
            dot = "<span class='dot off'></span>"
        else:
            dot = "<span class='dot up'></span>" if up else "<span class='dot down'></span>"
        name_cell = e(svc.get("name", ""))
        if not enabled:
            name_cell = f"<span class='mut' style='text-decoration:line-through'>{name_cell}</span>"
        btn_lbl = e(tr("admin.btn_off")) if enabled else e(tr("admin.btn_on"))
        btn_tip = e(tr("admin.tip_toggle_off")) if enabled else e(tr("admin.tip_toggle_on"))
        rows += (f"<tr><td>{dot}{name_cell}</td>"
                 f"<td>{e(common.tr_maybe(svc.get('group', ''), lang))}</td>"
                 f"<td><a href='{e(svc.get('url', ''))}'>{e(svc.get('url', ''))}</a>"
                 f"<br><span class='mut'>{e(svc.get('desc', ''))}</span></td>"
                 f"<td>{svc.get('port', '')}</td>"
                 f"<td><form class='inline' method='post' action='/services/toggle'>"
                 f"<input type='hidden' name='idx' value='{i}'>"
                 f"<button class='gray' data-tip=\"{btn_tip}\">{btn_lbl}</button></form> "
                 f"<form class='inline' method='post' action='/services/delete'>"
                 f"<input type='hidden' name='idx' value='{i}'>"
                 f"<button class='danger' data-tip='{e(tr('admin.tip_svc_delete'))}' "
                 f"onclick=\"return confirm('{e(tr('admin.confirm_svc_delete'))}')\">{e(tr('ui.delete'))}</button>"
                 f"</form></td></tr>")
    if not rows:
        rows = f"<tr><td colspan='5' class='mut'>{e(tr('admin.svc_empty'))}</td></tr>"
    ph_name = e(tr("admin.ph_svc_name"))
    ph_group = e(tr("admin.ph_svc_group"))
    ph_url = e(tr("admin.ph_svc_url"))
    ph_port = e(tr("admin.ph_port"))
    ph_desc = e(tr("admin.ph_svc_desc"))
    form = f"""
<div class='card'><form method='post' action='/services/add'>
<div class='row'>
<input name='name' placeholder='{ph_name}' maxlength='40' required style='flex:1;min-width:180px'>
<input name='group' placeholder='{ph_group}' maxlength='30' style='flex:1;min-width:160px'>
<input name='url' placeholder='{ph_url}' maxlength='120' required style='flex:2;min-width:220px'>
<input name='port' type='number' min='1' max='65535' placeholder='{ph_port}' required style='width:110px'>
<input name='desc' placeholder='{ph_desc}' maxlength='100' style='flex:2;min-width:200px'>
</div><br><button>{e(tr('admin.btn_svc_add'))}</button></form></div>"""
    body = (head(e(tr("nav.services")), e(tr("admin.svc_sub")))
            + banner
            + f"<div class='card'><table><tr><th data-tip='{e(tr('admin.tip_dot'))}'>{e(tr('admin.th_service'))}</th>"
              f"<th>{e(tr('admin.th_group'))}</th><th>{e(tr('admin.th_url_desc'))}</th><th>{e(tr('admin.th_port'))}</th><th></th></tr>{rows}</table></div>"
            + f"<h2>{e(tr('admin.btn_svc_add'))}</h2>" + form)
    return page(tr("nav.services"), body, "/services")


@router.post("/services/add")
def services_add(req: Request, name: str = Form(""), url: str = Form(""),
                 port: int = Form(0), group: str = Form(""), desc: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    name = name.strip()[:40]
    url = url.strip()[:120]
    group = group.strip()[:30]
    desc = desc.strip()[:100]
    if not name or not url or not (1 <= port <= 65535):
        audit("service_add_reject", f"{name[:20]}:{port}")
        return RedirectResponse("/services?err=1", 303)
    lst = get_services()
    lst.append({"name": name, "url": url, "port": port,
                "group": group or tr("admin.svc_group_other"), "desc": desc})
    save_services(lst)
    audit("service_add", f"{name} ({port})")
    return RedirectResponse("/services", 303)


@router.post("/services/toggle")
def services_toggle(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    svcs = get_services()
    if 0 <= idx < len(svcs):
        svc = svcs[idx]
        svc["enabled"] = not svc.get("enabled", True)
        save_services(svcs)
        audit("services_toggle", f"{svc.get('name', '')[:40]} -> {svc['enabled']}")
    return RedirectResponse("/services", 303)


@router.post("/services/delete")
def services_delete(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lst = get_services()
    if 0 <= idx < len(lst):
        gone = lst.pop(idx)
        save_services(lst)
        audit("service_delete", gone.get("name", ""))
    else:
        audit("service_delete_reject", str(idx))
    return RedirectResponse("/services", 303)


# ---------- SSH-ключі ----------
def _key_lines() -> list:
    try:
        return [l for l in KEYS_FILE.read_text().splitlines()
                if l.strip() and not l.lstrip().startswith("#")]
    except (FileNotFoundError, OSError):
        return []


@router.get("/keys", response_class=HTMLResponse)
def keys(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    rows = ""
    for i, line in enumerate(_key_lines()):
        parts = line.split()
        kind = parts[0] if parts else "?"
        fp = (parts[1][:28] + "…") if len(parts) > 1 else "?"
        comment = " ".join(parts[2:]) if len(parts) > 2 else ""
        rows += (f"<tr><td><span class='badge'>{e(kind)}</span></td>"
                 f"<td><code>{e(fp)}</code></td><td>{e(comment)}</td>"
                 f"<td><form class='inline' method='post' action='/keys/delete'>"
                 f"<input type='hidden' name='idx' value='{i}'>"
                 f"<button class='danger' data-tip='{e(tr('admin.tip_key_delete'))}' "
                 f"onclick=\"return confirm('{e(tr('admin.confirm_key_delete'))}')\">"
                 f"{e(tr('ui.delete'))}</button></form></td></tr>")
    if not rows:
        rows = f"<tr><td colspan='4' class='mut'>{e(tr('admin.keys_empty'))}</td></tr>"
    form = f"""
<div class='card'><form method='post' action='/keys/add'>
<input name='key' placeholder='ssh-ed25519 AAAA… comment' style='width:100%' required>
<br><br><button>{e(tr('admin.btn_key_add'))}</button></form>
<p class='mut'>{tr('admin.keys_note_a')}{e(KEYS_FILE)}{tr('admin.keys_note_b')}</p></div>"""
    body = (head(e(tr("nav.keys")), e(tr("admin.keys_sub").format(n=len(_key_lines()))))
            + f"<div class='card'><table><tr><th>{e(tr('admin.th_type'))}</th><th>{e(tr('admin.th_fingerprint'))}</th><th>{e(tr('admin.th_comment'))}</th><th></th></tr>"
              f"{rows}</table></div>"
            + f"<h2>{e(tr('admin.btn_key_add'))}</h2>" + form)
    return page(tr("nav.keys"), body, "/keys")


@router.post("/keys/add")
def keys_add(req: Request, key: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    key = key.strip()
    if not KEY_RE.match(key):
        audit("key_add_reject", key[:40])
        return RedirectResponse("/keys?err=1", 303)
    KEYS_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    existing = KEYS_FILE.read_text() if KEYS_FILE.exists() else ""
    KEYS_FILE.write_text(existing.rstrip("\n") + "\n" + key + "\n")
    os.chmod(KEYS_FILE, 0o600)
    audit("key_add", key.split()[1][:16] + "…")
    return RedirectResponse("/keys", 303)


@router.post("/keys/delete")
def keys_delete(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lines = _key_lines()
    if 0 <= idx < len(lines):
        gone = lines.pop(idx)
        KEYS_FILE.write_text("\n".join(lines) + ("\n" if lines else ""))
        os.chmod(KEYS_FILE, 0o600)
        audit("key_delete", gone.split()[1][:16] + "…" if len(gone.split()) > 1 else gone[:16])
    else:
        audit("key_delete_reject", str(idx))
    return RedirectResponse("/keys", 303)


# ---------- Аудит ----------
@router.get("/audit", response_class=HTMLResponse)
def audit_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    try:
        lines = AUDIT_FILE.read_text().strip().splitlines()[-150:][::-1]
    except (FileNotFoundError, OSError):
        lines = []
    rows = ""
    for line in lines:
        try:
            d = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        hhmm, date = "—", "—"
        try:
            dt = datetime.fromisoformat(d.get("t", ""))
            hhmm, date = dt.strftime("%H:%M"), dt.strftime("%d.%m.%Y")
        except (ValueError, TypeError):
            pass
        rows += (f"<tr><td>{e(hhmm)}</td><td class='mut'>{e(date)}</td>"
                 f"<td>{e(d.get('ip', ''))}</td><td><b>{e(d.get('action', ''))}</b></td>"
                 f"<td class='mut'>{e(d.get('detail', ''))}</td></tr>")
    if not rows:
        rows = f"<tr><td colspan='5' class='mut'>{e(tr('admin.audit_empty'))}</td></tr>"
    body = (head(e(tr("nav.audit")), e(tr("admin.audit_sub")))
            + f"<div class='card'><table><tr><th>{e(tr('admin.th_time'))}</th><th>{e(tr('admin.th_date'))}</th><th>IP</th>"
              f"<th>{e(tr('admin.th_action'))}</th><th>{e(tr('admin.th_details'))}</th></tr>{rows}</table></div>")
    return page(tr("nav.audit"), body, "/audit")


# ---------- Налаштування ----------
@router.get("/settings", response_class=HTMLResponse)
def settings(req: Request):
    if not session_ok(req):
        return LOGIN
    ip = set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    q = req.url.query
    banner = ""
    if "ok=1" in q:
        banner = f"<p class='ok'>{e(tr('admin.pw_changed'))}</p>"
    elif "err=1" in q:
        banner = f"<p class='err'>{e(tr('admin.pw_err'))}</p>"
    ph_cur = e(tr("admin.ph_cur_pw"))
    ph_new1 = e(tr("admin.ph_new_pw"))
    ph_new2 = e(tr("admin.ph_new_pw2"))
    form = f"""
<div class='card'><form method='post' action='/settings/password'>
<div class='row'>
<input type='password' name='current' placeholder='{ph_cur}' required style='flex:1;min-width:200px'>
<input type='password' name='new1' placeholder='{ph_new1}' minlength='8' required style='flex:1;min-width:200px'>
<input type='password' name='new2' placeholder='{ph_new2}' minlength='8' required style='flex:1;min-width:200px'>
</div><br><button>{e(tr('admin.btn_change_pw'))}</button></form></div>"""
    a = load_auth()
    fl = int(a.get("fails_limit", 5))
    ls_min = int(a.get("lockout_seconds", 900)) // 60
    if "lockout=1" in q:
        banner += f"<p class='ok'>{e(tr('admin.lockout_saved'))}</p>"
    if "err=lockout" in q:
        banner += f"<p class='err'>{e(tr('admin.lockout_err'))}</p>"

    # --- 2FA ---
    if a.get("totp_enabled"):
        tfa = (f"<div class='card'><div class='kv'><span>{e(tr('admin.state'))}</span>"
               f"<span class='badge ok'>{e(tr('admin.tfa_on'))}</span></div>"
               f"<div class='kv'><span>{e(tr('admin.tfa_login_l'))}</span>"
               f"<span class='mut'>{e(tr('admin.tfa_login_d'))}</span></div></div>")
    elif a.get("totp_pending"):
        tfa = (f"<div class='card'><p class='mut'>{e(tr('admin.tfa_pending'))}</p>"
               f"<a href='/settings/2fa/setup'><button>{e(tr('admin.tfa_continue'))}</button></a></div>")
    else:
        tfa = (f"<div class='card'><form method='post' action='/settings/2fa/start'>"
               f"<button>{e(tr('admin.btn_2fa_enable'))}</button> "
               f"<span class='mut' data-tip='{e(tr('admin.tip_2fa_start'))}'> {e(tr('admin.tfa_start_d'))}</span></form></div>")

    # --- мережа ---
    ext_ip = tr("admin.ip_unknown")
    try:
        with urlopen("https://api.ipify.org", timeout=4) as r:
            ext_ip = r.read().decode("utf-8", "replace").strip()[:45] or ext_ip
    except Exception:
        pass
    lan_ip = HOST_IP
    try:
        _s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        _s.connect(("1.1.1.1", 80))
        lan_ip = _s.getsockname()[0]
        _s.close()
    except OSError:
        pass
    net = ("<div class='card'>"
           f"<div class='kv'><span data-tip='{e(tr('admin.tip_ext_ip'))}'>{e(tr('admin.l_ext_ip'))}</span>"
           f"<span><code>{e(ext_ip)}</code></span></div>"
           f"<div class='kv'><span data-tip='{e(tr('admin.tip_lan_ip'))}'>LAN IP</span>"
           f"<span><code>{e(lan_ip)}</code></span></div>"
           "</div>")

    # --- віддалений доступ: Tailscale / Cloudflare Tunnel / LAN-проксі ---
    try:
        from app_docker import PANEL_PORT as _PANEL_PORT
    except Exception:
        _PANEL_PORT = 8090
    ra = ("<div class='card'>"
          f"<span class='mut'>{e(tr('admin.ra_intro').format(ip=lan_ip, port=_PANEL_PORT))}</span>"
          "<ul style='margin:8px 0 0'>"
          "<li><b>Tailscale</b> — <code>curl -fsSL https://tailscale.com/install.sh | sh &amp;&amp; sudo tailscale up</code>"
          f"<br><span class='mut'>{e(tr('admin.ra_ts'))}</span></li>"
          f"<li><b>Cloudflare Tunnel</b> — <code>cloudflared tunnel --url http://{e(lan_ip)}:{_PANEL_PORT}</code>"
          f"<br><span class='mut'>{e(tr('admin.ra_cf'))}</span></li>"
          f"<li><b>{e(tr('admin.ra_lan'))}</b> — <code>/proxy</code>"
          f" <span class='mut'>{e(tr('admin.ra_lan_note'))}</span></li>"
          "</ul></div>")

    # --- блокування входу ---
    lock = f"""
<div class='card'><form method='post' action='/settings/lockout'>
<div class='row'>
<input type='number' name='max_fails' min='3' max='10' value='{fl}' required
       data-tip='{e(tr('admin.tip_max_fails'))}' style='width:120px'>
<input type='number' name='lockout_minutes' min='5' max='120' value='{ls_min}' required
       data-tip='{e(tr('admin.tip_lockout_min'))}' style='width:140px'>
</div><br><button>{e(tr('ui.save'))}</button>
<span class='mut' style='font-size:12px'> {e(tr('admin.lockout_now').format(fl=fl, ls=ls_min))}</span></form></div>"""

    info = "<div class='card'>" + "".join([
        f"<div class='kv'><span data-tip='{e(tr('admin.tip_your_ip'))}'>{e(tr('admin.l_your_ip'))}</span><span>{e(ip)}</span></div>",
        f"<div class='kv'><span>{e(tr('admin.l_session_len'))}</span><span class='mut'>{e(tr('admin.session_12h'))}</span></div>",
        f"<div class='kv'><span data-tip='{e(tr('admin.tip_lockout_info'))}'>{e(tr('admin.l_lockout'))}</span>"
        f"<span class='mut'>{e(tr('admin.lockout_short').format(fl=fl, ls=ls_min))}</span></div>",
    ]) + "</div>"
    body = (head(e(tr("nav.settings")), e(tr("admin.set_sub")))
            + banner + f"<h2>{e(tr('admin.h2_pw'))}</h2>" + form
            + f"<h2>{e(tr('admin.h2_2fa'))}</h2>" + tfa
            + f"<h2>{e(tr('admin.h2_net'))}</h2>" + net
            + f"<h2>{e(tr('admin.h2_remote'))}</h2>" + ra
            + f"<h2>{e(tr('admin.l_lockout'))}</h2>" + lock
            + f"<h2>{e(tr('admin.h2_info'))}</h2>" + info
            + f"<h2>{e(tr('admin.h2_session'))}</h2><div class='card'>"
              f"<a href='/logout'><button class='gray'>{e(tr('admin.btn_logout'))}</button></a> "
              f"<span class='mut'>{e(tr('admin.session_end_note'))}</span></div>")
    return page(tr("nav.settings"), body, "/settings")


@router.post("/settings/password")
def settings_password(req: Request, current: str = Form(""),
                      new1: str = Form(""), new2: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    a = load_auth()
    if not check_pw(current, a) or new1 != new2 or len(new1) < 8:
        audit("password_change_reject")
        return RedirectResponse("/settings?err=1", 303)
    a["salt"] = secrets.token_bytes(16).hex()
    a["hash"] = hashlib.pbkdf2_hmac("sha256", new1.encode(),
                                    bytes.fromhex(a["salt"]), 200_000).hex()
    save_auth(a)
    audit("password_change")
    return RedirectResponse("/settings?ok=1", 303)


@router.get("/logout")
def logout(req: Request):
    if session_ok(req):
        set_ip(req)
        audit("logout")
    r = RedirectResponse("/login", 303)
    r.delete_cookie("lh_session")
    return r


# ==================== Частина A: drill-down безпеки ====================

_FAIL_RE = re.compile(
    r"Failed password for (?:invalid user )?(?P<user>\S+) from (?P<ip>\S+)(?: port (?P<port>\d+))?")
_INVALID_RE = re.compile(r"Invalid user (?P<user>\S+) from (?P<ip>\S+)(?: port (?P<port>\d+))?")
_CLOSED_RE = re.compile(r"Connection closed by (?:invalid user |authenticating user )?"
                        r"(?P<user>\S+) (?P<ip>\d+\.\d+\.\d+\.\d+) port (?P<port>\d+)")
_CLOSED_NOUSER_RE = re.compile(r"Connection closed by (?P<ip>\d+\.\d+\.\d+\.\d+) port (?P<port>\d+)")
_ACCEPTED_RE = re.compile(r"Accepted (?P<method>\S+) for (?P<user>\S+) from (?P<ip>\S+) port (?P<port>\d+)")
_PWD_RE = re.compile(r"\b(?:password|pass|pwd)\s*[=:]\s*(?P<pw>\S+)", re.I)
_IP_ONLY_RE = re.compile(r"^(\d{1,3}\.){3}\d{1,3}$")


def _ssh_events() -> list:
    """Події SSH за 24 години (хронологічно): t, kind, ip, port, user, method, password."""
    out = run_cmd(["journalctl", "-u", "ssh", "-u", "sshd", "--since", "-24 hours",
                   "--no-pager", "-o", "short"], timeout=20)
    events = []
    for line in out.splitlines():
        m = _ACCEPTED_RE.search(line)
        if m:
            ev = {"kind": "Accepted", "method": m.group("method"), "user": m.group("user"),
                  "ip": m.group("ip"), "port": m.group("port")}
        else:
            if "Failed password" not in line and "Invalid user" not in line \
                    and "Connection closed by" not in line:
                continue
            m = (_FAIL_RE.search(line) or _INVALID_RE.search(line)
                 or _CLOSED_RE.search(line) or _CLOSED_NOUSER_RE.search(line))
            if not m:
                continue
            d = m.groupdict()
            kind = ("Failed password" if "Failed password" in line
                    else "Invalid user" if "Invalid user" in line else "Connection closed")
            ev = {"kind": kind, "method": "", "user": d.get("user") or "—",
                  "ip": d.get("ip") or "—", "port": d.get("port") or "—"}
        pw = _PWD_RE.search(line)
        ev["password"] = pw.group("pw") if pw else ""
        parts = line.split()
        ev["t"] = " ".join(parts[:3]) if len(parts) >= 3 else "—"
        events.append(ev)
    return events


def _sudo_ok() -> bool:
    return bool(run_cmd(["sudo", "-n", "true"]))


@router.get("/security/detail/failed", response_class=HTMLResponse)
def detail_failed(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    if not _plat_ok():   # не Linux: вкладка недоступна, кнопки бану не показуємо
        body = (head(e(tr("admin.dfailed_title")), e(tr("admin.dfailed_sub")))
                + _plat_note() + f"<p><a href='/security'>{e(tr('admin.back_security'))}</a></p>")
        return page(tr("admin.dfailed_title"), body, "/security")
    q = req.url.query
    note = ""
    if "banned=" in q:
        note = (f"<div class='top-note ok'>IP <code>{e(q.split('banned=', 1)[1].split('&')[0])}</code>"
                + tr("admin.banned_ok") + "</div>")
    elif "err=sudo" in q:
        note = ("<div class='top-note'><span class='err'>" + tr("admin.err_sudo_ban") + "</span></div>")
    elif "err=ip" in q:
        note = f"<div class='top-note'><span class='err'>{e(tr('admin.err_ip'))}</span></div>"

    events = _ssh_events()
    failed = [ev for ev in events if ev["kind"] != "Accepted"][-150:][::-1]

    rows = ""
    for ev in failed:
        ip = ev["ip"] if _IP_ONLY_RE.match(ev["ip"]) else ""
        ban_btn = (f"<form class='inline' method='post' action='/security/ban'>"
                   f"<input type='hidden' name='ip' value='{e(ip)}'>"
                   f"<button class='danger' data-tip='sudo ufw insert 1 deny from {e(ip)}'>"
                   f"{e(tr('admin.btn_ban'))}</button></form>" if ip else "")
        rows += (f"<tr><td class='mut'>{e(ev['t'])}</td><td><code>{e(ev['ip'])}</code></td>"
                 f"<td>{e(ev['port'])}</td><td><span class='badge bad'>{e(ev['kind'])}</span></td>"
                 f"<td>{e(ev['user'])}</td>"
                 f"<td class='mut' data-tip='{e(tr('admin.tip_pw_col'))}'>{e(ev['password'] or '—')}</td>"
                 f"<td>{ban_btn}</td></tr>")
    if not rows:
        rows = f"<tr><td colspan='7' class='mut'>{e(tr('admin.dfailed_empty'))}</td></tr>"

    agg: dict = {}
    for ev in events:
        if ev["kind"] == "Accepted" or not _IP_ONLY_RE.match(ev["ip"]):
            continue
        d = agg.setdefault(ev["ip"], {"n": 0, "first": ev["t"], "last": ev["t"]})
        d["n"] += 1
        d["first"] = min(d["first"], ev["t"])
        d["last"] = max(d["last"], ev["t"])
    arows = ""
    for ip, d in sorted(agg.items(), key=lambda kv: -kv[1]["n"]):
        arows += (f"<tr><td><code>{e(ip)}</code></td><td><b>{d['n']}</b></td>"
                  f"<td class='mut'>{e(d['first'])}</td><td class='mut'>{e(d['last'])}</td>"
                  f"<td><form class='inline' method='post' action='/security/ban'>"
                  f"<input type='hidden' name='ip' value='{e(ip)}'>"
                  f"<button class='danger'>{e(tr('admin.btn_ban'))}</button></form></td></tr>")
    if not arows:
        arows = f"<tr><td colspan='5' class='mut'>{e(tr('admin.agg_empty'))}</td></tr>"

    body = (head(e(tr("admin.dfailed_title")), e(tr("admin.dfailed_sub")))
            + note
            + f"<h2>{e(tr('admin.h2_agg'))}</h2><div class='card'><table>"
              f"<tr><th>IP</th><th>{e(tr('admin.th_tries'))}</th><th>{e(tr('admin.th_first'))}</th><th>{e(tr('admin.th_last'))}</th><th></th></tr>{arows}</table></div>"
            + f"<h2>{e(tr('admin.h2_last150'))}</h2><div class='card'><table>"
              f"<tr><th>{e(tr('admin.th_time'))}</th><th>IP</th><th>{e(tr('admin.th_port'))}</th><th>{e(tr('admin.th_event'))}</th><th>{e(tr('admin.th_user'))}</th>"
              f"<th>{e(tr('admin.th_password'))}</th><th></th></tr>{rows}</table></div>"
            + f"<p><a href='/security'>{e(tr('admin.back_security'))}</a></p>")
    return page(tr("admin.dfailed_title"), body, "/security")


@router.post("/security/ban")
def security_ban(req: Request, ip: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _plat_ok():   # ufw є лише на Linux
        audit("ip_ban_reject", f"{ip[:40]}: платформа не Linux")
        return RedirectResponse("/security/detail/failed", 303)
    ip = ip.strip()
    if not _IP_ONLY_RE.match(ip):
        audit("ip_ban_reject", ip[:40])
        return RedirectResponse("/security/detail/failed?err=ip", 303)
    if not _sudo_ok():
        audit("ip_ban_fail", f"{ip}: sudo -n недоступний")
        return RedirectResponse("/security/detail/failed?err=sudo", 303)
    run_cmd(["sudo", "-n", "ufw", "insert", "1", "deny", "from", ip], timeout=30)
    audit("ip_ban", ip)
    return RedirectResponse(f"/security/detail/failed?banned={ip}", 303)


@router.get("/security/detail/bans", response_class=HTMLResponse)
def detail_bans(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    if not _plat_ok():   # не Linux: вкладка недоступна
        body = (head(e(tr("admin.dbans_title")), e(tr("admin.dbans_sub")))
                + _plat_note() + f"<p><a href='/security'>{e(tr('admin.back_security'))}</a></p>")
        return page(tr("admin.dbans_title"), body, "/security")
    q = req.url.query
    note = ""
    if "unbanned=" in q:
        note = (f"<div class='top-note ok'>IP <code>{e(q.split('unbanned=', 1)[1].split('&')[0])}</code>"
                + tr("admin.unbanned_ok") + "</div>")
    elif "err=sudo" in q:
        note = ("<div class='top-note'><span class='err'>" + tr("admin.err_sudo_unban") + "</span></div>")
    elif "err=ip" in q:
        note = f"<div class='top-note'><span class='err'>{e(tr('admin.err_ip_jail'))}</span></div>"

    sudo_ok = _sudo_ok()
    ips: list = []
    meta: dict = {}  # ip -> (jail, "date time")
    src = "fail2ban-client"
    if sudo_ok:
        out = run_cmd(["sudo", "-n", "fail2ban-client", "status", "sshd"], timeout=15)
        m = re.search(r"IP list:\s*(\S.*)", out)
        if m:
            ips = m.group(1).split()
        log = run_cmd(["sudo", "-n", "cat", "/var/log/fail2ban.log"], timeout=15)
    else:
        try:
            log = Path("/var/log/fail2ban.log").read_text(errors="replace")
            src = "/var/log/fail2ban.log"
        except OSError:
            log = ""
            src = ""
    for line in log.splitlines():
        m = re.search(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}).*?\[([\w.-]+)\]\s+Ban\s+(\d+\.\d+\.\d+\.\d+)\s*$", line)
        if m:
            meta[m.group(3)] = (m.group(2), m.group(1))
            if m.group(3) not in ips and not sudo_ok:
                ips.append(m.group(3))

    rows = ""
    for ip in sorted(set(ips)):
        jail, bt = meta.get(ip, ("sshd", "—"))
        can_unban = sudo_ok and jail == "sshd"
        btn = (f"<form class='inline' method='post' action='/security/unban'>"
               f"<input type='hidden' name='ip' value='{e(ip)}'>"
               f"<input type='hidden' name='jail' value='{e(jail)}'>"
               f"<button class='gray'>{e(tr('admin.btn_unban'))}</button></form>" if can_unban
               else f"<span class='mut'>{e(tr('admin.manual'))}</span>")
        rows += (f"<tr><td><code>{e(ip)}</code></td><td class='mut'>{e(bt)}</td>"
                 f"<td><span class='badge'>{e(jail)}</span></td><td>{btn}</td></tr>")
    if not rows:
        rows = f"<tr><td colspan='4' class='mut'>{e(tr('admin.dbans_empty'))}</td></tr>"

    if not sudo_ok and not src:
        note += ("<div class='top-note'><span class='err'>" + tr("admin.no_sudo_no_log") + "</span></div>")
    elif not sudo_ok and src == "/var/log/fail2ban.log":
        note += (f"<div class='top-note' data-tip='{e(tr('admin.tip_log_stale'))}'>"
                 f"{e(tr('admin.log_data_note'))}</div>")

    body = (head(e(tr("admin.dbans_title")), e(tr("admin.dbans_sub")))
            + note
            + f"<div class='card'><table><tr><th>IP</th><th>{e(tr('admin.th_ban_time'))}</th><th>Jail</th><th></th></tr>"
              f"{rows}</table></div>"
            + f"<p><a href='/security'>{e(tr('admin.back_security'))}</a></p>")
    return page(tr("admin.dbans_title"), body, "/security")


@router.post("/security/unban")
def security_unban(req: Request, ip: str = Form(""), jail: str = Form("sshd")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _plat_ok():   # fail2ban-client є лише на Linux
        audit("ip_unban_reject", f"{ip[:40]}: платформа не Linux")
        return RedirectResponse("/security/detail/bans", 303)
    ip = ip.strip()
    jail = jail.strip() if re.match(r"^[\w.-]+$", jail.strip()) else "sshd"
    if not _IP_ONLY_RE.match(ip):
        audit("ip_unban_reject", f"{ip} ({jail})")
        return RedirectResponse("/security/detail/bans?err=ip", 303)
    if not _sudo_ok():
        audit("ip_unban_fail", f"{ip}: sudo -n недоступний")
        return RedirectResponse("/security/detail/bans?err=sudo", 303)
    run_cmd(["sudo", "-n", "fail2ban-client", "set", jail, "unbanip", ip], timeout=15)
    audit("ip_unban", f"{ip} ({jail})")
    return RedirectResponse(f"/security/detail/bans?unbanned={ip}", 303)


@router.get("/security/detail/success", response_class=HTMLResponse)
def detail_success(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    if not _plat_ok():   # не Linux: вкладка недоступна
        body = (head(e(tr("admin.dok_title")), e(tr("admin.dok_sub")))
                + _plat_note() + f"<p><a href='/security'>{e(tr('admin.back_security'))}</a></p>")
        return page(tr("admin.dok_title"), body, "/security")
    events = [ev for ev in _ssh_events() if ev["kind"] == "Accepted"][-150:][::-1]
    rows = ""
    for ev in events:
        badge = ("<span class='badge ok'>LAN</span>" if LAN_RE.match(ev["ip"])
                 else f"<span class='badge bad'>{e(tr('admin.badge_ext'))}</span>")
        rows += (f"<tr><td class='mut'>{e(ev['t'])}</td><td><b>{e(ev['user'])}</b></td>"
                 f"<td><code>{e(ev['ip'])}</code></td><td>{e(ev['method'])}</td>"
                 f"<td>{badge}</td></tr>")
    if not rows:
        rows = f"<tr><td colspan='5' class='mut'>{e(tr('admin.dok_empty'))}</td></tr>"
    body = (head(e(tr("admin.dok_title")), e(tr("admin.dok_sub")))
            + f"<div class='card'><table><tr><th>{e(tr('admin.th_time'))}</th><th>{e(tr('admin.th_user'))}</th><th>IP</th>"
              f"<th>{e(tr('admin.th_method'))}</th><th>{e(tr('admin.th_source'))}</th></tr>{rows}</table></div>"
            + f"<p><a href='/security'>{e(tr('admin.back_security'))}</a></p>")
    return page(tr("admin.dok_title"), body, "/security")


@router.get("/security/detail/ports", response_class=HTMLResponse)
def detail_ports(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    if not _plat_ok():   # ss/nc — Linux-інструменти
        body = (head(e(tr("admin.ports_h2")), e(tr("admin.dports_sub")))
                + _plat_note() + f"<p><a href='/security'>{e(tr('admin.back_security'))}</a></p>")
        return page(tr("admin.dports_page"), body, "/security")
    q = req.url.query
    port_f = None
    mp = re.search(r"(?:^|&)port=(\d+)", q)
    if mp:
        port_f = int(mp.group(1))
    note = ""
    if "scan=" in q:
        scan = q.split("scan=", 1)[1].split("&")[0]
        p_ok = "succeeded" in scan or "open" in scan
        note = (f"<div class='top-note'>{e(tr('admin.scan_lbl'))}<span class='{'ok' if p_ok else 'err'}'>"
                f"{e(scan[:200])}</span></div>")

    out = run_cmd(["ss", "-tlnp"])
    ports: dict = {}  # port -> {"addr": set, "proc": str}
    for line in out.splitlines()[1:]:
        p = line.split()
        if len(p) < 4 or p[0] != "LISTEN":
            continue
        local = p[3]
        addr, _, ps = local.rpartition(":")
        try:
            port = int(ps)
        except ValueError:
            continue
        mu = re.search(r'users:\(\("([^"]+)"', line)
        d = ports.setdefault(port, {"addr": set(), "proc": mu.group(1) if mu else "—"})
        d["addr"].add(addr or "*")

    est = run_cmd(["ss", "-tn", "state", "established"])
    counts: dict = {}
    for line in est.splitlines()[1:]:
        p = line.split()
        if len(p) >= 4 and ":" in p[3]:
            try:
                lp = int(p[3].rsplit(":", 1)[1])
            except ValueError:
                continue
            counts[lp] = counts.get(lp, 0) + 1

    known = {svc.get("port"): svc.get("name", "") for svc in get_services() if svc.get("port")}
    shown = sorted([p for p in ports if port_f is None or p == port_f])
    rows = ""
    for port in shown:
        d = ports[port]
        svc = known.get(port, "")
        svc_html = f"<span class='badge ok'>{e(svc)}</span>" if svc else f"<span class='mut'>{e(tr('admin.unknown_svc'))}</span>"
        n = counts.get(port, 0)
        rows += (f"<tr><td><a href='/security/detail/ports?port={port}'><b>{port}</b></a></td>"
                 f"<td class='mut'>{e(', '.join(sorted(d['addr'])))}</td>"
                 f"<td>{e(d['proc'])}</td><td>{svc_html}</td>"
                 f"<td>{n}</td>"
                 f"<td><form class='inline' method='post' action='/security/portscan'>"
                 f"<input type='hidden' name='port' value='{port}'>"
                 f"<button class='gray' data-tip='{e(tr('admin.tip_scan').format(port=port))}'>{e(tr('admin.btn_scan'))}</button></form></td></tr>")
    if not rows:
        rows = f"<tr><td colspan='6' class='mut'>{e(tr('admin.dports_empty'))}</td></tr>"
    if port_f is not None:
        note += (f"<div class='top-note'>{e(tr('admin.filter_port'))}<b>{port_f}</b>. "
                 f"<a href='/security/detail/ports'>{e(tr('admin.show_all'))}</a></div>")

    body = (head(e(tr("admin.ports_h2")), e(tr("admin.dports_sub")))
            + note
            + f"<div class='card'><table><tr><th>{e(tr('admin.th_port'))}</th><th>{e(tr('admin.th_addr'))}</th><th>{e(tr('admin.th_process'))}</th>"
              f"<th>{e(tr('admin.th_service'))}</th><th>{e(tr('admin.th_conns'))}</th><th></th></tr>{rows}</table></div>"
            + f"<p class='mut'>{e(tr('admin.ports_footer'))}</p>"
              f"<p><a href='/security'>{e(tr('admin.back_security'))}</a></p>")
    return page(tr("admin.dports_page"), body, "/security")


@router.post("/security/portscan")
def security_portscan(req: Request, port: int = Form(0)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    if not _plat_ok():   # nc — Linux-інструмент
        audit("portscan_reject", f"{port}: платформа не Linux")
        return RedirectResponse("/security/detail/ports", 303)
    if not (1 <= port <= 65535):
        audit("portscan_reject", str(port))
        return RedirectResponse("/security/detail/ports", 303)
    out = run_cmd(["bash", "-c", f"nc -zv localhost {port} 2>&1"], timeout=15)
    audit("portscan", f"localhost:{port}")
    msg = (out.strip().splitlines()[-1] if out.strip()
           else tr("admin.scan_no_reply").format(port=port))
    from urllib.parse import quote
    return RedirectResponse(f"/security/detail/ports?port={port}&scan={quote(msg[:200])}", 303)


# ---------- методи захисту ----------
# назви/підказки/команди заходів — ключі admin.prot_<item>_{l,tip,cmd};
# команди однакові для всіх мов (перекладу не потребують)
PROTECT_ITEMS = ("auto_updates", "apparmor", "antivirus", "rkhunter", "auditd", "portknock")

PROTECT_FILE = DATA / "protect.json"


def _load_protect() -> dict:
    try:
        return json.loads(read_json_compat(PROTECT_FILE))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _save_protect(p: dict):
    PROTECT_FILE.write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")


def _protect_detected(item: str) -> bool:
    if item == "auto_updates":
        return (run_cmd(["systemctl", "is-active", "unattended-upgrades"]).strip() == "active"
                or Path("/usr/bin/unattended-upgrade").exists())
    if item == "apparmor":
        return Path("/sys/kernel/security/apparmor").exists()
    if item == "antivirus":
        return any(shutil.which(x) for x in ("clamd", "clamscan", "freshclam"))
    if item == "rkhunter":
        return shutil.which("rkhunter") is not None
    if item == "auditd":
        return run_cmd(["systemctl", "is-active", "auditd"]).strip() == "active"
    if item == "portknock":
        return run_cmd(["systemctl", "is-active", "knockd"]).strip() == "active"
    return False


@router.get("/security/detail/protect", response_class=HTMLResponse)
def detail_protect(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    if not _plat_ok():   # systemctl/ufw/sshd_config — Linux-специфіка
        body = (head(e(tr("admin.dprot_title")), e(tr("admin.dprot_sub")))
                + _plat_note() + f"<p><a href='/security'>{e(tr('admin.back_security'))}</a></p>")
        return page(tr("admin.dprot_title"), body, "/security")
    note = ""
    if "ok=1" in req.url.query:
        note = f"<div class='top-note ok'>{e(tr('admin.state_saved'))}</div>"

    # поточний стан базових захистів
    f2b = run_cmd(["systemctl", "is-active", "fail2ban"]).strip() == "active"
    ufw_out = run_cmd(["sudo", "-n", "ufw", "status"], timeout=15)
    if ufw_out:
        ufw_active = ufw_out.strip().splitlines()[0].strip().lower() == "active"
        ufw_html = ("<span class='badge ok'>active</span>" if ufw_active
                    else "<span class='badge warn'>inactive</span>")
    else:
        ufw_html = f"<span class='badge'>{e(tr('admin.ufw_unknown'))}</span>"
    sshd_cfg = ""
    try:
        sshd_cfg = Path("/etc/ssh/sshd_config").read_text(errors="replace")
    except OSError:
        sshd_cfg = run_cmd(["sshd", "-T"])
    mport = re.search(r"^\s*Port\s+(\d+)", sshd_cfg, re.M)
    mroot = re.search(r"^\s*PermitRootLogin\s+(\S+)", sshd_cfg, re.M)
    base = "<div class='card'>" + "".join([
        f"<div class='kv'><span data-tip='{e(tr('admin.tip_f2b'))}'>fail2ban</span>"
        f"<span class='badge {'ok' if f2b else 'bad'}'>{'active' if f2b else e(tr('admin.f2b_off'))}</span></div>",
        f"<div class='kv'><span data-tip='{e(tr('admin.tip_ufw'))}'>UFW</span>{ufw_html}</div>",
        f"<div class='kv'><span data-tip='{e(tr('admin.tip_ssh_port'))}'>{e(tr('admin.l_ssh_port'))}</span>"
        f"<span class='badge'>{e(mport.group(1) if mport else SSH_PORT)}</span></div>",
        f"<div class='kv'><span data-tip='{e(tr('admin.tip_root_login'))}'>"
        f"PermitRootLogin</span><span class='badge {'' if (mroot and mroot.group(1) == 'prohibit-password') else 'warn'}'>"
        f"{e(mroot.group(1) if mroot else '—')}</span></div>",
    ]) + "</div>"

    saved = _load_protect()
    rows = ""
    for item in PROTECT_ITEMS:
        st = saved.get(item, {}).get("state", "")
        det = _protect_detected(item)
        if st == "applied":
            st_html = f"<span class='badge ok'>{e(tr('admin.st_applied'))}</span>"
        elif st == "skipped":
            st_html = f"<span class='badge warn'>{e(tr('admin.st_skipped'))}</span>"
        else:
            st_html = (f"<span class='badge ok'>{e(tr('admin.st_detected'))}</span>" if det
                       else f"<span class='badge'>{e(tr('admin.st_undetected'))}</span>")
        rows += (f"<tr><td><span data-tip='{e(tr('admin.prot_' + item + '_tip'))}'><b>{e(tr('admin.prot_' + item + '_l'))}</b></span></td>"
                 f"<td>{st_html}</td>"
                 f"<td><form class='inline' method='post' action='/security/protect/toggle'>"
                 f"<input type='hidden' name='item' value='{item}'>"
                 f"<input type='hidden' name='state' value='applied'>"
                 f"<button class='gray' data-tip='{e(tr('admin.tip_mark_applied'))}'>{e(tr('admin.btn_mark_applied'))}</button></form> "
                 f"<form class='inline' method='post' action='/security/protect/toggle'>"
                 f"<input type='hidden' name='item' value='{item}'>"
                 f"<input type='hidden' name='state' value='skipped'>"
                 f"<button class='gray' data-tip='{e(tr('admin.tip_mark_skip'))}'>{e(tr('admin.btn_skip'))}</button></form></td>"
                 f"<td><details><summary class='mut' style='cursor:pointer'>{e(tr('admin.howto'))}</summary>"
                 f"<pre>{e(tr('admin.prot_' + item + '_cmd'))}</pre>"
                 f"<p class='mut'>{e(tr('admin.howto_note'))}</p></details></td></tr>")

    body = (head(e(tr("admin.dprot_title")), e(tr("admin.dprot_sub")))
            + note + f"<h2>{e(tr('admin.h2_current'))}</h2>" + base
            + f"<h2>{e(tr('admin.h2_reco'))}</h2>"
              f"<div class='card'><table><tr><th>{e(tr('admin.th_measure'))}</th><th>{e(tr('admin.state'))}</th><th>{e(tr('admin.th_mark'))}</th><th></th></tr>"
              f"{rows}</table></div>"
            + f"<p><a href='/security'>{e(tr('admin.back_security'))}</a></p>")
    return page(tr("admin.dprot_title"), body, "/security")


@router.post("/security/protect/toggle")
def protect_toggle(req: Request, item: str = Form(""), state: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if item not in PROTECT_ITEMS or state not in ("applied", "skipped"):
        audit("protect_toggle_reject", f"{item}={state}")
        return RedirectResponse("/security/detail/protect", 303)
    p = _load_protect()
    p[item] = {"state": state, "t": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    _save_protect(p)
    audit("protect_toggle", f"{item}={state}")
    return RedirectResponse("/security/detail/protect?ok=1", 303)


# ==================== Частина B: 2FA (TOTP), мережа, блокування ====================

PRE_AUTH = "lh_pre_auth"
PRE_AUTH_TTL = 5 * 60


def set_pre_auth(resp):
    """Cookie-претендент після вірного пароля: 5 хв, чекає TOTP-код."""
    a = load_auth()
    payload = base64.urlsafe_b64encode(
        json.dumps({"pre": "user", "exp": time.time() + PRE_AUTH_TTL}).encode()).decode()
    resp.set_cookie(PRE_AUTH, f"{payload}.{sign(payload, a['secret'])}",
                    httponly=True, samesite="strict", max_age=PRE_AUTH_TTL)
    return resp


def pre_auth_ok(req: Request) -> bool:
    a = load_auth()
    tok = req.cookies.get(PRE_AUTH, "")
    if not tok or "." not in tok:
        return False
    payload, sig = tok.rsplit(".", 1)
    if not hmac.compare_digest(sign(payload, a["secret"]), sig):
        return False
    try:
        d = json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return False
    return d.get("pre") == "user" and d.get("exp", 0) > time.time()


def _totp(secret_b32: str, counter: int) -> str:
    key = base64.b32decode(secret_b32, casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = digest[19] & 0x0F
    val = ((digest[o] & 0x7F) << 24 | digest[o + 1] << 16 | digest[o + 2] << 8 | digest[o + 3]) % 10 ** 6
    return f"{val:06d}"


def totp_check(secret_b32: str, code: str, window: int = 1) -> bool:
    """RFC 6238: HMAC-SHA1, крок 30 с, 6 цифр, вікно ±1 крок."""
    code = code.strip()
    if not code.isdigit() or len(code) != 6 or not secret_b32:
        return False
    counter = int(time.time()) // 30
    for off in range(-window, window + 1):
        if hmac.compare_digest(_totp(secret_b32, counter + off), code):
            return True
    return False


def _recovery_hash(code: str) -> str:
    return hashlib.sha256(code.strip().lower().replace(" ", "").replace("-", "").encode()).hexdigest()


# ---------- вендорені статичні файли (B6) ----------
# qrcode.min.js (davidshimjs/qrcodejs 1.0.0) вендорено в репо: CDN-скрипт на
# сторінці налаштування 2FA означав, що компрометація cdnjs.cloudflare.com
# виконує довільний JS в origin панелі саме під час введення TOTP-секрету.
# Файл без секретів (публічна бібліотека) — роздаємо як fonts/pwa-іконки,
# з білим списком імен і кеш-заголовком.
VENDOR_DIR = Path(__file__).resolve().parent / "vendor"
_VENDOR_FILES = {"qrcode.min.js": "application/javascript"}


@router.get("/vendor/{fname}")
def vendor_file(fname: str):
    # тільки прості імена з білого списку — без шляхів
    if "/" in fname or "\\" in fname or ".." in fname or fname not in _VENDOR_FILES:
        return JSONResponse({"error": "not found"}, status_code=404)
    p = VENDOR_DIR / fname
    if not p.is_file():
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(p, media_type=_VENDOR_FILES[fname],
                        headers={"Cache-Control": "public, max-age=2592000"})


@router.post("/settings/2fa/start")
def tfa_start(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    a = load_auth()
    if a.get("totp_enabled"):
        return RedirectResponse("/settings", 303)
    a["totp_secret"] = base64.b32encode(secrets.token_bytes(20)).decode()
    a["totp_pending"] = True
    save_auth(a)
    audit("2fa_start")
    return RedirectResponse("/settings/2fa/setup", 303)


@router.get("/settings/2fa/setup", response_class=HTMLResponse)
def tfa_setup(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    a = load_auth()
    if a.get("totp_enabled") or not a.get("totp_pending") or not a.get("totp_secret"):
        return RedirectResponse("/settings", 303)
    secret = a["totp_secret"]
    otpauth = f"otpauth://totp/LocalHub:user?secret={secret}&issuer=LocalHub&digits=6&period=30"
    qr_html = f"""
<div id='qrbox' style='background:#fff;padding:12px;border-radius:10px;width:204px;margin:10px 0'></div>
<div id='qrmanual' style='display:none'>
  <p class='mut'>{e(tr('admin.qr_na'))}</p>
  <pre style='user-select:all'>{e(secret)}</pre>
  <p class='mut'>{e(tr('admin.totp_params'))}</p>
</div>
<script src='/vendor/qrcode.min.js'
        onerror="document.getElementById('qrbox').style.display='none';document.getElementById('qrmanual').style.display='block'"></script>
<script>
try {{
  new QRCode(document.getElementById('qrbox'),
    {{ text: {json.dumps(otpauth)}, width: 180, height: 180, correctLevel: QRCode.CorrectLevel.M }});
}} catch (err) {{
  document.getElementById('qrbox').style.display='none';
  document.getElementById('qrmanual').style.display='block';
}}
</script>"""
    err = f"<p class='err'>{e(tr('admin.code_err'))}</p>" \
        if "err" in req.url.query else ""
    body = (head(e(tr("admin.tfa_setup_title")), e(tr("admin.tfa_setup_sub")))
            + err + qr_html
            + "<div class='card'><form method='post' action='/settings/2fa/enable'>"
              f"<input name='code' placeholder='{e(tr('admin.ph_code'))}' maxlength='6' "
              "pattern='\\d{6}' inputmode='numeric' required style='width:160px'> "
              f"<button>{e(tr('ui.confirm'))}</button></form></div>"
            + f"<p><a href='/settings'>{e(tr('admin.back_settings'))}</a></p>")
    return page(tr("admin.tfa_setup_title"), body, "/settings")


@router.post("/settings/2fa/enable")
def tfa_enable(req: Request, code: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    a = load_auth()
    if a.get("totp_enabled") or not a.get("totp_pending") or not a.get("totp_secret"):
        audit("2fa_enable_reject", "немає pending-секрету")
        return RedirectResponse("/settings", 303)
    if not totp_check(a["totp_secret"], code):
        audit("2fa_enable_fail", "невірний код")
        return RedirectResponse("/settings/2fa/setup?err=1", 303)
    a["totp_enabled"] = True
    a["totp_pending"] = False
    codes_plain = [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(8)]
    a["totp_recovery"] = [_recovery_hash(c) for c in codes_plain]
    a["totp_recovery_plain"] = codes_plain
    save_auth(a)
    audit("2fa_enable")
    return RedirectResponse("/settings/2fa/codes", 303)


@router.get("/settings/2fa/codes", response_class=HTMLResponse)
def tfa_codes(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    a = load_auth()
    plain = a.pop("totp_recovery_plain", None)
    if not plain:
        return RedirectResponse("/settings", 303)
    save_auth(a)  # показуємо один раз: прибрали відкритий текст, лишились лише хеші
    codes_html = "<div class='card'>" + "".join(
        f"<div class='kv'><span class='mut'>{e(tr('admin.reco_item').format(n=i + 1))}</span>"
        f"<code style='user-select:all;font-size:16px'>{e(c)}</code></div>"
        for i, c in enumerate(plain)) + "</div>"
    body = (head(e(tr("admin.reco_title")), e(tr("admin.reco_sub")))
            + codes_html
            + f"<p class='err'>{e(tr('admin.reco_warn'))}</p>"
            + f"<p><a href='/settings'><button>{e(tr('admin.btn_saved_back'))}</button></a></p>")
    return page(tr("admin.reco_page"), body, "/settings")


@router.post("/settings/lockout")
def settings_lockout(req: Request, max_fails: int = Form(0), lockout_minutes: int = Form(0)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not (3 <= max_fails <= 10 and 5 <= lockout_minutes <= 120):
        audit("lockout_reject", f"{max_fails}/{lockout_minutes}")
        return RedirectResponse("/settings?err=lockout", 303)
    a = load_auth()
    a["fails_limit"] = max_fails
    a["lockout_seconds"] = lockout_minutes * 60
    save_auth(a)
    audit("lockout_set", f"{max_fails} спроб / {lockout_minutes} хв")
    return RedirectResponse("/settings?lockout=1", 303)


# ---------- двоетапний вхід: /login/2fa ----------

# Брутфорс-захист 2FA: лічильник невдалих кодів на pre_auth-токен (не глобальний
# локдаут акаунта). Після ліміту відмова до кінця вікна pre_auth; новий вхід з
# паролем дає новий токен і свіжий лічильник. in-memory + lock, патерн app_apigw._rl.
_TFA_FAILS_LOCK = threading.Lock()
_TFA_FAILS = {}          # токен pre_auth -> [fails, exp вікна]
_TFA_FAIL_LIMIT = 5


def _pre_auth_exp(req: Request) -> float:
    """exp із підписаного pre_auth-токена; викликати лише після pre_auth_ok()."""
    try:
        payload, _sig = req.cookies.get(PRE_AUTH, "").rsplit(".", 1)
        return float(json.loads(base64.urlsafe_b64decode(payload)).get("exp", 0))
    except Exception:
        return 0.0


def _tfa_fails_get(tok: str, exp: float) -> int:
    """Лічильник невдач токена; 0, якщо запису немає або вікно вже минуло."""
    with _TFA_FAILS_LOCK:
        st = _TFA_FAILS.get(tok)
        if not st or st[1] != exp or st[1] <= time.time():
            return 0
        return st[0]


def _tfa_fails_hit(tok: str, exp: float) -> int:
    """Зареєструвати невдалу спробу; повернути нове значення лічильника."""
    with _TFA_FAILS_LOCK:
        st = _TFA_FAILS.get(tok)
        if not st or st[1] != exp or st[1] <= time.time():
            st = [0, exp]
            _TFA_FAILS[tok] = st
            if len(_TFA_FAILS) > 500:  # прибирання прострочених вікон (in-place)
                now = time.time()
                for k in [k for k, v in _TFA_FAILS.items() if v[1] <= now]:
                    _TFA_FAILS.pop(k, None)
        st[0] += 1
        return st[0]


def _tfa_fails_reset(tok: str) -> None:
    """Успіх — лічильник вікна скинуто (токен разом із cookie видаляється)."""
    with _TFA_FAILS_LOCK:
        _TFA_FAILS.pop(tok, None)


def _tfa_login_page(err: str = "") -> HTMLResponse:
    from common import CSS
    msg_key = "admin.tfa_locked" if err == "lock" else "admin.code_err2"
    banner = f"<p class='err'>{e(_i18n.tr(msg_key))}</p>" if err else ""
    return HTMLResponse(
        "<!doctype html><html lang='" + _i18n._user_lang() + "'" + _i18n.dir_attr()
        + "><head><meta charset='utf-8'><title>LocalHub · 2FA</title>"
        f"<style>{CSS}</style></head><body><div style='max-width:360px;margin:16vh auto' class='card'>"
        "<h1>LocalHub</h1><p class='sub'>" + e(_i18n.tr("admin.tfa_sub")) + "</p>"
        + banner +
        "<form method='post' action='/login/2fa'>"
        f"<input name='code' placeholder='{e(_i18n.tr('admin.ph_code_rec'))}' "
        "style='width:100%' required autofocus autocomplete='one-time-code'>"
        f"<br><br><button style='width:100%'>{e(_i18n.tr('ui.confirm'))}</button></form>"
        f"<p class='mut' style='font-size:12px'>{e(_i18n.tr('admin.tfa_login_note'))}</p>"
        "</div></body></html>")


@router.get("/login/2fa", response_class=HTMLResponse)
def tfa_login_form(req: Request):
    a = load_auth()
    if not a.get("totp_enabled") or not pre_auth_ok(req):
        return RedirectResponse("/login", 303)
    return _tfa_login_page(req.query_params.get("err", ""))


@router.post("/login/2fa")
def tfa_login(req: Request, code: str = Form("")):
    a = load_auth()
    if not a.get("totp_enabled") or not pre_auth_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    tok = req.cookies.get(PRE_AUTH, "")
    exp = _pre_auth_exp(req)
    if _tfa_fails_get(tok, exp) >= _TFA_FAIL_LIMIT:
        audit("2fa_lock")
        return RedirectResponse("/login/2fa?err=lock", 303)
    ok = totp_check(a.get("totp_secret", ""), code)
    if not ok:
        norm = _recovery_hash(code)
        for h in list(a.get("totp_recovery", [])):
            if hmac.compare_digest(h, norm):
                a["totp_recovery"].remove(h)
                save_auth(a)
                ok = True
                break
    if not ok:
        _tfa_fails_hit(tok, exp)
        audit("2fa_fail")
        return RedirectResponse("/login/2fa?err=1", 303)
    _tfa_fails_reset(tok)
    resp = RedirectResponse("/", 303)
    set_session(resp)
    resp.delete_cookie(PRE_AUTH)
    audit("login_ok")
    return resp
