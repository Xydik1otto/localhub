#!/usr/bin/env python3
"""LocalHub v2 — оновлення панелі з GitHub Releases.

Секції:
  • поточна версія панелі (PANEL_VERSION з common, реекспорт app_update.APP_VERSION);
  • налаштування у DATA/release_settings.json: repo (user/name), канал, автооновлення
    (auto: on/off, auto_window: '03:30-05:30', auto_interval: годин між перевірками);
  • фонова перевірка (тред-демон, старт разом із першим відкриттям сторінки
    панел-оновлень): раз на auto_interval годин тягне GitHub API
    api.github.com/repos/{repo}/releases/latest і оновлює DATA/release_check.json;
  • статус-бар (common.page) читає release_check.json і, якщо є новіший реліз,
    показує маленький попап «Оновити / Пізніше» (Пізніше — на 24 год через localStorage);
  • автооновлення: якщо auto=on і зараз у нічному вікні — скачує archive {tag}.tar.gz,
    розпаковує, копіює *.py у ~/localhub/ (data/ і venv/ не чіпаються) і, якщо й надалі
    нічого не зайнято (pull/bench/датасети, інференс Ollama), перезапускає процес (execv);
  • кнопка «Перевірити» -> POST /updates/panel/check; «Оновити» -> POST /updates/panel/apply;
    «Рестарт» -> POST /updates/panel/restart.

Все graceful: без мережі — повідомлення, жодних небезпечних дій поза вікном.
"""
import importlib, json, os, re, shutil, sys, tarfile, tempfile, threading, time
from datetime import datetime
from pathlib import Path
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import i18n as _i18n
from common import (DATA, OLLAMA, audit, e, head, page, read_json_compat,
                    session_ok, set_ip)

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

try:
    from app_update import APP_VERSION
except Exception:      # pragma: no cover — app_update відсутній/зламаний
    APP_VERSION = "dev"

SETTINGS_FILE = DATA / "release_settings.json"
STATE_FILE = DATA / "release_check.json"
APP_DIR = Path.home() / "localhub"
DEFAULT_REPO = "Xydik1otto/localhub"
REPO_RE = re.compile(r"^[\w.\-]+/[\w.\-]+$")
TAG_RE = re.compile(r"^[\w.\-]+$")
WIN_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})$")
SKIP_DIRS = {"data", "venv", ".venv", "venv-old", "__pycache__", ".git", "node_modules"}
UA = "LocalHub-panel"

