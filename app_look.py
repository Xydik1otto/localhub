#!/usr/bin/env python3
"""LocalHub 0.2.2 — «Вигляд»: кастомізація теми та розкладки панелі.

Що дає модуль:
- кольори (акцент / фон сторінки / фон сайдбара);
- шрифт інтерфейсу (Inter / системний / моноспейс) і масштаб тексту 0.85–1.25;
- сайдбар зліва або справа, статус-бар знизу або зверху.

Як це працює:
- значення зберігаються у DATA/look.json (JSON із ключами DEFAULT_LOOK);
- common.page() після підключення батьком пропускає html через inject_look():
  якщо всі значення дефолтні — html проходить без змін, інакше перед </head>
  вставляється <style id='lh-look'>, який ПЕРЕВИЗНАЧАЄ змінні з common.CSS
  (наш тег стоїть пізніше за базовий <style>, тому при однаковій специфічності
  селекторів перемагає саме він);
- перемикання розкладки миттєве, без анімацій і без зайвих запитів: увігляд
  описує один інлайн-тег style, JS превʼю теж нічого не завантажує з мережі.

UI-тексти локалізовані: ключі look.* реєструються через i18n.register() на рівні модуля.
"""
import json
import os
import re
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from common import DATA, audit, e, head, page, session_ok, set_ip

