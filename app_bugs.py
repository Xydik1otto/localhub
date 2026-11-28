#!/usr/bin/env python3
"""LocalHub v2 — баг-репорти: локальний журнал звітів і передача на GitHub.

Дані: DATA/bugreports.jsonl (рядок-JSON на звіт: id, ts, title, body, kind,
version, platform, context, status). Список показує останні 50 звітів,
новіші зверху; статуси: new / reported / closed. З кожного звіту можна
одним кліком зібрати посилання на новий issue у репозиторії панелі —
заголовок, опис, лог-контекст, версія й платформа кодуються в query-рядок.
"""
import json
import secrets
import threading
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from common import DATA, PANEL_VERSION, PLATFORM_NAME, audit, e, head, page, session_ok, set_ip

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

BUGS_FILE = DATA / "bugreports.jsonl"
GH_ISSUES_URL = "https://github.com/Xydik1otto/localhub/issues/new"
GH_ISSUES_LIST = "https://github.com/Xydik1otto/localhub/issues"
GH_CONTRIB_URL = "https://github.com/Xydik1otto/localhub#contributing"
KINDS = ("bug", "idea", "question")
STATUSES = ("new", "reported", "closed")
TITLE_MAX = 120
BODY_MAX = 4000
CONTEXT_MAX = 2000
LIST_LIMIT = 50

_lock = threading.Lock()


# ---------- зберігання ----------
def _load_bugs() -> list:
    """Усі звіти з bugreports.jsonl; пошкоджені рядки мовчки пропускаються."""
    try:
        raw = BUGS_FILE.read_text(encoding="utf-8")
    except OSError:
        return []
    out = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(d, dict) and d.get("id"):
            out.append(d)
    return out


def _save_bugs(items: list) -> bool:
    try:
        # атомарний запис: спершу в тимчасовий файл, потім replace — читачі
        # ніколи не побачать напівзаписаний jsonl
        tmp = BUGS_FILE.with_suffix(".jsonl.tmp")
        tmp.write_text(
            "".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items),
            encoding="utf-8")
        tmp.replace(BUGS_FILE)
        return True
    except OSError:
        return False


def _append_bug(rep: dict) -> bool:
    with _lock:
        items = _load_bugs()
        items.append(rep)
        return _save_bugs(items)


def _get_bug(bid: str):
    for it in _load_bugs():
        if it.get("id") == bid:
            return it
    return None


def _new_id() -> str:
    return secrets.token_hex(6)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


# ---------- GitHub-посилання ----------
def _github_url(rep: dict) -> str:
    """Issue-URL з title/body у query-рядку (все користувацьке — через quote)."""
    parts = []
    body = (rep.get("body") or "").strip()
    if body:
        parts.append(body)
    ctx = (rep.get("context") or "").strip()
    if ctx:
        parts.append("Лог-контекст:\n" + ctx)
    parts.append("Версія панелі: " + (rep.get("version") or "—"))
    parts.append("Платформа: " + (rep.get("platform") or "—"))
    text = "\n\n".join(parts)
    return (GH_ISSUES_URL + "?title=" + quote(rep.get("title") or "", safe="")
            + "&body=" + quote(text, safe=""))


