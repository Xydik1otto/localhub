#!/usr/bin/env python3
"""LocalHub i18n — локалізація інтерфейсу. Мови: en, zh, hi, es, fr, ar, pt, de, ja, uk."""
import json
import os
import tempfile
import threading
from pathlib import Path

from data_paths import DATA

LANG_FILE = DATA / "lang.json"
_LANG_LOCK = threading.RLock()
DEFAULT_LANG = "uk"
SUPPORTED = ["uk", "en", "zh", "hi", "es", "fr", "ar", "pt", "de", "ja"]
RTL = {"ar"}  # мови з письмом справа-наліво

# Ключові фрази інтерфейсу. uk — база (джерело правди), решта — переклади.
T = {
    "app.name":        {"uk": "LocalHub", "en": "LocalHub", "zh": "LocalHub", "hi": "LocalHub", "es": "LocalHub", "fr": "LocalHub", "ar": "LocalHub", "pt": "LocalHub", "de": "LocalHub", "ja": "LocalHub"},
    "app.server":      {"uk": "сервер", "en": "server", "zh": "服务器", "hi": "सर्वर", "es": "servidor", "fr": "serveur", "ar": "الخادم", "pt": "servidor", "de": "Server", "ja": "サーバー"},
    "nav.dash":        {"uk": "Дашборд", "en": "Dashboard", "zh": "仪表板", "hi": "डैशबोर्ड", "es": "Panel", "fr": "Tableau de bord", "ar": "لوحة القيادة", "pt": "Painel", "de": "Dashboard", "ja": "ダッシュボード"},
    "nav.models":      {"uk": "Моделі", "en": "Models", "zh": "模型", "hi": "मॉडल", "es": "Modelos", "fr": "Modèles", "ar": "النماذج", "pt": "Modelos", "de": "Modelle", "ja": "モデル"},
    "nav.datasets":    {"uk": "Датасети", "en": "Datasets", "zh": "数据集", "hi": "डेटासेट", "es": "Datasets", "fr": "Datasets", "ar": "مجموعات البيانات", "pt": "Datasets", "de": "Datasets", "ja": "データセット"},
    "nav.services":    {"uk": "Сервіси", "en": "Services", "zh": "服务", "hi": "सेवाएँ", "es": "Servicios", "fr": "Services", "ar": "الخدمات", "pt": "Serviços", "de": "Dienste", "ja": "サービス"},
    "nav.install":     {"uk": "Встановлення", "en": "Install", "zh": "安装", "hi": "इंस्टॉल", "es": "Instalar", "fr": "Installation", "ar": "تثبيت", "pt": "Instalar", "de": "Installation", "ja": "インストール"},
    "nav.keys":        {"uk": "SSH-ключі", "en": "SSH keys", "zh": "SSH 密钥", "hi": "SSH कुंजियाँ", "es": "Claves SSH", "fr": "Clés SSH", "ar": "مفاتيح SSH", "pt": "Chaves SSH", "de": "SSH-Schlüssel", "ja": "SSH キー"},
    "nav.security":    {"uk": "Безпека", "en": "Security", "zh": "安全", "hi": "सुरक्षा", "es": "Seguridad", "fr": "Sécurité", "ar": "الأمان", "pt": "Segurança", "de": "Sicherheit", "ja": "セキュリティ"},
    "nav.audit":       {"uk": "Аудит", "en": "Audit", "zh": "审计", "hi": "ऑडिट", "es": "Auditoría", "fr": "Audit", "ar": "التدقيق", "pt": "Auditoria", "de": "Audit", "ja": "監査"},
    "nav.settings":    {"uk": "Налаштування", "en": "Settings", "zh": "设置", "hi": "सेटिंग्स", "es": "Ajustes", "fr": "Paramètres", "ar": "الإعدادات", "pt": "Configurações", "de": "Einstellungen", "ja": "設定"},
    "nav.catalog":     {"uk": "Каталог", "en": "Catalog", "zh": "目录", "hi": "कैटलॉग", "es": "Catálogo", "fr": "Catalogue", "ar": "الكتالوج", "pt": "Catálogo", "de": "Katalog", "ja": "カタログ"},
    "nav.bench":       {"uk": "Бенчмарки", "en": "Benchmarks", "zh": "基准测试", "hi": "बेंचमार्क", "es": "Benchmarks", "fr": "Benchmarks", "ar": "اختبارات الأداء", "pt": "Benchmarks", "de": "Benchmarks", "ja": "ベンチマーク"},
    "nav.uncensor":    {"uk": "Анцензор", "en": "Uncensor", "zh": "去审查", "hi": "अनसेन्सर्ड", "es": "Sin censura", "fr": "Sans censure", "ar": "بلا رقابة", "pt": "Sem censura", "de": "Ohne Zensur", "ja": "アンセンサード"},
    "nav.qwen":        {"uk": "Qwen-агент", "en": "Qwen agent", "zh": "Qwen 智能体", "hi": "Qwen एजेंट", "es": "Agente Qwen", "fr": "Agent Qwen", "ar": "وكيل Qwen", "pt": "Agente Qwen", "de": "Qwen-Agent", "ja": "Qwenエージェント"},
    "nav.forge":       {"uk": "Коваль", "en": "Forge", "zh": "锻造炉", "hi": "फोर्ज", "es": "Forja", "fr": "Forge", "ar": "السندان", "pt": "Forja", "de": "Schmiede", "ja": "鍛冶場"},
    "nav.storage":     {"uk": "Сховище", "en": "Storage", "zh": "存储", "hi": "स्टोरेज", "es": "Almacenamiento", "fr": "Stockage", "ar": "التخزين", "pt": "Armazenamento", "de": "Speicher", "ja": "ストレージ"},
    "nav.alerts":      {"uk": "Сповіщення", "en": "Alerts", "zh": "警报", "hi": "अलर्ट", "es": "Alertas", "fr": "Alertes", "ar": "التنبيهات", "pt": "Alertas", "de": "Warnungen", "ja": "アラート"},
    "nav.backup":      {"uk": "Резервні копії", "en": "Backups", "zh": "备份", "hi": "बैकअप", "es": "Copias de seguridad", "fr": "Sauvegardes", "ar": "النسخ الاحتياطية", "pt": "Backups", "de": "Backups", "ja": "バックアップ"},
    "nav.stats":       {"uk": "Статистика", "en": "Statistics", "zh": "统计", "hi": "आंकड़े", "es": "Estadísticas", "fr": "Statistiques", "ar": "الإحصائيات", "pt": "Estatísticas", "de": "Statistik", "ja": "統計"},
    "nav.updates":     {"uk": "Оновлення", "en": "Updates", "zh": "更新", "hi": "अपडेट", "es": "Actualizaciones", "fr": "Mises à jour", "ar": "التحديثات", "pt": "Atualizações", "de": "Updates", "ja": "アップデート"},
    "nav.bots":        {"uk": "Боти/сканери", "en": "Bots/scanners", "zh": "机器人/扫描器", "hi": "बॉट/स्कैनर", "es": "Bots/escáneres", "fr": "Bots/scanners", "ar": "البوتات/الماسحات", "pt": "Bots/scanners", "de": "Bots/Scanner", "ja": "ボット/スキャナー"},
    "nav.panel_updates": {"uk": "Оновлення панелі", "en": "Panel updates", "zh": "面板更新", "hi": "पैनल अपडेट", "es": "Actualizaciones del panel", "fr": "Mises à jour du panneau", "ar": "تحديثات اللوحة", "pt": "Atualizações do painel", "de": "Panel-Updates", "ja": "パネル更新"},
    "nav.uptime": {"uk": "Моніторинг", "en": "Uptime", "zh": "监控", "hi": "अपटाइम", "es": "Monitoreo", "fr": "Supervision", "ar": "المراقبة", "pt": "Monitoramento", "de": "Überwachung", "ja": "監視"},
    "nav.disks": {"uk": "Диски", "en": "Disks", "zh": "磁盘", "hi": "डिस्क", "es": "Discos", "fr": "Disques", "ar": "الأقراص", "pt": "Discos", "de": "Festplatten", "ja": "ディスク"},
    "nav.swap": {"uk": "Swap моделей", "en": "Model swap", "zh": "模型切换", "hi": "मॉडल स्वैप", "es": "Cambio de modelos", "fr": "Swap de modèles", "ar": "تبديل النماذج", "pt": "Troca de modelos", "de": "Modell-Swap", "ja": "モデル切替"},
    "nav.apigw": {"uk": "API-шлюз", "en": "API gateway", "zh": "API网关", "hi": "API गेटवे", "es": "Gateway API", "fr": "Passerelle API", "ar": "بوابة API", "pt": "Gateway de API", "de": "API-Gateway", "ja": "APIゲートウェイ"},
    "nav.service_updates": {"uk": "Безпечні оновлення", "en": "Safe updates", "zh": "安全更新", "hi": "सुरक्षित अपडेट", "es": "Actualizaciones seguras", "fr": "Mises à jour sûres", "ar": "تحديثات آمنة", "pt": "Atualizações seguras", "de": "Sichere Updates", "ja": "安全な更新"},
    "nav.chat": {"uk": "Чат", "en": "Chat", "zh": "聊天", "hi": "चैट", "es": "Chat", "fr": "Chat", "ar": "الدردشة", "pt": "Chat", "de": "Chat", "ja": "チャット"},
    "nav.rag": {"uk": "База знань", "en": "Knowledge base", "zh": "知识库", "hi": "ज्ञान कोष", "es": "Base de conocimiento", "fr": "Base de connaissances", "ar": "قاعدة المعرفة", "pt": "Base de conhecimento", "de": "Wissensbasis", "ja": "ナレッジベース"},
    "nav.notify": {"uk": "Хаб сповіщень", "en": "Notification hub", "zh": "通知中心", "hi": "सूचना केंद्र", "es": "Centro de notificaciones", "fr": "Centre de notifications", "ar": "مركز الإشعارات", "pt": "Central de notificações", "de": "Benachrichtigungs-Hub", "ja": "通知ハブ"},
    "nav.usage": {"uk": "Використання", "en": "Usage", "zh": "使用情况", "hi": "उपयोग", "es": "Uso", "fr": "Utilisation", "ar": "الاستخدام", "pt": "Uso", "de": "Verbrauch", "ja": "使用状況"},
    "nav.proxy": {"uk": "Reverse proxy", "en": "Reverse proxy", "zh": "反向代理", "hi": "रिवर्स प्रॉक्सी", "es": "Proxy inverso", "fr": "Proxy inverse", "ar": "وكيل عكسي", "pt": "Proxy reverso", "de": "Reverse-Proxy", "ja": "リバースプロキシ"},
    "nav.users": {"uk": "Користувачі", "en": "Users", "zh": "用户", "hi": "उपयोगकर्ता", "es": "Usuarios", "fr": "Utilisateurs", "ar": "المستخدمون", "pt": "Usuários", "de": "Benutzer", "ja": "ユーザー"},
    "nav.composer": {"uk": "Compose-редактор", "en": "Compose editor", "zh": "Compose 编辑器", "hi": "Compose संपादक", "es": "Editor de Compose", "fr": "Éditeur Compose", "ar": "محرر Compose", "pt": "Editor de Compose", "de": "Compose-Editor", "ja": "Composeエディタ"},
    "nav.pwa": {"uk": "PWA", "en": "PWA", "zh": "PWA 应用", "hi": "PWA ऐप", "es": "PWA", "fr": "PWA", "ar": "تطبيق PWA", "pt": "PWA", "de": "PWA", "ja": "PWAアプリ"},
    "nav.offsite": {"uk": "Оффсайт-бекапи", "en": "Offsite backups", "zh": "异地备份", "hi": "ऑफसाइट बैकअप", "es": "Copias externas", "fr": "Sauvegardes externes", "ar": "النسخ الاحتياطي الخارجي", "pt": "Backups externos", "de": "Externe Backups", "ja": "オフサイトバックアップ"},
    # Нові пункти/групи меню та заголовки сторінок (page.*: tab, _title=h1, _sub=підзаголовок, {name} підставляє викликач).
    "nav.console": {"uk": "Консоль", "en": "Console", "zh": "控制台", "hi": "कंसोल", "es": "Consola", "fr": "Console", "ar": "وحدة التحكم", "pt": "Console", "de": "Konsole", "ja": "コンソール"},
    "nav.creds": {"uk": "Паролі сервісів", "en": "Service passwords", "zh": "服务密码", "hi": "सेवाओं के पासवर्ड", "es": "Contraseñas de servicios", "fr": "Mots de passe des services", "ar": "كلمات مرور الخدمات", "pt": "Senhas dos serviços", "de": "Dienst-Passwörter", "ja": "サービスのパスワード"},
    "nav.docker": {"uk": "Docker-керування", "en": "Docker management", "zh": "Docker 管理", "hi": "Docker प्रबंधन", "es": "Gestión de Docker", "fr": "Gestion Docker", "ar": "إدارة Docker", "pt": "Gestão do Docker", "de": "Docker-Verwaltung", "ja": "Docker 管理"},
    "nav.menu": {"uk": "Усі розділи", "en": "All sections", "zh": "全部栏目", "hi": "सभी अनुभाग", "es": "Todas las secciones", "fr": "Toutes les sections", "ar": "جميع الأقسام", "pt": "Todas as seções", "de": "Alle Bereiche", "ja": "すべてのセクション"},
    "nav.genlog": {"uk": "Журнал генерацій", "en": "Generation log", "zh": "生成日志", "hi": "जनरेशन लॉग", "es": "Registro de generaciones", "fr": "Journal des générations", "ar": "سجل التوليد", "pt": "Registro de gerações", "de": "Generierungsprotokoll", "ja": "生成ログ"},
    "nav.more": {"uk": "Ще", "en": "More", "zh": "更多", "hi": "और", "es": "Más", "fr": "Plus", "ar": "المزيد", "pt": "Mais", "de": "Mehr", "ja": "その他"},
    "nav.group_main": {"uk": "Головне", "en": "Main", "zh": "主要", "hi": "मुख्य", "es": "Principal", "fr": "Principal", "ar": "الرئيسية", "pt": "Principal", "de": "Allgemein", "ja": "メイン"},
    "nav.group_ai": {"uk": "ШІ-стек", "en": "AI stack", "zh": "AI 栈", "hi": "AI स्टैक", "es": "Stack de IA", "fr": "Stack IA", "ar": "حزمة الذكاء الاصطناعي", "pt": "Stack de IA", "de": "KI-Stack", "ja": "AIスタック"},
    "nav.group_ai_models": {"uk": "ШІ · Моделі та дані", "en": "AI · Models and data", "zh": "AI · 模型与数据", "hi": "AI · मॉडल और डेटा", "es": "IA · Modelos y datos", "fr": "IA · Modèles et données", "ar": "الذكاء الاصطناعي · النماذج والبيانات", "pt": "IA · Modelos e dados", "de": "KI · Modelle und Daten", "ja": "AI · モデルとデータ"},
    "nav.group_ai_lab": {"uk": "ШІ · Лабораторія", "en": "AI · Lab", "zh": "AI · 实验室", "hi": "AI · लैब", "es": "IA · Laboratorio", "fr": "IA · Labo", "ar": "الذكاء الاصطناعي · المختبر", "pt": "IA · Laboratório", "de": "KI · Labor", "ja": "AI · ラボ"},
    "nav.group_ai_chat": {"uk": "ШІ · Чат і API", "en": "AI · Chat and API", "zh": "AI · 聊天与 API", "hi": "AI · चैट और API", "es": "IA · Chat y API", "fr": "IA · Chat et API", "ar": "الذكاء الاصطناعي · الدردشة و API", "pt": "IA · Chat e API", "de": "KI · Chat und API", "ja": "AI · チャットと API"},
    "nav.filter": {"uk": "Фільтр розділів…", "en": "Filter sections…", "zh": "筛选栏目…", "hi": "सेक्शन फ़िल्टर…", "es": "Filtrar secciones…", "fr": "Filtrer les sections…", "ar": "تصفية الأقسام…", "pt": "Filtrar seções…", "de": "Bereiche filtern…", "ja": "セクションを検索…"},
    "nav.docs": {"uk": "API-специфікація", "en": "API spec", "zh": "API 规范", "hi": "API विनिर्देश", "es": "Especificación API", "fr": "Spécification API", "ar": "مواصفات API", "pt": "Especificação da API", "de": "API-Spezifikation", "ja": "API仕様"},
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
    "page.docker_sub": {"uk": "Усі контейнери/образи/томи (не лише білий список). «сервіс» — позначка сервісів з дашборда.", "en": "All containers/images/volumes (not just the whitelist). The “service” tag marks services from the dashboard.", "zh": "全部容器/镜像/卷（不只是白名单）。「服务」标签表示来自仪表板的服务。", "hi": "सभी कंटेनर/इमेज/वॉल्यूम (केवल व्हाइटलिस्ट नहीं)। “सेवा” लेबल — डैशबोर्ड की सेवाएँ।", "es": "Todos los contenedores/imágenes/volúmenes (no solo la lista blanca). La etiqueta «servicio» señala los servicios del panel.", "fr": "Tous les conteneurs/images/volumes (pas seulement la liste blanche). L’étiquette « service » désigne les services du tableau de bord.", "ar": "جميع الحاويات/الصور/الأحجام (ليس القائمة المسموحة فقط). وسم «خدمة» يعني خدمات من لوحة القيادة.", "pt": "Todos os contêineres/imagens/volumes (não apenas a lista branca). O rótulo «serviço» marca os serviços do painel.", "de": "Alle Container/Images/Volumes (nicht nur die Whitelist). Die Markierung „Dienst“ bezeichnet Dienste aus dem Dashboard.", "ja": "すべてのコンテナ/イメージ/ボリューム（ホワイトリスト以外も）。「サービス」ラベルはダッシュボードのサービスを示します。"},
    "page.docker_logs": {"uk": "Логи {name}", "en": "Logs {name}", "zh": "日志 {name}", "hi": "लॉग {name}", "es": "Registros {name}", "fr": "Journaux {name}", "ar": "السجلات {name}", "pt": "Logs {name}", "de": "Logs {name}", "ja": "ログ {name}"},
    "page.docker_logs_title": {"uk": "Логи: {name}", "en": "Logs: {name}", "zh": "日志：{name}", "hi": "लॉग: {name}", "es": "Registros: {name}", "fr": "Journaux : {name}", "ar": "السجلات: {name}", "pt": "Logs: {name}", "de": "Logs: {name}", "ja": "ログ：{name}"},
    "page.menu": {"uk": "Меню", "en": "Menu", "zh": "菜单", "hi": "मेनू", "es": "Menú", "fr": "Menu", "ar": "القائمة", "pt": "Menu", "de": "Menü", "ja": "メニュー"},
    "page.menu_title": {"uk": "Усі розділи", "en": "All sections", "zh": "全部栏目", "hi": "सभी अनुभाग", "es": "Todas las secciones", "fr": "Toutes les sections", "ar": "جميع الأقسام", "pt": "Todas as seções", "de": "Alle Bereiche", "ja": "すべてのセクション"},
    "page.menu_sub": {"uk": "Повне меню панелі — великі кнопки для телефона", "en": "Full panel menu — large buttons for the phone", "zh": "完整面板菜单 — 手机用的大按钮", "hi": "पैनल का पूरा मेनू — फ़ोन के लिए बड़े बटन", "es": "Menú completo del panel — botones grandes para el teléfono", "fr": "Menu complet du panneau — gros boutons pour le téléphone", "ar": "القائمة الكاملة للوحة — أزرار كبيرة للهاتف", "pt": "Menu completo do painel — botões grandes para o celular", "de": "Vollständiges Panel-Menü — große Schaltflächen fürs Smartphone", "ja": "パネルの全メニュー — スマホ向けの大きいボタン"},
    "page.genlog": {"uk": "Журнал генерацій", "en": "Generation log", "zh": "生成日志", "hi": "जनरेशन लॉग", "es": "Registro de generaciones", "fr": "Journal des générations", "ar": "سجل التوليد", "pt": "Registro de gerações", "de": "Generierungsprotokoll", "ja": "生成ログ"},
    "page.genlog_title": {"uk": "Журнал генерацій", "en": "Generation log", "zh": "生成日志", "hi": "जनरेशन लॉग", "es": "Registro de generaciones", "fr": "Journal des générations", "ar": "سجل التوليد", "pt": "Registro de gerações", "de": "Generierungsprotokoll", "ja": "生成ログ"},
    "page.genlog_sub": {"uk": "Ollama не тримає історію запитів — тому її витягнуто з журналу сервісу (journalctl): хто, коли, модель, токени і швидкість.", "en": "Ollama doesn't keep request history — so it was extracted from the service log (journalctl): who, when, model, tokens and speed.", "zh": "Ollama 不保存请求历史——因此从服务日志（journalctl）中提取：谁、何时、模型、令牌和速度。", "hi": "Ollama अनुरोध इतिहास नहीं रखता — इसलिए इसे सेवा लॉग (journalctl) से निकाला गया: कौन, कब, मॉडल, टोकन और गति।", "es": "Ollama no guarda el historial de solicitudes — por eso se extrae del registro del servicio (journalctl): quién, cuándo, modelo, tokens y velocidad.", "fr": "Ollama ne conserve pas l'historique des requêtes — il est donc extrait du journal du service (journalctl) : qui, quand, modèle, jetons et vitesse.", "ar": "لا يحتفظ Ollama بسجل الطلبات — لذلك استُخرج من سجل الخدمة (journalctl): من، متى، النموذج، الرموز والسرعة.", "pt": "O Ollama não guarda o histórico de requisições — por isso foi extraído do log do serviço (journalctl): quem, quando, modelo, tokens e velocidade.", "de": "Ollama speichert keinen Anfragen-Verlauf — er wird daher aus dem Dienst-Log (journalctl) extrahiert: wer, wann, Modell, Tokens und Geschwindigkeit.", "ja": "Ollama はリクエスト履歴を保持しません — そのためサービスログ（journalctl）から抽出しました：誰が、いつ、モデル、トークン数と速度。"},
    "/bench": {"uk": "Бенчмарки", "en": "Benchmarks", "zh": "基准测试", "hi": "बेंचमार्क", "es": "Benchmarks", "fr": "Benchmarks", "ar": "اختبارات الأداء", "pt": "Benchmarks", "de": "Benchmarks", "ja": "ベンチマーク"},
    "/alerts": {"uk": "Сповіщення", "en": "Alerts", "zh": "警报", "hi": "अलर्ट", "es": "Alertas", "fr": "Alertes", "ar": "التنبيهات", "pt": "Alertas", "de": "Warnungen", "ja": "アラート"},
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

# баг-репорти (сторінка /bugs: меню, форма, список, статуси, кнопки)
T.update({
    "nav.bugs":        {"uk": "Баг-репорти", "en": "Bug reports", "zh": "错误报告", "hi": "बग रिपोर्ट", "es": "Informes de errores", "fr": "Rapports de bogues", "ar": "تقارير الأخطاء", "pt": "Relatórios de erros", "de": "Fehlerberichte", "ja": "バグ報告"},
    "/bugs":           {"uk": "Баг-репорти", "en": "Bug reports", "zh": "错误报告", "hi": "बग रिपोर्ट", "es": "Informes de errores", "fr": "Rapports de bogues", "ar": "تقارير الأخطاء", "pt": "Relatórios de erros", "de": "Fehlerberichte", "ja": "バグ報告"},
    "bugs.title":      {"uk": "Баг-репорти", "en": "Bug reports", "zh": "错误报告", "hi": "बग रिपोर्ट", "es": "Informes de errores", "fr": "Rapports de bogues", "ar": "تقارير الأخطاء", "pt": "Relatórios de erros", "de": "Fehlerberichte", "ja": "バグ報告"},
    "bugs.sub":        {"uk": "Звіти про проблеми та ідеї: збережіть локально або передайте на GitHub одним кліком.", "en": "Reports of problems and ideas: save locally or hand over to GitHub in one click.", "zh": "问题和想法的报告：保存在本地，或一键提交到 GitHub。", "hi": "समस्याओं और विचारों की रिपोर्ट: लोकल सेव करें या एक क्लिक में GitHub पर भेजें।", "es": "Informes de problemas e ideas: guárdelos localmente o páselos a GitHub con un clic.", "fr": "Signalements de problèmes et d'idées : enregistrez-les localement ou transmettez-les à GitHub en un clic.", "ar": "تقارير المشكلات والأفكار: احفظها محليًا أو أرسلها إلى GitHub بنقرة واحدة.", "pt": "Relatórios de problemas e ideias: guarde localmente ou envie para o GitHub com um clique.", "de": "Meldungen zu Problemen und Ideen: lokal sichern oder mit einem Klick an GitHub übergeben.", "ja": "問題やアイデアの報告：ローカルに保存するか、ワンクリックで GitHub へ渡せます。"},
    "bugs.hint":       {"uk": "Знайшли проблему або маєте ідею? Опишіть у формі нижче; перед тим як писати — гляньте наявні issues і правила:", "en": "Found a problem or have an idea? Describe it in the form below; before writing, check existing issues and the rules:", "zh": "发现了问题或有想法？请在下方表单中描述；写之前请先查看已有 issue 和规则：", "hi": "कोई समस्या मिली या कोई विचार है? नीचे फ़ॉर्म में लिखें; लिखने से पहले मौजूदा issue और नियम देख लें:", "es": "¿Encontró un problema o tiene una idea? Descríbalo en el formulario; antes de escribir, revise los issues existentes y las reglas:", "fr": "Un problème trouvé ou une idée ? Décrivez-le dans le formulaire ci-dessous ; avant d'écrire, consultez les issues existantes et les règles :", "ar": "وجدت مشكلة أو لديك فكرة؟ صِفها في النموذج أدناه؛ وقبل الكتابة تحقق من المشكلات القائمة والقواعد:", "pt": "Encontrou um problema ou tem uma ideia? Descreva no formulário abaixo; antes de escrever, veja os issues existentes e as regras:", "de": "Problem gefunden oder eine Idee? Beschreiben Sie es im Formular unten; vorher bitte vorhandene Issues und die Regeln ansehen:", "ja": "問題を見つけたか、アイデアがありますか？下のフォームに記入してください。書く前に既存の issue とルールを確認してください："},
    "bugs.link_issues":  {"uk": "усі issues", "en": "all issues", "zh": "全部 issue", "hi": "सभी issue", "es": "todos los issues", "fr": "toutes les issues", "ar": "كل المشكلات", "pt": "todos os issues", "de": "alle Issues", "ja": "すべての issue"},
    "bugs.link_contrib": {"uk": "Contributing (README)", "en": "Contributing (README)", "zh": "Contributing（README）", "hi": "Contributing (README)", "es": "Contributing (README)", "fr": "Contributing (README)", "ar": "Contributing (README)", "pt": "Contributing (README)", "de": "Contributing (README)", "ja": "Contributing（README）"},
    "bugs.form_h2":    {"uk": "Новий звіт", "en": "New report", "zh": "新报告", "hi": "नई रिपोर्ट", "es": "Nuevo informe", "fr": "Nouveau signalement", "ar": "تقرير جديد", "pt": "Novo relatório", "de": "Neue Meldung", "ja": "新しい報告"},
    "bugs.f_title":    {"uk": "Заголовок", "en": "Title", "zh": "标题", "hi": "शीर्षक", "es": "Título", "fr": "Titre", "ar": "العنوان", "pt": "Título", "de": "Titel", "ja": "タイトル"},
    "bugs.f_body":     {"uk": "Опис", "en": "Description", "zh": "描述", "hi": "विवरण", "es": "Descripción", "fr": "Description", "ar": "الوصف", "pt": "Descrição", "de": "Beschreibung", "ja": "説明"},
    "bugs.f_kind":     {"uk": "Тип", "en": "Type", "zh": "类型", "hi": "प्रकार", "es": "Tipo", "fr": "Type", "ar": "النوع", "pt": "Tipo", "de": "Art", "ja": "種類"},
    "bugs.f_version":  {"uk": "Версія панелі", "en": "Panel version", "zh": "面板版本", "hi": "पैनल संस्करण", "es": "Versión del panel", "fr": "Version du panneau", "ar": "إصدار اللوحة", "pt": "Versão do painel", "de": "Panel-Version", "ja": "パネルのバージョン"},
    "bugs.f_platform": {"uk": "Платформа", "en": "Platform", "zh": "平台", "hi": "प्लेटफ़ॉर्म", "es": "Plataforma", "fr": "Plateforme", "ar": "المنصة", "pt": "Plataforma", "de": "Plattform", "ja": "プラットフォーム"},
    "bugs.f_context":  {"uk": "Лог-контекст (необов'язково)", "en": "Log context (optional)", "zh": "日志上下文（可选）", "hi": "लॉग संदर्भ (वैकल्पिक)", "es": "Contexto de registros (opcional)", "fr": "Contexte des journaux (facultatif)", "ar": "سياق السجلات (اختياري)", "pt": "Contexto de logs (opcional)", "de": "Log-Kontext (optional)", "ja": "ログの文脈（任意）"},
    "bugs.f_submit":   {"uk": "Зберегти звіт", "en": "Save report", "zh": "保存报告", "hi": "रिपोर्ट सेव करें", "es": "Guardar informe", "fr": "Enregistrer le signalement", "ar": "حفظ التقرير", "pt": "Guardar relatório", "de": "Meldung sichern", "ja": "報告を保存"},
    "bugs.kind_bug":     {"uk": "Баг", "en": "Bug", "zh": "错误", "hi": "बग", "es": "Error", "fr": "Bogue", "ar": "خطأ", "pt": "Erro", "de": "Fehler", "ja": "バグ"},
    "bugs.kind_idea":    {"uk": "Пропозиція", "en": "Suggestion", "zh": "建议", "hi": "सुझाव", "es": "Sugerencia", "fr": "Suggestion", "ar": "اقتراح", "pt": "Sugestão", "de": "Vorschlag", "ja": "提案"},
    "bugs.kind_question":{"uk": "Питання", "en": "Question", "zh": "问题", "hi": "प्रश्न", "es": "Pregunta", "fr": "Question", "ar": "سؤال", "pt": "Pergunta", "de": "Frage", "ja": "質問"},
    "bugs.list_h2":    {"uk": "Збережені звіти", "en": "Saved reports", "zh": "已保存的报告", "hi": "सेव की गई रिपोर्ट", "es": "Informes guardados", "fr": "Signalements enregistrés", "ar": "التقارير المحفوظة", "pt": "Relatórios guardados", "de": "Gespeicherte Meldungen", "ja": "保存済みの報告"},
    "bugs.empty":      {"uk": "Звітів ще немає — перший можна додати формою вище.", "en": "No reports yet — add the first one with the form above.", "zh": "还没有报告——可以用上面的表单添加第一个。", "hi": "अभी कोई रिपोर्ट नहीं — ऊपर के फ़ॉर्म से पहली जोड़ें।", "es": "Aún no hay informes — añada el primero con el formulario de arriba.", "fr": "Aucun signalement pour l'instant — ajoutez le premier avec le formulaire ci-dessus.", "ar": "لا توجد تقارير بعد — أضف الأول بالنموذج أعلاه.", "pt": "Ainda não há relatórios — adicione o primeiro com o formulário acima.", "de": "Noch keine Meldungen — die erste lässt sich mit dem Formular oben anlegen.", "ja": "報告はまだありません — 上のフォームで最初のものを追加できます。"},
    "bugs.st_new":     {"uk": "новий", "en": "new", "zh": "新建", "hi": "नया", "es": "nuevo", "fr": "nouveau", "ar": "جديد", "pt": "novo", "de": "neu", "ja": "新規"},
    "bugs.st_reported":{"uk": "передано", "en": "reported", "zh": "已提交", "hi": "भेजा गया", "es": "enviado", "fr": "transmis", "ar": "أُرسل", "pt": "enviado", "de": "gemeldet", "ja": "報告済み"},
    "bugs.st_closed":  {"uk": "закрито", "en": "closed", "zh": "已关闭", "hi": "बंद", "es": "cerrado", "fr": "fermé", "ar": "مغلق", "pt": "fechado", "de": "geschlossen", "ja": "終了"},
    "bugs.gh_link":    {"uk": "Передати на GitHub", "en": "Hand over to GitHub", "zh": "转到 GitHub", "hi": "GitHub पर भेजें", "es": "Pasar a GitHub", "fr": "Transmettre à GitHub", "ar": "إرسال إلى GitHub", "pt": "Enviar para o GitHub", "de": "An GitHub übergeben", "ja": "GitHub へ渡す"},
    "bugs.btn_reported":{"uk": "Позначити переданим", "en": "Mark as reported", "zh": "标记为已提交", "hi": "भेजा गया चिह्नित करें", "es": "Marcar como enviado", "fr": "Marquer comme transmis", "ar": "وضع علامة أُرسل", "pt": "Marcar como enviado", "de": "Als gemeldet markieren", "ja": "報告済みにする"},
    "bugs.btn_closed": {"uk": "Закрити", "en": "Close", "zh": "关闭", "hi": "बंद करें", "es": "Cerrar", "fr": "Fermer", "ar": "إغلاق", "pt": "Fechar", "de": "Schließen", "ja": "閉じる"},
    "bugs.btn_reopen": {"uk": "Повернути в нові", "en": "Reopen as new", "zh": "重新标为新建", "hi": "नया करें", "es": "Reabrir como nuevo", "fr": "Remettre en nouveau", "ar": "إعادته كجديد", "pt": "Reabrir como novo", "de": "Wieder als neu öffnen", "ja": "新規に戻す"},
    "bugs.btn_delete": {"uk": "Видалити", "en": "Delete", "zh": "删除", "hi": "हटाएँ", "es": "Eliminar", "fr": "Supprimer", "ar": "حذف", "pt": "Excluir", "de": "Löschen", "ja": "削除"},
    "bugs.saved":      {"uk": "Звіт збережено.", "en": "Report saved.", "zh": "报告已保存。", "hi": "रिपोर्ट सेव हो गई।", "es": "Informe guardado.", "fr": "Signalement enregistré.", "ar": "تم حفظ التقرير.", "pt": "Relatório guardado.", "de": "Meldung gespeichert.", "ja": "報告を保存しました。"},
    "bugs.err_title":  {"uk": "Вкажіть заголовок звіту (до 120 символів).", "en": "Enter a report title (up to 120 characters).", "zh": "请填写报告标题（最多 120 个字符）。", "hi": "रिपोर्ट का शीर्षक दर्ज करें (अधिकतम 120 अक्षर)।", "es": "Indique el título del informe (hasta 120 caracteres).", "fr": "Indiquez le titre du signalement (120 caractères max.).", "ar": "أدخل عنوان التقرير (حتى 120 حرفًا).", "pt": "Indique o título do relatório (até 120 caracteres).", "de": "Bitte einen Meldungstitel angeben (max. 120 Zeichen).", "ja": "報告のタイトルを入力してください（最大120文字）。"},
})

T.update({
    "sb.uptime": {"uk": "аптайм", "en": "uptime", "zh": "运行时间", "hi": "अपटाइम",
                  "es": "tiempo activo", "fr": "disponibilité", "ar": "مدة التشغيل",
                  "pt": "tempo ativo", "de": "Laufzeit", "ja": "稼働時間"},
    "nav.look": {"uk": "Вигляд", "en": "Appearance", "zh": "外观", "hi": "रूप",
                 "es": "Apariencia", "fr": "Apparence", "ar": "المظهر",
                 "pt": "Aparência", "de": "Erscheinungsbild", "ja": "外観"},
    "sys.unknown_os": {"uk": "невідома ОС", "en": "unknown OS", "zh": "未知操作系统",
                       "hi": "अज्ञात OS", "es": "SO desconocido", "fr": "OS inconnu",
                       "ar": "نظام تشغيل غير معروف", "pt": "SO desconhecido",
                       "de": "unbekanntes OS", "ja": "不明なOS"},
})


# ---- 0.2.21: спільні ключі локалізації (каркас) ----
T.update({
    "ui.on": {"uk": "увімкнути", "en": "enable", "zh": "启用", "hi": "सक्षम करें", "es": "activar", "fr": "activer", "ar": "تفعيل", "pt": "ativar", "de": "aktivieren", "ja": "有効化"},
    "ui.off": {"uk": "вимкнути", "en": "disable", "zh": "停用", "hi": "अक्षम करें", "es": "desactivar", "fr": "désactiver", "ar": "تعطيل", "pt": "desativar", "de": "deaktivieren", "ja": "無効化"},
    "ui.enable": {"uk": "Увімкнути", "en": "Enable", "zh": "启用", "hi": "सक्षम करें", "es": "Activar", "fr": "Activer", "ar": "تفعيل", "pt": "Ativar", "de": "Aktivieren", "ja": "有効化"},
    "ui.disable": {"uk": "Вимкнути", "en": "Disable", "zh": "停用", "hi": "अक्षम करें", "es": "Desactivar", "fr": "Désactiver", "ar": "تعطيل", "pt": "Desativar", "de": "Deaktivieren", "ja": "無効化"},
    "ui.delete": {"uk": "Видалити", "en": "Delete", "zh": "删除", "hi": "हटाएँ", "es": "Eliminar", "fr": "Supprimer", "ar": "حذف", "pt": "Excluir", "de": "Löschen", "ja": "削除"},
    "ui.skip_content": {"uk": "Перейти до вмісту", "en": "Skip to content", "zh": "跳到内容", "hi": "मुख्य सामग्री पर जाएँ", "es": "Ir al contenido", "fr": "Aller au contenu", "ar": "تخطَّ إلى المحتوى", "pt": "Ir para o conteúdo", "de": "Zum Inhalt springen", "ja": "本文へスキップ"},
    "ui.save": {"uk": "Зберегти", "en": "Save", "zh": "保存", "hi": "सहेजें", "es": "Guardar", "fr": "Enregistrer", "ar": "حفظ", "pt": "Salvar", "de": "Speichern", "ja": "保存"},
    "ui.cancel": {"uk": "Скасувати", "en": "Cancel", "zh": "取消", "hi": "रद्द करें", "es": "Cancelar", "fr": "Annuler", "ar": "إلغاء", "pt": "Cancelar", "de": "Abbrechen", "ja": "キャンセル"},
    "ui.close": {"uk": "Закрити", "en": "Close", "zh": "关闭", "hi": "बंद करें", "es": "Cerrar", "fr": "Fermer", "ar": "إغلاق", "pt": "Fechar", "de": "Schließen", "ja": "閉じる"},
    "ui.add": {"uk": "Додати", "en": "Add", "zh": "添加", "hi": "जोड़ें", "es": "Añadir", "fr": "Ajouter", "ar": "إضافة", "pt": "Adicionar", "de": "Hinzufügen", "ja": "追加"},
    "ui.edit": {"uk": "Змінити", "en": "Edit", "zh": "编辑", "hi": "संपादित करें", "es": "Editar", "fr": "Modifier", "ar": "تحرير", "pt": "Editar", "de": "Bearbeiten", "ja": "編集"},
    "ui.apply": {"uk": "Застосувати", "en": "Apply", "zh": "应用", "hi": "लागू करें", "es": "Aplicar", "fr": "Appliquer", "ar": "تطبيق", "pt": "Aplicar", "de": "Anwenden", "ja": "適用"},
    "ui.reset": {"uk": "Скинути", "en": "Reset", "zh": "重置", "hi": "रीसेट करें", "es": "Restablecer", "fr": "Réinitialiser", "ar": "إعادة تعيين", "pt": "Redefinir", "de": "Zurücksetzen", "ja": "リセット"},
    "ui.search": {"uk": "Пошук", "en": "Search", "zh": "搜索", "hi": "खोजें", "es": "Buscar", "fr": "Rechercher", "ar": "بحث", "pt": "Pesquisar", "de": "Suchen", "ja": "検索"},
    "ui.copy": {"uk": "Копіювати", "en": "Copy", "zh": "复制", "hi": "कॉपी करें", "es": "Copiar", "fr": "Copier", "ar": "نسخ", "pt": "Copiar", "de": "Kopieren", "ja": "コピー"},
    "ui.back": {"uk": "Назад", "en": "Back", "zh": "返回", "hi": "वापस", "es": "Atrás", "fr": "Retour", "ar": "رجوع", "pt": "Voltar", "de": "Zurück", "ja": "戻る"},
    "ui.open": {"uk": "Відкрити", "en": "Open", "zh": "打开", "hi": "खोलें", "es": "Abrir", "fr": "Ouvrir", "ar": "فتح", "pt": "Abrir", "de": "Öffnen", "ja": "開く"},
    "ui.show": {"uk": "Показати", "en": "Show", "zh": "显示", "hi": "दिखाएँ", "es": "Mostrar", "fr": "Afficher", "ar": "عرض", "pt": "Mostrar", "de": "Anzeigen", "ja": "表示"},
    "ui.hide": {"uk": "Приховати", "en": "Hide", "zh": "隐藏", "hi": "छिपाएँ", "es": "Ocultar", "fr": "Masquer", "ar": "إخفاء", "pt": "Ocultar", "de": "Ausblenden", "ja": "非表示"},
    "ui.yes": {"uk": "Так", "en": "Yes", "zh": "是", "hi": "हाँ", "es": "Sí", "fr": "Oui", "ar": "نعم", "pt": "Sim", "de": "Ja", "ja": "はい"},
    "ui.no": {"uk": "Ні", "en": "No", "zh": "否", "hi": "नहीं", "es": "No", "fr": "Non", "ar": "لا", "pt": "Não", "de": "Nein", "ja": "いいえ"},
    "ui.none": {"uk": "Немає", "en": "None", "zh": "无", "hi": "कोई नहीं", "es": "Ninguno", "fr": "Aucun", "ar": "لا شيء", "pt": "Nenhum", "de": "Keine", "ja": "なし"},
    "ui.all": {"uk": "Усі", "en": "All", "zh": "全部", "hi": "सभी", "es": "Todos", "fr": "Tout", "ar": "الكل", "pt": "Todos", "de": "Alle", "ja": "すべて"},
    "ui.refresh": {"uk": "Оновити", "en": "Refresh", "zh": "刷新", "hi": "रीफ्रेश करें", "es": "Actualizar", "fr": "Actualiser", "ar": "تحديث", "pt": "Atualizar", "de": "Aktualisieren", "ja": "更新"},
    "ui.stop": {"uk": "Стоп", "en": "Stop", "zh": "停止", "hi": "रोकें", "es": "Detener", "fr": "Arrêter", "ar": "إيقاف", "pt": "Parar", "de": "Stopp", "ja": "停止"},
    "ui.start": {"uk": "Запуск", "en": "Start", "zh": "启动", "hi": "शुरू करें", "es": "Iniciar", "fr": "Démarrer", "ar": "تشغيل", "pt": "Iniciar", "de": "Start", "ja": "開始"},
    "ui.restart": {"uk": "Перезапустити", "en": "Restart", "zh": "重启", "hi": "पुनरारंभ", "es": "Reiniciar", "fr": "Redémarrer", "ar": "إعادة تشغيل", "pt": "Reiniciar", "de": "Neustart", "ja": "再起動"},
    "ui.remove": {"uk": "Прибрати", "en": "Remove", "zh": "移除", "hi": "हटाएँ", "es": "Quitar", "fr": "Retirer", "ar": "إزالة", "pt": "Remover", "de": "Entfernen", "ja": "削除"},
    "ui.download": {"uk": "Завантажити", "en": "Download", "zh": "下载", "hi": "डाउनलोड करें", "es": "Descargar", "fr": "Télécharger", "ar": "تنزيل", "pt": "Baixar", "de": "Herunterladen", "ja": "ダウンロード"},
    "ui.status": {"uk": "Статус", "en": "Status", "zh": "状态", "hi": "स्थिति", "es": "Estado", "fr": "Statut", "ar": "الحالة", "pt": "Status", "de": "Status", "ja": "状態"},
    "ui.name": {"uk": "Назва", "en": "Name", "zh": "名称", "hi": "नाम", "es": "Nombre", "fr": "Nom", "ar": "الاسم", "pt": "Nome", "de": "Name", "ja": "名前"},
    "ui.desc": {"uk": "Опис", "en": "Description", "zh": "描述", "hi": "विवरण", "es": "Descripción", "fr": "Description", "ar": "الوصف", "pt": "Descrição", "de": "Beschreibung", "ja": "説明"},
    "ui.details": {"uk": "деталі", "en": "details", "zh": "详情", "hi": "विवरण", "es": "detalles", "fr": "détails", "ar": "التفاصيل", "pt": "detalhes", "de": "Details", "ja": "詳細"},
    "ui.confirm": {"uk": "Підтвердити", "en": "Confirm", "zh": "确认", "hi": "पुष्टि करें", "es": "Confirmar", "fr": "Confirmer", "ar": "تأكيد", "pt": "Confirmar", "de": "Bestätigen", "ja": "確認"},
    "ui.error": {"uk": "Помилка", "en": "Error", "zh": "错误", "hi": "त्रुटि", "es": "Error", "fr": "Erreur", "ar": "خطأ", "pt": "Erro", "de": "Fehler", "ja": "エラー"},
    "ui.saved": {"uk": "Збережено", "en": "Saved", "zh": "已保存", "hi": "सहेजा गया", "es": "Guardado", "fr": "Enregistré", "ar": "تم الحفظ", "pt": "Salvo", "de": "Gespeichert", "ja": "保存済み"},
    "ui.loading": {"uk": "Завантаження…", "en": "Loading…", "zh": "加载中…", "hi": "लोड हो रहा है…", "es": "Cargando…", "fr": "Chargement…", "ar": "جارٍ التحميل…", "pt": "Carregando…", "de": "Wird geladen…", "ja": "読み込み中…"},
    "ui.empty": {"uk": "Порожньо", "en": "Empty", "zh": "空", "hi": "खाली", "es": "Vacío", "fr": "Vide", "ar": "فارغ", "pt": "Vazio", "de": "Leer", "ja": "空"},
    "ui.actions": {"uk": "Дії", "en": "Actions", "zh": "操作", "hi": "क्रियाएँ", "es": "Acciones", "fr": "Actions", "ar": "إجراءات", "pt": "Ações", "de": "Aktionen", "ja": "操作"},
    "ui.optional": {"uk": "необов'язково", "en": "optional", "zh": "可选", "hi": "वैकल्पिक", "es": "opcional", "fr": "facultatif", "ar": "اختياري", "pt": "opcional", "de": "optional", "ja": "任意"},
    "ui.required": {"uk": "обов'язково", "en": "required", "zh": "必填", "hi": "आवश्यक", "es": "obligatorio", "fr": "obligatoire", "ar": "مطلوب", "pt": "obrigatório", "de": "erforderlich", "ja": "必須"},
    "ui.never": {"uk": "ніколи", "en": "never", "zh": "从不", "hi": "कभी नहीं", "es": "nunca", "fr": "jamais", "ar": "أبدًا", "pt": "nunca", "de": "nie", "ja": "しない"},
    "unit.b": {"uk": "Б", "en": "B", "zh": "B", "hi": "B", "es": "B", "fr": "o", "ar": "ب", "pt": "B", "de": "B", "ja": "B"},
    "unit.kb": {"uk": "КБ", "en": "KB", "zh": "KB", "hi": "केबी", "es": "KB", "fr": "Ko", "ar": "ك.ب", "pt": "KB", "de": "KB", "ja": "KB"},
    "unit.mb": {"uk": "МБ", "en": "MB", "zh": "MB", "hi": "एमबी", "es": "MB", "fr": "Mo", "ar": "م.ب", "pt": "MB", "de": "MB", "ja": "MB"},
    "unit.gb": {"uk": "ГБ", "en": "GB", "zh": "GB", "hi": "जीबी", "es": "GB", "fr": "Go", "ar": "غ.ب", "pt": "GB", "de": "GB", "ja": "GB"},
    "unit.tb": {"uk": "ТБ", "en": "TB", "zh": "TB", "hi": "टीबी", "es": "TB", "fr": "To", "ar": "ت.ب", "pt": "TB", "de": "TB", "ja": "TB"},
    "time.d": {"uk": "д", "en": "d", "zh": "天", "hi": "दिन", "es": "d", "fr": "j", "ar": "يوم", "pt": "d", "de": "T", "ja": "日"},
    "time.h": {"uk": "год", "en": "h", "zh": "小时", "hi": "घंटे", "es": "h", "fr": "h", "ar": "ساعة", "pt": "h", "de": "Std.", "ja": "時間"},
    "time.m": {"uk": "хв", "en": "m", "zh": "分钟", "hi": "मिनट", "es": "min", "fr": "min", "ar": "دقيقة", "pt": "min", "de": "Min.", "ja": "分"},
    "time.sec": {"uk": "с", "en": "s", "zh": "秒", "hi": "सेकंड", "es": "s", "fr": "s", "ar": "ثانية", "pt": "s", "de": "Sek.", "ja": "秒"},
    "time.d_h": {"uk": "{d} д {h} год", "en": "{d}d {h}h", "zh": "{d} 天 {h} 小时", "hi": "{d} दिन {h} घंटे", "es": "{d}d {h}h", "fr": "{d} j {h} h", "ar": "{d} يوم {h} ساعة", "pt": "{d}d {h}h", "de": "{d} T {h} Std.", "ja": "{d}日 {h}時間"},
    "time.h_m": {"uk": "{h} год {m} хв", "en": "{h}h {m}m", "zh": "{h} 小时 {m} 分钟", "hi": "{h} घंटे {m} मिनट", "es": "{h}h {m}min", "fr": "{h} h {m} min", "ar": "{h} ساعة {m} دقيقة", "pt": "{h}h {m}min", "de": "{h} Std. {m} Min.", "ja": "{h}時間 {m}分"},
    "time.m_only": {"uk": "{m} хв", "en": "{m}m", "zh": "{m} 分钟", "hi": "{m} मिनट", "es": "{m}min", "fr": "{m} min", "ar": "{m} دقيقة", "pt": "{m}min", "de": "{m} Min.", "ja": "{m}分"},
    "svc.group.panel": {"uk": "Панель керування", "en": "Control panel", "zh": "控制面板", "hi": "नियंत्रण कक्ष", "es": "Panel de control", "fr": "Panneau de contrôle", "ar": "لوحة التحكم", "pt": "Painel de controle", "de": "Bedienfeld", "ja": "制御パネル"},
    "svc.group.ai": {"uk": "ШІ", "en": "AI", "zh": "AI", "hi": "एआई", "es": "IA", "fr": "IA", "ar": "الذكاء الاصطناعي", "pt": "IA", "de": "KI", "ja": "AI"},
    "svc.group.mon": {"uk": "Моніторинг", "en": "Monitoring", "zh": "监控", "hi": "मॉनिटरिंग", "es": "Monitoreo", "fr": "Surveillance", "ar": "المراقبة", "pt": "Monitoramento", "de": "Überwachung", "ja": "モニタリング"},
    "svc.cockpit.desc": {"uk": "Система, диски, сервіси, оновлення", "en": "System, disks, services, updates", "zh": "系统、磁盘、服务、更新", "hi": "सिस्टम, डिस्क, सेवाएँ, अपडेट", "es": "Sistema, discos, servicios, actualizaciones", "fr": "Système, disques, services, mises à jour", "ar": "النظام والأقراص والخدمات والتحديثات", "pt": "Sistema, discos, serviços, atualizações", "de": "System, Festplatten, Dienste, Updates", "ja": "システム、ディスク、サービス、更新"},
    "svc.dockge.desc": {"uk": "Docker-стеки", "en": "Docker stacks", "zh": "Docker 堆栈", "hi": "Docker स्टैक", "es": "Stacks de Docker", "fr": "Stacks Docker", "ar": "حزم Docker", "pt": "Stacks Docker", "de": "Docker-Stacks", "ja": "Dockerスタック"},
    "svc.openwebui.desc": {"uk": "Чат з локальними моделями", "en": "Chat with local models", "zh": "与本地模型聊天", "hi": "स्थानीय मॉडलों से चैट", "es": "Chat con modelos locales", "fr": "Chat avec modèles locaux", "ar": "الدردشة مع النماذج المحلية", "pt": "Chat com modelos locais", "de": "Chat mit lokalen Modellen", "ja": "ローカルモデルとのチャット"},
    "svc.homepage.desc": {"uk": "Дашборд сервісів", "en": "Services dashboard", "zh": "服务仪表板", "hi": "सेवाओं का डैशबोर्ड", "es": "Panel de servicios", "fr": "Tableau de bord des services", "ar": "لوحة خدمات", "pt": "Painel de serviços", "de": "Dienst-Dashboard", "ja": "サービスダッシュボード"},
    "svc.cloudbeaver.desc": {"uk": "Керування базами даних", "en": "Database management", "zh": "数据库管理", "hi": "डेटाबेस प्रबंधन", "es": "Gestión de bases de datos", "fr": "Gestion de bases de données", "ar": "إدارة قواعد البيانات", "pt": "Gerenciamento de bancos de dados", "de": "Datenbankverwaltung", "ja": "データベース管理"},
    "svc.adguard.desc": {"uk": "DNS, блокування реклами", "en": "DNS, ad blocking", "zh": "DNS、广告拦截", "hi": "DNS, विज्ञापन अवरोधन", "es": "DNS, bloqueo de anuncios", "fr": "DNS, blocage de publicité", "ar": "DNS وحجب الإعلانات", "pt": "DNS, bloqueio de anúncios", "de": "DNS, Werbeblockierung", "ja": "DNS、広告ブロック"},
    "svc.glances.desc": {"uk": "CPU/RAM/GPU/мережа", "en": "CPU/RAM/GPU/network", "zh": "CPU/RAM/GPU/网络", "hi": "CPU/RAM/GPU/नेटवर्क", "es": "CPU/RAM/GPU/red", "fr": "CPU/RAM/GPU/réseau", "ar": "المعالج/الذاكرة/الرسومات/الشبكة", "pt": "CPU/RAM/GPU/rede", "de": "CPU/RAM/GPU/Netzwerk", "ja": "CPU/RAM/GPU/ネットワーク"},
    "svc.ollama.desc": {"uk": "OpenAI-сумісний API", "en": "OpenAI-compatible API", "zh": "OpenAI 兼容 API", "hi": "OpenAI-संगत API", "es": "API compatible con OpenAI", "fr": "API compatible OpenAI", "ar": "واجهة متوافقة مع OpenAI", "pt": "API compatível com OpenAI", "de": "OpenAI-kompatible API", "ja": "OpenAI互換API"},
    "svc.localhub.desc": {"uk": "Ця панель", "en": "This panel", "zh": "本面板", "hi": "यह पैनल", "es": "Este panel", "fr": "Ce panneau", "ar": "هذه اللوحة", "pt": "Este painel", "de": "Dieses Panel", "ja": "このパネル"},
    "login.for_ip": {"uk": "Вхід на сервер {ip}", "en": "Sign in to {ip}", "zh": "登录 {ip}", "hi": "{ip} में लॉगिन", "es": "Acceder a {ip}", "fr": "Connexion à {ip}", "ar": "تسجيل الدخول إلى {ip}", "pt": "Acessar {ip}", "de": "Anmeldung bei {ip}", "ja": "{ip} にログイン"},
    "login.btn": {"uk": "Увійти", "en": "Sign in", "zh": "登录", "hi": "लॉगिन करें", "es": "Acceder", "fr": "Se connecter", "ar": "تسجيل الدخول", "pt": "Entrar", "de": "Anmelden", "ja": "ログイン"},
    "login.locked": {"uk": "Заблоковано. Спроба через {m} хв.", "en": "Locked. Try again in {m} min.", "zh": "已锁定，{m} 分钟后再试。", "hi": "लॉक है। {m} मिनट में फिर कोशिश करें।", "es": "Bloqueado. Inténtalo en {m} min.", "fr": "Verrouillé. Réessayez dans {m} min.", "ar": "محظور. حاول بعد {m} دقيقة.", "pt": "Bloqueado. Tente em {m} min.", "de": "Gesperrt. Versuch in {m} Min.", "ja": "ロック中。{m}分後に再試行。"},
    "dash.sub": {"uk": "Стан сервера, сервісів і безпеки. Наведений на плитку — опис.", "en": "Server, services and security status. Hover a tile for details.", "zh": "服务器、服务和安全状态。悬停磁贴可查看说明。", "hi": "सर्वर, सेवाएँ और सुरक्षा की स्थिति। विवरण के लिए टाइल पर होवर करें।", "es": "Estado del servidor, servicios y seguridad. Pasa el cursor por una tarjeta para ver detalles.", "fr": "État du serveur, des services et de la sécurité. Survolez une tuile pour le détail.", "ar": "حالة الخادم والخدمات والأمان. مرّر على البلاطة لعرض التفاصيل.", "pt": "Estado do servidor, serviços e segurança. Passe o mouse no cartão para detalhes.", "de": "Zustand von Server, Diensten und Sicherheit. Für Details auf die Kachel zeigen.", "ja": "サーバー・サービス・セキュリティの状態。タイルにカーソルを合わせると説明。"},
    "dash.load1_n_one": {"uk": "Load 1 хв / {n} ядро", "en": "Load 1m / {n} core", "zh": "1 分钟负载 / {n} 核", "hi": "1 मिनट लोड / {n} कोर", "es": "Carga 1 min / {n} núcleo", "fr": "Charge 1 min / {n} cœur", "ar": "حمل دقيقة / {n} نواة", "pt": "Carga 1 min / {n} núcleo", "de": "Load 1 Min. / {n} Kern", "ja": "1分負荷 / {n}コア"},
    "dash.load1_n_few": {"uk": "Load 1 хв / {n} ядра", "en": "Load 1m / {n} cores", "zh": "1 分钟负载 / {n} 核", "hi": "1 मिनट लोड / {n} कोर", "es": "Carga 1 min / {n} núcleos", "fr": "Charge 1 min / {n} cœurs", "ar": "حمل دقيقة / {n} أنوية", "pt": "Carga 1 min / {n} núcleos", "de": "Load 1 Min. / {n} Kerne", "ja": "1分負荷 / {n}コア"},
    "dash.load1_n_many": {"uk": "Load 1 хв / {n} ядер", "en": "Load 1m / {n} cores", "zh": "1 分钟负载 / {n} 核", "hi": "1 मिनट लोड / {n} कोर", "es": "Carga 1 min / {n} núcleos", "fr": "Charge 1 min / {n} cœurs", "ar": "حمل دقيقة / {n} نواة", "pt": "Carga 1 min / {n} núcleos", "de": "Load 1 Min. / {n} Kerne", "ja": "1分負荷 / {n}コア"},
    "dash.load1_n_other": {"uk": "Load 1 хв / {n} ядер", "en": "Load 1m / {n} cores", "zh": "1 分钟负载 / {n} 核", "hi": "1 मिनट लोड / {n} कोर", "es": "Carga 1 min / {n} núcleos", "fr": "Charge 1 min / {n} cœurs", "ar": "حمل دقيقة / {n} نواة", "pt": "Carga 1 min / {n} núcleos", "de": "Load 1 Min. / {n} Kerne", "ja": "1分負荷 / {n}コア"},
    "dash.ram": {"uk": "RAM {u}/{t} МБ", "en": "RAM {u}/{t} MB", "zh": "RAM {u}/{t} MB", "hi": "RAM {u}/{t} MB", "es": "RAM {u}/{t} MB", "fr": "RAM {u}/{t} Mo", "ar": "RAM {u}/{t} م.ب", "pt": "RAM {u}/{t} MB", "de": "RAM {u}/{t} MB", "ja": "RAM {u}/{t} MB"},
    "dash.gpu_na": {"uk": "недоступний", "en": "unavailable", "zh": "不可用", "hi": "अनुपलब्ध", "es": "no disponible", "fr": "indisponible", "ar": "غير متاح", "pt": "indisponível", "de": "nicht verfügbar", "ja": "利用不可"},
    "dash.models": {"uk": "Моделей Ollama", "en": "Ollama models", "zh": "Ollama 模型", "hi": "Ollama मॉडल", "es": "Modelos de Ollama", "fr": "Modèles Ollama", "ar": "نماذج Ollama", "pt": "Modelos Ollama", "de": "Ollama-Modelle", "ja": "Ollamaモデル"},
    "dash.ssh_fail": {"uk": "Невдалих SSH за 24 год", "en": "Failed SSH in 24h", "zh": "24 小时内 SSH 失败", "hi": "24 घंटे में असफल SSH", "es": "SSH fallidos en 24 h", "fr": "SSH échoués en 24 h", "ar": "فشل SSH خلال 24 ساعة", "pt": "SSH falhados em 24 h", "de": "Fehlgeschlagene SSH in 24 Std", "ja": "24時間のSSH失敗"},
    "dash.uptime_l": {"uk": "Аптайм сервера", "en": "Server uptime", "zh": "服务器运行时间", "hi": "सर्वर अपटाइम", "es": "Tiempo activo del servidor", "fr": "Disponibilité du serveur", "ar": "مدة تشغيل الخادم", "pt": "Uptime do servidor", "de": "Server-Uptime", "ja": "サーバーアップタイム"},
    "dash.th_container": {"uk": "Контейнер", "en": "Container", "zh": "容器", "hi": "कंटेनर", "es": "Contenedor", "fr": "Conteneur", "ar": "الحاوية", "pt": "Contêiner", "de": "Container", "ja": "コンテナ"},
    "dash.docker_h": {"uk": "Docker-контейнери", "en": "Docker containers", "zh": "Docker 容器", "hi": "Docker कंटेनर", "es": "Contenedores Docker", "fr": "Conteneurs Docker", "ar": "حاويات Docker", "pt": "Contêineres Docker", "de": "Docker-Container", "ja": "Dockerコンテナ"},
    "dash.docker_tip": {"uk": "Перезапуск дозволений лише для сервісів із білого списку. Системні сервіси (ollama, ssh) — через Cockpit -> Services.", "en": "Restart is allowed only for whitelisted services. System services (ollama, ssh) — via Cockpit -> Services.", "zh": "仅允许重启白名单中的服务。系统服务（ollama、ssh）请通过 Cockpit -> Services。", "hi": "रीस्टार्ट केवल व्हाइटलिस्ट सेवाओं के लिए। सिस्टम सेवाएँ (ollama, ssh) — Cockpit -> Services से।", "es": "El reinicio solo está permitido para servicios de la lista blanca. Servicios del sistema (ollama, ssh) — vía Cockpit -> Services.", "fr": "Le redémarrage n'est autorisé que pour les services de la liste blanche. Services système (ollama, ssh) — via Cockpit -> Services.", "ar": "إعادة التشغيل مسموحة فقط لخدمات القائمة المسموحة. خدمات النظام (ollama, ssh) — عبر Cockpit -> Services.", "pt": "A reinicialização é permitida apenas para serviços da lista branca. Serviços do sistema (ollama, ssh) — via Cockpit -> Services.", "de": "Neustart nur für Dienste der Whitelist. Systemdienste (ollama, ssh) — über Cockpit -> Services.", "ja": "再起動はホワイトリストのサービスのみ許可。システムサービス（ollama、ssh）はCockpit -> Servicesから。"},
    "dash.docker_na": {"uk": "docker недоступний", "en": "docker unavailable", "zh": "docker 不可用", "hi": "docker अनुपलब्ध", "es": "docker no disponible", "fr": "docker indisponible", "ar": "docker غير متاح", "pt": "docker indisponível", "de": "docker nicht verfügbar", "ja": "docker 利用不可"},
    "dash.manage_models": {"uk": "Керувати моделями", "en": "Manage models", "zh": "管理模型", "hi": "मॉडल प्रबंधित करें", "es": "Gestionar modelos", "fr": "Gérer les modèles", "ar": "إدارة النماذج", "pt": "Gerenciar modelos", "de": "Modelle verwalten", "ja": "モデルを管理"},
    "dash.models_n": {"uk": "Моделей Ollama:", "en": "Ollama models:", "zh": "Ollama 模型：", "hi": "Ollama मॉडल:", "es": "Modelos de Ollama:", "fr": "Modèles Ollama :", "ar": "نماذج Ollama:", "pt": "Modelos Ollama:", "de": "Ollama-Modelle:", "ja": "Ollamaモデル："},
    "sys.load_title": {"uk": "Навантаження CPU", "en": "CPU load", "zh": "CPU 负载", "hi": "CPU लोड", "es": "Carga de CPU", "fr": "Charge CPU", "ar": "حمل المعالج", "pt": "Carga de CPU", "de": "CPU-Last", "ja": "CPU負荷"},
    "sys.load_sub": {"uk": "Load average, по-ядерний % і топ-10 процесів за CPU", "en": "Load average, per-core % and top-10 processes by CPU", "zh": "平均负载、单核百分比和 CPU 占用前 10 的进程", "hi": "लोड औसत, प्रति-कोर % और CPU के टॉप-10 प्रक्रियाएँ", "es": "Carga media, % por núcleo y top-10 de procesos por CPU", "fr": "Charge moyenne, % par cœur et top 10 des processus CPU", "ar": "متوسط الحمل والنسبة لكل نواة وأفضل 10 عمليات", "pt": "Carga média, % por núcleo e top-10 de processos por CPU", "de": "Load-Durchschnitt, %-Anteil je Kern und Top-10-Prozesse", "ja": "ロードアベレージ、コア別%、CPU使用率トップ10"},
    "sys.cpu_top": {"uk": "Топ-10 процесів за CPU", "en": "Top-10 processes by CPU", "zh": "CPU 占用前 10 的进程", "hi": "CPU के टॉप-10 प्रक्रियाएँ", "es": "Top-10 de procesos por CPU", "fr": "Top 10 des processus CPU", "ar": "أفضل 10 عمليات للمعالج", "pt": "Top-10 de processos por CPU", "de": "Top-10-Prozesse nach CPU", "ja": "CPU使用トップ10プロセス"},
    "sys.ps_na": {"uk": "Дані ps недоступні.", "en": "ps data unavailable.", "zh": "ps 数据不可用。", "hi": "ps डेटा अनुपलब्ध।", "es": "Datos de ps no disponibles.", "fr": "Données ps indisponibles.", "ar": "بيانات ps غير متوفرة.", "pt": "Dados do ps indisponíveis.", "de": "ps-Daten nicht verfügbar.", "ja": "psデータを取得できません。"},
    "sys.ps_none": {"uk": "Немає даних про процеси.", "en": "No process data.", "zh": "没有进程数据。", "hi": "कोई प्रक्रिया डेटा नहीं।", "es": "Sin datos de procesos.", "fr": "Aucune donnée de processus.", "ar": "لا توجد بيانات عن العمليات.", "pt": "Sem dados de processos.", "de": "Keine Prozessdaten.", "ja": "プロセスデータがありません。"},
    "sys.th_user": {"uk": "Користувач", "en": "User", "zh": "用户", "hi": "उपयोगकर्ता", "es": "Usuario", "fr": "Utilisateur", "ar": "المستخدم", "pt": "Usuário", "de": "Benutzer", "ja": "ユーザー"},
    "sys.th_rss": {"uk": "RSS, КБ", "en": "RSS, KB", "zh": "RSS（KB）", "hi": "RSS, केबी", "es": "RSS, KB", "fr": "RSS, Ko", "ar": "RSS، ك.ب", "pt": "RSS, KB", "de": "RSS, KB", "ja": "RSS（KB）"},
    "sys.th_cmd": {"uk": "Команда", "en": "Command", "zh": "命令", "hi": "कमांड", "es": "Comando", "fr": "Commande", "ar": "الأمر", "pt": "Comando", "de": "Befehl", "ja": "コマンド"},
    "sys.ps_parse_err": {"uk": "Не вдалося розібрати вивід ps: {ex}", "en": "Could not parse ps output: {ex}", "zh": "无法解析 ps 输出：{ex}", "hi": "ps आउटपुट पार्स नहीं हुआ: {ex}", "es": "No se pudo analizar la salida de ps: {ex}", "fr": "Impossible d'analyser la sortie ps : {ex}", "ar": "تعذر تحليل مخرجات ps: {ex}", "pt": "Não foi possível analisar a saída do ps: {ex}", "de": "ps-Ausgabe nicht auswertbar: {ex}", "ja": "ps出力を解析できません：{ex}"},
    "sys.cores_h": {"uk": "По-ядерний % (інтервал 0.5 с)", "en": "Per-core % (0.5 s interval)", "zh": "单核百分比（0.5 秒间隔）", "hi": "प्रति-कोर % (0.5 सेकंड अंतराल)", "es": "% por núcleo (intervalo 0,5 s)", "fr": "% par cœur (intervalle 0,5 s)", "ar": "النسبة لكل نواة (فاصل 0.5 ث)", "pt": "% por núcleo (intervalo 0,5 s)", "de": "% je Kern (Intervall 0,5 s)", "ja": "コア別%（0.5秒間隔）"},
    "sys.procstat_na": {"uk": "/proc/stat недоступний.", "en": "/proc/stat unavailable.", "zh": "/proc/stat 不可用。", "hi": "/proc/stat अनुपलब्ध।", "es": "/proc/stat no disponible.", "fr": "/proc/stat indisponible.", "ar": "/proc/stat غير متاح.", "pt": "/proc/stat indisponível.", "de": "/proc/stat nicht verfügbar.", "ja": "/proc/stat を取得できません。"},
    "sys.cores_err": {"uk": "По-ядерне навантаження недоступне: {ex}", "en": "Per-core load unavailable: {ex}", "zh": "单核负载不可用：{ex}", "hi": "प्रति-कोर लोड अनुपलब्ध: {ex}", "es": "Carga por núcleo no disponible: {ex}", "fr": "Charge par cœur indisponible : {ex}", "ar": "حمل كل نواة غير متاح: {ex}", "pt": "Carga por núcleo indisponível: {ex}", "de": "Last je Kern nicht verfügbar: {ex}", "ja": "コア別負荷を取得できません：{ex}"},
    "sys.load_na": {"uk": "Load average недоступний на цій платформі.", "en": "Load average unavailable on this platform.", "zh": "此平台不支持 load average。", "hi": "इस प्लेटफ़ॉर्म पर load average अनुपलब्ध।", "es": "Load average no disponible en esta plataforma.", "fr": "Load average indisponible sur cette plateforme.", "ar": "متوسط الحمل غير متاح على هذه المنصة.", "pt": "Load average indisponível nesta plataforma.", "de": "Load average auf dieser Plattform nicht verfügbar.", "ja": "このプラットフォームではロードアベレージを取得できません。"},
    "sys.load_1m": {"uk": "Load 1 хв", "en": "Load 1m", "zh": "1 分钟负载", "hi": "1 मिनट लोड", "es": "Carga 1 min", "fr": "Charge 1 min", "ar": "حمل دقيقة", "pt": "Carga 1 min", "de": "Load 1 Min.", "ja": "1分負荷"},
    "sys.load_5m": {"uk": "Load 5 хв", "en": "Load 5m", "zh": "5 分钟负载", "hi": "5 मिनट लोड", "es": "Carga 5 min", "fr": "Charge 5 min", "ar": "حمل 5 دقائق", "pt": "Carga 5 min", "de": "Load 5 Min.", "ja": "5分負荷"},
    "sys.load_15m": {"uk": "Load 15 хв", "en": "Load 15m", "zh": "15 分钟负载", "hi": "15 मिनट लोड", "es": "Carga 15 min", "fr": "Charge 15 min", "ar": "حمل 15 دقيقة", "pt": "Carga 15 min", "de": "Load 15 Min.", "ja": "15分負荷"},
    "sys.gather_err": {"uk": "Не вдалося зібрати дані: {ex}", "en": "Failed to gather data: {ex}", "zh": "数据收集失败：{ex}", "hi": "डेटा एकत्र करने में विफल: {ex}", "es": "No se pudieron recopilar los datos: {ex}", "fr": "Échec de la collecte des données : {ex}", "ar": "فشل جمع البيانات: {ex}", "pt": "Falha ao coletar dados: {ex}", "de": "Datenabruf fehlgeschlagen: {ex}", "ja": "データ収集に失敗しました：{ex}"},
    "sys.mem_title": {"uk": "Оперативна пам'ять", "en": "Memory", "zh": "内存", "hi": "मेमोरी", "es": "Memoria", "fr": "Mémoire vive", "ar": "الذاكرة", "pt": "Memória", "de": "Arbeitsspeicher", "ja": "メモリ"},
    "sys.mem_sub": {"uk": "RAM, swap і топ-10 процесів за пам'яттю", "en": "RAM, swap and top-10 processes by memory", "zh": "RAM、swap 和内存占用前 10 的进程", "hi": "RAM, swap और मेमोरी के टॉप-10 प्रक्रियाएँ", "es": "RAM, swap y top-10 de procesos por memoria", "fr": "RAM, swap et top 10 des processus par mémoire", "ar": "الذاكرة والتبديل وأفضل 10 عمليات بالذاكرة", "pt": "RAM, swap e top-10 de processos por memória", "de": "RAM, Swap und Top-10-Prozesse nach Speicher", "ja": "RAM・スワップ・メモリ使用トップ10"},
    "sys.mem_total": {"uk": "Всього", "en": "Total", "zh": "总计", "hi": "कुल", "es": "Total", "fr": "Total", "ar": "الإجمالي", "pt": "Total", "de": "Gesamt", "ja": "合計"},
    "sys.mem_used": {"uk": "Зайнято (Total − Available)", "en": "Used (Total − Available)", "zh": "已用（Total − Available）", "hi": "उपयोग (Total − Available)", "es": "Usado (Total − Disponible)", "fr": "Utilisé (Total − Disponible)", "ar": "مستخدم (الإجمالي − المتاح)", "pt": "Usado (Total − Disponível)", "de": "Belegt (Gesamt − Verfügbar)", "ja": "使用中（合計 − 空き）"},
    "sys.mem_free": {"uk": "Вільно (MemFree)", "en": "Free (MemFree)", "zh": "空闲（MemFree）", "hi": "खाली (MemFree)", "es": "Libre (MemFree)", "fr": "Libre (MemFree)", "ar": "حر (MemFree)", "pt": "Livre (MemFree)", "de": "Frei (MemFree)", "ja": "空き（MemFree）"},
    "sys.mem_buffers": {"uk": "Буфери", "en": "Buffers", "zh": "缓冲区", "hi": "बफ़र", "es": "Búferes", "fr": "Buffers", "ar": "المخازن", "pt": "Buffers", "de": "Puffer", "ja": "バッファ"},
    "sys.mem_cached": {"uk": "Кеш", "en": "Cache", "zh": "缓存", "hi": "कैश", "es": "Caché", "fr": "Cache", "ar": "ذاكرة التخزين المؤقت", "pt": "Cache", "de": "Cache", "ja": "キャッシュ"},
    "sys.mem_swap_total": {"uk": "Swap всього", "en": "Swap total", "zh": "swap 总计", "hi": "कुल swap", "es": "Swap total", "fr": "Swap total", "ar": "إجمالي الـswap", "pt": "Swap total", "de": "Swap gesamt", "ja": "スワップ合計"},
    "sys.mem_swap_free": {"uk": "Swap вільно", "en": "Swap free", "zh": "swap 空闲", "hi": "swap खाली", "es": "Swap libre", "fr": "Swap libre", "ar": "swap حر", "pt": "Swap livre", "de": "Swap frei", "ja": "スワップ空き"},
    "sys.mem_used2": {"uk": "Зайнято", "en": "Used", "zh": "已用", "hi": "उपयोग में", "es": "Usado", "fr": "Utilisé", "ar": "مستخدم", "pt": "Usado", "de": "Belegt", "ja": "使用中"},
    "sys.mem_na": {"uk": "Статистика пам'яті недоступна на цій платформі.", "en": "Memory statistics unavailable on this platform.", "zh": "此平台不支持内存统计。", "hi": "इस प्लेटफ़ॉर्म पर मेमोरी आँकड़े अनुपलब्ध।", "es": "Estadísticas de memoria no disponibles en esta plataforma.", "fr": "Statistiques mémoire indisponibles sur cette plateforme.", "ar": "إحصاءات الذاكرة غير متاحة على هذه المنصة.", "pt": "Estatísticas de memória indisponíveis nesta plataforma.", "de": "Speicherstatistiken auf dieser Plattform nicht verfügbar.", "ja": "このプラットフォームではメモリ統計を取得できません。"},
    "sys.ram_top": {"uk": "Топ-10 процесів за RAM", "en": "Top-10 processes by RAM", "zh": "内存占用前 10 的进程", "hi": "RAM के टॉप-10 प्रक्रियाएँ", "es": "Top-10 de procesos por RAM", "fr": "Top 10 des processus par RAM", "ar": "أفضل 10 عمليات بالذاكرة", "pt": "Top-10 de processos por RAM", "de": "Top-10-Prozesse nach RAM", "ja": "メモリ使用トップ10プロセス"},
    "sys.mem_page": {"uk": "Пам'ять", "en": "Memory", "zh": "内存", "hi": "मेमोरी", "es": "Memoria", "fr": "Mémoire", "ar": "الذاكرة", "pt": "Memória", "de": "Speicher", "ja": "メモリ"},
    "sys.gpu_title": {"uk": "GPU", "en": "GPU", "zh": "GPU", "hi": "GPU", "es": "GPU", "fr": "GPU", "ar": "وحدة معالجة الرسومات", "pt": "GPU", "de": "GPU", "ja": "GPU"},
    "sys.gpu_sub": {"uk": "nvidia-smi, compute-процеси та завантажені моделі Ollama", "en": "nvidia-smi, compute processes and loaded Ollama models", "zh": "nvidia-smi、计算进程和已加载的 Ollama 模型", "hi": "nvidia-smi, कंप्यूट प्रक्रियाएँ और लोड किए गए Ollama मॉडल", "es": "nvidia-smi, procesos de cómputo y modelos de Ollama cargados", "fr": "nvidia-smi, processus de calcul et modèles Ollama chargés", "ar": "nvidia-smi وعمليات الحساب ونماذج Ollama المحمّلة", "pt": "nvidia-smi, processos de computação e modelos Ollama carregados", "de": "nvidia-smi, Compute-Prozesse und geladene Ollama-Modelle", "ja": "nvidia-smi、計算プロセス、ロード済みOllamaモデル"},
    "sys.gpu_na_drv": {"uk": "nvidia-smi недоступний — GPU не знайдено або драйвер відсутній.", "en": "nvidia-smi unavailable — no GPU found or driver missing.", "zh": "nvidia-smi 不可用——未找到 GPU 或缺少驱动。", "hi": "nvidia-smi अनुपलब्ध — GPU नहीं मिला या ड्राइवर गायब।", "es": "nvidia-smi no disponible — sin GPU o sin controlador.", "fr": "nvidia-smi indisponible — aucun GPU trouvé ou pilote manquant.", "ar": "nvidia-smi غير متاح — لم يتم العثور على وحدة معالجة رسومات أو التعريف مفقود.", "pt": "nvidia-smi indisponível — nenhuma GPU encontrada ou driver ausente.", "de": "nvidia-smi nicht verfügbar — keine GPU gefunden oder Treiber fehlt.", "ja": "nvidia-smi を取得できません — GPUが見つからないかドライバーがありません。"},
    "sys.th_proc": {"uk": "Процес", "en": "Process", "zh": "进程", "hi": "प्रक्रिया", "es": "Proceso", "fr": "Processus", "ar": "العملية", "pt": "Processo", "de": "Prozess", "ja": "プロセス"},
    "sys.th_vram": {"uk": "VRAM", "en": "VRAM", "zh": "显存", "hi": "VRAM", "es": "VRAM", "fr": "VRAM", "ar": "ذاكرة العرض", "pt": "VRAM", "de": "VRAM", "ja": "VRAM"},
    "sys.th_model": {"uk": "Модель", "en": "Model", "zh": "模型", "hi": "मॉडल", "es": "Modelo", "fr": "Modèle", "ar": "النموذج", "pt": "Modelo", "de": "Modell", "ja": "モデル"},
    "sys.gpu_no_compute": {"uk": "Немає процесів, що використовують GPU для обчислень.", "en": "No processes using the GPU for compute.", "zh": "没有使用 GPU 进行计算的进程。", "hi": "GPU का उपयोग करने वाली कोई प्रक्रिया नहीं।", "es": "No hay procesos que usen la GPU para cómputo.", "fr": "Aucun processus n'utilise le GPU pour le calcul.", "ar": "لا توجد عمليات تستخدم وحدة معالجة الرسومات للحساب.", "pt": "Nenhum processo usando a GPU para computação.", "de": "Keine Prozesse, die die GPU für Berechnungen nutzen.", "ja": "GPUを計算に使用しているプロセスはありません。"},
    "sys.gpu_compute_h": {"uk": "Compute-процеси", "en": "Compute processes", "zh": "计算进程", "hi": "कंप्यूट प्रक्रियाएँ", "es": "Procesos de cómputo", "fr": "Processus de calcul", "ar": "عمليات الحساب", "pt": "Processos de computação", "de": "Compute-Prozesse", "ja": "計算プロセス"},
    "sys.gpu_models_h": {"uk": "Завантажені моделі Ollama (VRAM)", "en": "Loaded Ollama models (VRAM)", "zh": "已加载的 Ollama 模型（显存）", "hi": "लोड किए गए Ollama मॉडल (VRAM)", "es": "Modelos de Ollama cargados (VRAM)", "fr": "Modèles Ollama chargés (VRAM)", "ar": "نماذج Ollama المحمّلة (ذاكرة العرض)", "pt": "Modelos Ollama carregados (VRAM)", "de": "Geladene Ollama-Modelle (VRAM)", "ja": "ロード済みOllamaモデル（VRAM）"},
    "sys.gpu_models_na": {"uk": "Немає завантажених моделей Ollama.", "en": "No loaded Ollama models.", "zh": "没有已加载的 Ollama 模型。", "hi": "कोई लोड किया Ollama मॉडल नहीं।", "es": "No hay modelos de Ollama cargados.", "fr": "Aucun modèle Ollama chargé.", "ar": "لا توجد نماذج Ollama محمّلة.", "pt": "Nenhum modelo Ollama carregado.", "de": "Keine geladenen Ollama-Modelle.", "ja": "ロード済みのOllamaモデルはありません。"},
    "sys.uptime_sub": {"uk": "Час роботи, завантаження системи та перезавантаження", "en": "Uptime, system load and reboots", "zh": "运行时间、系统负载和重启", "hi": "अपटाइम, सिस्टम लोड और रीबूट", "es": "Tiempo activo, carga del sistema y reinicios", "fr": "Durée de fonctionnement, charge système et redémarrages", "ar": "مدة التشغيل وحمل النظام وإعادة التشغيل", "pt": "Tempo ativo, carga do sistema e reinicializações", "de": "Betriebszeit, Systemlast und Neustarts", "ja": "稼働時間・システム負荷・再起動"},
    "sys.t_utc": {"uk": "Час UTC", "en": "UTC time", "zh": "UTC 时间", "hi": "UTC समय", "es": "Hora UTC", "fr": "Heure UTC", "ar": "التوقيت العالمي", "pt": "Hora UTC", "de": "UTC-Zeit", "ja": "UTC時刻"},
    "sys.t_kyiv": {"uk": "Час (Київ)", "en": "Time (Kyiv)", "zh": "时间（基辅）", "hi": "समय (कीव)", "es": "Hora (Kiev)", "fr": "Heure (Kyiv)", "ar": "الوقت (كييف)", "pt": "Hora (Kiev)", "de": "Zeit (Kiew)", "ja": "時刻（キーウ）"},
    "sys.uptime_l2": {"uk": "Аптайм", "en": "Uptime", "zh": "运行时间", "hi": "अपटाइम", "es": "Tiempo activo", "fr": "Disponibilité", "ar": "مدة التشغيل", "pt": "Uptime", "de": "Betriebszeit", "ja": "アップタイム"},
    "sys.boot_l": {"uk": "Останнє завантаження (who -b)", "en": "Last boot (who -b)", "zh": "最近一次启动（who -b）", "hi": "अंतिम बूट (who -b)", "es": "Último arranque (who -b)", "fr": "Dernier démarrage (who -b)", "ar": "آخر إقلاع (who -b)", "pt": "Último boot (who -b)", "de": "Letzter Start (who -b)", "ja": "最終ブート（who -b）"},
    "sys.last_na": {"uk": "Команда last недоступна.", "en": "last command unavailable.", "zh": "last 命令不可用。", "hi": "last कमांड अनुपलब्ध।", "es": "Comando last no disponible.", "fr": "Commande last indisponible.", "ar": "أمر last غير متاح.", "pt": "Comando last indisponível.", "de": "Befehl last nicht verfügbar.", "ja": "lastコマンドを取得できません。"},
    "sys.reboots_h": {"uk": "Останні перезавантаження (last reboot)", "en": "Recent reboots (last reboot)", "zh": "最近的重新启动（last reboot）", "hi": "हाल के रीबूट (last reboot)", "es": "Reinicios recientes (last reboot)", "fr": "Redémarrages récents (last reboot)", "ar": "إعادة التشغيل الأخيرة (last reboot)", "pt": "Reinícios recentes (last reboot)", "de": "Letzte Neustarts (last reboot)", "ja": "最近の再起動（last reboot）"},
    "sys.th_image": {"uk": "Образ", "en": "Image", "zh": "镜像", "hi": "इमेज", "es": "Imagen", "fr": "Image", "ar": "الصورة", "pt": "Imagem", "de": "Image", "ja": "イメージ"},
    "sys.docker_sub": {"uk": "Контейнери, споживання ресурсів і займане місце", "en": "Containers, resource usage and disk space", "zh": "容器、资源占用和磁盘空间", "hi": "कंटेनर, संसाधन उपयोग और डिस्क स्थान", "es": "Contenedores, uso de recursos y espacio en disco", "fr": "Conteneurs, usage des ressources et espace disque", "ar": "الحاويات واستخدام الموارد والمساحة", "pt": "Contêineres, uso de recursos e espaço em disco", "de": "Container, Ressourcennutzung und Speicherplatz", "ja": "コンテナ・リソース使用量・ディスク容量"},
    "sys.docker_na2": {"uk": "docker недоступний або контейнерів немає.", "en": "docker unavailable or no containers.", "zh": "docker 不可用或没有容器。", "hi": "docker अनुपलब्ध या कोई कंटेनर नहीं।", "es": "docker no disponible o sin contenedores.", "fr": "docker indisponible ou aucun conteneur.", "ar": "docker غير متاح أو لا توجد حاويات.", "pt": "docker indisponível ou sem contêineres.", "de": "docker nicht verfügbar oder keine Container.", "ja": "docker 利用不可またはコンテナがありません。"},
    "sys.stats_na": {"uk": "docker stats недоступний.", "en": "docker stats unavailable.", "zh": "docker stats 不可用。", "hi": "docker stats अनुपलब्ध।", "es": "docker stats no disponible.", "fr": "docker stats indisponible.", "ar": "docker stats غير متاح.", "pt": "docker stats indisponível.", "de": "docker stats nicht verfügbar.", "ja": "docker stats を取得できません。"},
    "sys.df_na": {"uk": "docker system df недоступний.", "en": "docker system df unavailable.", "zh": "docker system df 不可用。", "hi": "docker system df अनुपलब्ध।", "es": "docker system df no disponible.", "fr": "docker system df indisponible.", "ar": "docker system df غير متاح.", "pt": "docker system df indisponível.", "de": "docker system df nicht verfügbar.", "ja": "docker system df を取得できません。"}
})

NAMES = {"uk": "Українська", "en": "English", "zh": "中文", "hi": "हिन्दी", "es": "Español",
         "fr": "Français", "ar": "العربية", "pt": "Português", "de": "Deutsch", "ja": "日本語"}

def _user_lang():
    with _LANG_LOCK:
        try:
            code = json.loads(LANG_FILE.read_text(encoding="utf-8")).get("lang", DEFAULT_LANG)
            return code if code in SUPPORTED else DEFAULT_LANG
        except (OSError, ValueError, AttributeError, TypeError):
            return DEFAULT_LANG

def set_lang(code):
    if code not in SUPPORTED:
        return False
    with _LANG_LOCK:
        return _write_language(code)


def _write_language(code):
    LANG_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=LANG_FILE.parent,
                                         prefix="lang-", suffix=".tmp", delete=False) as stream:
            tmp = Path(stream.name)
            json.dump({"lang": code}, stream)
        os.replace(tmp, LANG_FILE)
        return True
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _migrate_legacy_language(legacy=None):
    """Keep an existing checkout's preference; explicit storage overrides start isolated."""
    legacy = Path(legacy) if legacy else Path(__file__).parent / "data" / "lang.json"
    if os.environ.get("LOCALHUB_DATA_DIR") or LANG_FILE.exists() or legacy.resolve() == LANG_FILE.resolve():
        return
    try:
        code = json.loads(legacy.read_text(encoding="utf-8")).get("lang")
        if code in SUPPORTED:
            set_lang(code)
    except (OSError, ValueError, AttributeError, TypeError):
        pass

