#!/usr/bin/env python3
"""LocalHub v2 — PWA: manifest.webmanifest, іконки, service worker, сторінка встановлення.

Панель працює по http у локальній мережі. Можливості залежать від контексту:
  - manifest, іконки, theme-color і standalone-режим ПРАЦЮЮТЬ і по http
    (Chrome/Android, частково iOS через «На головний екран»);
  - service worker браузер активує ЛИШЕ в безпечному контексті (https або
    localhost), тому JS-реєстрація на сторінці /pwa захищена перевіркою
    location.protocol === 'https:' або hostname localhost/127.0.0.1 —
    по звичайному http у LAN вона тихо пропускається, без помилок у консолі;
  - web push через власний сервер (VAPID) не використовується: сповіщення
    приходять через ntfy-канал (розділ «Хаб сповіщень»), який шле push
    на телефон без свого сервера.

Іконки генеруються при першому запуску чистим Python (zlib + struct) у DATA/pwa/.
Маршрути /manifest.webmanifest, /pwa/icon-*.png, /sw.js — БЕЗ auth: браузер грузить
їх до логіна, але вони не містять секретів. Сторінка /pwa — за звичайною сесією.
"""
import struct, zlib

import i18n as _i18n
from fastapi import APIRouter, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               PlainTextResponse, RedirectResponse)

from common import DATA, e, head, page, session_ok, set_ip