# ---------- i18n: ключі модуля look (реєстрація на рівні імпорту) ----------
_i18n.register("look", {
    "subtitle": {"uk": "Кольори, шрифт і масштаб тексту, сайдбар і статус-бар. Зміни видно одразу — застосовуються до панелі лише за кнопкою «Зберегти».",
                 "en": "Colors, font and text scale, sidebar and status bar. Changes are visible immediately — they apply to the panel only via the «Save» button.",
                 "zh": "颜色、字体和文本缩放、侧边栏和状态栏。更改立即可见 — 仅在点击「保存」按钮后才会应用到面板。",
                 "hi": "रंग, फ़ॉन्ट और टेक्स्ट स्केल, साइडबार और स्टेटस बार। बदलाव तुरंत दिखते हैं — पैनल पर केवल «सहेजें» बटन से लागू होते हैं।",
                 "es": "Colores, fuente y escala del texto, barra lateral y barra de estado. Los cambios se ven de inmediato — se aplican al panel solo con el botón «Guardar».",
                 "fr": "Couleurs, police et échelle du texte, barre latérale et barre d'état. Les changements sont visibles immédiatement — ils ne s'appliquent au panneau qu'avec le bouton « Enregistrer ».",
                 "ar": "الألوان والخط ومقياس النص والشريط الجانبي وشريط الحالة. تظهر التغييرات فورًا — لا تُطبق على اللوحة إلا عبر زر «حفظ».",
                 "pt": "Cores, fonte e escala do texto, barra lateral e barra de estado. As alterações são visíveis de imediato — aplicam-se ao painel apenas através do botão «Guardar».",
                 "de": "Farben, Schriftart und Textskalierung, Seitenleiste und Statusleiste. Änderungen sind sofort sichtbar — auf das Panel werden sie erst über die Schaltfläche „Speichern“ angewendet.",
                 "ja": "色、フォントと文字スケール、サイドバーとステータスバー。変更はすぐに表示されます — 「保存」ボタンで初めてパネルに適用されます。"},
    "h2_colors": {"uk": "Кольори", "en": "Colors", "zh": "颜色", "hi": "रंग",
                  "es": "Colores", "fr": "Couleurs", "ar": "الألوان", "pt": "Cores",
                  "de": "Farben", "ja": "色"},
    "lbl_accent": {"uk": "Акцент — посилання, кнопки, смуги", "en": "Accent — links, buttons, bars",
                   "zh": "强调色 — 链接、按钮、条带", "hi": "एक्सेंट — लिंक, बटन, पट्टियाँ",
                   "es": "Acento — enlaces, botones, barras", "fr": "Accent — liens, boutons, barres",
                   "ar": "اللون المميز — الروابط والأزرار والأشرطة", "pt": "Acento — links, botões, barras",
                   "de": "Akzent — Links, Schaltflächen, Balken", "ja": "アクセント — リンク、ボタン、バー"},
    "lbl_bg": {"uk": "Фон сторінки", "en": "Page background", "zh": "页面背景", "hi": "पेज का बैकग्राउंड",
               "es": "Fondo de la página", "fr": "Arrière-plan de la page", "ar": "خلفية الصفحة",
               "pt": "Fundo da página", "de": "Seitenhintergrund", "ja": "ページの背景"},
    "lbl_side": {"uk": "Фон сайдбара", "en": "Sidebar background", "zh": "侧边栏背景",
                 "hi": "साइडबार का बैकग्राउंड", "es": "Fondo de la barra lateral",
                 "fr": "Arrière-plan de la barre latérale", "ar": "خلفية الشريط الجانبي",
                 "pt": "Fundo da barra lateral", "de": "Hintergrund der Seitenleiste", "ja": "サイドバーの背景"},
    "h2_font": {"uk": "Шрифт", "en": "Font", "zh": "字体", "hi": "फ़ॉन्ट",
                "es": "Fuente", "fr": "Police", "ar": "الخط", "pt": "Fonte",
                "de": "Schriftart", "ja": "フォント"},
    "lbl_font": {"uk": "Шрифт інтерфейсу", "en": "Interface font", "zh": "界面字体", "hi": "इंटरफ़ेस फ़ॉन्ट",
                 "es": "Fuente de la interfaz", "fr": "Police de l'interface", "ar": "خط الواجهة",
                 "pt": "Fonte da interface", "de": "Schriftart der Oberfläche", "ja": "インターフェースのフォント"},
    "font_default": {"uk": "За замовчуванням (Inter)", "en": "Default (Inter)", "zh": "默认 (Inter)",
                     "hi": "डिफ़ॉल्ट (Inter)", "es": "Predeterminada (Inter)", "fr": "Par défaut (Inter)",
                     "ar": "افتراضي (Inter)", "pt": "Predefinida (Inter)", "de": "Standard (Inter)",
                     "ja": "デフォルト (Inter)"},
    "font_system": {"uk": "Системний", "en": "System", "zh": "系统", "hi": "सिस्टम",
                    "es": "Sistema", "fr": "Système", "ar": "النظام", "pt": "Sistema",
                    "de": "System", "ja": "システム"},
    "font_mono": {"uk": "Моноспейс", "en": "Monospace", "zh": "等宽", "hi": "मोनोस्पेस",
                  "es": "Monoespaciada", "fr": "Monospace", "ar": "ثابت العرض", "pt": "Monoespaçada",
                  "de": "Monospace", "ja": "等幅"},
    "lbl_scale": {"uk": "Масштаб тексту", "en": "Text scale", "zh": "文本缩放", "hi": "टेक्स्ट स्केल",
                  "es": "Escala del texto", "fr": "Échelle du texte", "ar": "مقياس النص",
                  "pt": "Escala do texto", "de": "Textskalierung", "ja": "文字スケール"},
    "h2_layout": {"uk": "Розкладка", "en": "Layout", "zh": "布局", "hi": "लेआउट",
                  "es": "Diseño", "fr": "Disposition", "ar": "التخطيط", "pt": "Esquema",
                  "de": "Layout", "ja": "レイアウト"},
    "lbl_side_pos": {"uk": "Сайдбар", "en": "Sidebar", "zh": "侧边栏", "hi": "साइडबार",
                     "es": "Barra lateral", "fr": "Barre latérale", "ar": "الشريط الجانبي",
                     "pt": "Barra lateral", "de": "Seitenleiste", "ja": "サイドバー"},
    "pos_left": {"uk": "Зліва", "en": "Left", "zh": "左侧", "hi": "बाएँ",
                 "es": "Izquierda", "fr": "À gauche", "ar": "يسارًا", "pt": "À esquerda",
                 "de": "Links", "ja": "左"},
    "pos_right": {"uk": "Справа", "en": "Right", "zh": "右侧", "hi": "दाएँ",
                  "es": "Derecha", "fr": "À droite", "ar": "يمينًا", "pt": "À direita",
                  "de": "Rechts", "ja": "右"},
    "lbl_sbar": {"uk": "Статус-бар", "en": "Status bar", "zh": "状态栏", "hi": "स्टेटस बार",
                 "es": "Barra de estado", "fr": "Barre d'état", "ar": "شريط الحالة",
                 "pt": "Barra de estado", "de": "Statusleiste", "ja": "ステータスバー"},
    "sbar_bottom": {"uk": "Знизу", "en": "Bottom", "zh": "底部", "hi": "नीचे",
                    "es": "Abajo", "fr": "En bas", "ar": "أسفل", "pt": "Em baixo",
                    "de": "Unten", "ja": "下"},
    "sbar_top": {"uk": "Зверху", "en": "Top", "zh": "顶部", "hi": "ऊपर",
                 "es": "Arriba", "fr": "En haut", "ar": "أعلى", "pt": "Em cima",
                 "de": "Oben", "ja": "上"},
    "btn_reset": {"uk": "Скинути до стандартних", "en": "Reset to defaults", "zh": "恢复默认",
                  "hi": "डिफ़ॉल्ट पर रीसेट करें", "es": "Restablecer los valores predeterminados",
                  "fr": "Réinitialiser aux valeurs par défaut", "ar": "إعادة التعيين إلى الافتراضي",
                  "pt": "Repor os valores predefinidos", "de": "Auf die Standardwerte zurücksetzen",
                  "ja": "デフォルトに戻す"},
    "h2_preview": {"uk": "Превʼю", "en": "Preview", "zh": "预览", "hi": "प्रीव्यू",
                   "es": "Vista previa", "fr": "Aperçu", "ar": "معاينة", "pt": "Pré-visualização",
                   "de": "Vorschau", "ja": "プレビュー"},
    "preview_note": {"uk": "Застосовується до цієї сторінки одразу, ще до збереження.",
                     "en": "Applies to this page immediately, even before saving.",
                     "zh": "立即应用到此页面，甚至在保存之前。",
                     "hi": "इस पेज पर तुरंत लागू होता है, सहेजने से भी पहले।",
                     "es": "Se aplica a esta página de inmediato, incluso antes de guardar.",
                     "fr": "S'applique à cette page immédiatement, avant même l'enregistrement.",
                     "ar": "يُطبق على هذه الصفحة فورًا، حتى قبل الحفظ.",
                     "pt": "Aplica-se a esta página de imediato, ainda antes de guardar.",
                     "de": "Gilt sofort für diese Seite, noch vor dem Speichern.",
                     "ja": "このページには、保存する前からすぐに適用されます。"},
    "pv_service": {"uk": "Сервіс", "en": "Service", "zh": "服务", "hi": "सेवा",
                   "es": "Servicio", "fr": "Service", "ar": "خدمة", "pt": "Serviço",
                   "de": "Dienst", "ja": "サービス"},
    "pv_running": {"uk": "працює", "en": "running", "zh": "运行中", "hi": "चल रहा है",
                   "es": "en funcionamiento", "fr": "en marche", "ar": "يعمل", "pt": "em execução",
                   "de": "läuft", "ja": "稼働中"},
    "pv_text": {"uk": "Звичайний текст сторінки, <a href='#'>посилання</a> та <span class='mut'>другорядний</span>.",
                "en": "Regular page text, <a href='#'>a link</a> and <span class='mut'>secondary text</span>.",
                "zh": "普通页面文本、<a href='#'>链接</a> 和 <span class='mut'>次要文本</span>。",
                "hi": "सामान्य पेज टेक्स्ट, <a href='#'>लिंक</a> और <span class='mut'>द्वितीयक टेक्स्ट</span>।",
                "es": "Texto normal de la página, <a href='#'>un enlace</a> y <span class='mut'>texto secundario</span>.",
                "fr": "Texte normal de la page, <a href='#'>un lien</a> et <span class='mut'>texte secondaire</span>.",
                "ar": "نص عادي للصفحة، <a href='#'>رابط</a> و<span class='mut'>نص ثانوي</span>.",
                "pt": "Texto normal da página, <a href='#'>uma ligação</a> e <span class='mut'>texto secundário</span>.",
                "de": "Normaler Seitentext, <a href='#'>ein Link</a> und <span class='mut'>Sekundärtext</span>.",
                "ja": "通常のページテキスト、<a href='#'>リンク</a>、<span class='mut'>補助テキスト</span>。"},
    "pv_button": {"uk": "Кнопка", "en": "Button", "zh": "按钮", "hi": "बटन",
                  "es": "Botón", "fr": "Bouton", "ar": "زر", "pt": "Botão",
                  "de": "Schaltfläche", "ja": "ボタン"},
    "pv_btn_muted": {"uk": "Другорядна", "en": "Secondary", "zh": "次要", "hi": "द्वितीयक",
                     "es": "Secundario", "fr": "Secondaire", "ar": "ثانوي", "pt": "Secundário",
                     "de": "Sekundär", "ja": "サブ"},
    "flash_saved": {"uk": "Вигляд збережено", "en": "Appearance saved", "zh": "外观已保存",
                    "hi": "रूप सहेजा गया", "es": "Apariencia guardada", "fr": "Apparence enregistrée",
                    "ar": "تم حفظ المظهر", "pt": "Aparência guardada",
                    "de": "Erscheinungsbild gespeichert", "ja": "外観を保存しました"},
    "flash_reset": {"uk": "Повернуто стандартний вигляд", "en": "Standard appearance restored",
                    "zh": "已恢复标准外观", "hi": "मानक रूप पुनर्स्थापित हुआ",
                    "es": "Se restableció la apariencia estándar", "fr": "Apparence standard rétablie",
                    "ar": "تمت إعادة المظهر القياسي", "pt": "Aparência padrão reposta",
                    "de": "Standarddarstellung wiederhergestellt", "ja": "標準の外観に戻しました"},
})

