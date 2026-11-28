#!/usr/bin/env python3
"""LocalHub v2 — reverse proxy менеджер для caddy: перегляд Caddyfile,
список site-блоків, додавання/видалення маршрутів з бекапом, валідацією
і reload; історія бекапів з відновленням. Сторінка /proxy.

Розвідка: caddy працює як docker-контейнер
«caddy» (образ caddy:2-alpine, systemd-юніт inactive). Caddyfile на хості
~/infra/caddy/Caddyfile (user володіє і може писати), змонтований
у контейнер read-only як /etc/caddy/Caddyfile. Валідація і reload — через
docker exec (user у групі docker, sudo не потрібен). Модуль сам робить
розвідку при кожному запиті і працює і з docker-, і з нативною установкою.
"""
import os, re, subprocess
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DATA, HOST_IP, audit, e, head, page, session_ok, set_ip

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

BACKUP_DIR = DATA / "proxy_backups"
CONTAINER = "caddy"
CONTAINER_CONF = "/etc/caddy/Caddyfile"
HOST_CANDIDATES = ["~/infra/caddy/Caddyfile", "/etc/caddy/Caddyfile",
                   "/usr/local/etc/caddy/Caddyfile"]
KEEP_BACKUPS = 20

DOMAIN_RE = re.compile(r"^[A-Za-z0-9*_.-]+(:\d{1,5})?$")
TARGET_RE = re.compile(r"^(https?://)?[A-Za-z0-9._-]+(:\d{1,5})?$")
BACKUP_NAME_RE = re.compile(r"^Caddyfile\.\d{8}-\d{6}$")

# локальні домени: сертифікат Let's Encrypt для них не потрібен/неможливий
# (":порт", localhost, IP-адреса, *.lan, *.local, *.home.arpa, *.internal,
#  а також домени з лейблом .lan. — як app.lan.example.com)
_LOCAL_RE = re.compile(
    r"^:\d+$|^localhost$|^\d{1,3}(\.\d{1,3}){3}$"
    r"|(?:^|\.)lan(?:\.|$)|(?:^|\.)(local|home\.arpa|internal)$", re.I)


def _exec(cmd, timeout=30):
    """subprocess з timeout і захопленням stderr (на відміну від run_cmd)."""
    try:
        p = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except Exception as ex:
        return 1, str(ex)


# ---------- розвідка установки caddy ----------
def _caddy_info() -> dict:
    info = {"mode": "none", "container": "", "host_path": "",
            "readable": False, "writable": False}
    rc, _ = _exec(["docker", "inspect", "--format", "{{.State.Running}}", CONTAINER])
    if rc == 0 and "true" in _exec(["docker", "inspect", "--format",
                                    "{{.State.Running}}", CONTAINER])[1]:
        info["mode"] = "docker"
        info["container"] = CONTAINER
        mounts = _exec(["docker", "inspect", "--format",
                        "{{range .Mounts}}{{println .Source .Destination}}{{end}}",
                        CONTAINER])[1]
        for line in mounts.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == CONTAINER_CONF:
                info["host_path"] = parts[0]
    elif _exec(["systemctl", "is-active", "--quiet", "caddy"])[0] == 0:
        info["mode"] = "native"
    if not info["host_path"]:
        for cand in HOST_CANDIDATES:
            if Path(cand).exists():
                info["host_path"] = cand
                break
    if info["host_path"]:
        info["readable"] = os.access(info["host_path"], os.R_OK)
        info["writable"] = os.access(info["host_path"], os.W_OK)
    return info


def _read_conf(info) -> str:
    """Читає Caddyfile: спочатку хост-файл, якщо ні — docker exec (read-only)."""
    if info["host_path"] and info["readable"]:
        try:
            return Path(info["host_path"]).read_text(errors="replace")
        except OSError:
            pass
    if info["container"]:
        out = _exec(["docker", "exec", info["container"], "cat", CONTAINER_CONF])
        if out[0] == 0:
            return out[1]
    return ""


def _validate(info) -> tuple:
    """Валідація конфіга. Повертає (ok, вивід)."""
    if info["container"]:
        rc, out = _exec(["docker", "exec", info["container"],
                         "caddy", "validate", "--config", CONTAINER_CONF])
    elif info["mode"] == "native" and info["host_path"]:
        rc, out = _exec(["caddy", "validate", "--config", info["host_path"]])
    else:
        return False, "caddy не знайдено (ні docker, ні native)"
    return rc == 0, out or ("OK" if rc == 0 else "невідома помилка")


