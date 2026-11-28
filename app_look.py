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

Це до-локалізаційна версія: усі тексти — українською, у 0.2.21 переїдуть в i18n.
"""
import json
import os
import re
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DATA, audit, e, head, page, session_ok, set_ip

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
        raw = json.loads(LOOK_FILE.read_text())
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
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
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
        # масштаб на html (для rem-розмірів) + на body, бо базовий текст
        # у common.CSS заданий у фіксованих px і сам по собі не масштабується
        parts.append(f"html{{font-size:{s * 100:g}%}}")
        parts.append(f"body{{font-size:{15 * s:g}px}}")
    if d["side_pos"] == "right" or d["sbar_pos"] == "top":
        rules = []
        if d["side_pos"] == "right":
            # сайдбар — перший елемент body, тому row-reverse ставить його праворуч;
            # змінюємо лише межу та «ручку» перетягування (вона має стати на внутрішній край)
            rules += [
                "body{flex-direction:row-reverse}",
                ".side{border-right:none;border-left:1px solid var(--bord)}",
                ".sidegrip{right:auto;left:-3px}",
                f".sbar{{left:0;right:{192 + 1}px}}",   # 192px сайдбар + 1px рамка
                ".toast{left:18px;right:auto}",          # сповіщення теж не під сайдбаром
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
   // масштаб: на html (rem) і на body (бо базовий текст у common заданий у px)
   var s = parseFloat(val('l-scale')) || 1;
   var v = document.getElementById('l-scale-v');
   if (v) v.textContent = s.toFixed(2);
   st.fontSize = (s * 100).toFixed(0) + '%';
   body.style.fontSize = (15 * s).toFixed(1) + 'px';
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
       grip.style.right = right ? 'auto' : '';
       grip.style.left = right ? '-3px' : '';
     }
     if (sbar) {
       sbar.style.left = right ? '0' : '';
       sbar.style.right = right ? '193px' : '';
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
    opts = [("", "За замовчуванням (Inter)"), ("inter", "Inter"),
            ("system", "Системний"), ("mono", "Моноспейс")]
    font_opts = "".join(
        f"<option value='{v}'{' selected' if d['font_family'] == v else ''}>{t}</option>"
        for v, t in opts)
    note = f"<div class='top-note ok'>{e(msg)}</div>" if msg else ""
    return (f"{head('Вигляд', 'Кольори, шрифт і масштаб тексту, сайдбар і статус-бар. '
                         'Зміни видно одразу — застосовуються до панелі лише за кнопкою «Зберегти».')}"
            f"{note}"
            f"<div class='row'>"
            f"<form method='post' action='/look/save' id='lookform' class='card' "
            f"style='flex:2;min-width:330px'>"
            f"<h2 style='margin-top:0'>Кольори</h2>"
            f"<div class='kv'><span>Акцент — посилання, кнопки, смуги</span>"
            f"<input type='color' id='l-accent' name='accent' value='{accent_v}'></div>"
            f"<div class='kv'><span>Фон сторінки</span>"
            f"<input type='color' id='l-bg' name='bg' value='{bg_v}'></div>"
            f"<div class='kv'><span>Фон сайдбара</span>"
            f"<input type='color' id='l-side' name='side' value='{side_v}'></div>"
            f"<h2>Шрифт</h2>"
            f"<div class='kv'><span>Шрифт інтерфейсу</span>"
            f"<select id='l-font' name='font_family'>{font_opts}</select></div>"
            f"<div class='kv'><span>Масштаб тексту</span>"
            f"<span><input type='range' id='l-scale' name='font_scale' min='0.85' max='1.25' "
            f"step='0.05' value='{fs}'> <b id='l-scale-v'>{fs}</b></span></div>"
            f"<h2>Розкладка</h2>"
            f"<div class='kv'><span>Сайдбар</span><span style='display:flex;gap:14px'>"
            f"<label><input type='radio' name='side_pos' value='left'{_ck(d, 'side_pos', 'left')}> Зліва</label>"
            f"<label><input type='radio' name='side_pos' value='right'{_ck(d, 'side_pos', 'right')}> Справа</label>"
            f"</span></div>"
            f"<div class='kv'><span>Статус-бар</span><span style='display:flex;gap:14px'>"
            f"<label><input type='radio' name='sbar_pos' value='bottom'{_ck(d, 'sbar_pos', 'bottom')}> Знизу</label>"
            f"<label><input type='radio' name='sbar_pos' value='top'{_ck(d, 'sbar_pos', 'top')}> Зверху</label>"
            f"</span></div>"
            f"<p style='margin:16px 0 0'><button type='submit'>Зберегти</button></p>"
            f"</form>"
            f"<div class='card' style='flex:1;min-width:250px'>"
            f"<h2 style='margin-top:0'>Превʼю</h2>"
            f"<p class='mut' style='font-size:12.5px'>Застосовується до цієї сторінки одразу, ще до збереження.</p>"
            f"<div style='border:1px solid var(--bord);border-radius:10px;padding:12px'>"
            f"<div class='kv'><span>Сервіс</span><span><span class='dot up'></span>працює</span></div>"
            f"<div class='bar'><i style='width:62%'></i></div>"
            f"<p style='margin:8px 0'>Звичайний текст сторінки, <a href='#'>посилання</a> "
            f"та <span class='mut'>другорядний</span>.</p>"
            f"<p style='margin:8px 0'><button>Кнопка</button> <button class='gray'>Другорядна</button></p>"
            f"</div>"
            f"</div>"
            f"</div>"
            f"<form method='post' action='/look/reset' style='margin-top:14px'>"
            f"<button class='danger' type='submit'>Скинути до стандартних</button>"
            f"</form>" + _PREVIEW_JS)


# ---------- роути ----------
@router.get("/look", response_class=HTMLResponse)
async def look_page(req: Request, msg: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    return page("Вигляд", _look_body(look_load(), msg), active="/look")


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
    return RedirectResponse("/look?msg=" + quote("Вигляд збережено"), 303)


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
    return RedirectResponse("/look?msg=" + quote("Повернуто стандартний вигляд"), 303)
