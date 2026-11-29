#!/usr/bin/env python3
"""LocalHub v2 — перевірка оновлень (passive, без автокачання: канал вузький ~0.3 МБ/с).

Секції:
  а) Моделі — стан кожної встановленої моделі проти реєстру ollama.com
     (curl https://ollama.com/<base>/tags, на Windows — резерв через urllib,
     максимум 15 моделей за один чек,
     результати кешуються в DATA/update_check.json з TTL 6 год);
  б) Панель і система — версія Ollama, версія панелі, ОС, apt-оновлення.

Оновлення НІКОЛИ не качаються автоматично — лише кнопка «Оновити модель»
запускає pull (реюз pull_jobs з app_models).
"""
import json, platform as _platform, re, threading, time, uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import i18n as _i18n
from common import (DATA, IS_LINUX, IS_WINDOWS, OLLAMA, PANEL_VERSION, audit, e,
                    fmt_size, head, ollama_api, page, run_cmd, session_ok, set_ip)

# ---------- i18n: ключі модуля update (реєстрація на рівні імпорту) ----------
_i18n.register("update", {
    "sub": {"uk": "Пасивна перевірка нових версій моделей, панелі та системи",
            "en": "Passive check for new versions of models, the panel and the system",
            "zh": "被动检查模型、面板与系统的新版本",
            "hi": "मॉडल, पैनल और सिस्टम के नए संस्करणों की निष्क्रिय जाँच",
            "es": "Comprobación pasiva de nuevas versiones de modelos, del panel y del sistema",
            "fr": "Vérification passive des nouvelles versions des modèles, du panneau et du système",
            "ar": "تحقق سلبي من الإصدارات الجديدة للنماذج واللوحة والنظام",
            "pt": "Verificação passiva de novas versões de modelos, do painel e do sistema",
            "de": "Passive Prüfung auf neue Versionen von Modellen, Panel und System",
            "ja": "モデル・パネル・システムの新バージョンを受動的に確認します"},
    "note_passive": {"uk": "Оновлення не качаються автоматично — канал вузький (~0.3 МБ/с). Панель лише повідомляє про наявність нових версій; завантаження — тільки вручну, кнопкою.",
                     "en": "Updates are never downloaded automatically — the channel is narrow (~0.3 MB/s). The panel only reports that new versions exist; downloading is manual only, via the button.",
                     "zh": "更新永远不会自动下载——通道狭窄（约 0.3 MB/s）。面板只提示存在新版本；下载只能通过按钮手动进行。",
                     "hi": "अपडेट कभी स्वतः डाउनलोड नहीं होते — चैनल धीमा है (~0.3 MB/s)। पैनल केवल नए संस्करणों की उपलब्धता बताता है; डाउनलोड केवल बटन से मैन्युअल रूप से होता है।",
                     "es": "Las actualizaciones nunca se descargan automáticamente — el canal es lento (~0,3 MB/s). El panel solo avisa de que existen versiones nuevas; la descarga es únicamente manual, con el botón.",
                     "fr": "Les mises à jour ne sont jamais téléchargées automatiquement — le canal est lent (~0,3 Mo/s). Le panneau signale seulement la présence de nouvelles versions ; le téléchargement se fait manuellement, via le bouton.",
                     "ar": "لا يتم تنزيل التحديثات تلقائيًا أبدًا — القناة بطيئة (~0.3 ميجابايت/ث). تُعلم اللوحة فقط بوجود إصدارات جديدة؛ التنزيل يدوي فقط، عبر الزر.",
                     "pt": "As atualizações nunca são descarregadas automaticamente — o canal é lento (~0,3 MB/s). O painel apenas informa que existem versões novas; a descarga é só manual, pelo botão.",
                     "de": "Updates werden nie automatisch geladen — die Leitung ist schmal (~0,3 MB/s). Das Panel meldet nur, dass es neue Versionen gibt; das Laden erfolgt nur manuell über die Schaltfläche.",
                     "ja": "更新が自動ダウンロードされることはありません（回線は遅く、約0.3 MB/s）。パネルは新しいバージョンの存在を知らせるだけで、ダウンロードはボタンによる手動操作のみです。"},
    "note_pull": {"uk": "Запущено завантаження <b>{name}</b> — прогрес у розділі «Моделі».",
                  "en": "Download started for <b>{name}</b> — progress is in the «Models» section.",
                  "zh": "已开始下载 <b>{name}</b> —— 进度见「模型」部分。",
                  "hi": "<b>{name}</b> का डाउनलोड शुरू हो गया — प्रगति «मॉडल» अनुभाग में है।",
                  "es": "Descarga iniciada de <b>{name}</b> — el progreso está en la sección «Modelos».",
                  "fr": "Téléchargement de <b>{name}</b> lancé — la progression est dans la section « Modèles ».",
                  "ar": "بدأ تنزيل <b>{name}</b> — التقدم في قسم «النماذج».",
                  "pt": "Descarga de <b>{name}</b> iniciada — o progresso está na secção «Modelos».",
                  "de": "Download von <b>{name}</b> gestartet — der Fortschritt ist im Bereich „Modelle“.",
                  "ja": "<b>{name}</b> のダウンロードを開始しました —— 進捗は「モデル」セクションにあります。"},
    "note_bad_name": {"uk": "Некоректне ім'я моделі або тегу.",
                      "en": "Invalid model or tag name.",
                      "zh": "模型名或标签无效。",
                      "hi": "मॉडल या टैग का नाम अमान्य है।",
                      "es": "Nombre de modelo o etiqueta no válido.",
                      "fr": "Nom de modèle ou de tag invalide.",
                      "ar": "اسم النموذج أو الوسم غير صالح.",
                      "pt": "Nome de modelo ou etiqueta inválido.",
                      "de": "Ungültiger Modell- oder Tag-Name.",
                      "ja": "モデル名またはタグが不正です。"},
    "btn_check": {"uk": "Перевірити оновлення", "en": "Check for updates", "zh": "检查更新",
                  "hi": "अपडेट जाँचें", "es": "Buscar actualizaciones", "fr": "Vérifier les mises à jour",
                  "ar": "التحقق من التحديثات", "pt": "Verificar atualizações", "de": "Auf Updates prüfen",
                  "ja": "更新を確認"},
    "h2_models": {"uk": "Моделі", "en": "Models", "zh": "模型", "hi": "मॉडल",
                  "es": "Modelos", "fr": "Modèles", "ar": "النماذج", "pt": "Modelos",
                  "de": "Modelle", "ja": "モデル"},
    "h2_sys": {"uk": "Панель і система", "en": "Panel and system", "zh": "面板与系统",
               "hi": "पैनल और सिस्टम", "es": "Panel y sistema", "fr": "Panneau et système",
               "ar": "اللوحة والنظام", "pt": "Painel e sistema", "de": "Panel und System",
               "ja": "パネルとシステム"},
    "models_count": {"uk": "({n}, чек — до {max} найновіших)",
                     "en": "({n}, the check covers up to {max} newest)",
                     "zh": "（{n}，检查最近 {max} 个）",
                     "hi": "({n}, जाँच — नवीनतम {max} तक)",
                     "es": "({n}, la comprobación cubre hasta {max} las más nuevas)",
                     "fr": "({n}, la vérification couvre les {max} plus récentes)",
                     "ar": "({n}، الفحص يغطي حتى {max} الأحدث)",
                     "pt": "({n}, a verificação cobre até {max} as mais recentes)",
                     "de": "({n}, Prüfung — bis zu {max} neueste)",
                     "ja": "（{n}、チェックは最新 {max} 件まで）"},
    "th_model": {"uk": "Модель", "en": "Model", "zh": "模型", "hi": "मॉडल",
                 "es": "Modelo", "fr": "Modèle", "ar": "النموذج", "pt": "Modelo",
                 "de": "Modell", "ja": "モデル"},
    "th_size": {"uk": "Розмір", "en": "Size", "zh": "大小", "hi": "आकार",
                "es": "Tamaño", "fr": "Taille", "ar": "الحجم", "pt": "Tamanho",
                "de": "Größe", "ja": "サイズ"},
    "th_registry": {"uk": "Стан у реєстрі ollama.com",
                    "en": "Status in the ollama.com registry",
                    "zh": "在 ollama.com 注册库中的状态",
                    "hi": "ollama.com रजिस्ट्री में स्थिति",
                    "es": "Estado en el registro de ollama.com",
                    "fr": "État dans le registre ollama.com",
                    "ar": "الحالة في سجل ollama.com",
                    "pt": "Estado no registo ollama.com",
                    "de": "Status im ollama.com-Register",
                    "ja": "ollama.com レジストリでの状態"},
    "limited": {"uk": "(поза лімітом чека)", "en": "(beyond the check limit)",
                "zh": "（超出检查上限）", "hi": "(जाँच सीमा से बाहर)",
                "es": "(fuera del límite de la comprobación)", "fr": "(hors limite de la vérification)",
                "ar": "(خارج حد الفحص)", "pt": "(fora do limite da verificação)",
                "de": "(außerhalb des Prüf-Limits)", "ja": "（チェック上限外）"},
    "badge_unknown": {"uk": "не перевірено", "en": "not checked", "zh": "未检查",
                      "hi": "जाँचा नहीं गया", "es": "sin comprobar", "fr": "non vérifié",
                      "ar": "لم يُفحص", "pt": "não verificado", "de": "nicht geprüft",
                      "ja": "未確認"},
    "badge_err": {"uk": "реєстр недоступний", "en": "registry unreachable", "zh": "注册库不可用",
                  "hi": "रजिस्ट्री अनुपलब्ध", "es": "registro no disponible", "fr": "registre inaccessible",
                  "ar": "السجل غير متاح", "pt": "registo indisponível", "de": "Register nicht erreichbar",
                  "ja": "レジストリに接続できません"},
    "badge_absent": {"uk": "немає в реєстрі", "en": "not in the registry", "zh": "注册库中没有",
                     "hi": "रजिस्ट्री में नहीं है", "es": "no está en el registro", "fr": "absent du registre",
                     "ar": "غير موجود في السجل", "pt": "não está no registo", "de": "nicht im Register",
                     "ja": "レジストリにありません"},
    "badge_new": {"uk": "нова версія", "en": "new version", "zh": "有新版本",
                  "hi": "नया संस्करण", "es": "versión nueva", "fr": "nouvelle version",
                  "ar": "إصدار جديد", "pt": "versão nova", "de": "neue Version",
                  "ja": "新しいバージョン"},
    "badge_ok": {"uk": "актуальна", "en": "up to date", "zh": "已是最新",
                 "hi": "अद्यतित", "es": "al día", "fr": "à jour",
                 "ar": "محدّث", "pt": "atualizada", "de": "aktuell",
                 "ja": "最新"},
    "tip_pull": {"uk": "ollama pull {name} (канал вузький — завантаження йде у фоні)",
                 "en": "ollama pull {name} (the channel is narrow — the download runs in the background)",
                 "zh": "ollama pull {name}（通道狭窄——下载在后台进行）",
                 "hi": "ollama pull {name} (चैनल धीमा है — डाउनलोड पृष्ठभूमि में चलता है)",
                 "es": "ollama pull {name} (el canal es lento — la descarga va en segundo plano)",
                 "fr": "ollama pull {name} (le canal est lent — le téléchargement s'exécute en arrière-plan)",
                 "ar": "ollama pull {name} (القناة بطيئة — يتم التنزيل في الخلفية)",
                 "pt": "ollama pull {name} (o canal é lento — a descarga corre em segundo plano)",
                 "de": "ollama pull {name} (die Leitung ist schmal — das Laden läuft im Hintergrund)",
                 "ja": "ollama pull {name}（回線が細いため、ダウンロードはバックグラウンドで行われます）"},
    "more_tags": {"uk": "…та ще {n}", "en": "…and {n} more", "zh": "…还有 {n} 个",
                  "hi": "…और {n} और", "es": "…y {n} más", "fr": "…et {n} de plus",
                  "ar": "…و{n} أخرى", "pt": "…e mais {n}", "de": "…und {n} weitere",
                  "ja": "…ほか {n} 件"},
    "tags_list": {"uk": "теги в реєстрі: {list}", "en": "tags in the registry: {list}",
                  "zh": "注册库中的标签：{list}", "hi": "रजिस्ट्री में टैग: {list}",
                  "es": "etiquetas en el registro: {list}", "fr": "tags dans le registre : {list}",
                  "ar": "الوسوم في السجل: {list}", "pt": "etiquetas no registo: {list}",
                  "de": "Tags im Register: {list}", "ja": "レジストリのタグ: {list}"},
    "tags_count": {"uk": "тегів у реєстрі: {n}", "en": "tags in the registry: {n}",
                   "zh": "注册库中的标签数：{n}", "hi": "रजिस्ट्री में टैग: {n}",
                   "es": "etiquetas en el registro: {n}", "fr": "tags dans le registre : {n}",
                   "ar": "الوسوم في السجل: {n}", "pt": "etiquetas no registo: {n}",
                   "de": "Tags im Register: {n}", "ja": "レジストリのタグ数: {n}"},
    "empty": {"uk": "Моделей немає.", "en": "No models.", "zh": "没有模型。",
              "hi": "कोई मॉडल नहीं है।", "es": "No hay modelos.", "fr": "Aucun modèle.",
              "ar": "لا توجد نماذج.", "pt": "Não há modelos.", "de": "Keine Modelle.",
              "ja": "モデルがありません。"},
    "stat_ollama": {"uk": "Версія Ollama", "en": "Ollama version", "zh": "Ollama 版本",
                    "hi": "Ollama संस्करण", "es": "Versión de Ollama", "fr": "Version d'Ollama",
                    "ar": "إصدار Ollama", "pt": "Versão do Ollama", "de": "Ollama-Version",
                    "ja": "Ollama のバージョン"},
    "stat_panel": {"uk": "Версія панелі LocalHub", "en": "LocalHub panel version",
                   "zh": "LocalHub 面板版本", "hi": "LocalHub पैनल संस्करण",
                   "es": "Versión del panel LocalHub", "fr": "Version du panneau LocalHub",
                   "ar": "إصدار لوحة LocalHub", "pt": "Versão do painel LocalHub",
                   "de": "Version des LocalHub-Panels", "ja": "LocalHub パネルのバージョン"},
    "stat_os": {"uk": "ОС", "en": "OS", "zh": "操作系统", "hi": "OS",
                "es": "SO", "fr": "OS", "ar": "نظام التشغيل", "pt": "SO",
                "de": "BS", "ja": "OS"},
    "stat_apt": {"uk": "apt-пакетів до оновлення", "en": "apt packages to update",
                 "zh": "待更新的 apt 软件包", "hi": "अपडेट के लिए apt पैकेज",
                 "es": "paquetes apt por actualizar", "fr": "paquets apt à mettre à jour",
                 "ar": "حزم apt للتحديث", "pt": "pacotes apt a atualizar",
                 "de": "apt-Pakete zum Aktualisieren", "ja": "更新待ちの apt パッケージ"},
    "age_now": {"uk": "перевірено щойно", "en": "checked just now", "zh": "刚刚检查过",
                "hi": "अभी जाँचा गया", "es": "comprobado hace un momento", "fr": "vérifié à l'instant",
                "ar": "فُحص للتو", "pt": "verificado há pouco", "de": "gerade geprüft",
                "ja": "確認済み（たった今）"},
    "age_ago": {"uk": "перевірено {h} год {m} хв тому", "en": "checked {h} h {m} min ago",
                "zh": "{h} 小时 {m} 分钟前检查过", "hi": "{h} घंटे {m} मिनट पहले जाँचा गया",
                "es": "comprobado hace {h} h {m} min", "fr": "vérifié il y a {h} h {m} min",
                "ar": "فُحص قبل {h} س {m} د", "pt": "verificado há {h} h {m} min",
                "de": "vor {h} Std. {m} Min. geprüft", "ja": "{h} 時間 {m} 分前に確認"},
    "age_stale": {"uk": "остання перевірка застаріла (>6 год)", "en": "last check is stale (>6 h)",
                  "zh": "上次检查已过期（>6 小时）", "hi": "अंतिम जाँच पुरानी है (>6 घंटे)",
                  "es": "la última comprobación está obsoleta (>6 h)", "fr": "la dernière vérification est périmée (>6 h)",
                  "ar": "آخر فحص قديم (>6 ساعات)", "pt": "a última verificação está desatualizada (>6 h)",
                  "de": "letzte Prüfung ist veraltet (>6 Std.)", "ja": "最終確認が古い（6時間超）"},
    "age_never": {"uk": "ще не перевірено", "en": "not checked yet", "zh": "尚未检查",
                  "hi": "अभी तक जाँचा नहीं गया", "es": "aún sin comprobar", "fr": "pas encore vérifié",
                  "ar": "لم يُفحص بعد", "pt": "ainda não verificado", "de": "noch nicht geprüft",
                  "ja": "まだ確認していません"},
    "js_polling": {"uk": "Перевіряю оновлення… {done}/{total} (кожна модель — до 10 с)",
                   "en": "Checking updates… {done}/{total} (each model — up to 10 s)",
                   "zh": "正在检查更新… {done}/{total}（每个模型最多 10 秒）",
                   "hi": "अपडेट जाँच रहे हैं… {done}/{total} (प्रत्येक मॉडल — 10 सेकंड तक)",
                   "es": "Comprobando actualizaciones… {done}/{total} (cada modelo — hasta 10 s)",
                   "fr": "Vérification des mises à jour… {done}/{total} (chaque modèle — jusqu'à 10 s)",
                   "ar": "جارٍ التحقق من التحديثات… {done}/{total} (كل نموذج — حتى 10 ثوانٍ)",
                   "pt": "A verificar atualizações… {done}/{total} (cada modelo — até 10 s)",
                   "de": "Updates werden geprüft… {done}/{total} (jedes Modell — bis zu 10 s)",
                   "ja": "更新を確認中… {done}/{total}（各モデル — 最大10秒）"},
    "js_reload": {"uk": "Перевірку оновлень завершено ({n} моделей). Оновлюю сторінку…",
                  "en": "Update check finished ({n} models). Reloading the page…",
                  "zh": "更新检查已完成（{n} 个模型）。正在刷新页面…",
                  "hi": "अपडेट जाँच पूरी हुई ({n} मॉडल)। पृष्ठ पुनः लोड हो रहा है…",
                  "es": "Comprobación de actualizaciones terminada ({n} modelos). Actualizando la página…",
                  "fr": "Vérification des mises à jour terminée ({n} modèles). Rechargement de la page…",
                  "ar": "انتهى التحقق من التحديثات ({n} نماذج). جارٍ تحديث الصفحة…",
                  "pt": "Verificação de atualizações concluída ({n} modelos). A atualizar a página…",
                  "de": "Update-Prüfung abgeschlossen ({n} Modelle). Seite wird neu geladen…",
                  "ja": "更新の確認が完了しました（{n} モデル）。ページを再読み込みします…"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

APP_VERSION = PANEL_VERSION  # версія панелі — з common.py (єдине джерело)
UPDATE_FILE = DATA / "update_check.json"
CACHE_TTL = 6 * 3600          # 6 годин
MAX_MODELS_CHECK = 15         # ліміт моделей за один чек (щоб не довго)
MAX_TAGS = 60                 # стеля на модель у кеші
MAX_PULL_BTNS = 4             # скільки new-тегів показуємо кнопками
TAG_RE = re.compile(r"^[\w.+\-]+$")
NAME_RE = re.compile(r"^[\w./\-]+$")

# ---------- pull: реюз pull_jobs з app_models (fallback — компактна копія) ----------
try:
    from app_models import pull_jobs, _pull_worker
except Exception:  # pragma: no cover — app_models відсутній/зламаний
    pull_jobs = {}

    def _pull_worker(job_id, name):
        job = pull_jobs[job_id]
        body = json.dumps({"model": name, "stream": True}).encode()
        req = _Req(OLLAMA + "/api/pull", data=body, method="POST",
                   headers={"Content-Type": "application/json"})
        try:
            with _urlopen(req, timeout=600) as resp:
                for raw in resp:
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    if ev.get("error"):
                        job["status"], job["err"] = "error", str(ev["error"])
                        return
                    st = str(ev.get("status", ""))
                    if ev.get("total"):
                        job["total"] = int(ev["total"])
                        job["done"] = int(ev.get("completed", job["done"]) or 0)
                    job["status"] = st
                    if st == "success":
                        job["status"], job["done"], job["total"] = "done", job["total"], job["total"]
                        return
            job["status"], job["err"] = "error", "з'єднання обірвалось"
        except Exception as ex:
            job["status"], job["err"] = "error", str(ex)[:300]

# ---------- кеш результатів перевірки ----------
def _load_cache() -> dict:
    try:
        d = json.loads(UPDATE_FILE.read_text())
        if isinstance(d, dict) and isinstance(d.get("results"), dict):
            return d
    except Exception:
        pass
    return {}

def _save_cache(d: dict):
    try:
        UPDATE_FILE.write_text(json.dumps(d, ensure_ascii=False))
    except OSError:
        pass

def _sorted_models(tags_raw: list) -> list:
    """Всі встановлені моделі, найновіші (за датою modified_at) першими."""
    return sorted(tags_raw, key=lambda m: str(m.get("modified_at", "")), reverse=True)

# ---------- фонова перевірка реєстру ----------
_check = {"running": False, "done": 0, "total": 0}
_check_lock = threading.Lock()

def _parse_tags(page_html: str, base: str):
    """Теги моделі з HTML-сторінки реєстру (спільний парсинг для curl і urllib)."""
    found = set(re.findall(r"\b" + re.escape(base) + r":([A-Za-z0-9._+\-]+)", page_html))
    return sorted(t for t in found if TAG_RE.match(t))[:MAX_TAGS]

def _fetch_registry_tags(base: str):
    """Список тегів з https://ollama.com/<base>/tags (curl, ≤10 с; на Windows
    повтор через urllib, якщо curl недоступний) або None."""
    url = "https://ollama.com/library/" + base + "/tags"
    out = run_cmd(["curl", "-sL", "--max-time", "10", url], timeout=15)
    if out:
        return _parse_tags(out, base)
    if IS_WINDOWS:
        # curl на Windows буває відсутній або блокований — повторна спроба через urllib
        try:
            req = _Req(url, headers={"User-Agent": "LocalHub-panel"})
            with _urlopen(req, timeout=10) as resp:
                return _parse_tags(resp.read().decode("utf-8", "replace"), base)
        except Exception:
            return None
    return None

def _check_worker(pairs: list, local_names: set):
    results: dict = {}
    for i, (_, base) in enumerate(pairs):
        with _check_lock:
            _check["done"] = i
        tags = _fetch_registry_tags(base)
        if tags is None:
            results[base] = {"tags": [], "new": [], "err": 1}
        else:
            results[base] = {"tags": tags,
                             "new": [t for t in tags if f"{base}:{t}" not in local_names]}
    cache = _load_cache()
    cache["t"] = time.time()
    merged = dict(cache.get("results", {}))
    merged.update(results)
    cache["results"] = merged
    _save_cache(cache)
    with _check_lock:
        _check["running"] = False
        _check["done"] = len(pairs)

# ---------- сторінка ----------
def _models_rows(models: list, results: dict) -> str:
    rows = ""
    for i, m in enumerate(models):
        name = m.get("name", "?")
        base = name.split(":")[0] or name
        det = m.get("details") or {}
        mod = str(m.get("modified_at", "")).replace("T", " ")[:16]
        limited = (f" <span class='mut'>{_i18n.tr('update.limited')}</span>"
                   if i >= MAX_MODELS_CHECK else "")
        r = results.get(base)
        if r is None:
            badge = f"<span class='badge'>{_i18n.tr('update.badge_unknown')}</span>"
        elif r.get("err"):
            badge = f"<span class='badge'>{_i18n.tr('update.badge_err')}</span>"
        elif not r.get("tags"):
            badge = f"<span class='badge'>{_i18n.tr('update.badge_absent')}</span>"
        elif r.get("new"):
            parts = []
            for t in r["new"][:MAX_PULL_BTNS]:
                # текст підказки формуємо окремо: .format всередині f-рядка погано читається
                tip = e(_i18n.tr("update.tip_pull").format(name=f"{base}:{t}"))
                parts.append(
                    f"<form class='inline' method='post' action='/updates/pull'>"
                    f"<input type='hidden' name='model' value='{e(base)}'>"
                    f"<input type='hidden' name='tag' value='{e(t)}'>"
                    f"<button class='gray' data-tip='{tip}'>{e(t)}</button></form>")
            btns = " ".join(parts)
            extra = (f" <span class='mut'>{_i18n.tr('update.more_tags').format(n=len(r['new']) - MAX_PULL_BTNS)}</span>"
                     if len(r["new"]) > MAX_PULL_BTNS else "")
            tlist = ", ".join(r.get("tags", [])[:8]) + ("…" if len(r.get("tags", [])) > 8 else "")
            badge = (f"<span class='badge warn'>{_i18n.tr('update.badge_new')}</span><br>"
                     f"<span class='mut' style='font-size:12px'>"
                     f"{_i18n.tr('update.tags_list').format(list=e(tlist))}</span>"
                     f"<br>{btns}{extra}")
        else:
            badge = (f"<span class='badge ok'>{_i18n.tr('update.badge_ok')}</span><br>"
                     f"<span class='mut' style='font-size:12px'>"
                     f"{_i18n.tr('update.tags_count').format(n=len(r.get('tags', [])))}</span>")
        rows += (f"<tr><td><b>{e(name)}</b><br><span class='mut'>"
                 f"{e(det.get('family', '—'))} · {e(det.get('parameter_size', '—'))} · "
                 f"{e(mod)}{limited}</span></td>"
                 f"<td>{fmt_size(m.get('size', 0))}</td><td>{badge}</td></tr>")
    if not rows:
        rows = f"<tr><td colspan='3' class='mut'>{_i18n.tr('update.empty')}</td></tr>"
    return rows

def _sys_stats() -> str:
    oll_v = (run_cmd(["ollama", "--version"]).strip().splitlines() or [""])[0]
    oll_v = oll_v.replace("ollama version is", "").strip() or "—"
    if IS_LINUX:
        try:
            pretty = next(l.split("=", 1)[1].strip('"') for l in
                          Path("/etc/os-release").read_text().splitlines()
                          if l.startswith("PRETTY_NAME="))
        except Exception:
            pretty = "—"
    else:
        # поза Linux /etc/os-release немає — ім'я ОС зі стандартного platform
        pretty = " ".join(x for x in (_platform.system(), _platform.release()) if x) or "—"
    if IS_LINUX:
        # grep -c повертає код 1 при нульовій кількості — "|| true" зберігає вивід "0"
        apt_out = run_cmd(["bash", "-c",
                           "apt list --upgradable 2>/dev/null | grep -c upgradable || true"]).strip()
        apt_n = apt_out if apt_out.isdigit() else "—"
    else:
        apt_n = "—"  # apt є лише в Linux — на інших ОС показуємо прочерк
    return "<div class='row'>" + "".join([
        f"<div class='card stat'><div class='v'>{e(oll_v)}</div>"
        f"<div class='l'>{_i18n.tr('update.stat_ollama')}</div></div>",
        f"<div class='card stat'><div class='v'>{APP_VERSION}</div>"
        f"<div class='l'>{_i18n.tr('update.stat_panel')}</div></div>",
        f"<div class='card stat'><div class='v' style='font-size:16px'>{e(pretty)}</div>"
        f"<div class='l'>{_i18n.tr('update.stat_os')}</div></div>",
        f"<div class='card stat'><div class='v'>{e(apt_n)}</div>"
        f"<div class='l'>{_i18n.tr('update.stat_apt')}</div></div>",
    ]) + "</div>"

# JS полінгу: видимі рядки перекладені константами T_POLLING/T_RELOAD,
# значення підставляються через _js_json (безпечний JSON, лапки не ламають JS)
CHECK_JS = """
let sawRunning=false;
const T_POLLING=__JS_POLLING__;
const T_RELOAD=__JS_RELOAD__;
async function pollCheck(){
  try{
    const d=await (await fetch('/updates/check/status')).json();
    const b=document.getElementById('checknote');
    if(d.running){sawRunning=true;
      b.innerHTML=T_POLLING.replace('{done}',d.done).replace('{total}',d.total);
      setTimeout(pollCheck,1500);}
    else if(sawRunning){
      b.innerHTML=T_RELOAD.replace('{n}',d.total);
      setTimeout(()=>location.reload(),1200);}
  }catch(e){setTimeout(pollCheck,3000);}
}
pollCheck();
"""

def _js_json(obj):
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")

def _check_js_data():
    js = CHECK_JS
    for name, key in (("POLLING", "js_polling"), ("RELOAD", "js_reload")):
        js = js.replace("__JS_" + name + "__", _js_json(_i18n.tr("update." + key)))
    return js

@router.get("/updates", response_class=HTMLResponse)
def updates_page(req: Request, pull: str = "", err: str = ""):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    tags_raw = (ollama_api("/api/tags") or {}).get("models", [])
    models = _sorted_models(tags_raw)

    cache = _load_cache()
    fresh = cache.get("t", 0) > time.time() - CACHE_TTL
    results = cache.get("results", {}) if fresh else {}
    if fresh:
        age = int(time.time() - cache.get("t", 0))
        age_html = (tr("update.age_now") if age < 60
                    else tr("update.age_ago").format(h=age // 3600, m=age % 3600 // 60))
    elif cache:
        age_html = tr("update.age_stale")
    else:
        age_html = tr("update.age_never")

    note = ""
    if pull:
        # у шаблоні є тег <b> — вставляємо сирим, e() лише для значення name
        note += f"<div class='top-note'>{tr('update.note_pull').format(name=e(pull[:80]))}</div>"
    if err == "name":
        note += f"<div class='top-note'><span class='err'>{tr('update.note_bad_name')}</span></div>"

    with _check_lock:
        running = _check["running"]
    check_btn = (f"<form class='inline' method='post' action='/updates/check'>"
                 f"<button{' disabled' if running else ''}>{tr('update.btn_check')}</button></form>"
                 f"<span id='checknote' class='mut' style='margin-left:10px'></span>"
                 f"<span class='mut' style='margin-left:10px'>{age_html}</span>")

    body = (head(tr("nav.updates"), tr("update.sub"))
            + f"<div class='top-note'>{tr('update.note_passive')}</div>"
            + note
            + f"<h2>{tr('update.h2_models')} <span class='mut' style='font-size:12px'>"
              f"{tr('update.models_count').format(n=len(models), max=MAX_MODELS_CHECK)}</span></h2>"
            + "<div class='card'>" + check_btn + "</div>"
            + ("<div class='card'><table><tr>"
               f"<th>{tr('update.th_model')}</th><th>{tr('update.th_size')}"
               f"</th><th>{tr('update.th_registry')}</th></tr>"
               + _models_rows(models, results) + "</table></div>")
            + f"<h2>{tr('update.h2_sys')}</h2>" + _sys_stats()
            + f"<script>{_check_js_data()}</script>")
    return page(tr("nav.updates"), body, "/updates")

@router.get("/updates/check/status")
def updates_check_status(req: Request):
    if not session_ok(req):
        return JSONResponse({"running": False, "done": 0, "total": 0}, status_code=401)
    with _check_lock:
        return JSONResponse({"running": _check["running"], "done": _check["done"],
                             "total": _check["total"]})

@router.post("/updates/check")
def updates_check(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    with _check_lock:
        if _check["running"]:
            return RedirectResponse("/updates", 303)
        _check["running"] = True
        _check["done"] = 0
    tags_raw = (ollama_api("/api/tags") or {}).get("models", [])
    pairs = [(m.get("name", ""), (m.get("name", "").split(":")[0] or m.get("name", "")))
             for m in _sorted_models(tags_raw)[:MAX_MODELS_CHECK]]
    local_names = {m.get("name", "") for m in tags_raw}
    with _check_lock:
        _check["total"] = len(pairs)
    if not pairs:
        with _check_lock:
            _check["running"] = False
        audit("update_check", "моделей немає")
        return RedirectResponse("/updates", 303)
    threading.Thread(target=_check_worker, args=(pairs, local_names), daemon=True).start()
    audit("update_check", f"{len(pairs)} моделей (max {MAX_MODELS_CHECK})")
    return RedirectResponse("/updates", 303)

@router.post("/updates/pull")
def updates_pull(req: Request, model: str = Form(""), tag: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    model, tag = model.strip(), tag.strip()
    if not NAME_RE.match(model) or not TAG_RE.match(tag):
        audit("update_pull_reject", f"{model[:60]}:{tag[:40]}")
        return RedirectResponse("/updates?err=name", 303)
    name = f"{model}:{tag}"
    job_id = uuid.uuid4().hex[:12]
    pull_jobs[job_id] = {"name": name, "status": "запуск…", "done": 0,
                         "total": 0, "err": "", "t0": time.time()}
    threading.Thread(target=_pull_worker, args=(job_id, name), daemon=True).start()
    audit("update_pull", name)
    return RedirectResponse("/updates?pull=" + quote(name), 303)