# i18n: ключі модуля PWA. uk-значення — дослівні рядки сторінки /pwa.
# manifest.webmanifest локалізується під поточну мову (data/lang.json):
# name/short_name/description — ключі pwa.mf_*; іконки та service worker —
# машинні поля, їх не перекладаємо.
_i18n.register("pwa", {
    "title":           {"uk": "PWA — встановлення", "en": "PWA — install", "zh": "PWA — 安装", "hi": "PWA — इंस्टॉलेशन", "es": "PWA — instalación", "fr": "PWA — installation", "ar": "PWA — التثبيت", "pt": "PWA — instalação", "de": "PWA — Installation", "ja": "PWA — インストール"},
    "sub":             {"uk": "Встановлення панелі як застосунку на телефон або комп'ютер", "en": "Install the panel as an app on a phone or computer", "zh": "将面板安装为手机或电脑上的应用", "hi": "पैनल को फ़ोन या कंप्यूटर पर ऐप के रूप में इंस्टॉल करें", "es": "Instalar el panel como aplicación en el teléfono o el ordenador", "fr": "Installer le panneau comme application sur téléphone ou ordinateur", "ar": "تثبيت اللوحة كتطبيق على الهاتف أو الحاسوب", "pt": "Instalar o painel como aplicativo no celular ou computador", "de": "Panel als App auf dem Telefon oder Computer installieren", "ja": "パネルをスマホやパソコンにアプリとしてインストール"},
    "chrome_b":        {"uk": "Android / Chrome, десктоп:", "en": "Android / Chrome, desktop:", "zh": "Android / Chrome，桌面端：", "hi": "Android / Chrome, डेस्कटॉप:", "es": "Android / Chrome, escritorio:", "fr": "Android / Chrome, ordinateur :", "ar": "Android / Chrome، سطح المكتب:", "pt": "Android / Chrome, desktop:", "de": "Android / Chrome, Desktop:", "ja": "Android / Chrome、デスクトップ："},
    "chrome_hint":     {"uk": "скористайтеся кнопкою нижче або меню браузера -> «Встановити застосунок».", "en": "use the button below or the browser menu -> \u201cInstall app\u201d.", "zh": "使用下面的按钮，或浏览器菜单 -> “安装应用”。", "hi": "नीचे वाले बटन का उपयोग करें या ब्राउज़र मेनू -> “ऐप इंस्टॉल करें”।", "es": "use el botón de abajo o el menú del navegador -> «Instalar aplicación».", "fr": "utilisez le bouton ci-dessous ou le menu du navigateur -> « Installer l'application ».", "ar": "استخدم الزر أدناه أو قائمة المتصفح -> «تثبيت التطبيق».", "pt": "use o botão abaixo ou o menu do navegador -> «Instalar aplicativo».", "de": "nutzen Sie die Schaltfläche unten oder das Browsermenü -> „App installieren“.", "ja": "下のボタンを使うか、ブラウザのメニュー -> 「アプリをインストール」からどうぞ。"},
    "btn":             {"uk": "Встановити застосунок", "en": "Install app", "zh": "安装应用", "hi": "ऐप इंस्टॉल करें", "es": "Instalar aplicación", "fr": "Installer l'application", "ar": "تثبيت التطبيق", "pt": "Instalar aplicativo", "de": "App installieren", "ja": "アプリをインストール"},
    "btn_note":        {"uk": "Кнопка з'явиться, коли браузер дозволить встановлення (beforeinstallprompt).", "en": "The button appears when the browser allows installation (beforeinstallprompt).", "zh": "当浏览器允许安装时会出现按钮（beforeinstallprompt）。", "hi": "जब ब्राउज़र इंस्टॉलेशन की अनुमति देगा तब बटन दिखेगा (beforeinstallprompt)।", "es": "El botón aparecerá cuando el navegador permita la instalación (beforeinstallprompt).", "fr": "Le bouton apparaîtra quand le navigateur autorisera l'installation (beforeinstallprompt).", "ar": "سيظهر الزر عندما يسمح المتصفح بالتثبيت (beforeinstallprompt).", "pt": "O botão aparecerá quando o navegador permitir a instalação (beforeinstallprompt).", "de": "Die Schaltfläche erscheint, wenn der Browser die Installation erlaubt (beforeinstallprompt).", "ja": "ブラウザがインストールを許可するとボタンが表示されます（beforeinstallprompt）。"},
    "ios_b":           {"uk": "iOS / Safari:", "en": "iOS / Safari:", "zh": "iOS / Safari：", "hi": "iOS / Safari:", "es": "iOS / Safari:", "fr": "iOS / Safari :", "ar": "iOS / Safari:", "pt": "iOS / Safari:", "de": "iOS / Safari:", "ja": "iOS / Safari："},
    "ios_hint":        {"uk": "кнопка «Поділитися» -> «На головний екран» -> «Додати».", "en": "the Share button -> \u201cAdd to Home Screen\u201d -> \u201cAdd\u201d.", "zh": "“分享”按钮 -> “添加到主屏幕” -> “添加”。", "hi": "“शेयर” बटन -> “होम स्क्रीन पर जोड़ें” -> “जोड़ें”।", "es": "botón «Compartir» -> «Añadir a la pantalla de inicio» -> «Añadir».", "fr": "bouton « Partager » -> « Sur l'écran d'accueil » -> « Ajouter ».", "ar": "زر «مشاركة» -> «إضافة إلى الشاشة الرئيسية» -> «إضافة».", "pt": "botão «Compartilhar» -> «Adicionar à tela de início» -> «Adicionar».", "de": "Taste „Teilen“ -> „Zum Home-Bildschirm“ -> „Hinzufügen“.", "ja": "「共有」ボタン -> 「ホーム画面に追加」 -> 「追加」。"},
    "android_b":       {"uk": "Android / Chrome вручну:", "en": "Android / Chrome manually:", "zh": "Android / Chrome 手动：", "hi": "Android / Chrome मैन्युअल रूप से:", "es": "Android / Chrome manualmente:", "fr": "Android / Chrome manuellement :", "ar": "Android / Chrome يدويًا:", "pt": "Android / Chrome manualmente:", "de": "Android / Chrome manuell:", "ja": "Android / Chrome 手動："},
    "android_hint":    {"uk": "меню -> «Встановити застосунок» (або «Додати на головний екран»).", "en": "menu -> \u201cInstall app\u201d (or \u201cAdd to Home Screen\u201d).", "zh": "菜单 -> “安装应用”（或“添加到主屏幕”）。", "hi": "मेनू -> “ऐप इंस्टॉल करें” (या “होम स्क्रीन पर जोड़ें”)।", "es": "menú -> «Instalar aplicación» (o «Añadir a la pantalla de inicio»).", "fr": "menu -> « Installer l'application » (ou « Ajouter à l'écran d'accueil »).", "ar": "القائمة -> «تثبيت التطبيق» (أو «إضافة إلى الشاشة الرئيسية»).", "pt": "menu -> «Instalar aplicativo» (ou «Adicionar à tela de início»).", "de": "Menü -> „App installieren“ (oder „Zum Home-Bildschirm hinzufügen“).", "ja": "メニュー -> 「アプリをインストール」（または「ホーム画面に追加」）。"},
    "https_ok_b":      {"uk": "Працює без HTTPS:", "en": "Works without HTTPS:", "zh": "无需 HTTPS 即可工作：", "hi": "HTTPS के बिना काम करता है:", "es": "Funciona sin HTTPS:", "fr": "Fonctionne sans HTTPS :", "ar": "يعمل بدون HTTPS:", "pt": "Funciona sem HTTPS:", "de": "Funktioniert ohne HTTPS:", "ja": "HTTPS なしで動作："},
    "https_ok_hint":   {"uk": "іконка, назва, колір теми і standalone-режим — панель відкривається окремим вікном без адресного рядка.", "en": "icon, name, theme color and standalone mode — the panel opens in its own window without the address bar.", "zh": "图标、名称、主题色和独立模式——面板以不带地址栏的独立窗口打开。", "hi": "आइकन, नाम, थीम रंग और स्टैंडअलोन मोड — पैनल एड्रेस बार के बिना अलग विंडो में खुलता है।", "es": "icono, nombre, color del tema y modo standalone — el panel se abre en una ventana propia sin barra de direcciones.", "fr": "icône, nom, couleur du thème et mode standalone — le panneau s'ouvre dans sa propre fenêtre sans barre d'adresse.", "ar": "الأيقونة والاسم ولون السمة ووضع standalone — تُفتح اللوحة في نافذة مستقلة دون شريط العنوان.", "pt": "ícone, nome, cor do tema e modo standalone — o painel abre em janela própria sem barra de endereço.", "de": "Symbol, Name, Theme-Farbe und Standalone-Modus — das Panel öffnet sich in einem eigenen Fenster ohne Adressleiste.", "ja": "アイコン、名前、テーマカラー、スタンドアロンモード — パネルはアドレスバーなしの独立したウィンドウで開きます。"},
    "https_no_b":      {"uk": "Потребує https або localhost:", "en": "Requires https or localhost:", "zh": "需要 https 或 localhost：", "hi": "https या localhost ज़रूरी है:", "es": "Requiere https o localhost:", "fr": "Nécessite https ou localhost :", "ar": "يتطلب https أو localhost:", "pt": "Requer https ou localhost:", "de": "Benötigt https oder localhost:", "ja": "https または localhost が必要："},
    "https_no_hint":   {"uk": "офлайн-режим і web push — service worker активується лише в безпечному контексті: сторінка має бути відкрита по https або на localhost; у локальній мережі по звичайному http він не працює, реєстрація тихо пропускається (без помилок у консолі).", "en": "offline mode and web push — the service worker only runs in a secure context: the page must be opened over https or on localhost; on plain http in the local network it does not work, registration is silently skipped (no console errors).", "zh": "离线模式和 web push——service worker 仅在安全上下文中运行：页面必须通过 https 或在 localhost 上打开；本地网络中的普通 http 下它不可用，注册会被静默跳过（控制台无报错）。", "hi": "ऑफ़लाइन मोड और web push — service worker केवल सुरक्षित संदर्भ में चलता है: पेज https पर या localhost पर खुला होना चाहिए; स्थानीय नेटवर्क में साधारण http पर यह काम नहीं करता, पंजीकरण चुपचाप छोड़ दिया जाता है (कंसोल में कोई त्रुटि नहीं)।", "es": "modo sin conexión y web push — el service worker solo funciona en contexto seguro: la página debe abrirse por https o en localhost; por http normal en la red local no funciona, el registro se omite silenciosamente (sin errores en la consola).", "fr": "mode hors ligne et web push — le service worker ne fonctionne que dans un contexte sécurisé : la page doit être ouverte en https ou sur localhost ; en http simple sur le réseau local il ne fonctionne pas, l'enregistrement est ignoré silencieusement (aucune erreur console).", "ar": "وضع عدم الاتصال و web push — يعمل service worker في السياق الآمن فقط: يجب فتح الصفحة عبر https أو على localhost؛ عبر http العادي في الشبكة المحلية لا يعمل، ويُتجاهل التسجيل بصمت (بدون أخطاء في وحدة التحكم).", "pt": "modo offline e web push — o service worker só funciona em contexto seguro: a página deve ser aberta por https ou em localhost; por http comum na rede local não funciona, o registro é silenciosamente ignorado (sem erros no console).", "de": "Offline-Modus und Web-Push — der Service Worker läuft nur in einem sicheren Kontext: die Seite muss über https oder auf localhost geöffnet sein; über einfaches http im lokalen Netz funktioniert er nicht, die Registrierung wird still übersprungen (ohne Konsolenfehler).", "ja": "オフラインモードと web push — service worker は安全なコンテキストでのみ動作します。ページは https または localhost で開く必要があります。ローカルネットワークの通常の http では動作せず、登録は静かにスキップされます（コンソールにエラーは出ません）。"},
    "notify_b":        {"uk": "Сповіщення:", "en": "Notifications:", "zh": "通知：", "hi": "सूचनाएँ:", "es": "Notificaciones:", "fr": "Notifications :", "ar": "الإشعارات:", "pt": "Notificações:", "de": "Benachrichtigungen:", "ja": "通知："},
    "notify_pre":      {"uk": "приходять через ntfy-канал (розділ ", "en": "arrive via the ntfy channel (section ", "zh": "通过 ntfy 频道发送（章节 ", "hi": "ntfy चैनल से आती हैं (खंड ", "es": "llegan a través del canal ntfy (sección ", "fr": "arrivent via le canal ntfy (section ", "ar": "تصل عبر قناة ntfy (القسم ", "pt": "chegam pelo canal ntfy (seção ", "de": "kommen über den ntfy-Kanal (Abschnitt ", "ja": "ntfy チャネル経由で届きます（セクション "},
    "notify_post":     {"uk": ") — ntfy шле push на телефон без власного push-сервера.", "en": ") — ntfy sends push to the phone without its own push server.", "zh": "）——ntfy 无需自建推送服务器即可向手机推送。", "hi": ") — ntfy बिना अपने push सर्वर के फ़ोन पर push भेजता है।", "es": ") — ntfy envía push al teléfono sin servidor push propio.", "fr": ") — ntfy envoie un push au téléphone sans serveur push dédié.", "ar": ") — يرسل ntfy إشعارات push إلى الهاتف دون خادم push خاص.", "pt": ") — o ntfy envia push para o celular sem servidor push próprio.", "de": ") — ntfy sendet Push aufs Telefon ohne eigenen Push-Server.", "ja": "）— ntfy は専用の push サーバーなしでスマホへプッシュ通知を送ります。"},
    "installed":       {"uk": "Застосунок уже встановлено.", "en": "App is already installed.", "zh": "应用已安装。", "hi": "ऐप पहले से इंस्टॉल है।", "es": "La aplicación ya está instalada.", "fr": "L'application est déjà installée.", "ar": "التطبيق مثبّت بالفعل.", "pt": "O aplicativo já está instalado.", "de": "App ist bereits installiert.", "ja": "アプリはすでにインストールされています。"},
    # manifest.webmanifest: локалізується під поточну мову (uk — дослівно старий hardcoded-рядок)
    "mf_name":         {"uk": "LocalHub", "en": "LocalHub", "zh": "LocalHub", "hi": "LocalHub", "es": "LocalHub", "fr": "LocalHub", "ar": "LocalHub", "pt": "LocalHub", "de": "LocalHub", "ja": "LocalHub"},
    "mf_short":        {"uk": "LocalHub", "en": "LocalHub", "zh": "LocalHub", "hi": "LocalHub", "es": "LocalHub", "fr": "LocalHub", "ar": "LocalHub", "pt": "LocalHub", "de": "LocalHub", "ja": "LocalHub"},
    "mf_desc":         {"uk": "Домашня панель керування сервером (LAN)", "en": "Home server control panel (LAN)", "zh": "家庭服务器控制面板（局域网）", "hi": "होम सर्वर नियंत्रण पैनल (LAN)", "es": "Panel de control del servidor doméstico (LAN)", "fr": "Panneau de contrôle du serveur domestique (LAN)", "ar": "لوحة التحكم بالخادم المنزلي (الشبكة المحلية)", "pt": "Painel de controle do servidor doméstico (LAN)", "de": "Kontrollpanel für den Heimserver (LAN)", "ja": "ホームサーバー管理パネル（LAN）"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

from pathlib import Path

PWA_DIR = DATA / "pwa"
BG = (0x0E, 0x10, 0x13)      # --bg
ACC = (0x5B, 0x8C, 0xFF)     # --acc

# ---------- мінімальний PNG-writer (тільки stdlib: zlib + struct) ----------
def _chunk(tag: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

def _icon_png(size: int) -> bytes:
    """Суцільний квадрат #0e1013 з рамкою #5b8cff і літерою «L».

    8-бітний RGB (colortype 2), filter type 0 на кожному рядку, один IDAT.
    """
    u = max(1, size // 100)
    f = 6 * u                        # товщина рамки
    x0v, x1v = 32 * u, 46 * u        # вертикальний штрих «L»
    y0v, y1v = 26 * u, 74 * u
    x0h, x1h = 32 * u, 68 * u        # горизонтальна «п'ята» «L»
    y0h, y1h = 62 * u, 74 * u
    rows = []
    for y in range(size):
        row = bytearray((0,))        # filter type 0 (None) перед кожним рядком
        for x in range(size):
            if x < f or y < f or x >= size - f or y >= size - f:
                c = ACC              # рамка
            elif (x0v <= x < x1v and y0v <= y < y1v) or (x0h <= x < x1h and y0h <= y < y1h):
                c = ACC              # літера L
            else:
                c = BG
            row += bytes(c)
        rows.append(bytes(row))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
            + _chunk(b"IEND", b""))

def _ensure_icons():
    try:
        PWA_DIR.mkdir(parents=True, exist_ok=True)
        for s in (192, 512):
            p = PWA_DIR / f"icon-{s}.png"
            if not p.exists() or p.stat().st_size == 0:
                p.write_bytes(_icon_png(s))
    except Exception as ex:
        print("app_pwa: не вдалося згенерувати іконки:", ex)

_ensure_icons()

# ---------- маршрути без auth (іконки/manifest/sw не містять секретів) ----------
@router.get("/manifest.webmanifest")
def manifest():
    # manifest без auth: мова — поточний рантайм-стан панелі (data/lang.json)
    lang = _i18n._user_lang()
    return JSONResponse({
        "name": _i18n.tr("pwa.mf_name", lang),
        "short_name": _i18n.tr("pwa.mf_short", lang),
        "description": _i18n.tr("pwa.mf_desc", lang),
        "id": "/",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#15181c",
        "theme_color": "#15181c",
        "lang": lang,
        "langs": list(_i18n.SUPPORTED),
        "icons": [
            {"src": "/pwa/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/pwa/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    })

@router.get("/pwa/icon-{size}.png")
def pwa_icon(size: int):
    if size not in (192, 512):
        return JSONResponse({"error": "not found"}, status_code=404)
    p = PWA_DIR / f"icon-{size}.png"
    if not p.exists() or p.stat().st_size == 0:
        _ensure_icons()
    if not p.exists():
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(p, media_type="image/png",
                        headers={"Cache-Control": "public, max-age=604800"})

# шрифти інтерфейсу (woff2) — статичні файли без секретів, як і іконки
FONTS_DIR = Path(__file__).resolve().parent / "fonts"

@router.get("/fonts/{fname}")
def font_file(fname: str):
    # тільки прості імена файлів зі білим списком розширень — без шляхів
    if "/" in fname or "\\" in fname or ".." in fname or not fname.endswith(".woff2"):
        return JSONResponse({"error": "not found"}, status_code=404)
    p = FONTS_DIR / fname
    if not p.exists():
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(p, media_type="font/woff2",
                        headers={"Cache-Control": "public, max-age=2592000"})

# service worker: чому мінімальний — див. коментар всередині.
_SW_JS = """/* LocalHub service worker — НАВМИСНО мінімальний.
   Панель працює по http у локальній мережі, а service worker браузери
   активують лише в безпечному контексті (https або localhost) — по звичайному
   http LAN цей файл ніколи не виконається; сторінка /pwa реєструє його саме
   за цією умовою:
     if ('serviceWorker' in navigator && (location.protocol === 'https:' ||
         location.hostname === 'localhost' || location.hostname === '127.0.0.1'))
   Тому мінімум функцій: cache-first лише для дрібної статики (CSS, іконки,
   manifest), network-only для всього іншого — API, сторінки та телеметрію
   ніколи не віддаємо з кеша (застарілі дані панелі керування небезпечні).
   Офлайн-режим і web push по звичайному http у LAN недоступні; сповіщення
   йдуть через ntfy-канал (розділ «Хаб сповіщень») — push на телефон без
   власного сервера. */
const CACHE = 'localhub-static-v1';
const STATIC = ['/manifest.webmanifest', '/pwa/icon-192.png', '/pwa/icon-512.png'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE)
    .then((c) => c.addAll(STATIC))
    .then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  // network-only: не-GET, крос-домен, сторінки й API — просто не втручаємось
  if (e.request.method !== 'GET' || url.origin !== self.location.origin) return;
  const isStatic = url.pathname.endsWith('.css') || STATIC.includes(url.pathname);
  if (!isStatic) return;
  // cache-first лише для статики
  e.respondWith(
    caches.match(e.request).then((hit) => hit || fetch(e.request).then((resp) => {
      if (resp.ok) caches.open(CACHE).then((c) => c.put(e.request, resp.clone()));
      return resp;
    }))
  );
});
"""

@router.get("/sw.js")
def service_worker():
    return PlainTextResponse(_SW_JS, media_type="application/javascript; charset=utf-8",
                             headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

# ---------- сторінка встановлення (за сесією) ----------
_INSTALL_JS = """<script>
(function () {
  var btn = document.getElementById('pwa-install');
  var note = document.getElementById('pwa-note');
  var deferred = null;
  function standalone() {
    return window.matchMedia('(display-mode: standalone)').matches
        || window.navigator.standalone === true;
  }
  if (standalone()) {
    note.textContent = __PWA_INSTALLED__;
    return;
  }
  window.addEventListener('beforeinstallprompt', function (ev) {
    ev.preventDefault();            // прибираємо авто-банер, показуємо свою кнопку
    deferred = ev;
    btn.style.display = 'inline-block';
    note.textContent = '';
  });
  btn.addEventListener('click', function () {
    if (!deferred) return;
    deferred.prompt();
    deferred.userChoice.then(function () {
      deferred = null;
      btn.style.display = 'none';
    });
  });
  // Service worker реєструємо лише в безпечному контексті (браузери вважають
  // безпечними https і localhost; по звичайному http у LAN SW не активується
  // взагалі) — перевірка лише прибирає консольні помилки.
  if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost' || location.hostname === '127.0.0.1')) {
    navigator.serviceWorker.register('/sw.js').catch(function () {});
  }
})();
</script>"""

def _js_str(s: str) -> str:
    """Екранування тексту для вставки в рядковий літерал JS (note.textContent)."""
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"

@router.get("/pwa", response_class=HTMLResponse)
def pwa_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    body = (head(e(tr("pwa.title")), e(tr("pwa.sub")))
        + f"""<div class='card'>
<p><b>{e(tr('pwa.chrome_b'))}</b> {e(tr('pwa.chrome_hint'))}</p>
<p><button id='pwa-install' style='display:none'>{e(tr('pwa.btn'))}</button></p>
<p id='pwa-note' class='mut' style='margin:8px 0 0'>{e(tr('pwa.btn_note'))}</p>
<hr style='border:none;border-top:1px solid #262c38;margin:14px 0'>
<p><b>{e(tr('pwa.ios_b'))}</b> {e(tr('pwa.ios_hint'))}</p>
<p><b>{e(tr('pwa.android_b'))}</b> {e(tr('pwa.android_hint'))}</p>
</div>
<div class='card'>
<p><b>{e(tr('pwa.https_ok_b'))}</b> {e(tr('pwa.https_ok_hint'))}</p>
<p><b>{e(tr('pwa.https_no_b'))}</b> {e(tr('pwa.https_no_hint'))}</p>
<p class='ok'><b>{e(tr('pwa.notify_b'))}</b> {e(tr('pwa.notify_pre'))}<a href='/notify'>{e(tr('nav.notify'))}</a>{e(tr('pwa.notify_post'))}</p>
</div>"""
        + _INSTALL_JS.replace("__PWA_INSTALLED__", "'\\u2713 ' + " + _js_str(tr("pwa.installed"))))
    return page(tr("nav.pwa"), body, "/pwa")