# ---------- i18n: ключі модуля release (реєстрація на рівні імпорту) ----------
# Назва сторінки в меню і <title> — готовий nav.panel_updates зі спільного словника.
_i18n.register("release", {
    "sub": {"uk": "Перевірка та встановлення релізів панелі з GitHub Releases",
            "en": "Check and install panel releases from GitHub Releases",
            "zh": "检查并安装来自 GitHub Releases 的面板版本",
            "hi": "GitHub Releases से पैनल रिलीज़ की जाँच और इंस्टॉलेशन",
            "es": "Comprobación e instalación de versiones del panel desde GitHub Releases",
            "fr": "Vérification et installation des versions du panel depuis GitHub Releases",
            "ar": "فحص وتثبيت إصدارات اللوحة من GitHub Releases",
            "pt": "Verificação e instalação de versões do painel a partir do GitHub Releases",
            "de": "Prüfung und Installation von Panel-Releases über GitHub Releases",
            "ja": "GitHub Releasesからパネルのリリースを確認・インストール"},
    "note_applied": {"uk": "Оновлення скопійовано — потрібен рестарт панелі.",
                     "en": "Update copied — a panel restart is required.",
                     "zh": "更新已复制 — 需要重启面板。",
                     "hi": "अपडेट कॉपी हो गया — पैनल रीस्टार्ट आवश्यक है।",
                     "es": "Actualización copiada — hace falta reiniciar el panel.",
                     "fr": "Mise à jour copiée — un redémarrage du panel est nécessaire.",
                     "ar": "تم نسخ التحديث — يلزم إعادة تشغيل اللوحة.",
                     "pt": "Atualização copiada — é necessário reiniciar o painel.",
                     "de": "Update kopiert — ein Neustart des Panels ist erforderlich.",
                     "ja": "更新をコピーしました — パネルの再起動が必要です。"},
    "note_autosaved": {"uk": "Налаштування автооновлення збережено.",
                       "en": "Auto-update settings saved.",
                       "zh": "自动更新设置已保存。",
                       "hi": "ऑटो-अपडेट सेटिंग्स सहेज ली गईं।",
                       "es": "Ajustes de actualización automática guardados.",
                       "fr": "Paramètres de mise à jour automatique enregistrés.",
                       "ar": "تم حفظ إعدادات التحديث التلقائي.",
                       "pt": "Configurações de atualização automática guardadas.",
                       "de": "Auto-Update-Einstellungen gespeichert.",
                       "ja": "自動更新の設定を保存しました。"},
    "err_norepo": {"uk": "Вкажи репозиторій user/name (наприклад <code>myuser/localhub</code>).",
                   "en": "Specify a user/name repository (for example <code>myuser/localhub</code>).",
                   "zh": "请填写 user/name 格式的仓库（例如 <code>myuser/localhub</code>）。",
                   "hi": "user/name रिपॉज़िटरी बताएं (जैसे <code>myuser/localhub</code>)।",
                   "es": "Indica el repositorio usuario/nombre (por ejemplo <code>myuser/localhub</code>).",
                   "fr": "Indique le dépôt user/name (par exemple <code>myuser/localhub</code>).",
                   "ar": "حدّد المستودع بصيغة user/name (مثل <code>myuser/localhub</code>).",
                   "pt": "Indica o repositório user/name (por exemplo <code>myuser/localhub</code>).",
                   "de": "Gib das Repository user/name an (z. B. <code>myuser/localhub</code>).",
                   "ja": "user/name 形式のリポジトリを指定してください（例：<code>myuser/localhub</code>）。"},
    "err_net": {"uk": "GitHub недоступний або репозиторій не знайдено: {err}",
                "en": "GitHub unreachable or repository not found: {err}",
                "zh": "GitHub 不可访问或未找到仓库：{err}",
                "hi": "GitHub उपलब्ध नहीं या रिपॉज़िटरी नहीं मिला: {err}",
                "es": "GitHub no disponible o repositorio no encontrado: {err}",
                "fr": "GitHub inaccessible ou dépôt introuvable : {err}",
                "ar": "GitHub غير متاح أو لم يُعثر على المستودع: {err}",
                "pt": "GitHub indisponível ou repositório não encontrado: {err}",
                "de": "GitHub nicht erreichbar oder Repository nicht gefunden: {err}",
                "ja": "GitHub に接続できないか、リポジトリが見つかりません：{err}"},
    "err_apply": {"uk": "Помилка оновлення: {err}",
                  "en": "Update error: {err}",
                  "zh": "更新出错：{err}",
                  "hi": "अपडेट में त्रुटि: {err}",
                  "es": "Error de actualización: {err}",
                  "fr": "Erreur de mise à jour : {err}",
                  "ar": "خطأ في التحديث: {err}",
                  "pt": "Erro de atualização: {err}",
                  "de": "Update-Fehler: {err}",
                  "ja": "更新エラー：{err}"},
    "err_window": {"uk": "Формат вікна: <code>03:30-05:30</code>.",
                   "en": "Window format: <code>03:30-05:30</code>.",
                   "zh": "时间窗格式：<code>03:30-05:30</code>。",
                   "hi": "विंडो का प्रारूप: <code>03:30-05:30</code>।",
                   "es": "Formato de la ventana: <code>03:30-05:30</code>.",
                   "fr": "Format de la fenêtre : <code>03:30-05:30</code>.",
                   "ar": "تنسيق النافذة: <code>03:30-05:30</code>.",
                   "pt": "Formato da janela: <code>03:30-05:30</code>.",
                   "de": "Format des Zeitfensters: <code>03:30-05:30</code>.",
                   "ja": "時間帯の形式：<code>03:30-05:30</code>。"},
    "badge_on": {"uk": "увімкнено", "en": "on", "zh": "已启用", "hi": "चालू",
                 "es": "activado", "fr": "activé", "ar": "مُفعّل", "pt": "ativado",
                 "de": "aktiviert", "ja": "有効"},
    "badge_off": {"uk": "вимкнено", "en": "off", "zh": "已停用", "hi": "बंद",
                  "es": "desactivado", "fr": "désactivé", "ar": "مُعطّل", "pt": "desativado",
                  "de": "deaktiviert", "ja": "無効"},
    "badge_newer": {"uk": "Доступне оновлення", "en": "Update available",
                    "zh": "有可用更新", "hi": "अपडेट उपलब्ध है",
                    "es": "Actualización disponible", "fr": "Mise à jour disponible",
                    "ar": "يتوفر تحديث", "pt": "Atualização disponível",
                    "de": "Update verfügbar", "ja": "更新があります"},
    "badge_actual": {"uk": "актуальна версія", "en": "up to date",
                     "zh": "已是最新版本", "hi": "अद्यतित संस्करण",
                     "es": "versión actualizada", "fr": "version à jour",
                     "ar": "الإصدار محدّث", "pt": "versão atualizada",
                     "de": "aktuelle Version", "ja": "最新バージョン"},
    "kv_version": {"uk": "Поточна версія панелі", "en": "Current panel version",
                   "zh": "当前面板版本", "hi": "वर्तमान पैनल संस्करण",
                   "es": "Versión actual del panel", "fr": "Version actuelle du panel",
                   "ar": "الإصدار الحالي للوحة", "pt": "Versão atual do painel",
                   "de": "Aktuelle Panel-Version", "ja": "現在のパネルバージョン"},
    "kv_repo": {"uk": "Репозиторій", "en": "Repository", "zh": "仓库", "hi": "रिपॉज़िटरी",
                "es": "Repositorio", "fr": "Dépôt", "ar": "المستودع", "pt": "Repositório",
                "de": "Repository", "ja": "リポジトリ"},
    "kv_channel": {"uk": "Канал", "en": "Channel", "zh": "渠道", "hi": "चैनल",
                   "es": "Canal", "fr": "Canal", "ar": "القناة", "pt": "Canal",
                   "de": "Kanal", "ja": "チャネル"},
    "kv_auto": {"uk": "Автооновлення", "en": "Auto-update", "zh": "自动更新",
                "hi": "ऑटो-अपडेट", "es": "Actualización automática",
                "fr": "Mise à jour auto", "ar": "التحديث التلقائي",
                "pt": "Atualização automática", "de": "Auto-Update", "ja": "自動更新"},
    "auto_every": {"uk": "· раз на {n} год", "en": "· every {n} h",
                   "zh": "· 每 {n} 小时", "hi": "· हर {n} घंटे",
                   "es": "· cada {n} h", "fr": "· toutes les {n} h",
                   "ar": "· كل {n} ساعة", "pt": "· a cada {n} h",
                   "de": "· alle {n} Std.", "ja": "・{n}時間ごと"},
    "ph_repo": {"uk": "user/name (наприклад myuser/localhub)",
                "en": "user/name (e.g. myuser/localhub)",
                "zh": "user/name（例如 myuser/localhub）",
                "hi": "user/name (जैसे myuser/localhub)",
                "es": "user/name (p. ej. myuser/localhub)",
                "fr": "user/name (ex. myuser/localhub)",
                "ar": "user/name (مثل myuser/localhub)",
                "pt": "user/name (ex. myuser/localhub)",
                "de": "user/name (z. B. myuser/localhub)",
                "ja": "user/name（例 myuser/localhub）"},
    "btn_check": {"uk": "Перевірити оновлення", "en": "Check for updates",
                  "zh": "检查更新", "hi": "अपडेट जाँचें",
                  "es": "Buscar actualizaciones", "fr": "Vérifier les mises à jour",
                  "ar": "التحقق من التحديثات", "pt": "Verificar atualizações",
                  "de": "Auf Updates prüfen", "ja": "更新を確認"},
    "opt_off": {"uk": "Вимкнено", "en": "Off", "zh": "关闭", "hi": "बंद",
                "es": "Desactivado", "fr": "Désactivé", "ar": "معطّل", "pt": "Desativado",
                "de": "Aus", "ja": "オフ"},
    "opt_on": {"uk": "Увімкнено", "en": "On", "zh": "开启", "hi": "चालू",
               "es": "Activado", "fr": "Activé", "ar": "مُفعّل", "pt": "Ativado",
               "de": "Ein", "ja": "オン"},
    "tip_window": {"uk": "Нічне вікно: з та до (HH:MM)",
                   "en": "Night window: from and to (HH:MM)",
                   "zh": "夜间时间窗：开始与结束 (HH:MM)",
                   "hi": "नाइट विंडो: से और तक (HH:MM)",
                   "es": "Ventana nocturna: desde y hasta (HH:MM)",
                   "fr": "Fenêtre nocturne : de et à (HH:MM)",
                   "ar": "النافذة الليلية: من وإلى (HH:MM)",
                   "pt": "Janela noturna: de e até (HH:MM)",
                   "de": "Nachtfenster: von und bis (HH:MM)",
                   "ja": "夜間ウィンドウ：開始と終了 (HH:MM)"},
    "tip_interval": {"uk": "Інтервал фонової перевірки, годин",
                     "en": "Background check interval, hours",
                     "zh": "后台检查间隔，小时",
                     "hi": "बैकग्राउंड जाँच का अंतराल, घंटे",
                     "es": "Intervalo de comprobación en segundo plano, horas",
                     "fr": "Intervalle de vérification en arrière-plan, heures",
                     "ar": "فاصل الفحص في الخلفية، ساعات",
                     "pt": "Intervalo da verificação em segundo plano, horas",
                     "de": "Intervall der Hintergrundprüfung, Stunden",
                     "ja": "バックグラウンド確認の間隔、時間"},
    "auto_hint": {"uk": "У вікні панель сама встановить новий реліз і перезапуститься — але тільки якщо ніщо не зайняте: активні pull/бенчмарки/датасети або інференс Ollama. Поза вікном — лише перевірка і попап у статус-барі.",
                  "en": "Inside the window the panel installs the new release and restarts itself — but only if nothing is busy: active pulls/benchmarks/datasets or Ollama inference. Outside the window — only a check and a popup in the status bar.",
                  "zh": "在时间窗内，面板会自行安装新版本并重启 — 但前提是什么都不忙：进行中的 pull/基准测试/数据集或 Ollama 推理。时间窗之外 — 仅检查并在状态栏弹出提示。",
                  "hi": "विंडो के भीतर पैनल नया रिलीज़ खुद इंस्टॉल करके रीस्टार्ट हो जाता है — लेकिन केवल तब जब कुछ भी व्यस्त न हो: चालू pull/बेंचमार्क/डेटासेट या Ollama इनफ़ेरेंस। विंडो के बाहर — केवल जाँच और स्टेटस बार में पॉपअप।",
                  "es": "Dentro de la ventana el panel instala el nuevo release y se reinicia — pero solo si nada está ocupado: pull/benchmarks/datasets activos o inferencia de Ollama. Fuera de la ventana — solo comprobación y popup en la barra de estado.",
                  "fr": "Pendant la fenêtre, le panel installe le nouveau release et redémarre — mais seulement si rien n'occupe le serveur : pull/benchmarks/datasets actifs ou inférence Ollama. Hors fenêtre — simple vérification et popup dans la barre d'état.",
                  "ar": "خلال النافذة تُثبّت اللوحة الإصدار الجديد وتعيد التشغيل بنفسها — لكن فقط إذا لم يكن شيء مشغولًا: عمليات pull/اختبارات أداء/بيانات نشطة أو استدلال Ollama. خارج النافذة — فحص فقط ونافذة منبثقة في شريط الحالة.",
                  "pt": "Dentro da janela o painel instala o novo release e reinicia-se — mas apenas se nada estiver ocupado: pulls/benchmarks/datasets ativos ou inferência do Ollama. Fora da janela — apenas verificação e popup na barra de estado.",
                  "de": "Im Zeitfenster installiert das Panel das neue Release und startet neu — aber nur, wenn nichts beschäftigt ist: aktive Pulls/Benchmarks/Datasets oder Ollama-Inferenz. Außerhalb des Fensters — nur Prüfung und Popup in der Statusleiste.",
                  "ja": "時間帯内であればパネルが新しいリリースを自動でインストールし再起動します — ただし何も処理中でない場合のみ：進行中の pull/ベンチマーク/データセットまたは Ollama の推論。時間帯の外は確認とステータスバーのポップアップのみ。"},
    "h2_check": {"uk": "Перевірка", "en": "Check", "zh": "检查", "hi": "जाँच",
                 "es": "Comprobación", "fr": "Vérification", "ar": "الفحص",
                 "pt": "Verificação", "de": "Prüfung", "ja": "確認"},
    "h2_auto": {"uk": "Автооновлення", "en": "Auto-update", "zh": "自动更新",
                "hi": "ऑटो-अपडेट", "es": "Actualización automática",
                "fr": "Mise à jour auto", "ar": "التحديث التلقائي",
                "pt": "Atualização automática", "de": "Auto-Update", "ja": "自動更新"},
    "h2_last": {"uk": "Останній реліз", "en": "Latest release", "zh": "最新版本",
                "hi": "नवीनतम रिलीज़", "es": "Último release", "fr": "Dernière version",
                "ar": "أحدث إصدار", "pt": "Último release", "de": "Neuestes Release",
                "ja": "最新リリース"},
    "checked_at": {"uk": "перевірено {when}", "en": "checked {when}",
                   "zh": "检查于 {when}", "hi": "{when} पर जाँचा गया",
                   "es": "comprobado {when}", "fr": "vérifié {when}",
                   "ar": "فُحص {when}", "pt": "verificado {when}",
                   "de": "geprüft {when}", "ja": "{when} に確認"},
    "kv_tag": {"uk": "Версія (tag)", "en": "Version (tag)", "zh": "版本 (tag)",
               "hi": "संस्करण (tag)", "es": "Versión (tag)", "fr": "Version (tag)",
               "ar": "الإصدار (tag)", "pt": "Versão (tag)", "de": "Version (tag)",
               "ja": "バージョン (tag)"},
    "kv_published": {"uk": "Опубліковано", "en": "Published", "zh": "发布于",
                     "hi": "प्रकाशित", "es": "Publicado", "fr": "Publié",
                     "ar": "نُشر", "pt": "Publicado", "de": "Veröffentlicht",
                     "ja": "公開日時"},
    "kv_state": {"uk": "Стан", "en": "State", "zh": "状态", "hi": "स्थिति",
                 "es": "Estado", "fr": "État", "ar": "الحالة", "pt": "Estado",
                 "de": "Zustand", "ja": "状態"},
    "release_notes": {"uk": "Release notes:", "en": "Release notes:",
                      "zh": "发布说明：", "hi": "रिलीज़ नोट्स:",
                      "es": "Notas de la versión:", "fr": "Notes de version :",
                      "ar": "ملاحظات الإصدار:", "pt": "Notas da versão:",
                      "de": "Release-Notes:", "ja": "リリースノート："},
    "btn_apply": {"uk": "Оновити", "en": "Update", "zh": "更新", "hi": "अपडेट",
                  "es": "Actualizar", "fr": "Mettre à jour", "ar": "تحديث",
                  "pt": "Atualizar", "de": "Aktualisieren", "ja": "更新"},
    "tip_apply": {"uk": "Скачає {tag} і скопіює *.py у ~/localhub/ (data/ і venv/ не чіпає)",
                  "en": "Downloads {tag} and copies *.py into ~/localhub/ (leaves data/ and venv/ untouched)",
                  "zh": "下载 {tag} 并复制 *.py 到 ~/localhub/（不动 data/ 和 venv/）",
                  "hi": "{tag} डाउनलोड करके *.py को ~/localhub/ में कॉपी करता है (data/ और venv/ को नहीं छेड़ता)",
                  "es": "Descarga {tag} y copia *.py en ~/localhub/ (no toca data/ ni venv/)",
                  "fr": "Télécharge {tag} et copie les *.py dans ~/localhub/ (ne touche pas à data/ ni venv/)",
                  "ar": "ينزّل {tag} وينسخ ملفات *.py إلى ~/localhub/ (لا يمس data/ ولا venv/)",
                  "pt": "Descarrega {tag} e copia *.py para ~/localhub/ (não toca em data/ nem venv/)",
                  "de": "Lädt {tag} herunter und kopiert *.py nach ~/localhub/ (data/ und venv/ bleiben unangetastet)",
                  "ja": "{tag} をダウンロードして *.py を ~/localhub/ にコピーします（data/ と venv/ は触りません）"},
    "h2_restart": {"uk": "Рестарт", "en": "Restart", "zh": "重启", "hi": "रीस्टार्ट",
                    "es": "Reinicio", "fr": "Redémarrage", "ar": "إعادة التشغيل",
                    "pt": "Reinício", "de": "Neustart", "ja": "再起動"},
    "btn_restart": {"uk": "Рестартувати панель", "en": "Restart the panel",
                    "zh": "重启面板", "hi": "पैनल रीस्टार्ट करें",
                    "es": "Reiniciar el panel", "fr": "Redémarrer le panel",
                    "ar": "إعادة تشغيل اللوحة", "pt": "Reiniciar o painel",
                    "de": "Panel neu starten", "ja": "パネルを再起動"},
    "tip_restart": {"uk": "os.execv: процес панелі перезапуститься, сторінка перепідключиться",
                    "en": "os.execv: the panel process restarts, the page reconnects",
                    "zh": "os.execv：面板进程将重启，页面会重新连接",
                    "hi": "os.execv: पैनल प्रक्रिया रीस्टार्ट होगी, पेज पुनः कनेक्ट होगा",
                    "es": "os.execv: el proceso del panel se reinicia, la página se reconecta",
                    "fr": "os.execv : le processus du panel redémarre, la page se reconnecte",
                    "ar": "os.execv: تُعاد عملية اللوحة تشغيلها وتعيد الصفحة الاتصال",
                    "pt": "os.execv: o processo do painel reinicia, a página reconecta",
                    "de": "os.execv: der Panel-Prozess startet neu, die Seite verbindet sich neu",
                    "ja": "os.execv：パネルのプロセスが再起動し、ページが再接続します"},
    "after_restart": {"uk": "Після рестарту оновлена версія стане активною.",
                      "en": "After the restart the updated version becomes active.",
                      "zh": "重启后更新后的版本即生效。",
                      "hi": "रीस्टार्ट के बाद अपडेट किया गया संस्करण सक्रिय हो जाएगा।",
                      "es": "Tras el reinicio la versión actualizada quedará activa.",
                      "fr": "Après le redémarrage, la version mise à jour sera active.",
                      "ar": "بعد إعادة التشغيل سيصبح الإصدار المحدّث نشطًا.",
                      "pt": "Após o reinício a versão atualizada fica ativa.",
                      "de": "Nach dem Neustart wird die aktualisierte Version aktiv.",
                      "ja": "再起動後、更新されたバージョンが有効になります。"},
    "h2_howto": {"uk": "Як створити реліз", "en": "How to create a release",
                 "zh": "如何创建版本", "hi": "रिलीज़ कैसे बनाएं",
                 "es": "Cómo crear un release", "fr": "Comment créer une version",
                 "ar": "كيفية إنشاء إصدار", "pt": "Como criar um release",
                 "de": "Wie man ein Release erstellt", "ja": "リリースの作り方"},
    "howto_summary": {"uk": "Як створити реліз (git-інструкція)",
                      "en": "How to create a release (git guide)",
                      "zh": "如何创建版本（git 指南）",
                      "hi": "रिलीज़ कैसे बनाएं (git गाइड)",
                      "es": "Cómo crear un release (guía git)",
                      "fr": "Comment créer une version (guide git)",
                      "ar": "كيفية إنشاء إصدار (دليل git)",
                      "pt": "Como criar um release (guia git)",
                      "de": "Wie man ein Release erstellt (git-Anleitung)",
                      "ja": "リリースの作り方（git ガイド）"},
    "howto_note": {"uk": "У архіві мають бути *.py файли проєкту; <code>data/</code> та <code>venv/</code> на сервері не перезаписуються.",
                   "en": "The archive must contain the project's *.py files; <code>data/</code> and <code>venv/</code> on the server are not overwritten.",
                   "zh": "压缩包内必须有项目的 *.py 文件；服务器上的 <code>data/</code> 和 <code>venv/</code> 不会被覆盖。",
                   "hi": "आर्काइव में प्रोजेक्ट की *.py फ़ाइलें होनी चाहिए; सर्वर पर <code>data/</code> और <code>venv/</code> अधिलेखित नहीं होते।",
                   "es": "El archivo debe contener los *.py del proyecto; <code>data/</code> y <code>venv/</code> en el servidor no se sobrescriben.",
                   "fr": "L'archive doit contenir les fichiers *.py du projet ; <code>data/</code> et <code>venv/</code> sur le serveur ne sont pas écrasés.",
                   "ar": "يجب أن يحتوي الأرشيف على ملفات *.py للمشروع؛ لا تُستبدل <code>data/</code> و<code>venv/</code> على الخادم.",
                   "pt": "O arquivo deve conter os *.py do projeto; <code>data/</code> e <code>venv/</code> no servidor não são substituídos.",
                   "de": "Das Archiv muss die *.py-Dateien des Projekts enthalten; <code>data/</code> und <code>venv/</code> auf dem Server werden nicht überschrieben.",
                   "ja": "アーカイブにはプロジェクトの *.py ファイルが必要です。サーバー上の <code>data/</code> と <code>venv/</code> は上書きされません。"},
})