def _reload(info) -> tuple:
    """Reload caddy. Повертає (ok, вивід)."""
    if info["container"]:
        return _exec(["docker", "exec", info["container"],
                      "caddy", "reload", "--config", CONTAINER_CONF, "--force"])
    if info["mode"] == "native":
        return _exec(["systemctl", "reload", "caddy"])
    return 1, "caddy не знайдено"


# ---------- парсинг блоків ----------
def _parse_blocks(text: str) -> list:
    """Site-блоки: [{"domain", "start", "end", "lines", "upstream"}] індекси рядків."""
    blocks, cur, depth = [], None, 0
    lines = text.splitlines()
    for i, raw in enumerate(lines):
        if cur is None:
            s = raw.strip()
            if s and s != "{" and not s.startswith("#") and s.endswith("{"):
                cur = {"domain": s[:-1].strip(), "start": i, "lines": []}
                depth = 1
            continue
        cur["lines"].append(raw)
        depth += raw.count("{") - raw.count("}")
        if depth <= 0:
            body = cur["lines"]
            while body and not body[-1].strip():
                body.pop()
            if body and body[-1].strip() == "}":
                body.pop()
            cur["lines"] = body
            cur["end"] = i
            blocks.append(cur)
            cur = None
    if cur:  # незакритий блок — ігноруємо (валідація на записі все одно спрацює)
        cur = None
    for b in blocks:
        b["upstream"] = ""
        for ln in b["lines"]:
            ls = ln.strip()
            if ls.startswith("reverse_proxy"):
                b["upstream"] = ls[len("reverse_proxy"):].strip()
                break
    return blocks


def _highlight(text: str) -> str:
    """Escape + підсвітка site-блоків і ключових слів для <pre>."""
    out, inblock, depth = [], False, 0
    for ln in text.splitlines():
        s = ln.strip()
        if not inblock:
            if s and s != "{" and not s.startswith("#") and s.endswith("{"):
                inblock, depth = True, 1
                out.append(f"<span class='pb'>{e(ln)}</span>")
                continue
            esc = e(ln)
            if s.startswith("#"):
                esc = f"<span class='pc'>{esc}</span>"
            else:
                esc = re.sub(r"^(\s*)(reverse_proxy|tls|handle|handle_path|root|encode)(\s)",
                             r"\1<span class='pk'>\2</span>\3", esc)
            out.append(esc)
        else:
            depth += ln.count("{") - ln.count("}")
            esc = re.sub(r"^(\s*)(reverse_proxy|tls|handle|handle_path|root|encode)(\s)",
                         r"\1<span class='pk'>\2</span>\3", e(ln))
            out.append(f"<span class='pb'>{esc}</span>")
            if depth <= 0:
                inblock = False
    return "\n".join(out)


def _is_local_domain(dom: str) -> bool:
    return bool(_LOCAL_RE.search(dom.strip()))


def _backup(old_text: str) -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    bak = BACKUP_DIR / f"Caddyfile.{ts}"
    bak.write_text(old_text)
    # тримаємо останні KEEP_BACKUPS
    baks = sorted(BACKUP_DIR.glob("Caddyfile.*"))
    for old in baks[:-KEEP_BACKUPS]:
        try:
            old.unlink()
        except OSError:
            pass
    return bak


def _write_cycle(info, new_text: str, action: str, detail: str) -> tuple:
    """Бекап -> запис -> валідація -> reload.
    Повертає (ok, err_kind, msg, reload_cmd) — усі поля чистим текстом."""
    if not (info["host_path"] and info["writable"]):
        return False, "write", "Файл недоступний для запису", ""
    old = _read_conf(info)
    bak = _backup(old)
    try:
        Path(info["host_path"]).write_text(new_text)
    except OSError as ex:
        return False, "write", f"Не вдалося записати {info['host_path']}: {ex}"[:300], ""
    ok, vout = _validate(info)
    if not ok:
        try:
            Path(info["host_path"]).write_text(old)  # відкат на бекап
        except OSError:
            pass
        audit(action + "_invalid", detail)
        return False, "validate", "Помилка валідації: " + vout[-400:], ""
    rok, rout = _reload(info)
    audit(action, detail)
    if not rok:
        cmd = (f"docker exec {info['container']} caddy reload --config {CONTAINER_CONF} --force"
               if info["container"] else "sudo systemctl reload caddy")
        return True, "reload", rout[-250:], cmd
    return True, "", "", ""


