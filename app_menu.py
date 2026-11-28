"""app_menu.py — мобільне «Ще»: повний список розділів панелі одним екраном
з великими сенсорними цілями (сайдбар на телефоні захований за нижніми
вкладками, звідси цей маршрут)."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import NAV_GROUPS, e, head, page, session_ok, set_ip

router = APIRouter()


@router.get("/menu", response_class=HTMLResponse)
def menu_page(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    parts = ""
    for gname, items in NAV_GROUPS:
        rows = ""
        for href, label, icon in items:
            rows += (f"<a class='mrow' href='{href}'>"
                     f"<span class='ic'>{icon}</span><span>{e(label)}</span>"
                     f"<span class='arr'>→</span></a>")
        parts += (f"<div class='card' style='padding:8px 6px'><div class='gname'>{e(gname)}</div>{rows}</div>")
    body = (head("Усі розділи", "Повне меню панелі — великі кнопки для телефона") + parts)
    return page("Меню", body, "/menu")