# ---------- settings / state ----------
def _load_settings() -> dict:
    d = {"repo": DEFAULT_REPO, "channel": "stable", "auto": "off",
         "auto_window": "03:30-05:30", "auto_interval": 6}
    try:
        raw = json.loads(read_json_compat(SETTINGS_FILE))
        if isinstance(raw, dict):
            d.update({k: raw.get(k, d[k]) for k in d})
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return d


def _save_settings(d: dict):
    try:
        SETTINGS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def _load_state() -> dict:
    try:
        d = json.loads(read_json_compat(STATE_FILE))
        if isinstance(d, dict):
            return d
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return {}


def _save_state(d: dict):
    try:
        STATE_FILE.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


# ---------- GitHub ----------
def _fetch_release(repo: str) -> dict:
    """Останній реліз з GitHub API (UA header, timeout 10) або {'err': …}."""
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = _Req(url, headers={"User-Agent": UA,
                             "Accept": "application/vnd.github+json"})
    try:
        with _urlopen(req, timeout=10) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as ex:
        return {"err": str(ex)[:200]}
    return {"tag_name": str(d.get("tag_name", "")).strip(),
            "name": str(d.get("name", "")).strip(),
            "published_at": str(d.get("published_at", "")).strip(),
            "body": str(d.get("body", ""))}


