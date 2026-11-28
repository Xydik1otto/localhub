#!/usr/bin/env python3
"""LocalHub v2 — PWA: manifest.webmanifest, іконки, service worker, сторінка встановлення.

Панель працює по http (БЕЗ HTTPS) у локальній мережі. Без HTTPS:
  - manifest, іконки, theme-color і standalone-режим ПРАЦЮЮТЬ (Chrome/Android,
    частково iOS через «На головний екран»);
  - service worker браузер активує ЛИШЕ в безпечному контексті, тому JS-реєстрація
    на сторінці /pwa захищена перевіркою location.protocol === 'https:' —
    по http вона тихо пропускається, без помилок у консолі;
  - web push через власний сервер (VAPID) не використовується: сповіщення
    приходять через ntfy-канал (розділ «Хаб сповіщень»), який шле push
    на телефон без свого сервера.

Іконки генеруються при першому запуску чистим Python (zlib + struct) у DATA/pwa/.
Маршрути /manifest.webmanifest, /pwa/icon-*.png, /sw.js — БЕЗ auth: браузер грузить
їх до логіна, але вони не містять секретів. Сторінка /pwa — за звичайною сесією.
"""
import struct, zlib

from fastapi import APIRouter, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               PlainTextResponse, RedirectResponse)

from common import DATA, e, head, page, session_ok, set_ip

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
    return JSONResponse({
        "name": "LocalHub",
        "short_name": "LocalHub",
        "description": "Домашня панель керування сервером (LAN)",
        "id": "/",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#15181c",
        "theme_color": "#15181c",
        "lang": "uk",
        "langs": ["uk", "en"],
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
   Панель працює по http (без HTTPS) у локальній мережі, а service worker
   браузери активують лише в безпечному контексті — тобто по http цей файл
   ніколи не виконається; сторінка /pwa реєструє його тільки за https:
     if ('serviceWorker' in navigator && location.protocol === 'https:')
   Тому мінімум функцій: cache-first лише для дрібної статики (CSS, іконки,
   manifest), network-only для всього іншого — API, сторінки та телеметрію
   ніколи не віддаємо з кеша (застарілі дані панелі керування небезпечні).
   Офлайн-режим і web push без HTTPS недоступні; сповіщення йдуть через
   ntfy-канал (розділ «Хаб сповіщень») — push на телефон без власного сервера. */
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
    note.textContent = '\\u2713 Застосунок уже встановлено.';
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
  // Service worker реєструємо ТІЛЬКИ за https: панель працює по http,
  // де браузер SW все одно не активує — перевірка прибирає консольні помилки.
  if ('serviceWorker' in navigator && location.protocol === 'https:') {
    navigator.serviceWorker.register('/sw.js').catch(function () {});
  }
})();
</script>"""

@router.get("/pwa", response_class=HTMLResponse)
def pwa_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    body = (head("PWA — встановлення",
                 "Встановлення панелі як застосунку на телефон або комп'ютер")
        + """<div class='card'>
<p><b>Android / Chrome, десктоп:</b> скористайтеся кнопкою нижче або меню браузера -> «Встановити застосунок».</p>
<p><button id='pwa-install' style='display:none'>Встановити застосунок</button></p>
<p id='pwa-note' class='mut' style='margin:8px 0 0'>Кнопка з'явиться, коли браузер дозволить встановлення (beforeinstallprompt).</p>
<hr style='border:none;border-top:1px solid #262c38;margin:14px 0'>
<p><b>iOS / Safari:</b> кнопка «Поділитися» -> «На головний екран» -> «Додати».</p>
<p><b>Android / Chrome вручну:</b> меню -> «Встановити застосунок» (або «Додати на головний екран»).</p>
</div>
<div class='card'>
<p><b>Працює без HTTPS:</b> іконка, назва, колір теми і standalone-режим — панель відкривається окремим вікном без адресного рядка.</p>
<p><b>Не працює без HTTPS:</b> офлайн-режим і web push — service worker активується лише в безпечному контексті; реєстрація виконується тільки якщо сторінка відкрита по https, інакше тихо пропускається (без помилок у консолі).</p>
<p class='ok'><b>Сповіщення:</b> приходять через ntfy-канал (розділ <a href='/notify'>Хаб сповіщень</a>) — ntfy шле push на телефон без власного push-сервера.</p>
</div>"""
        + _INSTALL_JS)
    return page("PWA", body, "/pwa")