# ---------- сторінка ----------
_PAGE_STYLE = ("<style>.pb{display:block;background:#1a2130}"
               ".pk{color:#5b8cff;font-weight:600}.pc{color:#8b94a6;font-style:italic}</style>")


def _banner(q: str) -> str:
    if "ok=" in q:
        what = q.split("ok=", 1)[1].split("&")[0]
        words = {"add": "Маршрут додано, caddy перезавантажено.",
                 "delete": "Маршрут видалено, caddy перезавантажено.",
                 "restore": "Caddyfile відновлено з бекапу."}
        html = f"<div class='top-note ok'>{words.get(what, 'Готово.')}"
        if "warn=" in q:
            html += f"<br><span class='err'>{e(q.split('warn=', 1)[1].split('&')[0])[:300]}</span>"
            if "rcmd=" in q:
                html += (f"<br><code style='user-select:all'>"
                         f"{e(q.split('rcmd=', 1)[1].split('&')[0])}</code>")
        return html + "</div>"
    if "err=" in q:
        kind = q.split("err=", 1)[1].split("&")[0]
        msgs = {"invalid": "Некоректний домен або ціль — блок не записано.",
                "write": "Не вдалося записати Caddyfile.",
                "validate": "Валідація провалилась — бекап відновлено, конфіг не змінено.",
                "reload": "Конфіг записано і валідний, але reload не вдався.",
                "restore": "Не вдалося відновити з бекапу.",
                "notfound": "Блок або бекап не знайдено."}
        html = f"<div class='top-note'><span class='err'>{msgs.get(kind, 'Помилка.')}</span>"
        if "msg=" in q:
            html += f"<br><code style='user-select:all'>{e(q.split('msg=', 1)[1].split('&')[0])[:400]}</code>"
        return html + "</div>"
    return ""