def _vparts(v: str) -> list:
    """'v0.2.1' -> [0, 2, 1] — числові частини, нестабільні парти = 0."""
    v = str(v).strip().lstrip("vV")
    parts = []
    for p in v.split("."):
        m = re.match(r"\d+", p)
        parts.append(int(m.group(0)) if m else 0)
    return parts or [0]


def _is_newer(tag: str) -> bool:
    return _vparts(tag) > _vparts(APP_VERSION)


def _apply_tag(repo: str, tag: str):
    """Install release code and bundled UI assets, preserving instance data."""
    tmp = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    work = Path(tempfile.mkdtemp(prefix="lh_release_", dir=tmp))
    src = work / "src"
    tgz = work / "release.tar.gz"
    work.mkdir(parents=True, exist_ok=True)
    try:
        url = f"https://github.com/{repo}/archive/{tag}.tar.gz"
        req = _Req(url, headers={"User-Agent": UA})
        with _urlopen(req, timeout=120) as r, tgz.open("wb") as f:
            shutil.copyfileobj(r, f)
        with tarfile.open(tgz, "r:gz") as tf:
            try:
                tf.extractall(src, filter="data")
            except TypeError:            # старий Python без filter=
                tf.extractall(src)
        # GitHub-архів містить один корінь localhub-{tag}: якщо всередині рівно
        # одна папка і main.py у корені архіву немає — копіюємо з цієї папки.
        top = [p for p in src.iterdir() if p.is_dir()]
        if len(top) == 1 and not (src / "main.py").exists():
            src = top[0]
        n = 0
        for py in src.rglob("*.py"):
            rel = py.relative_to(src)
            if any(part in SKIP_DIRS for part in rel.parts[:-1]):
                continue
            dest = APP_DIR / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(py, dest)
            n += 1
        # Offline QR rendering and font licenses must survive self-updates too.
        for pattern in ("fonts/*.woff2", "fonts/*LICENSE*", "fonts/OFL*",
                        "vendor/*.js", "vendor/*LICENSE*", "vendor/README*",
                        "requirements.txt"):
            for asset in src.glob(pattern):
                if not asset.is_file():
                    continue
                dest = APP_DIR / asset.relative_to(src)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(asset, dest)
                n += 1
        return n, ""
    except Exception as ex:
        return 0, str(ex)[:300]
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------- автооновлення: вікно / зайнятість / фон ----------
def _win_ok(spec: str) -> bool:
    """Перевірка формату вікна '03:30-05:30' (без прив'язки до поточного часу)."""
    m = WIN_RE.match((spec or "").strip())
    if not m:
        return False
    h1, m1, h2, m2 = map(int, m.groups())
    return h1 < 24 and h2 < 24 and m1 < 60 and m2 < 60


