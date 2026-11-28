#!/usr/bin/env python3
"""LocalHub i18n — локалізація інтерфейсу. Мови: en, zh, hi, es, fr, ar, pt, de, ja, uk."""
import json
from pathlib import Path

DATA = Path(__file__).parent / "data"
LANG_FILE = DATA / "lang.json"
DEFAULT_LANG = "uk"
SUPPORTED = ["uk", "en", "zh", "hi", "es", "fr", "ar", "pt", "de", "ja"]
RTL = {"ar"}  # мови з письмом справа-наліво

# Ключові фрази інтерфейсу. uk — база (джерело правди), решта — переклади.
T = {
    "app.name":        {"uk": "LocalHub", "en": "LocalHub", "zh": "LocalHub", "hi": "LocalHub", "es": "LocalHub", "fr": "LocalHub", "ar": "LocalHub", "pt": "LocalHub", "de": "LocalHub", "ja": "LocalHub"},
    "app.server":      {"uk": "сервер", "en": "server", "zh": "服务器", "hi": "सर्वर", "es": "servidor", "fr": "serveur", "ar": "الخادم", "pt": "servidor", "de": "Server", "ja": "サーバー"},
    "nav.dash":        {"uk": "Дашборд", "en": "Dashboard", "zh": "仪表板", "hi": "डैशबोर्ड", "es": "Panel", "fr": "Tableau de bord", "ar": "لوحة القيادة", "pt": "Painel", "de": "Dashboard", "ja": "ダッシュボード"},
    "nav.models":      {"uk": "Моделі", "en": "Models", "zh": "模型", "hi": "मॉडल", "es": "Modelos", "fr": "Modèles", "ar": "النماذج", "pt": "Modelos", "de": "Modelle", "ja": "モデル"},
    "nav.datasets":    {"uk": "Датасети", "en": "Datasets", "zh": "数据集", "hi": "डेटासेट", "es": "Datasets", "fr": "Jeux de données", "ar": "مجموعات البيانات", "pt": "Datasets", "de": "Datasets", "ja": "データセット"},
    "nav.services":    {"uk": "Сервіси", "en": "Services", "zh": "服务", "hi": "सेवाएँ", "es": "Servicios", "fr": "Services", "ar": "الخدمات", "pt": "Serviços", "de": "Dienste", "ja": "サービス"},
    "nav.install":     {"uk": "Встановлення", "en": "Install", "zh": "安装", "hi": "इंस्टॉल", "es": "Instalar", "fr": "Installation", "ar": "تثبيت", "pt": "Instalar", "de": "Installation", "ja": "インストール"},
    "nav.keys":        {"uk": "SSH-ключі", "en": "SSH keys", "zh": "SSH 密钥", "hi": "SSH कुंजियाँ", "es": "Claves SSH", "fr": "Clés SSH", "ar": "مفاتيح SSH", "pt": "Chaves SSH", "de": "SSH-Schlüssel", "ja": "SSH キー"},
    "nav.security":    {"uk": "Безпека", "en": "Security", "zh": "安全", "hi": "सुरक्षा", "es": "Seguridad", "fr": "Sécurité", "ar": "الأمان", "pt": "Segurança", "de": "Sicherheit", "ja": "セキュリティ"},
    "nav.audit":       {"uk": "Аудит", "en": "Audit", "zh": "审计", "hi": "ऑडिट", "es": "Auditoría", "fr": "Audit", "ar": "التدقيق", "pt": "Auditoria", "de": "Audit", "ja": "監査"},
    "nav.settings":    {"uk": "Налаштування", "en": "Settings", "zh": "设置", "hi": "सेटिंग्स", "es": "Ajustes", "fr": "Paramètres", "ar": "الإعدادات", "pt": "Configurações", "de": "Einstellungen", "ja": "設定"},
    "nav.catalog":     {"uk": "Каталог", "en": "Catalog", "zh": "目录", "hi": "कैटलॉग", "es": "Catálogo", "fr": "Catalogue", "ar": "الكتالوج", "pt": "Catálogo", "de": "Katalog", "ja": "カタログ"},
    "nav.bench":       {"uk": "Бенчмарки", "en": "Benchmarks", "zh": "基准测试", "hi": "बेंचमार्क", "es": "Benchmarks", "fr": "Benchmarks", "ar": "اختبارات الأداء", "pt": "Benchmarks", "de": "Benchmarks", "ja": "ベンチマーク"},
    "nav.alerts":      {"uk": "Сповіщення", "en": "Alerts", "zh": "警报", "hi": "अलर्ट", "es": "Alertas", "fr": "Alertes", "ar": "التنبيهات", "pt": "Alertas", "de": "Warnungen", "ja": "アラート"},
    "nav.backup":      {"uk": "Резервні копії", "en": "Backups", "zh": "备份", "hi": "बैकअप", "es": "Copias de seguridad", "fr": "Sauvegardes", "ar": "النسخ الاحتياطية", "pt": "Backups", "de": "Backups", "ja": "バックアップ"},
    "nav.stats":       {"uk": "Статистика", "en": "Statistics", "zh": "统计", "hi": "आंकड़े", "es": "Estadísticas", "fr": "Statistiques", "ar": "الإحصائيات", "pt": "Estatísticas", "de": "Statistik", "ja": "統計"},
    "nav.updates":     {"uk": "Оновлення", "en": "Updates", "zh": "更新", "hi": "अपडेट", "es": "Actualizaciones", "fr": "Mises à jour", "ar": "التحديثات", "pt": "Atualizações", "de": "Updates", "ja": "アップデート"},
    "nav.bots":        {"uk": "Боти/сканери", "en": "Bots/scanners", "zh": "机器人/扫描器", "hi": "बॉट/स्कैनर", "es": "Bots/escáneres", "fr": "Bots/scanners", "ar": "البوتات/الماسحات", "pt": "Bots/scanners", "de": "Bots/Scanner", "ja": "ボット/スキャナー"},
    "nav.panel_updates": {"uk": "Оновлення панелі", "en": "Panel updates", "zh": "面板更新", "hi": "पैनल अपडेट", "es": "Actualizaciones del panel", "fr": "Mises à jour du panneau", "ar": "تحديثات اللوحة", "pt": "Atualizações do painel", "de": "Panel-Updates", "ja": "パネル更新"},
    "nav.uptime": {"uk": "Моніторинг", "en": "Uptime", "zh": "监控", "hi": "अपटाइम", "es": "Monitoreo", "fr": "Supervision", "ar": "المراقبة", "pt": "Monitoramento", "de": "Überwachung", "ja": "監視"},
    "nav.disks": {"uk": "Диски", "en": "Disks", "zh": "磁盘", "hi": "डिस्क", "es": "Discos", "fr": "Disques", "ar": "الأقراص", "pt": "Discos", "de": "Festplatten", "ja": "ディスク"},
    "nav.swap": {"uk": "Swap моделей", "en": "Model swap", "zh": "模型切换", "hi": "मॉडल स्वैप", "es": "Cambio de modelos", "fr": "Swap de modèles", "ar": "تبديل النماذج", "pt": "Troca de modelos", "de": "Modell-Swap", "ja": "モデル切替"},
    "nav.apigw": {"uk": "API-шлюз", "en": "API gateway", "zh": "API网关", "hi": "API गेटवे", "es": "Pasarela API", "fr": "Passerelle API", "ar": "بوابة API", "pt": "Gateway de API", "de": "API-Gateway", "ja": "APIゲートウェイ"},
    "nav.service_updates": {"uk": "Безпечні оновлення", "en": "Safe updates", "zh": "安全更新", "hi": "सुरक्षित अपडेट", "es": "Actualizaciones seguras", "fr": "Mises à jour sûres", "ar": "تحديثات آمنة", "pt": "Atualizações seguras", "de": "Sichere Updates", "ja": "安全な更新"},
    "nav.chat": {"uk": "Чат", "en": "Chat", "zh": "聊天", "hi": "चैट", "es": "Chat", "fr": "Chat", "ar": "الدردشة", "pt": "Chat", "de": "Chat", "ja": "チャット"},
    "nav.rag": {"uk": "База знань", "en": "Knowledge base", "zh": "知识库", "hi": "ज्ञान कोष", "es": "Base de conocimiento", "fr": "Base de connaissances", "ar": "قاعدة المعرفة", "pt": "Base de conhecimento", "de": "Wissensbasis", "ja": "ナレッジベース"},
    "nav.notify": {"uk": "Хаб сповіщень", "en": "Notify hub", "zh": "通知中心", "hi": "सूचना केंद्र", "es": "Centro de avisos", "fr": "Centre de notifications", "ar": "مركز الإشعارات", "pt": "Central de notificações", "de": "Benachrichtigungs-Hub", "ja": "通知ハブ"},
    "nav.usage": {"uk": "Використання", "en": "Usage", "zh": "使用情况", "hi": "उपयोग", "es": "Uso", "fr": "Utilisation", "ar": "الاستخدام", "pt": "Uso", "de": "Verbrauch", "ja": "使用状況"},
    "nav.proxy": {"uk": "Reverse proxy", "en": "Reverse proxy", "zh": "反向代理", "hi": "रिवर्स प्रॉक्सी", "es": "Proxy inverso", "fr": "Proxy inverse", "ar": "وكيل عكسي", "pt": "Proxy reverso", "de": "Reverse-Proxy", "ja": "リバースプロキシ"},
    "nav.users": {"uk": "Користувачі", "en": "Users", "zh": "用户", "hi": "उपयोगकर्ता", "es": "Usuarios", "fr": "Utilisateurs", "ar": "المستخدمون", "pt": "Usuários", "de": "Benutzer", "ja": "ユーザー"},
    "nav.composer": {"uk": "Compose-редактор", "en": "Compose editor", "zh": "Compose 编辑器", "hi": "Compose संपादक", "es": "Editor de Compose", "fr": "Éditeur Compose", "ar": "محرر Compose", "pt": "Editor de Compose", "de": "Compose-Editor", "ja": "Composeエディタ"},
    "nav.pwa": {"uk": "PWA", "en": "PWA", "zh": "PWA 应用", "hi": "PWA ऐप", "es": "PWA", "fr": "PWA", "ar": "تطبيق PWA", "pt": "PWA", "de": "PWA", "ja": "PWAアプリ"},
    "nav.offsite": {"uk": "Оффсайт-бекапи", "en": "Offsite backups", "zh": "异地备份", "hi": "ऑफसाइट बैकअप", "es": "Copias externas", "fr": "Sauvegardes externes", "ar": "النسخ الاحتياطي الخارجي", "pt": "Backups externos", "de": "Externe Backups", "ja": "オフサイトバックアップ"},
    # Додано ШІ-агентом: нові пункти/групи меню та заголовки сторінок (page.*: tab, _title=h1, _sub=підзаголовок, {name} підставляє викликач).
    "nav.console": {"uk": "Консоль", "en": "Console", "zh": "控制台", "hi": "कंसोल", "es": "Consola", "fr": "Console", "ar": "وحدة التحكم", "pt": "Console", "de": "Konsole", "ja": "コンソール"},
    "nav.creds": {"uk": "Паролі сервісів", "en": "Service passwords", "zh": "服务密码", "hi": "सेवाओं के पासवर्ड", "es": "Contraseñas de servicios", "fr": "Mots de passe des services", "ar": "كلمات مرور الخدمات", "pt": "Senhas dos serviços", "de": "Dienst-Passwörter", "ja": "サービスのパスワード"},
    "nav.docker": {"uk": "Docker-керування", "en": "Docker management", "zh": "Docker 管理", "hi": "Docker प्रबंधन", "es": "Gestión de Docker", "fr": "Gestion Docker", "ar": "إدارة Docker", "pt": "Gestão do Docker", "de": "Docker-Verwaltung", "ja": "Docker 管理"},
    "nav.menu": {"uk": "Усі розділи", "en": "All sections", "zh": "全部栏目", "hi": "सभी अनुभाग", "es": "Todas las secciones", "fr": "Toutes les sections", "ar": "جميع الأقسام", "pt": "Todas as seções", "de": "Alle Bereiche", "ja": "すべてのセクション"},
    "nav.genlog": {"uk": "Журнал генерацій", "en": "Generation log", "zh": "生成日志", "hi": "जनरेशन लॉग", "es": "Registro de generaciones", "fr": "Journal des générations", "ar": "سجل التوليد", "pt": "Registro de gerações", "de": "Generierungsprotokoll", "ja": "生成ログ"},
    "nav.more": {"uk": "Ще", "en": "More", "zh": "更多", "hi": "और", "es": "Más", "fr": "Plus", "ar": "المزيد", "pt": "Mais", "de": "Mehr", "ja": "その他"},
    "nav.group_main": {"uk": "Головне", "en": "Main", "zh": "主要", "hi": "मुख्य", "es": "Principal", "fr": "Principal", "ar": "الرئيسية", "pt": "Principal", "de": "Allgemein", "ja": "メイン"},
    "nav.group_ai": {"uk": "ШІ-стек", "en": "AI stack", "zh": "AI 栈", "hi": "AI स्टैक", "es": "Stack de IA", "fr": "Stack IA", "ar": "حزمة الذكاء الاصطناعي", "pt": "Stack de IA", "de": "KI-Stack", "ja": "AIスタック"},
    "nav.group_data": {"uk": "Оновлення і дані", "en": "Updates and data", "zh": "更新与数据", "hi": "अपडेट और डेटा", "es": "Actualizaciones y datos", "fr": "Mises à jour et données", "ar": "التحديثات والبيانات", "pt": "Atualizações e dados", "de": "Updates und Daten", "ja": "更新とデータ"},
    "nav.group_access": {"uk": "Доступ і безпека", "en": "Access and security", "zh": "访问与安全", "hi": "एक्सेस और सुरक्षा", "es": "Acceso y seguridad", "fr": "Accès et sécurité", "ar": "الوصول والأمان", "pt": "Acesso e segurança", "de": "Zugriff und Sicherheit", "ja": "アクセスとセキュリティ"},
    "nav.group_infra": {"uk": "Інфраструктура", "en": "Infrastructure", "zh": "基础设施", "hi": "इंफ्रास्ट्रक्चर", "es": "Infraestructura", "fr": "Infrastructure", "ar": "البنية التحتية", "pt": "Infraestrutura", "de": "Infrastruktur", "ja": "インフラ"},
    "nav.group_panel": {"uk": "Панель", "en": "Panel", "zh": "面板", "hi": "पैनल", "es": "Panel", "fr": "Panneau", "ar": "اللوحة", "pt": "Painel", "de": "Panel", "ja": "パネル"},
    "page.console": {"uk": "Консоль", "en": "Console", "zh": "控制台", "hi": "कंसोल", "es": "Consola", "fr": "Console", "ar": "وحدة التحكم", "pt": "Console", "de": "Konsole", "ja": "コンソール"},
    "page.console_title": {"uk": "Консоль сервера", "en": "Server console", "zh": "服务器控制台", "hi": "सर्वर कंसोल", "es": "Consola del servidor", "fr": "Console du serveur", "ar": "وحدة تحكم الخادم", "pt": "Console do servidor", "de": "Server-Konsole", "ja": "サーバーコンソール"},
    "page.console_sub": {"uk": "Безпечні команди з білого списку — щоб не переключати мишку. Кожен виклик пишеться в аудит.", "en": "Safe allow-listed commands — so you don't have to reach for the mouse. Every call is written to the audit log.", "zh": "白名单安全命令——免得为了小事去够鼠标。每次调用都会写入审计日志。", "hi": "अनुमत-सूची की सुरक्षित कमांड — ताकि छोटे-मोटे कामों के लिए माउस तक न जाना पड़े। हर कॉल ऑडिट में दर्ज होती है।", "es": "Comandos seguros de la lista blanca — para no cambiar de ventana por cada detalle. Cada llamada se registra en la auditoría.", "fr": "Commandes sûres de la liste blanche — pour ne pas courir après la souris. Chaque appel est consigné dans l'audit.", "ar": "أوامر آمنة من القائمة المسموحة — حتى لا تضطر إلى التنقل بالماوس. تُسجَّل كل عملية في التدقيق.", "pt": "Comandos seguros da lista branca — para não trocar de janela por cada detalhe. Cada chamada é registrada na auditoria.", "de": "Sichere Befehle aus der Whitelist — ohne ständigen Griff zur Maus. Jeder Aufruf wird auditiert.", "ja": "許可リストの安全なコマンド — マウスに手を伸ばさずに済みます。実行はすべて監査ログに記録されます。"},
    "page.creds": {"uk": "Паролі", "en": "Passwords", "zh": "密码", "hi": "पासवर्ड", "es": "Contraseñas", "fr": "Mots de passe", "ar": "كلمات المرور", "pt": "Senhas", "de": "Passwörter", "ja": "パスワード"},
    "page.creds_title": {"uk": "Паролі сервісів", "en": "Service passwords", "zh": "服务密码", "hi": "सेवाओं के पासवर्ड", "es": "Contraseñas de servicios", "fr": "Mots de passe des services", "ar": "كلمات مرور الخدمات", "pt": "Senhas dos serviços", "de": "Dienst-Passwörter", "ja": "サービスのパスワード"},
    "page.creds_sub": {"uk": "Облікові дані адмінських акаунтів selfhosted-сервісів — щоб не лізти в консоль.", "en": "Admin credentials of self-hosted services — so you don't have to dig in the console.", "zh": "自托管服务的管理员账户凭据——免得去开控制台。", "hi": "सेल्फ-होस्टेड सेवाओं के एडमिन खातों के क्रेडेंशियल — ताकि कंसोल में न झाँकना पड़े।", "es": "Credenciales de las cuentas de administración de servicios autoalojados — para no tener que entrar en la consola.", "fr": "Identifiants des comptes admin des services auto-hébergés — pour éviter de passer par la console.", "ar": "بيانات اعتماد حسابات المدير للخدمات المستضافة ذاتيًا — حتى لا تضطر إلى فتح وحدة التحكم.", "pt": "Credenciais das contas de administração dos serviços self-hosted — para não precisar abrir o console.", "de": "Zugangsdaten der Admin-Konten selbst gehosteter Dienste — damit Sie nicht in die Konsole müssen.", "ja": "セルフホストサービスの管理者アカウントの認証情報 — コンソールを開かずに済みます。"},
    "page.docker": {"uk": "Docker", "en": "Docker", "zh": "Docker", "hi": "Docker", "es": "Docker", "fr": "Docker", "ar": "Docker", "pt": "Docker", "de": "Docker", "ja": "Docker"},
    "page.docker_title": {"uk": "Docker — повне керування", "en": "Docker — full management", "zh": "Docker — 完整管理", "hi": "Docker — पूर्ण प्रबंधन", "es": "Docker — gestión completa", "fr": "Docker — gestion complète", "ar": "Docker — إدارة كاملة", "pt": "Docker — gestão completa", "de": "Docker — vollständige Verwaltung", "ja": "Docker — 完全管理"},
    "page.docker_sub": {"uk": "Усі контейнери/образи/томи (не лише білий список). ⭐ — сервіси з дашборда.", "en": "All containers/images/volumes (not just the whitelist). ⭐ — services from the dashboard.", "zh": "全部容器/镜像/卷（不只是白名单）。⭐ — 来自仪表板的服务。", "hi": "सभी कंटेनर/इमेज/वॉल्यूम (केवल व्हाइटलिस्ट नहीं)। ⭐ — डैशबोर्ड की सेवाएँ।", "es": "Todos los contenedores/imágenes/volúmenes (no solo la lista blanca). ⭐ — servicios del panel.", "fr": "Tous les conteneurs/images/volumes (pas seulement la liste blanche). ⭐ — services du tableau de bord.", "ar": "جميع الحاويات/الصور/الأحجام (ليس القائمة المسموحة فقط). ⭐ — خدمات من لوحة القيادة.", "pt": "Todos os contêineres/imagens/volumes (não apenas a lista branca). ⭐ — serviços do painel.", "de": "Alle Container/Images/Volumes (nicht nur die Whitelist). ⭐ — Dienste aus dem Dashboard.", "ja": "すべてのコンテナ/イメージ/ボリューム（ホワイトリスト以外も）。⭐ — ダッシュボードのサービス。"},
    "page.docker_logs": {"uk": "Логи {name}", "en": "Logs {name}", "zh": "日志 {name}", "hi": "लॉग {name}", "es": "Registros {name}", "fr": "Journaux {name}", "ar": "السجلات {name}", "pt": "Logs {name}", "de": "Logs {name}", "ja": "ログ {name}"},
    "page.docker_logs_title": {"uk": "Логи: {name}", "en": "Logs: {name}", "zh": "日志：{name}", "hi": "लॉग: {name}", "es": "Registros: {name}", "fr": "Journaux : {name}", "ar": "السجلات: {name}", "pt": "Logs: {name}", "de": "Logs: {name}", "ja": "ログ: {name}"},
    "page.menu": {"uk": "Меню", "en": "Menu", "zh": "菜单", "hi": "मेनू", "es": "Menú", "fr": "Menu", "ar": "القائمة", "pt": "Menu", "de": "Menü", "ja": "メニュー"},
    "page.menu_title": {"uk": "Усі розділи", "en": "All sections", "zh": "全部栏目", "hi": "सभी अनुभाग", "es": "Todas las secciones", "fr": "Toutes les sections", "ar": "جميع الأقسام", "pt": "Todas as seções", "de": "Alle Bereiche", "ja": "すべてのセクション"},
    "page.menu_sub": {"uk": "Повне меню панелі — великі кнопки для телефона", "en": "Full panel menu — large buttons for the phone", "zh": "完整面板菜单 — 手机用的大按钮", "hi": "पैनल का पूरा मेनू — फ़ोन के लिए बड़े बटन", "es": "Menú completo del panel — botones grandes para el teléfono", "fr": "Menu complet du panneau — gros boutons pour le téléphone", "ar": "القائمة الكاملة للوحة — أزرار كبيرة للهاتف", "pt": "Menu completo do painel — botões grandes para o celular", "de": "Vollständiges Panel-Menü — große Schaltflächen fürs Smartphone", "ja": "パネルの全メニュー — スマホ向けの大きいボタン"},
    "page.genlog": {"uk": "Журнал генерацій", "en": "Generation log", "zh": "生成日志", "hi": "जनरेशन लॉग", "es": "Registro de generaciones", "fr": "Journal des générations", "ar": "سجل التوليد", "pt": "Registro de gerações", "de": "Generierungsprotokoll", "ja": "生成ログ"},
    "page.genlog_title": {"uk": "Журнал генерацій", "en": "Generation log", "zh": "生成日志", "hi": "जनरेशन लॉग", "es": "Registro de generaciones", "fr": "Journal des générations", "ar": "سجل التوليد", "pt": "Registro de gerações", "de": "Generierungsprotokoll", "ja": "生成ログ"},
    "page.genlog_sub": {"uk": "Ollama не тримає історію запитів — тому її витягнуто з журналу сервісу (journalctl): хто, коли, модель, токени і швидкість.", "en": "Ollama doesn't keep request history — so it was extracted from the service log (journalctl): who, when, model, tokens and speed.", "zh": "Ollama 不保存请求历史——因此从服务日志（journalctl）中提取：谁、何时、模型、令牌和速度。", "hi": "Ollama अनुरोध इतिहास नहीं रखता — इसलिए इसे सेवा लॉग (journalctl) से निकाला गया: कौन, कब, मॉडल, टोकन और गति।", "es": "Ollama no guarda el historial de solicitudes — por eso se extrae del registro del servicio (journalctl): quién, cuándo, modelo, tokens y velocidad.", "fr": "Ollama ne conserve pas l'historique des requêtes — il est donc extrait du journal du service (journalctl) : qui, quand, modèle, jetons et vitesse.", "ar": "لا يحتفظ Ollama بسجل الطلبات — لذلك استُخرج من سجل الخدمة (journalctl): من، متى، النموذج، الرموز والسرعة.", "pt": "O Ollama não guarda o histórico de requisições — por isso foi extraído do log do serviço (journalctl): quem, quando, modelo, tokens e velocidade.", "de": "Ollama speichert keinen Anfragen-Verlauf — er wird daher aus dem Dienst-Log (journalctl) extrahiert: wer, wann, Modell, Tokens und Geschwindigkeit.", "ja": "Ollama はリクエスト履歴を保持しません — そのためサービスログ（journalctl）から抽出しました：誰が、いつ、モデル、トークン数と速度。"},
    "/bench":          {"uk": "Бенчмарки", "en": "Benchmarks"},
    "/alerts":         {"uk": "Сповіщення", "en": "Alerts"},
    "login.title":     {"uk": "Вхід на сервер", "en": "Server sign-in", "zh": "服务器登录", "hi": "सर्वर में लॉगिन", "es": "Acceso al servidor", "fr": "Connexion au serveur", "ar": "تسجيل الدخول إلى الخادم", "pt": "Acesso ao servidor", "de": "Server-Anmeldung", "ja": "サーバーログイン"},
    "login.password":  {"uk": "Пароль", "en": "Password", "zh": "密码", "hi": "पासवर्ड", "es": "Contraseña", "fr": "Mot de passe", "ar": "كلمة المرور", "pt": "Senha", "de": "Passwort", "ja": "パスワード"},
    "login.enter":     {"uk": "Увійти", "en": "Sign in", "zh": "登录", "hi": "लॉगिन करें", "es": "Entrar", "fr": "Connexion", "ar": "تسجيل الدخول", "pt": "Entrar", "de": "Anmelden", "ja": "ログイン"},
    "login.2fa":       {"uk": "Код 2FA", "en": "2FA code", "zh": "双因子验证码", "hi": "2FA कोड", "es": "Código 2FA", "fr": "Code 2FA", "ar": "رمز التحقق", "pt": "Código 2FA", "de": "2FA-Code", "ja": "2FAコード"},
    "common.save":     {"uk": "Зберегти", "en": "Save", "zh": "保存", "hi": "सहेजें", "es": "Guardar", "fr": "Enregistrer", "ar": "حفظ", "pt": "Salvar", "de": "Speichern", "ja": "保存"},
    "common.delete":   {"uk": "Видалити", "en": "Delete", "zh": "删除", "hi": "हटाएँ", "es": "Eliminar", "fr": "Supprimer", "ar": "حذف", "pt": "Excluir", "de": "Löschen", "ja": "削除"},
    "common.add":      {"uk": "Додати", "en": "Add", "zh": "添加", "hi": "जोड़ें", "es": "Añadir", "fr": "Ajouter", "ar": "إضافة", "pt": "Adicionar", "de": "Hinzufügen", "ja": "追加"},
    "common.cancel":   {"uk": "Скасувати", "en": "Cancel", "zh": "取消", "hi": "रद्द करें", "es": "Cancelar", "fr": "Annuler", "ar": "إلغاء", "pt": "Cancelar", "de": "Abbrechen", "ja": "キャンセル"},
    "common.exit":     {"uk": "Вийти", "en": "Sign out", "zh": "退出", "hi": "साइन आउट", "es": "Salir", "fr": "Déconnexion", "ar": "خروج", "pt": "Sair", "de": "Abmelden", "ja": "ログアウト"},
    "common.lang":     {"uk": "Мова", "en": "Language", "zh": "语言", "hi": "भाषा", "es": "Idioma", "fr": "Langue", "ar": "اللغة", "pt": "Idioma", "de": "Sprache", "ja": "言語"},
    "app.lan_note":    {"uk": "Захищена LAN-панель.<br>Всі дії записуються в аудит.", "en": "Protected LAN panel.<br>All actions are audited.", "zh": "受保护的局域网面板。<br>所有操作都会被审计。", "hi": "सुरक्षित LAN पैनल।<br>सभी क्रियाएँ ऑडिट होती हैं।", "es": "Panel LAN protegido.<br>Todas las acciones se auditan.", "fr": "Panneau LAN protégé.<br>Toutes les actions sont auditées.", "ar": "لوحة محمية للشبكة المحلية.<br>تُسجَّل جميع الإجراءات في التدقيق.", "pt": "Painel LAN protegido.<br>Todas as ações são auditadas.", "de": "Geschütztes LAN-Panel.<br>Alle Aktionen werden auditiert.", "ja": "保護されたLANパネル。<br>すべての操作が監査されます。"},
    "common.up":       {"uk": "працює", "en": "up", "zh": "在线", "hi": "चालू", "es": "activo", "fr": "actif", "ar": "يعمل", "pt": "ativo", "de": "aktiv", "ja": "稼働中"},
    "common.down":     {"uk": "недоступний", "en": "down", "zh": "离线", "hi": "बंद", "es": "caído", "fr": "hors ligne", "ar": "متوقف", "pt": "inativo", "de": "aus", "ja": "停止中"},
}