router = APIRouter()

LOOK_FILE = DATA / "look.json"

# дефолти = повністю стандартна тема common.CSS (порожній колір = не перевизначаємо)
DEFAULT_LOOK = {"accent": "", "bg": "", "side": "", "font_family": "",
                "font_scale": 1.0, "side_pos": "left", "sbar_pos": "bottom"}

# білий список шрифтів: ключ -> CSS-стек (синхронізовано з превʼю-JS на сторінці)
FONT_STACKS = {
    "inter": "Inter,'Segoe UI',system-ui,Roboto,'Helvetica Neue',Arial,sans-serif",
    "system": "system-ui,-apple-system,'Segoe UI',Roboto,Arial,sans-serif",
    "mono": "'JetBrains Mono','Cascadia Code',Consolas,'Courier New',monospace",
}

_HEX_RE = re.compile(r"^#[0-9a-f]{6}$")
_SCALE_MIN, _SCALE_MAX = 0.85, 1.25
# висота статус-бара .sbar: 12px * line-height 1.6 + 2×5px padding + 1px рамка
_SBAR_H = 31
# стандартна палітра з common.CSS — для показу в color-інпутах, коли значення порожнє
_THEME_DEFAULTS = {"accent": "#7f9cc4", "bg": "#15181c", "side": "#191d22"}