def _in_window(spec: str) -> bool:
    """Чи поточний час усередині вікна (підтримує перехід через північ)."""
    m = WIN_RE.match((spec or "").strip())
    if not m:
        return False
    h1, m1, h2, m2 = map(int, m.groups())
    a, b = h1 * 60 + m1, h2 * 60 + m2
    now = datetime.now().hour * 60 + datetime.now().minute
    return a <= now < b if a <= b else (now >= a or now < b)


def _busy() -> bool:
    """Чи панель/сервер зараз чимось зайняті: фонові job-и або інференс Ollama."""
    idle = {"done", "error", "cancelled", "cancel", "canceled", "failed",
            "завершено", "помилка"}
    for modname, attr in (("app_models", "pull_jobs"), ("app_bench", "BENCH_JOBS"),
                          ("app_datasets", "ds_jobs")):
        try:
            d = getattr(importlib.import_module(modname), attr, {})
            for j in d.values():
                if isinstance(j, dict) and str(j.get("status", "")).lower() not in idle:
                    return True
        except Exception:
            pass
    try:
        # OLLAMA — константа базового URL з common (її же підставляє
        # common.urllib_request для ollama_api). Імпортована ФУНКЦІЯ ollama_api
        # у f-string давала repr функції замість адреси — перевірка зайнятості
        # інференсом мовчки ніколи не спрацьовувала.
        req = _Req(f"{OLLAMA}/api/ps", headers={"User-Agent": UA})
        with _urlopen(req, timeout=3) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
            if d.get("models"):
                return True
    except Exception:
        pass
    return False