def tr(key, lang=None):
    lang = lang or _user_lang()
    row = T.get(key)
    if row is None:
        return key
    return row.get(lang) or row["uk"]

def is_rtl(lang=None):
    return (lang or _user_lang()) in RTL


# ---- 0.2.21: реєстрація ключів модулями + множинна форма (CLDR) ----
def register(prefix, table):
    """Реєстрація ключів модуля: table = {ім'я_без_префікса: {lang: текст}}.
    Модулі викликають і18n.register("mod", {...}) на рівні імпорту — конфліктів
    у спільному i18n.py при паралельній роботі немає."""
    for name, row in table.items():
        T[f"{prefix}.{name}"] = row

# категорії множини за CLDR (спрощено до вживаних у панелі)
_PLURAL_RULES = {
    "uk": lambda i: "one" if i % 10 == 1 and i % 100 != 11 else
                    ("few" if 2 <= i % 10 <= 4 and not 12 <= i % 100 <= 14 else "many"),
    "en": lambda i: "one" if i == 1 else "other",
    "de": lambda i: "one" if i == 1 else "other",
    "pt": lambda i: "one" if i == 1 else "other",
    "es": lambda i: "one" if i == 1 else "other",
    "hi": lambda i: "one" if i == 1 else "other",
    "fr": lambda i: "one" if i in (0, 1) else "other",
    "zh": lambda i: "other",
    "ja": lambda i: "other",
    "ar": lambda i: "zero" if i == 0 else "one" if i == 1 else "two" if i == 2 else
                    ("few" if 3 <= i % 100 <= 10 else "many" if 11 <= i % 100 <= 99 else "other"),
}