# ---------- зберігання ----------
def _color(v):
    """#rrggbb у нижньому регістрі або '' — інше відхиляємо (захист від CSS-інʼєкцій)."""
    v = ("" if v is None else str(v)).strip().lower()
    return v if _HEX_RE.match(v) else ""


def _sanitize(d):
    """Зводить довільний dict до безпечного вигляду з дефолтами."""
    out = dict(DEFAULT_LOOK)
    if not isinstance(d, dict):
        return out
    for key in ("accent", "bg", "side"):
        out[key] = _color(d.get(key))
    ff = "" if d.get("font_family") is None else str(d.get("font_family"))
    out["font_family"] = ff if ff in FONT_STACKS else ""
    try:
        fs = float(d.get("font_scale"))
    except (TypeError, ValueError):
        fs = 1.0
    out["font_scale"] = round(min(_SCALE_MAX, max(_SCALE_MIN, fs)), 2)
    out["side_pos"] = "right" if d.get("side_pos") == "right" else "left"
    out["sbar_pos"] = "top" if d.get("sbar_pos") == "top" else "bottom"
    return out


def look_load():
    """Читає DATA/look.json; при відсутності/пошкодженні — дефолти."""
    d = dict(DEFAULT_LOOK)
    try:
        raw = json.loads(LOOK_FILE.read_text(encoding='utf-8'))
        if isinstance(raw, dict):
            d.update(raw)
    except OSError:          # немає файлу / немає доступу
        pass
    except ValueError:       # битий json
        pass
    return _sanitize(d)


