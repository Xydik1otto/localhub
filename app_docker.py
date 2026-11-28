"""app_docker.py — повне керування Docker: усі контейнери, образи, томи,
мережі (не лише білий список з дашборда) + перевірка мережевої ізоляції
панелі від керованих сервісів.

Ізоляція: панель слухає HOST_IP:8090 на хості. Контейнери в docker-мережах
за замовчуванням можуть достукатися до хоста. Правило в DOCKER-USER
блокує docker-підмережі від панельного порту, але НЕ блокує контейнери
один до одного (сервіси бачать сервіси). Правило живе до ребуту — сторінка
показує команду для netfilter-persistent.
"""
import json
import re
import subprocess

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DOCKER_WHITELIST, HOST_IP, audit, e, head, page, run_cmd, session_ok, set_ip

router = APIRouter()
PANEL_PORT = 8090
NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,60}$")


def _docker(argv: list, timeout=25) -> tuple[bool, str]:
    try:
        r = subprocess.run(["docker"] + argv, capture_output=True, text=True,
                           timeout=timeout, errors="replace")
        return r.returncode == 0, ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as ex:
        return False, str(ex)[:200]


def _isol_rule_cidrs() -> list:
    """Підмережі docker-мереж (bridge по замовчуванню + custom)."""
    ok, out = _docker(["network", "ls", "--format", "{{.Name}}"])
    cidrs = []
    if ok:
        for net in [l.strip() for l in out.splitlines() if l.strip()]:
            if net in ("host", "none"):
                continue
            _ok2, out2 = _docker(["network", "inspect", "--format",
                                  "{{range .IPAM.Config}}{{.Subnet}} {{end}}", net])
            if _ok2:
                cidrs += [c for c in out2.split() if c]
    return sorted(set(cidrs))


def _isol_state() -> dict:
    ok, out = _docker(["ps", "--format", "{{.Names}}"])
    # правило шукаємо в iptables DOCKER-USER
    try:
        r = subprocess.run(["iptables", "-S", "DOCKER-USER"], capture_output=True,
                           text=True, timeout=10)
        rules = r.stdout if r.returncode == 0 else ""
    except Exception:
        rules = ""
    want = f"--dport {PANEL_PORT} "
    active = [ln for ln in rules.splitlines() if "--dport %d" % PANEL_PORT in ln and "-s" in ln]
    return {"cidrs": _isol_rule_cidrs(), "rules": active, "iptables_ok": bool(rules)}


def _apply_isol() -> tuple[bool, str]:
    st = _isol_state()
    cidrs = st["cidrs"]
    if not cidrs:
        return False, "не знайдено docker-підмереж"
    applied = []
    for cidr in cidrs:
        # -s <docker subnet> -d <host ip> --dport 8090 -j REJECT
        cmd = ["iptables", "-C", "DOCKER-USER", "-s", cidr, "-d", HOST_IP,
               "-p", "tcp", "--dport", str(PANEL_PORT), "-j", "REJECT"]
        chk = subprocess.run(cmd, capture_output=True, text=True)
        if chk.returncode != 0:
            ins = subprocess.run(["iptables", "-I", "DOCKER-USER", "1"] + cmd[2:],
                                 capture_output=True, text=True)
            if ins.returncode == 0:
                applied.append(cidr)
    return (bool(applied) or bool(st["rules"])), "додано: " + ", ".join(applied or ["(вже було)"])