@router.get("/proxy", response_class=HTMLResponse)
def proxy_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    q = req.url.query
    info = _caddy_info()
    text = _read_conf(info)
    blocks = _parse_blocks(text) if text else []

    note = _banner(q)
    if info["mode"] == "none":
        note += ("<div class='top-note'><span class='err'>Caddy не знайдено: "
                 "ні docker-контейнер «caddy», ні нативний сервіс.</span></div>")
    elif not text:
        note += ("<div class='top-note'><span class='err'>Caddyfile не читається для user."
                 "</span> Готова команда для копіювання:<br>"
                 f"<code style='user-select:all'>sudo chmod o+r {e(info['host_path'])}</code> "
                 "<span class='mut'>або додайте user у групу caddy</span></div>")
    elif not info["writable"]:
        note += ("<div class='top-note'>Режим <b>read-only</b>: файл не записуваний для user. "
                 "Маршрути можна лише генерувати для копіювання. Готова команда:"
                 f"<br><code style='user-select:all'>sudo chown user:user {e(info['host_path'])}</code></div>")

    # --- вміст Caddyfile ---
    conf_html = ""
    if text:
        conf_html = (f"<h2>Caddyfile <span class='badge'>{e(info['host_path'] or CONTAINER_CONF)}</span>"
                     f"{' <span class=badge warn>read-only</span>' if not info['writable'] else ''}</h2>"
                     f"<div class='card'><pre>{_highlight(text)}</pre></div>")

    # --- список блоків ---
    rows = ""
    for i, b in enumerate(blocks):
        dom = b["domain"]
        local = _is_local_domain(dom)
        if local:
            https_badge = "<span class='badge ok'>локальний</span>"
        else:
            https_badge = ("<span class='badge warn' data-tip='Let&#39;s Encrypt: caddy сам отримає "
                           "сертифікат лише якщо домен доступний з інтернету на портах 80/443 "
                           "(порт-форвардинг роутера)'>потрібен LE</span>")
        del_btn = ""
        if info["writable"]:
            del_btn = (f"<form class='inline' method='post' action='/proxy/delete'>"
                       f"<input type='hidden' name='idx' value='{i}'>"
                       f"<button class='danger' onclick=\"return confirm('Видалити маршрут {e(dom)}? "
                       f"Буде створено бекап і запущено валідацію.')\">Видалити</button></form>")
        rows += (f"<tr><td><b>{e(dom)}</b></td>"
                 f"<td><code>{e(b['upstream'] or '—')}</code></td>"
                 f"<td class='mut'>{len(b['lines'])} рядків</td>"
                 f"<td>{https_badge}</td><td>{del_btn}</td></tr>")
    if not rows:
        rows = "<tr><td colspan='5' class='mut'>Site-блоків не знайдено</td></tr>"

    # --- форма додавання ---
    if info["writable"]:
        add_form = ("""<div class='card'><form method='post' action='/proxy/add'>
<div class='row'>
<input name='domain' placeholder='Домен: app.lan.example.com або :8081' maxlength='100' required style='flex:2;min-width:220px'>
<input name='target' placeholder='Ціль: http://ЛКОСТЬ:ПОРТ' maxlength='100' required style='flex:2;min-width:220px'>
<button>Додати маршрут</button>
</div><p class='mut'>Перед записом створюється бекап, потім caddy validate; при помилці конфіг відкочується.</p></form></div>""")
    else:
        add_form = ("<div class='card'><p class='mut'>Файл не записуваний — заповніть форму, і блок "
                    "буде підготовлено для копіювання вручну.</p>"
                    """<form method='post' action='/proxy/add'>
<div class='row'>
<input name='domain' placeholder='Домен' maxlength='100' required style='flex:2;min-width:220px'>
<input name='target' placeholder='http://ХОСТ:ПОРТ' maxlength='100' required style='flex:2;min-width:220px'>
<button class='gray'>Згенерувати блок</button>
</div></form></div>""")

    # --- бекапи ---
    baks = sorted(BACKUP_DIR.glob("Caddyfile.*"), reverse=True) if BACKUP_DIR.exists() else []
    brows = ""
    for bak in baks:
        st = bak.stat()
        mt = datetime.fromtimestamp(st.st_mtime).strftime("%d.%m.%Y %H:%M")
        can_restore = info["writable"] and bak.exists()
        btn = (f"<form class='inline' method='post' action='/proxy/restore'>"
               f"<input type='hidden' name='name' value='{e(bak.name)}'>"
               f"<button class='gray' onclick=\"return confirm('Відновити Caddyfile з {e(bak.name)}? "
               f"Поточний конфіг теж буде збережено у бекап.')\">Відновити</button></form>"
               if can_restore else "<span class='mut'>read-only</span>")
        brows += (f"<tr><td><code>{e(bak.name)}</code></td><td class='mut'>{e(mt)}</td>"
                  f"<td class='mut'>{st.st_size} Б</td><td>{btn}</td></tr>")
    if not brows:
        brows = "<tr><td colspan='4' class='mut'>Бекапів ще немає</td></tr>"

    reload_note = ""
    if "warn=" in q and "rcmd=" not in q:
        reload_note = ""

    body = (head("Reverse proxy", "Маршрути caddy: перегляд Caddyfile, додавання/видалення "
                 "з бекапом, валідацією та reload")
            + _PAGE_STYLE + note + reload_note
            + conf_html
            + "<h2>Маршрути (site-блоки)</h2>"
            + f"<div class='card'><table><tr><th>Домен</th><th>Ціль (reverse_proxy)</th>"
              f"<th>Розмір</th><th>HTTPS</th><th></th></tr>{rows}</table></div>"
            + "<h2>Додати маршрут</h2>" + add_form
            + "<h2>Бекапи</h2>"
            + f"<div class='card'><table><tr><th>Файл</th><th>Час</th><th>Розмір</th>"
              f"<th></th></tr>{brows}</table></div>"
            + "<p class='mut'>Підказка HTTPS: для доменів, відмінних від локальних (*.lan, IP, :порт), "
              "caddy сам отримає сертифікат через Let's Encrypt — але лише якщо домен реально "
              "доступний з інтернету (порти 80/443 проброшені на сервер). Локальні домени працюють "
              "тільки всередині LAN.</p>")
    return page("Reverse proxy", body, "/proxy")