def look_save(d):
    """Атомарний запис вигляду: спершу tmp-файл, потім os.replace.

    Повертає записаний (нормалізований) dict — зручно для аудиту.
    """
    data = _sanitize(d)
    LOOK_FILE.parent.mkdir(parents=True, exist_ok=True)
    # pid у імені tmp — щоб два одночасні збереження не перетирали tmp один одного
    tmp = LOOK_FILE.with_name(f"{LOOK_FILE.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, LOOK_FILE)   # атомарно на рівні ФС
    return data


# ---------- CSS-оверрай ----------
def _is_default(d):
    """True, якщо вигляд повністю стандартний — тоді inject_look нічого не робить."""
    return (d["accent"] == "" and d["bg"] == "" and d["side"] == ""
            and d["font_family"] == "" and d["font_scale"] == 1.0
            and d["side_pos"] == "left" and d["sbar_pos"] == "bottom")


def _look_css(d):
    """Збирає CSS-оверрай зі збереженого вигляду (компактно, одним рядком на правило)."""
    d = {**DEFAULT_LOOK, **(d if isinstance(d, dict) else {})}
    parts = []
    vars_ = []
    for key, var in (("accent", "--acc"), ("bg", "--bg"), ("side", "--side")):
        if d[key]:
            vars_.append(f"{var}:{d[key]}")
    if vars_:
        parts.append(":root{" + ";".join(vars_) + "}")
    stack = FONT_STACKS.get(d["font_family"], "")
    if stack:
        parts.append(f"body{{font-family:{stack}}}")
    if d["font_scale"] != 1.0:
        s = d["font_scale"]
        # масштаб через html: у common база html{font-size:15px}, усі текстові
        # розміри в rem, тож 1rem = 15px * s масштабує весь інтерфейс одразу
        parts.append(f"html{{font-size:calc(15px * {s:g})}}")
    if d["side_pos"] == "right" or d["sbar_pos"] == "top":
        rules = []
        if d["side_pos"] == "right":
            # сайдбар — перший елемент body, тому row-reverse ставить його праворуч;
            # змінюємо межу та «ручку» перетягування (вона має стати на внутрішній край).
            # Логічні властивості (inset-inline-*) самі перевертаються в RTL, а офсет
            # статус-бара рахується від тієї ж змінної --side-w, що й ширина сайдбара
            rules += [
                "body{flex-direction:row-reverse}",
                ".side{border-inline-end:none;border-inline-start:1px solid var(--bord)}",
                ".sidegrip{inset-inline-end:auto;inset-inline-start:0}",
                ".sbar{inset-inline-start:0;inset-inline-end:calc(var(--side-w,192px) + 1px)}",
                ".toast{inset-inline-start:18px;inset-inline-end:auto}",  # не під сайдбаром
            ]
        if d["sbar_pos"] == "top":
            # статус-бар стає верхньою смугою: сайдбар і контент зсуваємо вниз,
            # інакше fixed-смуга перекриє перші ~31px
            rules += [
                ".sbar{top:0;bottom:auto;border-top:none;border-bottom:1px solid var(--bord)}",
                ".sbar .acc-bar{bottom:auto;top:0}",
                f".side{{top:{_SBAR_H}px;height:calc(100vh - {_SBAR_H}px)}}",
                f"main{{padding-top:{22 + _SBAR_H}px}}",   # 22px стандартний + висота смуги
                ".toast{bottom:18px}",
            ]
        # тільки десктоп: на мобілці (<=820px) сайдбар прихований, body — колонка,
        # і звичайний row-reverse там зламав би вертикальний layout
        parts.append("@media(min-width:821px){" + "".join(rules) + "}")
    return "".join(parts)


def inject_look(html):
    """Вставляє <style id='lh-look'> перед закриттям </head>.

    При повністю дефолтному вигляді повертає html як є (без зайвого тега).
    Терпить на вході не тільки str, а й HTMLResponse/bytes — для зручності викликача.
    """
    if not isinstance(html, str):
        raw = getattr(html, "body", html)
        html = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    d = look_load()
    if _is_default(d):
        return html
    pos = html.find("</head>")   # згенерований HTML — у нижньому регістрі
    if pos < 0:
        return html               # немає head — нічого не прошиваємо
    tag = f"<style id='lh-look'>{_look_css(d)}</style>"
    return html[:pos] + tag + html[pos:]


# ---------- сторінка /look ----------
# JS живого превʼю — звичайний рядок (без f-рядка: у JS багато фігурних дужок).
# Значень із сервера йому не треба — усе читає з контролів форми.
# Інлайн-стилі перебивають і базовий CSS, і lh-look, тому превʼю завжди точне.
_PREVIEW_JS = """
<script>
(function(){
 // стеки шрифтів — синхронно з FONT_STACKS на сервері
 var FONTS = {
   inter: "Inter,'Segoe UI',system-ui,Roboto,'Helvetica Neue',Arial,sans-serif",
   system: "system-ui,-apple-system,'Segoe UI',Roboto,Arial,sans-serif",
   mono: "'JetBrains Mono','Cascadia Code',Consolas,'Courier New',monospace"
 };
 var de = document.documentElement, body = document.body;
 var side = document.getElementById('side');
 var grip = side ? side.querySelector('.sidegrip') : null;
 var sbar = document.querySelector('.sbar');
 var main = document.querySelector('main');
 // превʼю розкладки має сенс лише на десктопі: на мобілці сайдбар прихований
 function desk(){ return window.matchMedia && window.matchMedia('(min-width:821px)').matches; }
 function val(id){ var el = document.getElementById(id); return el ? el.value : ''; }
 function apply(){
   var st = de.style;
   // кольори (color-інпут завжди має значення, тому просто ставимо)
   st.setProperty('--acc', val('l-accent'));
   st.setProperty('--bg', val('l-bg'));
   st.setProperty('--side', val('l-side'));
   // шрифт: порожній вибір = прибрати інлайн, лишити базовий/збережений стиль
   var f = val('l-font');
   if (f && FONTS[f]) body.style.fontFamily = FONTS[f]; else body.style.fontFamily = '';
   // масштаб: на html — у common база 15px, текстові розміри в rem
   var s = parseFloat(val('l-scale')) || 1;
   var v = document.getElementById('l-scale-v');
   if (v) v.textContent = s.toFixed(2);
   st.fontSize = 'calc(15px * ' + s + ')';
   // розкладка
   var right = (document.querySelector('input[name=side_pos]:checked') || {}).value === 'right';
   var stop = (document.querySelector('input[name=sbar_pos]:checked') || {}).value === 'top';
   if (desk()) {
     body.style.flexDirection = right ? 'row-reverse' : 'row';
     if (side) {
       side.style.borderRight = right ? 'none' : '';
       side.style.borderLeft = right ? '1px solid var(--bord)' : '';
       side.style.top = stop ? '31px' : '';
       side.style.height = stop ? 'calc(100vh - 31px)' : '';
     }
     if (grip) {
       grip.style.insetInlineEnd = right ? 'auto' : '';
       grip.style.insetInlineStart = right ? '-3px' : '';
     }
     if (sbar) {
       sbar.style.insetInlineStart = right ? '0' : '';
       sbar.style.insetInlineEnd = right ? 'calc(var(--side-w,192px) + 1px)' : '';
       sbar.style.top = stop ? '0' : '';
       sbar.style.bottom = stop ? 'auto' : '';
       sbar.style.borderTop = stop ? 'none' : '';
       sbar.style.borderBottom = stop ? '1px solid var(--bord)' : '';
     }
     if (main) main.style.paddingTop = stop ? '53px' : '';
   }
 }
 // input покриває color/range, change — select і radio
 ['input', 'change'].forEach(function(ev){
   document.querySelectorAll('#lookform input, #lookform select').forEach(function(el){
     el.addEventListener(ev, apply);
   });
 });
 apply(); // початковий стан одразу зі збережених значень
})();
</script>"""


def _ck(d, key, val):
    """Помічник для radio: ' checked', якщо значення збереженого вигляду дорівнює val."""
    return " checked" if d[key] == val else ""


def _look_body(d, msg=""):
    """HTML тіла сторінки /look (форма + превʼю-картка + кнопка скидання)."""
    # порожній колір показуємо як поточну палітру теми — інпут type=color не буває порожнім
    accent_v = d["accent"] or _THEME_DEFAULTS["accent"]
    bg_v = d["bg"] or _THEME_DEFAULTS["bg"]
    side_v = d["side"] or _THEME_DEFAULTS["side"]
    fs = f"{d['font_scale']:.2f}"
    opts = [("", _i18n.tr("look.font_default")), ("inter", "Inter"),
            ("system", _i18n.tr("look.font_system")), ("mono", _i18n.tr("look.font_mono"))]
    font_opts = "".join(
        f"<option value='{v}'{' selected' if d['font_family'] == v else ''}>{e(t)}</option>"
        for v, t in opts)
    note = f"<div class='top-note ok'>{e(msg)}</div>" if msg else ""
    return (f"{head(e(_i18n.tr('nav.look')), e(_i18n.tr('look.subtitle')))}"
            f"{note}"
            f"<div class='row'>"
            f"<form method='post' action='/look/save' id='lookform' class='card' "
            f"style='flex:2;max-width:100%'>"
            f"<h2 style='margin-top:0'>{e(_i18n.tr('look.h2_colors'))}</h2>"
            f"<div class='kv'><span>{e(_i18n.tr('look.lbl_accent'))}</span>"
            f"<input type='color' id='l-accent' name='accent' value='{accent_v}'></div>"
            f"<div class='kv'><span>{e(_i18n.tr('look.lbl_bg'))}</span>"
            f"<input type='color' id='l-bg' name='bg' value='{bg_v}'></div>"
            f"<div class='kv'><span>{e(_i18n.tr('look.lbl_side'))}</span>"
            f"<input type='color' id='l-side' name='side' value='{side_v}'></div>"
            f"<h2>{e(_i18n.tr('look.h2_font'))}</h2>"
            f"<div class='kv'><span>{e(_i18n.tr('look.lbl_font'))}</span>"
            f"<select id='l-font' name='font_family'>{font_opts}</select></div>"
            f"<div class='kv'><span>{e(_i18n.tr('look.lbl_scale'))}</span>"
            f"<span><input type='range' id='l-scale' name='font_scale' min='0.85' max='1.25' "
            f"step='0.05' value='{fs}'> <b id='l-scale-v'>{fs}</b></span></div>"
            f"<h2>{e(_i18n.tr('look.h2_layout'))}</h2>"
            f"<div class='kv'><span>{e(_i18n.tr('look.lbl_side_pos'))}</span><span style='display:flex;gap:14px'>"
            f"<label><input type='radio' name='side_pos' value='left'{_ck(d, 'side_pos', 'left')}> {e(_i18n.tr('look.pos_left'))}</label>"
            f"<label><input type='radio' name='side_pos' value='right'{_ck(d, 'side_pos', 'right')}> {e(_i18n.tr('look.pos_right'))}</label>"
            f"</span></div>"
            f"<div class='kv'><span>{e(_i18n.tr('look.lbl_sbar'))}</span><span style='display:flex;gap:14px'>"
            f"<label><input type='radio' name='sbar_pos' value='bottom'{_ck(d, 'sbar_pos', 'bottom')}> {e(_i18n.tr('look.sbar_bottom'))}</label>"
            f"<label><input type='radio' name='sbar_pos' value='top'{_ck(d, 'sbar_pos', 'top')}> {e(_i18n.tr('look.sbar_top'))}</label>"
            f"</span></div>"
            f"<p style='margin:16px 0 0'><button type='submit'>{e(_i18n.tr('ui.save'))}</button></p>"
            f"</form>"
            f"<div class='card' style='flex:1;min-width:250px'>"
            f"<h2 style='margin-top:0'>{e(_i18n.tr('look.h2_preview'))}</h2>"
            f"<p class='mut' style='font-size:0.8333rem'>{e(_i18n.tr('look.preview_note'))}</p>"
            f"<div style='border:1px solid var(--bord);border-radius:10px;padding:12px'>"
            f"<div class='kv'><span>{e(_i18n.tr('look.pv_service'))}</span><span><span class='dot up'></span>{e(_i18n.tr('look.pv_running'))}</span></div>"
            f"<div class='bar'><i style='width:62%'></i></div>"
            f"<p style='margin:8px 0'>{_i18n.tr('look.pv_text')}</p>"
            f"<p style='margin:8px 0'><button>{e(_i18n.tr('look.pv_button'))}</button> <button class='gray'>{e(_i18n.tr('look.pv_btn_muted'))}</button></p>"
            f"</div>"
            f"</div>"
            f"</div>"
            f"<form method='post' action='/look/reset' style='margin-top:14px'>"
            f"<button class='danger' type='submit'>{e(_i18n.tr('look.btn_reset'))}</button>"
            f"</form>" + _PREVIEW_JS)


# ---------- роути ----------
@router.get("/look", response_class=HTMLResponse)
async def look_page(req: Request, msg: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    return page(_i18n.tr("nav.look"), _look_body(look_load(), msg), active="/look")


@router.post("/look/save")
async def look_save_route(req: Request, accent: str = Form(""), bg: str = Form(""),
                          side: str = Form(""), font_family: str = Form(""),
                          font_scale: str = Form(""), side_pos: str = Form(""),
                          sbar_pos: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    try:
        fs = float(font_scale)
    except (TypeError, ValueError):
        fs = 1.0
    d = look_save({"accent": accent, "bg": bg, "side": side,
                   "font_family": font_family, "font_scale": fs,
                   "side_pos": side_pos, "sbar_pos": sbar_pos})
    audit("look_save", f"accent={d['accent'] or '-'} bg={d['bg'] or '-'} side={d['side'] or '-'} "
                       f"font={d['font_family'] or '-'} scale={d['font_scale']} "
                       f"side_pos={d['side_pos']} sbar_pos={d['sbar_pos']}")
    return RedirectResponse("/look?msg=" + quote(_i18n.tr("look.flash_saved")), 303)


@router.post("/look/reset")
async def look_reset_route(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    try:
        LOOK_FILE.unlink()    # немає файлу — дефолти й так активні
    except OSError:
        pass
    audit("look_reset", "повернуто стандартну тему")
    return RedirectResponse("/look?msg=" + quote(_i18n.tr("look.flash_reset")), 303)
