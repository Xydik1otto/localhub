"""app_menu.py — мобільне «Ще»: повний список розділів панелі одним екраном
з великими сенсорними цілями (сайдбар на телефоні захований за нижніми
вкладками, звідси цей маршрут)."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from common import (LANGS_UI, NAV_GROUPS, e, head, nav_group_label, page,
                    session_ok, set_ip)

router = APIRouter()


@router.get("/menu", response_class=HTMLResponse)
def menu_page(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    lang = _i18n._user_lang()
    parts = ""
    for gname, items in NAV_GROUPS:
        rows = ""
        for href, label, icon in items:
            # NAV_GROUPS носять ключі i18n напряму (той самий механізм, що в common.page())
            label = _i18n.tr(label, lang)
            rows += (f"<a class='mrow' href='{href}'>"
                     f"<span class='ic'>{icon}</span><span>{label}</span>"
                     f"</a>")
        parts += (f"<div class='card' style='padding:8px 6px'><div class='gname'>{nav_group_label(gname, lang)}</div>{rows}</div>")
    language = (
        "<form class='card' method='post' action='/lang' style='margin-bottom:12px'>"
        f"<label for='mobile-language'>{e(_i18n.tr('ui.language', lang))}</label>"
        f"<select id='mobile-language' name='code' onchange='this.form.submit()' "
        f"style='display:block;width:100%;margin-top:6px'>{LANGS_UI(lang)}</select>"
        f"<noscript><button>{e(_i18n.tr('ui.save', lang))}</button></noscript></form>"
    )
    body = (head(_i18n.tr('page.menu_title'), _i18n.tr('page.menu_sub')) + language + parts)
    return page(_i18n.tr('page.menu'), body, "/menu")