# ---------- сторінка ----------
@router.get("/bugs", response_class=HTMLResponse)
def bugs_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    q = req.url.query

    note = ""
    if "saved" in q:
        note += ("<div class='top-note ok'><b>" + e(tr("bugs.saved")) + "</b></div>")
    elif "err=title" in q:
        note += "<div class='top-note'><span class='err'>" + e(tr("bugs.err_title")) + "</span></div>"

    hint = ("<div class='top-note'>" + e(tr("bugs.hint")) + " "
            f"<a href='{GH_ISSUES_LIST}' target='_blank' rel='noopener'>{e(tr('bugs.link_issues'))}</a> · "
            f"<a href='{GH_CONTRIB_URL}' target='_blank' rel='noopener'>{e(tr('bugs.link_contrib'))}</a></div>")

    kind_opts = "".join(
        f"<option value='{k}'{' selected' if k == 'bug' else ''}>{e(tr('bugs.kind_' + k))}</option>"
        for k in KINDS)
    form = f"""
<div class='card'><form method='post' action='/bugs/new'>
<p style='margin:0 0 8px'><b>{e(tr('bugs.f_title'))}</b> <input name='title' maxlength='{TITLE_MAX}'
 required placeholder='{e(tr("bugs.f_title"))}' style='width:100%'></p>
<p style='margin:8px 0'><b>{e(tr('bugs.f_body'))}</b><br>
<textarea name='body' maxlength='{BODY_MAX}' rows='6' style='width:100%'></textarea></p>
<div class='row'>
<p style='margin:8px 0;flex:1;min-width:160px'><b>{e(tr('bugs.f_kind'))}</b><br>
<select name='kind' style='min-width:150px'>{kind_opts}</select></p>
<p style='margin:8px 0;flex:1;min-width:160px'><b>{e(tr('bugs.f_version'))}</b><br>
<input value='{e(PANEL_VERSION)}' disabled style='min-width:110px'></p>
<p style='margin:8px 0;flex:1;min-width:160px'><b>{e(tr('bugs.f_platform'))}</b><br>
<input value='{e(PLATFORM_NAME)}' disabled style='min-width:110px'></p>
</div>
<p style='margin:8px 0'><b>{e(tr('bugs.f_context'))}</b><br>
<textarea name='context' maxlength='{CONTEXT_MAX}' rows='4' style='width:100%'></textarea></p>
<button>{e(tr('bugs.f_submit'))}</button>
</form></div>"""

    st_cls = {"new": "", "reported": "warn", "closed": "ok"}
    rows = ""
    for rep in sorted(_load_bugs(), key=lambda r: str(r.get("ts", "")), reverse=True)[:LIST_LIMIT]:
        st = rep.get("status") if rep.get("status") in STATUSES else "new"
        kind = rep.get("kind") if rep.get("kind") in KINDS else "bug"
        when = str(rep.get("ts", ""))[:19].replace("T", " ")
        # кнопки статусу: усі стани, крім поточного
        st_btns = ""
        for s in STATUSES:
            if s == st:
                continue
            btn_key = {"new": "bugs.btn_reopen", "reported": "bugs.btn_reported",
                       "closed": "bugs.btn_closed"}[s]
            st_btns += (f"<form class='inline' method='post' action='/bugs/status'>"
                        f"<input type='hidden' name='id' value='{e(rep['id'])}'>"
                        f"<input type='hidden' name='status' value='{s}'>"
                        f"<button class='gray'>{e(tr(btn_key))}</button></form> ")
        ctx_html = ""
        if (rep.get("context") or "").strip():
            ctx_html = ("<details style='margin:6px 0'><summary class='mut' style='cursor:pointer'>"
                        + e(tr("bugs.f_context")) + "</summary><pre>" + e(rep["context"]) + "</pre></details>")
        rows += f"""
<div class='card'><p style='margin:0'><b>{e(rep.get('title', ''))}</b>
<span class='badge'>{e(tr('bugs.kind_' + kind))}</span>
<span class='badge {st_cls[st]}'>{e(tr('bugs.st_' + st))}</span>
<span class='mut' style='font-size:12px'>{e(when)} · v{e(rep.get('version', ''))} · {e(rep.get('platform', ''))}</span></p>
<pre style='margin:8px 0 4px'>{e(rep.get('body', ''))}</pre>{ctx_html}
<div class='row'>
<a href='{e(_github_url(rep))}' target='_blank' rel='noopener'
   style='display:inline-block;padding:8px 14px;border:1px solid #333b4c;border-radius:9px;
          background:#232a37;color:#c6cdd9;text-decoration:none'>{e(tr('bugs.gh_link'))}</a>
<form class='inline' method='post' action='/bugs/status'>
<input type='hidden' name='id' value='{e(rep['id'])}'>
<input type='hidden' name='status' value='reported'>
<button class='gray'>{e(tr('bugs.btn_reported'))}</button></form>
{st_btns}
<form class='inline' method='post' action='/bugs/delete'>
<input type='hidden' name='id' value='{e(rep['id'])}'>
<button class='danger'>{e(tr('bugs.btn_delete'))}</button></form>
</div></div>"""
    if rows:
        list_html = rows
    else:
        list_html = f"<div class='card'><p class='mut'>{e(tr('bugs.empty'))}</p></div>"

    body = (head(e(tr("bugs.title")), e(tr("bugs.sub")))
            + hint + note
            + f"<h2>{e(tr('bugs.form_h2'))}</h2>" + form
            + f"<h2>{e(tr('bugs.list_h2'))}</h2>" + list_html)
    return page(tr("bugs.title"), body, "/bugs")


# ---------- дії ----------
@router.post("/bugs/new")
def bugs_new(req: Request, title: str = Form(""), body: str = Form(""),
             kind: str = Form("bug"), context: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    title = (title or "").strip()[:TITLE_MAX]
    if not title:
        audit("bug_new_reject", "порожній заголовок")
        return RedirectResponse("/bugs?err=title", 303)
    rep = {"id": _new_id(), "ts": _now(), "title": title,
           "body": (body or "").strip()[:BODY_MAX],
           "kind": kind if kind in KINDS else "bug",
           "version": str(PANEL_VERSION), "platform": str(PLATFORM_NAME),
           "context": (context or "").strip()[:CONTEXT_MAX], "status": "new"}
    if not _append_bug(rep):
        audit("bug_new_fail", title[:60])
        return RedirectResponse("/bugs?err=title", 303)
    audit("bug_new", f"{title[:60]} ({rep['kind']})")
    return RedirectResponse("/bugs?saved=1", 303)


@router.post("/bugs/status")
def bugs_status(req: Request, id: str = Form(""), status: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if status not in STATUSES:
        audit("bug_status_reject", f"{id[:20]}: {status[:20]}")
        return RedirectResponse("/bugs", 303)
    with _lock:
        items = _load_bugs()
        changed = False
        for it in items:
            if it.get("id") == id:
                it["status"] = status
                changed = True
                break
        if changed:
            _save_bugs(items)
    if not changed:
        audit("bug_status_reject", f"немає звіту {id[:20]}")
        return RedirectResponse("/bugs", 303)
    audit("bug_status", f"{id[:12]} -> {status}")
    return RedirectResponse("/bugs", 303)


@router.post("/bugs/delete")
def bugs_delete(req: Request, id: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    with _lock:
        items = _load_bugs()
        rest = [it for it in items if it.get("id") != id]
        if len(rest) == len(items):
            audit("bug_delete_reject", f"немає звіту {id[:20]}")
            return RedirectResponse("/bugs", 303)
        _save_bugs(rest)
    audit("bug_delete", id[:20])
    return RedirectResponse("/bugs", 303)