@router.get("/docker", response_class=HTMLResponse)
def docker_page(req: Request, note: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    # --- контейнери: ВСІ (docker ps -a) ---
    ok, out = _docker(["ps", "-a", "--format",
                       "{{.Names}}|{{.State}}|{{.Status}}|{{.Image}}"])
    crows = ""
    if ok:
        for line in out.splitlines():
            if "|" not in line:
                continue
            parts = line.split("|", 3)
            if len(parts) < 4:
                continue
            n, state, status, image = parts
            running = state == "running"
            dot = ("<span class='dot up'></span>" if running
                   else "<span class='dot down'></span>")
            in_wl = n in DOCKER_WHITELIST
            mark = " <span class='badge'>сервіс</span>" if in_wl else ""
            acts = ""
            # рестарт: для всіх, крім критичних системних (dockge сам не чіпаємо?
            # ні — dockge теж можна, це зворотний звʼязок веб-панелі)
            acts += ("<form class='inline' method='post' action='/docker/restart'>"
                     f"<input type='hidden' name='name' value='{e(n)}'>"
                     "<button class='gray' title='Перезапустити'>Перезапустити</button></form>")
            if running:
                acts += ("<form class='inline' method='post' action='/docker/stop'>"
                         f"<input type='hidden' name='name' value='{e(n)}'>"
                         "<button class='gray' title='Зупинити'>Стоп</button></form>")
            else:
                acts += ("<form class='inline' method='post' action='/docker/start'>"
                         f"<input type='hidden' name='name' value='{e(n)}'>"
                         "<button class='gray' title='Запустити'>Запуск</button></form>")
            acts += ("<form class='inline' method='get' action='/docker/logs'>"
                     f"<input type='hidden' name='name' value='{e(n)}'>"
                     "<button class='gray' title='Логи (останні 80)'>Логи</button></form>")
            crows += (f"<tr><td>{dot}<b>{e(n)}</b>{mark}</td><td>{e(status)}</td>"
                      f"<td class='mut'>{e(image[:42])}</td><td>{acts}</td></tr>")
    else:
        crows = f"<tr><td colspan='4' class='mut'>docker недоступний: {e(out[:80])}</td></tr>"

    # --- образи ---
    oki, outi = _docker(["images", "--format", "{{.Repository}}:{{.Tag}}|{{.Size}}|{{.ID}}"])
    irows = ""
    if oki:
        imgs = [l for l in outi.splitlines() if "|" in l]
        for line in imgs:
            rep, size, iid = line.split("|", 2)
            irows += f"<tr><td>{e(rep)}</td><td class='mut'>{e(size)}</td><td class='mut'>{e(iid[:12])}</td></tr>"
        if not imgs:
            irows = "<tr><td colspan='3' class='mut'>Немає образів</td></tr>"
    else:
        irows = f"<tr><td colspan='3' class='mut'>docker недоступний</td></tr>"

    # --- томи ---
    okv, outv = _docker(["volume", "ls", "--format", "{{.Name}}"])
    vols = sorted(outv.splitlines()) if okv else []

    # --- мережі + ізоляція ---
    st = _isol_state()
    nro = ""
    for cidr in st["cidrs"]:
        nro += f"<li><code>{e(cidr)}</code></li>"
    if not nro:
        nro = "<li class='mut'>не знайдено</li>"
    rules_txt = "<br>".join(f"<code>{e(r.strip())}</code>" for r in st["rules"]) or "<span class='mut'>немає</span>"
    isol_active = bool(st["rules"])
    save_hint = ("auto-persist: додай у /etc/iptables/rules.v4 "
                 "(iptables-persistent) або netfilter-persistent save")

    note_html = {"restart_ok": "<div class='top-note ok'>Контейнер перезапущено.</div>",
                 "stopped": "<div class='top-note ok'>Контейнер зупинено.</div>",
                 "started": "<div class='top-note ok'>Контейнер запущено.</div>",
                 "isol_ok": "<div class='top-note ok'>Правило ізоляції застосовано (до ребуту).</div>",
                 "isol_err": "<div class='top-note err'>Не вдалося застосувати правило (потрібен root: sudo або CAP_NET_ADMIN).</div>"}.get(note, "")

    flash_isol = (f"<div class='card'><b>Ізоляція панелі від контейнерів</b><br>"
                  f"<span class='mut'>Панель: {e(HOST_IP)}:{PANEL_PORT}. Docker-підмережі: "
                  f"</span><ul style='margin:6px 0'>{nro}</ul>"
                  f"<span class='mut'>Стан правила DOCKER-USER:</span> {rules_txt}<br>"
                  f"<form class='inline' method='post' action='/docker/isol'>"
                  f"<button>{'Перевірити/додати правило' if not isol_active else 'Додати відсутні підмережі'}</button></form> "
                  f"<span class='mut'>Правило живе до ребуту; {e(save_hint)}</span></div>")

    body = (head("Docker — повне керування",
                 "Усі контейнери/образи/томи (не лише білий список). «сервіс» — сервіси з дашборда.")
            + note_html
            + flash_isol
            + "<h2>Контейнери (всі)</h2>"
            + f"<div class='card'><table><tr><th>Імʼя</th><th>Статус</th><th>Образ</th><th>Дії</th></tr>{crows}</table></div>"
            + "<h2>Образи</h2>"
            + f"<div class='card'><table><tr><th>Образ</th><th>Розмір</th><th>ID</th></tr>{irows}</table></div>"
            + "<h2>Томи</h2>"
            + "<div class='card'><div class='kv'>" + e(", ".join(vols)) + "</div></div>")
    return page("Docker", body, "/docker")


def _act(req: Request, name: str, verb: str, redirect_note: str):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    if not NAME_RE.match(name or ""):
        audit("docker_reject", f"{verb}:{name[:40]}")
        return RedirectResponse("/docker", 303)
    ok, out = _docker([verb, name], timeout=90)
    audit(f"docker_{verb}", f"{name}: {'ok' if ok else out[:80]}")
    return RedirectResponse(f"/docker?note={redirect_note}", 303)


@router.post("/docker/restart")
def docker_restart(req: Request, name: str = Form("")):
    return _act(req, name, "restart", "restart_ok")


@router.post("/docker/stop")
def docker_stop(req: Request, name: str = Form("")):
    return _act(req, name, "stop", "stopped")


@router.post("/docker/start")
def docker_start(req: Request, name: str = Form("")):
    return _act(req, name, "start", "started")


@router.get("/docker/logs", response_class=HTMLResponse)
def docker_logs(req: Request, name: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not NAME_RE.match(name or ""):
        return RedirectResponse("/docker", 303)
    ok, out = _docker(["logs", "--tail", "80", name], timeout=40)
    pre = e(out[:12000]) if ok else f"помилка: {e(out[:200])}"
    back = "<p style='margin:0 0 10px'><a class='gray' style='display:inline-block;padding:8px 14px;border:1px solid #333b4c;border-radius:9px;text-decoration:none' href='/docker'>До Docker</a></p>"
    body = head(f"Логи: {name}", "") + back + f"<div class='card'><pre style='max-height:520px;overflow:auto'>{pre}</pre></div>"
    return page(f"Логи {name}", body, "/docker")


@router.post("/docker/isol")
def docker_isol(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    ok, msg = _apply_isol()
    audit("docker_isol", f"{'ok' if ok else 'fail'}: {msg[:80]}")
    return RedirectResponse(f"/docker?note={'isol_ok' if ok else 'isol_err'}", 303)