def plural(n, key, lang=None):
    """Множинна форма: plural(3, 'bugs.reports') -> T['bugs.reports_few'] (для uk).
    Немає категорії-ключа — фолбек на _other, потім на сам ключ."""
    lang = lang or _user_lang()
    cat = _PLURAL_RULES.get(lang, _PLURAL_RULES["en"])(abs(int(n)))
    row = T.get(f"{key}_{cat}")
    if row is None:
        row = T.get(f"{key}_other")
    if row is None:
        return key
    return row.get(lang) or row["uk"]

def dir_attr(lang=None):
    """Атрибут напрямку письма для standalone-сторінок: ' dir=rtl' для арабської."""
    return " dir='rtl'" if is_rtl(lang) else ""


# ---- UI-polish 2026-11-29 (додано до циклу ui-review; агенти лише споживають tr) ----
T.update({
    "ui.language": {"uk": "Мова", "en": "Language", "zh": "语言", "hi": "भाषा", "es": "Idioma", "fr": "Langue", "ar": "اللغة", "pt": "Idioma", "de": "Sprache", "ja": "言語"},
    "ui.resize_sidebar": {"uk": "Змінити ширину меню", "en": "Resize sidebar", "zh": "调整侧栏宽度", "hi": "साइडबार का आकार बदलें", "es": "Cambiar ancho del menú", "fr": "Redimensionner le menu", "ar": "تغيير عرض الشريط الجانبي", "pt": "Redimensionar menu", "de": "Seitenleiste vergrößern oder verkleinern", "ja": "サイドバーの幅を変更"},
    "login.wrong": {"uk": "Невірний пароль.", "en": "Incorrect password.", "zh": "密码错误。", "hi": "गलत पासवर्ड।", "es": "Contraseña incorrecta.", "fr": "Mot de passe incorrect.", "ar": "كلمة المرور غير صحيحة.", "pt": "Palavra-passe incorreta.", "de": "Falsches Passwort.", "ja": "パスワードが正しくありません。"},
    "ui.net_err": {"uk": "Помилка мережі. Спробуйте ще раз.", "en": "Network error. Please try again.", "zh": "网络错误，请重试。", "hi": "नेटवर्क त्रुटि। पुनः प्रयास करें।", "es": "Error de red. Inténtelo de nuevo.", "fr": "Erreur réseau. Veuillez réessayer.", "ar": "خطأ في الشبكة. حاول مرة أخرى.", "pt": "Erro de rede. Tente novamente.", "de": "Netzwerkfehler. Bitte erneut versuchen.", "ja": "ネットワークエラーです。もう一度お試しください。"},
})

_migrate_legacy_language()