# статус-бар і попап оновлень (додається блоком, щоб не розтягувати головний словник)
T.update({
    "sb.stable":  {"uk": "стабільна", "en": "stable", "zh": "稳定版", "hi": "स्थिर", "es": "estable", "fr": "stable", "ar": "مستقرة", "pt": "estável", "de": "stabil", "ja": "安定版"},
    "sb.update":  {"uk": "є оновлення", "en": "update available", "zh": "有更新", "hi": "अपडेट उपलब्ध", "es": "hay actualización", "fr": "mise à jour dispo", "ar": "تحديث متاح", "pt": "atualização disponível", "de": "Update verfügbar", "ja": "更新あり"},
    "sb.noverify": {"uk": "перевірка ще не проводилась", "en": "not checked yet", "zh": "尚未检查", "hi": "जाँच नहीं हुई", "es": "sin verificación", "fr": "pas encore vérifié", "ar": "لم يتم التحقق", "pt": "não verificado", "de": "noch nicht geprüft", "ja": "未確認"},
    "upd.title":  {"uk": "Доступне оновлення панелі", "en": "Panel update available", "zh": "面板有可用更新", "hi": "पैनल अपडेट उपलब्ध", "es": "Actualización del panel disponible", "fr": "Mise à jour du panneau disponible", "ar": "يتوفر تحديث للوحة", "pt": "Atualização do painel disponível", "de": "Panel-Update verfügbar", "ja": "パネルの更新があります"},
    "upd.q":      {"uk": "Знайдено {tag}. Оновити зараз?", "en": "Found {tag}. Update now?", "zh": "发现 {tag}。立即更新？", "hi": "{tag} मिला। अभी अपडेट करें?", "es": "Se encontró {tag}. ¿Actualizar ahora?", "fr": "{tag} trouvé. Mettre à jour maintenant ?", "ar": "تم العثور على {tag}. التحديث الآن؟", "pt": "Encontrado {tag}. Atualizar agora?", "de": "{tag} gefunden. Jetzt aktualisieren?", "ja": "{tag} が見つかりました。今すぐ更新しますか？"},
    "upd.yes":    {"uk": "Оновити", "en": "Update", "zh": "更新", "hi": "अपडेट", "es": "Actualizar", "fr": "Mettre à jour", "ar": "تحديث", "pt": "Atualizar", "de": "Aktualisieren", "ja": "更新"},
    "upd.later":  {"uk": "Пізніше", "en": "Later", "zh": "稍后", "hi": "बाद में", "es": "Más tarde", "fr": "Plus tard", "ar": "لاحقًا", "pt": "Mais tarde", "de": "Später", "ja": "後で"},
})

NAMES = {"uk": "Українська", "en": "English", "zh": "中文", "hi": "हिन्दी", "es": "Español",
         "fr": "Français", "ar": "العربية", "pt": "Português", "de": "Deutsch", "ja": "日本語"}

def _user_lang():
    try:
        return json.loads(LANG_FILE.read_text()).get("lang", DEFAULT_LANG)
    except Exception:
        return DEFAULT_LANG

def set_lang(code):
    if code in SUPPORTED:
        DATA.mkdir(parents=True, exist_ok=True)
        LANG_FILE.write_text(json.dumps({"lang": code}))
        return True
    return False

def tr(key, lang=None):
    lang = lang or _user_lang()
    row = T.get(key)
    if row is None:
        return key
    return row.get(lang) or row["uk"]

def is_rtl(lang=None):
    return (lang or _user_lang()) in RTL