_BG_STARTED = False
_BG_LOCK = threading.Lock()


def _start_bg():
    """Запуск демона перевірки (один раз на процес)."""
    global _BG_STARTED
    with _BG_LOCK:
        if _BG_STARTED:
            return
        _BG_STARTED = True
    threading.Thread(target=_bg_loop, daemon=True).start()


def _bg_loop():
    while True:
        time.sleep(900)               # 15 хв між тиками
        try:
            _bg_tick()
        except Exception:
            pass


def _bg_tick():
    st = _load_settings()
    repo = st.get("repo", "")
    if not REPO_RE.match(repo):
        return
    last = _load_state()
    interval_h = max(1, int(st.get("auto_interval", 6) or 6))
    if time.time() - float(last.get("ts", 0) or 0) < interval_h * 3600:
        return                        # ще не час наступної перевірки
    rel = _fetch_release(repo)
    if rel.get("err"):
        last["err"] = rel["err"]
        _save_state(last)
        return
    tag = rel.get("tag_name", "")
    newer = _is_newer(tag) if tag else False
    last = {"repo": repo, "tag_name": tag, "name": rel.get("name", ""),
            "published_at": rel.get("published_at", ""), "body": rel.get("body", ""),
            "newer": newer, "ts": int(time.time()),
            "checked": datetime.now().strftime("%d.%m %H:%M")}
    _save_state(last)
    audit("release_autock", f"{repo} -> {tag} ({'новіша' if newer else 'актуальна'})")
    if not newer or st.get("auto") != "on":
        return
    if not _in_window(st.get("auto_window", "")):
        return
    if _busy():
        audit("release_auto_skip", "зайнято — переношу на наступний тик")
        return
    n, err = _apply_tag(repo, tag)
    if err:
        audit("release_auto_fail", f"{tag}: {err[:120]}")
        return
    audit("release_auto_applied", f"{tag}: {n} файлів, готую рестарт")
    time.sleep(5)
    if not _busy():
        os.execv(sys.executable, [sys.executable] + sys.argv)  # noqa: S606 — навмисний рестарт