# ---------- додавання ----------
@router.post("/proxy/add")
def proxy_add(req: Request, domain: str = Form(""), target: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    info = _caddy_info()
    domain = domain.strip()
    target = target.strip()

    if not DOMAIN_RE.match(domain) or not TARGET_RE.match(target) or not target.rsplit("/", 1)[-1]:
        audit("proxy_add_reject", f"{domain[:40]} -> {target[:40]}")
        return RedirectResponse("/proxy?err=invalid", 303)
    if "{" in target or "}" in target or "\n" in domain or "\n" in target:
        return RedirectResponse("/proxy?err=invalid", 303)
    if "://" not in target:
        target = "http://" + target

    block = f"{domain} {{\n    reverse_proxy {target}\n}}\n"

    if not (info["host_path"] and info["writable"]):
        # read-only: генеруємо блок + команди для копіювання
        audit("proxy_add_manual", f"{domain} -> {target}")
        cmds = ("# 1) додайте блок у кінець Caddyfile:\n"
                + ("sudo nano " + info["host_path"] if info["host_path"]
                   else f"docker exec {cont} vi {CONTAINER_CONF}")
                + "\n# 2) перевірка та перезавантаження:\n"
                + f"docker exec {cont} caddy validate --config {CONTAINER_CONF}\n"
                + f"docker exec {cont} caddy reload --config {CONTAINER_CONF} --force")
        sudo_note = " (sudo не потрібен — user у групі docker)" if info["container"] else ""
        body = (head("Reverse proxy — готовий блок", "Скопіюйте та застосуйте вручну")
                + f"<div class='top-note'>Файл {e(info['host_path'] or CONTAINER_CONF)} не записуваний. "
                  "Додайте блок у кінець Caddyfile та застосуйте:</div>"
                + f"<div class='card'><pre style='user-select:all'>{e(block)}</pre>"
                  f"<p>Команди{sudo_note}:</p>"
                  f"<pre style='user-select:all'>{e(cmds)}</pre></div>"
                + "<p><a href='/proxy'>Назад</a></p>")
        return page("Reverse proxy", body, "/proxy")

    text = _read_conf(info)
    if not text:
        return RedirectResponse("/proxy?err=write", 303)
    new_text = text.rstrip("\n") + "\n\n" + block
    ok, kind, msg, rcmd = _write_cycle(info, new_text, "proxy_add", f"{domain} -> {target}")
    if not ok:
        return RedirectResponse(f"/proxy?err={kind}&msg={quote(msg)}", 303)
    if kind == "reload":
        return RedirectResponse(f"/proxy?ok=add&warn={quote(msg[:200])}&rcmd={quote(rcmd)}", 303)
    return RedirectResponse("/proxy?ok=add", 303)


# ---------- видалення ----------
@router.post("/proxy/delete")
def proxy_delete(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    info = _caddy_info()
    text = _read_conf(info)
    blocks = _parse_blocks(text) if text else []
    if not (0 <= idx < len(blocks)):
        audit("proxy_delete_reject", str(idx))
        return RedirectResponse("/proxy?err=notfound", 303)
    b = blocks[idx]
    lines = text.splitlines()
    # захоплюємо також порожній рядок одразу після блоку, щоб не накопичувались пробіли
    end = b["end"] + 1
    if end < len(lines) and not lines[end].strip():
        end += 1
    new_text = "\n".join(lines[:b["start"]] + lines[end:])
    if new_text and not new_text.endswith("\n"):
        new_text += "\n"
    ok, kind, msg, rcmd = _write_cycle(info, new_text, "proxy_delete", b["domain"])
    if not ok:
        return RedirectResponse(f"/proxy?err={kind}&msg={quote(msg)}", 303)
    if kind == "reload":
        return RedirectResponse(f"/proxy?ok=delete&warn={quote(msg[:200])}&rcmd={quote(rcmd)}", 303)
    return RedirectResponse("/proxy?ok=delete", 303)


# ---------- відновлення ----------
@router.post("/proxy/restore")
def proxy_restore(req: Request, name: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    info = _caddy_info()
    name = name.strip()
    if not BACKUP_NAME_RE.match(name):
        audit("proxy_restore_reject", name[:60])
        return RedirectResponse("/proxy?err=notfound", 303)
    bak = BACKUP_DIR / name
    if not bak.exists() or not (info["host_path"] and info["writable"]):
        audit("proxy_restore_reject", name[:60])
        return RedirectResponse("/proxy?err=restore", 303)
    try:
        content = bak.read_text(errors="replace")
    except OSError:
        return RedirectResponse("/proxy?err=restore", 303)
    ok, kind, msg, rcmd = _write_cycle(info, content, "proxy_restore", name)
    if not ok:
        return RedirectResponse(f"/proxy?err={kind}&msg={quote(msg)}", 303)
    if kind == "reload":
        return RedirectResponse(f"/proxy?ok=restore&warn={quote(msg[:200])}&rcmd={quote(rcmd)}", 303)
    return RedirectResponse("/proxy?ok=restore", 303)