# ---------- release-notes: ескейп + мінімальне перетворення (без markdown-парсера) ----------
def _notes_html(body: str | None) -> str:
    """Тіло релізу без сирого markdown: спочатку e(), потім прибираємо парні
    ** (жирний) і замінюємо \\n на <br>. Списки/заголовки лишаються звичайним
    текстом — парсер markdown не потрібен, XSS неможливий (усе екрановано)."""
    raw = str(body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return e("—")
    return e(raw).replace("**", "").replace("\n", "<br>")


# ---------- сторінка ----------
@router.get("/updates/panel", response_class=HTMLResponse)
def panel(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    _start_bg()
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    st = _load_settings()
    last = _load_state()
    q = req.url.query

    note = ""
    if "applied" in q:
        note += ("<div class='top-note ok'><b>" + e(tr("release.note_applied")) + "</b></div>")
    if "autosaved" in q:
        note += ("<div class='top-note ok'><b>" + e(tr("release.note_autosaved")) + "</b></div>")
    if "err=norepo" in q:
        # <code> у значенні перекладу лишається сирим HTML (без e())
        note += ("<div class='top-note'><span class='err'>"
                 + tr("release.err_norepo") + "</span></div>")
    elif "err=net" in q:
        note += ("<div class='top-note'><span class='err'>"
                 + e(tr("release.err_net").format(err=last.get("err", ""))) + "</span></div>")
    elif "err=apply" in q:
        note += ("<div class='top-note'><span class='err'>"
                 + e(tr("release.err_apply").format(err=last.get("err", ""))) + "</span></div>")
    elif "err=window" in q:
        note += ("<div class='top-note'><span class='err'>"
                 + tr("release.err_window") + "</span></div>")

    auto_badge = (f"<span class='badge ok'>{e(tr('release.badge_on'))}</span>"
                  if st["auto"] == "on"
                  else f"<span class='badge'>{e(tr('release.badge_off'))}</span>")
    info = "<div class='card'>" + "".join([
        f"<div class='kv'><span>{e(tr('release.kv_version'))}</span><b>{e(APP_VERSION)}</b></div>",
        f"<div class='kv'><span>{e(tr('release.kv_repo'))}</span>"
        f"<span><code>{e(st['repo'])}</code></span></div>",
        f"<div class='kv'><span>{e(tr('release.kv_channel'))}</span>"
        f"<span class='badge'>{e(st['channel'])}</span></div>",
        f"<div class='kv'><span>{e(tr('release.kv_auto'))}</span><span>{auto_badge} "
        f"<span class='mut'>{e(st['auto_window'])} "
        f"{e(tr('release.auto_every').format(n=st['auto_interval']))}</span></span></div>",
    ]) + "</div>"

    form = f"""
<div class='card'><form method='post' action='/updates/panel/check'>
<div class='row'>
<input name='repo' placeholder='{e(tr('release.ph_repo'))}'
       value='{e(st["repo"])}' maxlength='80' style='flex:1;min-width:220px'>
<button>{e(tr('release.btn_check'))}</button>
</div></form></div>"""

    sel_off = "" if st["auto"] == "on" else " selected"
    sel_on = " selected" if st["auto"] == "on" else ""
    auto_form = f"""
<div class='card'><form method='post' action='/updates/panel/auto'>
<div class='row'>
<select name='auto' style='min-width:130px'>
<option value='off'{sel_off}>{e(tr('release.opt_off'))}</option>
<option value='on'{sel_on}>{e(tr('release.opt_on'))}</option>
</select>
<input name='auto_window' placeholder='03:30-05:30' value='{e(st["auto_window"])}'
       maxlength='16' style='min-width:150px' data-tip='{e(tr('release.tip_window'))}'>
<input name='auto_interval' type='number' min='1' max='48' value='{e(str(st["auto_interval"]))}'
       style='min-width:90px' data-tip='{e(tr('release.tip_interval'))}'>
<button>{e(tr('ui.save'))}</button>
</div>
<p class='mut' style='margin:8px 0 0'>{e(tr('release.auto_hint'))}</p>
</form></div>"""

    result = ""
    if last and last.get("tag_name"):
        newer = bool(last.get("newer"))
        badge = (f"<span class='badge warn'>{e(tr('release.badge_newer'))}</span>" if newer
                 else f"<span class='badge ok'>{e(tr('release.badge_actual'))}</span>")
        when = last.get("checked", "")
        pub = last.get("published_at", "").replace("T", " ")[:16] or "—"
        apply_btn = ""
        if newer:
            tip_apply = e(tr("release.tip_apply").format(tag=last["tag_name"]))
            apply_btn = ("<form class='inline' method='post' action='/updates/panel/apply'>"
                         f"<input type='hidden' name='tag' value='{e(last['tag_name'])}'>"
                         f"<button data-tip='{tip_apply}'>"
                         f"{e(tr('release.btn_apply'))}</button></form>")
        result = (f"<h2>{e(tr('release.h2_last'))} <span class='mut' style='font-size:12px'>"
                  f"{e(tr('release.checked_at').format(when=when))}</span></h2>"
                  "<div class='card'>"
                  f"<div class='kv'><span>{e(tr('release.kv_tag'))}</span>"
                  f"<b>{e(last['tag_name'])}</b></div>"
                  f"<div class='kv'><span>{e(tr('ui.name'))}</span>"
                  f"<span>{e(last.get('name') or '—')}</span></div>"
                  f"<div class='kv'><span>{e(tr('release.kv_published'))}</span>"
                  f"<span class='mut'>{e(pub)}</span></div>"
                  f"<div class='kv'><span>{e(tr('release.kv_state'))}</span>"
                  f"<span>{badge} {apply_btn}</span></div>"
                  f"<p class='mut' style='margin:8px 0 2px'>"
                  f"{e(tr('release.release_notes'))}</p>"
                  f"<div class='mut' style='font-size:13px;line-height:1.45'>"
                  f"{_notes_html(last.get('body'))}</div></div>")

    # git-блок нижче лишається сирим: це команди з укр. коментами (залишок
    # в allowlist гейту), перекладу підлягають лише заголовок і примітка
    git_pre = """
<pre># 1. Підніміть версію у common.py (PANEL_VERSION = "0.3")
# 2. Зафіксуйте та поставте тег:
git add -A && git commit -m "release v0.3"
git tag v0.3
git push origin main --tags

# 3. На GitHub: Releases -> Draft new release -> оберіть тег v0.3 -> Publish.
#    (Або CLI: gh release create v0.3 --title "v0.3 (stable)" --notes "…")

# Панель тягне releases/latest звідти і скачує
# https://github.com/user/name/archive/v0.3.tar.gz</pre>
"""
    howto = ("<details><summary class='mut' style='cursor:pointer'>"
             + e(tr("release.howto_summary")) + "</summary>" + git_pre
             + "<p class='mut'>" + tr("release.howto_note") + "</p></details>")

    restart = ""
    if "applied" in q:
        restart = (f"<h2>{e(tr('release.h2_restart'))}</h2><div class='card'>"
                   "<form method='post' action='/updates/panel/restart'>"
                   f"<button class='danger' data-tip='{e(tr('release.tip_restart'))}'>"
                   f"{e(tr('release.btn_restart'))}</button> "
                   f"<span class='mut'>{e(tr('release.after_restart'))}</span></form></div>")

    body = (head(e(tr("nav.panel_updates")), e(tr("release.sub")))
            + note + info + f"<h2>{e(tr('release.h2_check'))}</h2>" + form + result
            + f"<h2>{e(tr('release.h2_auto'))}</h2>" + auto_form + restart
            + f"<h2>{e(tr('release.h2_howto'))}</h2><div class='card'>" + howto + "</div>")
    return page(tr("nav.panel_updates"), body, "/updates/panel")


@router.get("/updates/panel/state")
def panel_state(req: Request):
    """JSON для статус-бара/попапа (викликається з кожної сторінки)."""
    if not session_ok(req):
        return JSONResponse({"err": "auth"}, status_code=401)
    _start_bg()
    st = _load_settings()
    last = _load_state()
    tag = last.get("tag_name", "")
    if not TAG_RE.match(tag or ""):
        tag = ""
    return JSONResponse({"version": str(APP_VERSION), "tag": tag,
                         "newer": bool(last.get("newer")) and bool(tag),
                         "checked": last.get("checked", ""),
                         "repo": st.get("repo", ""), "auto": st.get("auto", "off"),
                         "window": st.get("auto_window", "")})


@router.post("/updates/panel/check")
def panel_check(req: Request, repo: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    repo = repo.strip()
    if not repo:
        repo = _load_settings().get("repo", "")
    if not REPO_RE.match(repo):
        audit("release_check_reject", repo[:60] or "(порожньо)")
        return RedirectResponse("/updates/panel?err=norepo", 303)
    st = _load_settings()
    st["repo"] = repo
    _save_settings(st)
    rel = _fetch_release(repo)
    if rel.get("err"):
        _save_state({"err": rel["err"]})
        audit("release_check", f"{repo}: помилка — {rel['err'][:80]}")
        return RedirectResponse("/updates/panel?err=net", 303)
    tag = rel.get("tag_name", "")
    newer = _is_newer(tag) if tag else False
    _save_state({"repo": repo, "tag_name": tag, "name": rel.get("name", ""),
                 "published_at": rel.get("published_at", ""),
                 "body": rel.get("body", ""), "newer": newer, "ts": int(time.time()),
                 "checked": datetime.now().strftime("%d.%m %H:%M")})
    audit("release_check", f"{repo} -> {tag} ({'новіша' if newer else 'актуальна'})")
    return RedirectResponse("/updates/panel", 303)


@router.post("/updates/panel/auto")
def panel_auto(req: Request, auto: str = Form("off"), auto_window: str = Form(""),
               auto_interval: int = Form(6)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    win = (auto_window or "").strip().replace("–", "-").replace(" ", "")
    iv = min(48, max(1, int(auto_interval or 6)))
    if win and not _win_ok(win):
        audit("release_auto_reject", f"вікно: {win[:20]}")
        return RedirectResponse("/updates/panel?err=window", 303)
    st = _load_settings()
    st["auto"] = "on" if auto == "on" else "off"
    st["auto_window"] = win or st.get("auto_window", "03:30-05:30")
    st["auto_interval"] = iv
    _save_settings(st)
    audit("release_auto_cfg", f"{st['auto']} {st['auto_window']} {iv} год")
    return RedirectResponse("/updates/panel?autosaved=1", 303)


@router.post("/updates/panel/apply")
def panel_apply(req: Request, tag: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    tag = tag.strip()
    repo = _load_settings().get("repo", "")
    if not REPO_RE.match(repo) or not TAG_RE.match(tag):
        audit("release_apply_reject", f"{repo[:40]}@{tag[:40]}")
        return RedirectResponse("/updates/panel?err=norepo", 303)
    n, err = _apply_tag(repo, tag)
    if err:
        _save_state({"err": err})
        audit("release_apply", f"{repo}@{tag}: помилка — {err[:80]}")
        return RedirectResponse("/updates/panel?err=apply", 303)
    audit("release_apply", f"{repo}@{tag}: {n} файлів")
    return RedirectResponse("/updates/panel?applied=1", 303)


@router.post("/updates/panel/restart")
def panel_restart(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    audit("panel_restart")
    os.execv(sys.executable, [sys.executable] + sys.argv)  # noqa: S606 — навмисний рестарт
