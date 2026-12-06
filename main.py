#!/usr/bin/env python3
"""LocalHub v2 — головний модуль: логін, дашборд, підключення роутерів."""
import base64, json, os, secrets, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import common
import i18n as _i18n
from common import (CSS, audit, check_pw, e, fmt_size, get_services, head,
                    load_auth, mem_info, page, run_cmd, save_auth, session_ok, set_ip,
                    set_session, DOCKER_WHITELIST)

# специфікація 240 маршрутів увімкнена: /docs (Swagger UI) + /openapi.json
app = FastAPI(docs_url="/docs", redoc_url=None, openapi_url="/openapi.json")
from web_security import WebSecurity
app.add_middleware(WebSecurity)


@app.get('/healthz')
def healthz():
    return {'status': 'ok', 'boot_id': os.environ.get('LOCALHUB_BOOT_ID', ''),
            'pid': os.getpid(), 'version': common.PANEL_VERSION}

# ---- підключення модулів-роутерів ----
ssh_summary = None
try:
    import app_models
    app.include_router(app_models.router)
except Exception as ex:
    print("app_models not loaded:", ex)
try:
    import app_admin
    app.include_router(app_admin.router)
    ssh_summary = app_admin.ssh_summary
    set_pre_auth = app_admin.set_pre_auth
    pre_auth_ok = app_admin.pre_auth_ok
except Exception as ex:
    print("app_admin not loaded:", ex)
try:
    import app_catalog
    app.include_router(app_catalog.router)
except Exception as ex:
    print("app_catalog not loaded:", ex)
try:
    import app_installer
    app.include_router(app_installer.router)
except Exception as ex:
    print("app_installer not loaded:", ex)
try:
    import app_bench
    app.include_router(app_bench.router)
except Exception as ex:
    print("app_bench not loaded:", ex)
try:
    import app_alerts
    app.include_router(app_alerts.router)
except Exception as ex:
    print("app_alerts not loaded:", ex)
try:
    import app_backup
    app.include_router(app_backup.router)
except Exception as ex:
    print("app_backup not loaded:", ex)
try:
    import app_stats
    app.include_router(app_stats.router)
except Exception as ex:
    print("app_stats not loaded:", ex)
try:
    import app_update
    app.include_router(app_update.router)
except Exception as ex:
    print("app_update not loaded:", ex)
try:
    import app_release
    app.include_router(app_release.router)
except Exception as ex:
    print("app_release not loaded:", ex)
try:
    import app_botdetect
    app.include_router(app_botdetect.router)
except Exception as ex:
    print("app_botdetect not loaded:", ex)
try:
    import app_bugs
    app.include_router(app_bugs.router)
except Exception as ex:
    print("app_bugs not loaded:", ex)

for _mod in ("app_uptime", "app_smart", "app_serviceupd", "app_swap", "app_apigw",
             "app_rag", "app_chat", "app_proxy", "app_notify", "app_usage",
             "app_users", "app_composer", "app_pwa", "app_offsite", "app_datasets",
             "app_console", "app_creds", "app_docker", "app_menu", "app_genlog", "app_look",
             "app_setup", "app_uncensor", "app_qwen", "app_forge", "app_storage",
             "app_agent"):
    try:
        _m = __import__(_mod)
        app.include_router(_m.router)
        if _mod == 'app_creds':
            app.add_exception_handler(_m.VaultError, _m.vault_error_response)
    except Exception as ex:
        print(_mod, "not loaded:", ex)


def _ssh_ok_count():
    if ssh_summary is None: return {"failed": 0}
    try:
        s = ssh_summary()
        return {"failed": s.get("failed", 0)}
    except Exception:
        return {"failed": 0}

# ============================== login ==============================
@app.get("/login", response_class=HTMLResponse)
def login_form(req: Request):
    a = load_auth()
    if a["locked_until"] > time.time():
        left = int(a["locked_until"] - time.time())
        return HTMLResponse(f"<!doctype html><html lang='{_i18n._user_lang()}'{_i18n.dir_attr()}><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'><title>LocalHub</title></head><body style='background:#0e1013;color:#d7dce5;font:15px system-ui'>{_i18n.tr('login.locked').format(m=left//60+1)}</body></html>")
    try:
        if a.get("totp_enabled") and pre_auth_ok(req):
            return RedirectResponse("/login/2fa", 303)
    except NameError:
        pass
    err_html = f"<p class='sub' style='color:#f0d4d2'>{_i18n.tr('login.wrong')}</p>" if req.query_params.get("err") == "1" else ""
    return HTMLResponse(f"<!doctype html><html lang='{_i18n._user_lang()}'{_i18n.dir_attr()}><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'><title>LocalHub</title><style>{CSS}</style></head>"
        f"<body style='display:block'><div style='max-width:360px;margin:16vh auto' class='card'>"
        f"<h1>LocalHub</h1><p class='sub'>{_i18n.tr('login.for_ip').format(ip=e(common.HOST_IP))}</p>{err_html}"
        f"<form method='post' action='/login' autocomplete='on'>"
        f"<label for='pw' class='sub' style='display:block;margin-bottom:6px'>{_i18n.tr('login.password')}</label>"
        f"<input type='password' name='pw' id='pw' autocomplete='current-password' placeholder='{_i18n.tr('login.password')}' style='width:100%' autofocus>"
        f"<br><br><button style='width:100%'>{_i18n.tr('login.btn')}</button></form></div></body></html>")

@app.post("/login")
def login(req: Request, pw: str = Form("")):
    with common.AUTH_LOCK:
        return _login(req, pw)


def _login(req: Request, pw: str):
    # set_ip до audit-викликів: без нього audit писав би протухлу _last_ip
    # від попереднього запиту (login_ok/login_fail/login_lockout без IP клієнта).
    set_ip(req)
    a = load_auth()
    if a["locked_until"] > time.time(): return RedirectResponse("/login", 303)
    fails_limit = int(a.get("fails_limit", 5))
    lockout_seconds = int(a.get("lockout_seconds", 900))
    if check_pw(pw, a):
        a["fails"] = 0; save_auth(a)
        if a.get("totp_enabled"):
            resp = RedirectResponse("/login/2fa", 303)
            try:
                set_pre_auth(resp)
            except NameError:
                resp = RedirectResponse("/login", 303)
            return resp
        resp = RedirectResponse("/", 303)
        set_session(resp)
        audit("login_ok")
        return resp
    a["fails"] += 1
    if a["fails"] >= fails_limit:
        a["locked_until"] = time.time() + lockout_seconds; a["fails"] = 0
        audit("login_lockout")
    save_auth(a); audit("login_fail")
    return RedirectResponse("/login?err=1", 303)

# ============================== dashboard ==============================
@app.get("/", response_class=HTMLResponse)
def dash(req: Request):
    if not session_ok(req): return RedirectResponse("/login", 303)
    set_ip(req)
    svcs = get_services()
    groups = {}
    for s in svcs: groups.setdefault(s["group"], []).append(s)
    # проби портів паралельно і з TTL-кешем: послідовні tcp_up давали 0.7 с на кожен сервіс
    _ports = [s.get("port", 0) for s in svcs]
    with ThreadPoolExecutor(max_workers=8) as _ex:
        _ups = dict(zip(_ports, _ex.map(common.tcp_up_cached, _ports)))
    tiles = ""
    for g, items in groups.items():
        tiles += f"<h2>{e(common.tr_maybe(g))}</h2><div class='grid'>"
        for s in items:
            up = _ups[s.get("port", 0)]
            tiles += (f"<div class='card' data-tip='{e(common.tr_maybe(s.get('desc','')))}'><span class='dot {'up' if up else 'down'}'></span>"
                      f"<b>{e(s['name'])}</b> <a href='{e(s['url'])}' style='float:right' title='{_i18n.tr('ui.open')}'>{_i18n.tr('ui.open')}</a>"
                      f"<br><span class='mut' style='font-size:12px'>{e(s['url'])}</span></div>")
        tiles += "</div>"
    # load_avg() — крос-платформенна обгортка (на Windows повертає None)
    _avg = common.load_avg()
    load1 = _avg[0] if _avg is not None else None
    load_txt = "—" if load1 is None else f"{load1:.2f}"
    try:
        mem_t, mem_u = mem_info(); mem_pct = round(mem_u / mem_t * 100)
    except Exception:
        mem_t = mem_u = 0; mem_pct = 0
    gu, gmu, gmt = common.gpu_info_cached()
    try:
        uptime = float(Path("/proc/uptime").read_text().split()[0])
        upt_s = _i18n.tr('time.d_h').format(d=int(uptime//86400), h=int(uptime%86400//3600))
    except Exception:
        upt_s = "—"
    disk_html = ""
    for mp in common.DISK_PATHS:
        try:
            t, u, _ = shutil.disk_usage(mp); pct = round(u / t * 100)
            cls = "g" if pct < 80 else ("w" if pct < 92 else "b")
            disk_html += (f"<div class='kv'><span>{e(mp)}</span><span>{u//2**30} / {t//2**30} {_i18n.tr('unit.gb')} ({pct}%)</span></div>"
                          f"<div class='bar {cls}'><i style='width:{pct}%'></i></div>")
        except OSError:
            pass
    tags = common.ollama_models_cached()
    n_models = len(tags.get("models", [])) if tags else 0
    sec = _ssh_ok_count()
    stats = f"""
<div class='row'>
<div class='card stat'><a href='/system/load'><div class='v'>{load_txt}</div><div class='l'>{_i18n.plural(8, 'dash.load1_n').format(n=8)}</div></a></div>
<div class='card stat'><a href='/system/mem'><div class='v'>{mem_pct}%</div><div class='l'>{_i18n.tr('dash.ram').format(u=mem_u//2**20, t=mem_t//2**20)}</div><div class='bar g'><i style='width:{mem_pct}%'></i></div></a></div>
<div class='card stat'><a href='/system/gpu'><div class='v'>{'—' if gu is None else str(gu)+'%'}</div><div class='l'>GPU{' ' + str(gmu)+'/'+str(gmt)+' '+_i18n.tr('unit.mb') if gu is not None else ' ' + _i18n.tr('dash.gpu_na')}</div></a></div>
<div class='card stat'><a href='/models' style='color:inherit;text-decoration:none'><div class='v'>{n_models}</div><div class='l'>{_i18n.tr('dash.models')}</div></a></div>
<div class='card stat'><a href='/security' style='color:inherit;text-decoration:none'><div class='v' style="color:{'var(--ok)' if sec['failed']==0 else 'var(--warn)'}">{'0' if sec['failed']==0 else str(sec['failed'])}</div><div class='l'>{_i18n.tr('dash.ssh_fail')}</div></a></div>
<div class='card stat'><a href='/system/uptime'><div class='v'>{upt_s}</div><div class='l'>{_i18n.tr('dash.uptime_l')}</div></a></div></div>"""
    out = common.docker_ps_cached()
    rows = ""
    for line in out.strip().splitlines():
        if "|" not in line: continue
        n, s = line.split("|", 1)
        btn = (f"<form class='inline' method='post' action='/action/restart'><input type='hidden' name='name' value='{e(n)}'>"
               f"<button class='gray' {'disabled' if n not in DOCKER_WHITELIST else ''} title='{_i18n.tr('ui.restart')}'>{_i18n.tr('ui.restart')}</button></form>")
        rows += f"<tr><td>{e(n)}</td><td>{e(s)}</td><td>{btn}</td></tr>"
    ct = f"<table><tr><th>{_i18n.tr('dash.th_container')}</th><th>{_i18n.tr('ui.status')}</th><th></th></tr>{rows}</table>" if rows else f"<p class='mut'>{_i18n.tr('dash.docker_na')}</p>"
    models_link = f"<a href='/models'>{_i18n.tr('dash.manage_models')}</a>" if n_models else ""
    body = (head(_i18n.tr('nav.dash'), _i18n.tr('dash.sub'))
            + stats + tiles
            + f"<h2><a href='/system/docker' style='color:inherit;text-decoration:none'>{_i18n.tr('dash.docker_h')}</a> <span class='mut' data-tip='{e(_i18n.tr('dash.docker_tip'))}'>{_i18n.tr('ui.details')}</span></h2><div class='card'>{ct}</div>"
            + (f"<div class='top-note'>{_i18n.tr('dash.models_n')} <b>{n_models}</b> · {models_link} · <a href='/datasets'>{_i18n.tr('nav.datasets')}</a></div>"))
    return page(_i18n.tr('nav.dash'), body, "/")

@app.post("/action/restart")
def action_restart(req: Request, name: str = Form("")):
    if not session_ok(req): return RedirectResponse("/login", 303)
    if name not in DOCKER_WHITELIST:
        audit("restart_rejected", name); return RedirectResponse("/", 303)
    try:
        subprocess.run(["docker", "restart", name], timeout=60, check=True)
        audit("docker_restart", name)
    except Exception as ex:
        audit("docker_restart_fail", f"{name}: {ex}")
    return RedirectResponse("/", 303)

# ============================== system drill-down ==============================
def _guard(req: Request):
    if not session_ok(req): return RedirectResponse("/login", 303)
    set_ip(req)
    return None

def _back():
    return ("<p style='margin:0 0 12px'><a href='/' style='display:inline-block;padding:8px 14px;"
            f"border:1px solid #333b4c;border-radius:9px;background:#232a37;color:#c6cdd9'>{_i18n.tr('nav.dash')}</a></p>")

def _ps_table(out: str) -> str:
    """Таблиця .card з виводу `ps aux ... | head -11` (перший рядок — заголовок)."""
    try:
        lines = [ln for ln in (out or "").splitlines() if ln.strip()]
        if len(lines) < 2:
            return f"<p class='mut'>{_i18n.tr('sys.ps_na')}</p>"
        rows = ""
        for ln in lines[1:11]:
            parts = ln.split(None, 10)
            if len(parts) < 11: continue
            user, pid, cpu, mem, _vsz, rss, _tty, _stat, _start, _tm, cmd = parts
            rows += (f"<tr><td>{e(user)}</td><td>{e(pid)}</td><td>{e(cpu)}</td><td>{e(mem)}</td>"
                     f"<td>{e(rss)}</td><td class='mut'>{e(cmd[:90])}</td></tr>")
        if not rows:
            return f"<p class='mut'>{_i18n.tr('sys.ps_none')}</p>"
        return (f"<table><tr><th>{_i18n.tr('sys.th_user')}</th><th>PID</th><th>CPU %</th><th>MEM %</th>"
                f"<th>{_i18n.tr('sys.th_rss')}</th><th>{_i18n.tr('sys.th_cmd')}</th></tr>" + rows + "</table>")
    except Exception as ex:
        return f"<p class='mut'>{_i18n.tr('sys.ps_parse_err').format(ex=e(ex))}</p>"

def _cpu_cores_html() -> str:
    """По-ядерний % CPU: два сніпшоти /proc/stat з інтервалом 0.5 с."""
    try:
        def _snap():
            d = {}
            for line in Path("/proc/stat").read_text().splitlines():
                if line.startswith("cpu") and len(line) > 4 and line[4].isdigit():
                    p = line.split()
                    vals = [int(x) for x in p[1:9]]
                    d[p[0]] = (sum(vals), vals[3] + (vals[4] if len(vals) > 4 else 0))
            return d
        s1 = _snap(); time.sleep(0.5); s2 = _snap()
        cells = ""
        for cpu, (t2, i2) in s2.items():
            if cpu not in s1: continue
            dt = t2 - s1[cpu][0]; di = i2 - s1[cpu][1]
            pct = round((1 - di / dt) * 100) if dt > 0 else 0
            pct = max(0, min(100, pct))
            cls = "g" if pct < 60 else ("w" if pct < 85 else "b")
            cells += (f"<div class='kv'><span>{e(cpu)}</span><span>{pct}%</span></div>"
                      f"<div class='bar {cls}'><i style='width:{pct}%'></i></div>")
        if not cells:
            return f"<p class='mut'>{_i18n.tr('sys.procstat_na')}</p>"
        return f"<div class='card'><h2 style='margin-top:0'>{_i18n.tr('sys.cores_h')}</h2>{cells}</div>"
    except Exception as ex:
        return f"<p class='mut'>{_i18n.tr('sys.cores_err').format(ex=e(ex))}</p>"

@app.get("/system/load", response_class=HTMLResponse)
def sys_load(req: Request):
    g = _guard(req)
    if g: return g
    try:
        # load_avg() повертає tuple або None (на Windows getloadavg відсутній)
        avg = common.load_avg()
        if avg is None:
            loads = f"<p class='mut'>{_i18n.tr('sys.load_na')}</p>"
        else:
            l1, l5, l15 = avg
            loads = (f"<div class='kv'><span>{_i18n.tr('sys.load_1m')}</span><span>{l1:.2f}</span></div>"
                     f"<div class='kv'><span>{_i18n.tr('sys.load_5m')}</span><span>{l5:.2f}</span></div>"
                     f"<div class='kv'><span>{_i18n.tr('sys.load_15m')}</span><span>{l15:.2f}</span></div>")
        top = run_cmd(["bash", "-lc", "ps aux --sort=-%cpu | head -11"], 10)
        body = (_back() + head(_i18n.tr('sys.load_title'), _i18n.tr('sys.load_sub'))
                + f"<div class='card'>{loads}</div>" + _cpu_cores_html()
                + f"<h2>{_i18n.tr('sys.cpu_top')}</h2><div class='card'>{_ps_table(top)}</div>")
    except Exception as ex:
        body = _back() + head(_i18n.tr('sys.load_title'), "") + f"<p class='err'>{_i18n.tr('sys.gather_err').format(ex=e(ex))}</p>"
    return page(_i18n.tr('sys.load_title'), body, "/")

@app.get("/system/mem", response_class=HTMLResponse)
def sys_mem(req: Request):
    g = _guard(req)
    if g: return g
    try:
        if common.IS_LINUX:
            mi = {}
            for line in Path("/proc/meminfo").read_text().splitlines():
                k, v, *_ = line.split(); mi[k.rstrip(":")] = int(v)
            mb = lambda k: f"{mi.get(k, 0) // 1024} {_i18n.tr('unit.mb')}"
            total = mi.get("MemTotal", 0); used = total - mi.get("MemAvailable", 0)
            pct = round(used / total * 100) if total else 0
            rows = (f"<div class='kv'><span>{_i18n.tr('sys.mem_total')}</span><span>{mb('MemTotal')}</span></div>"
                    f"<div class='kv'><span>{_i18n.tr('sys.mem_used')}</span><span>{used // 1024} {_i18n.tr('unit.mb')}</span></div>"
                    f"<div class='kv'><span>{_i18n.tr('sys.mem_free')}</span><span>{mb('MemFree')}</span></div>"
                    f"<div class='kv'><span>{_i18n.tr('sys.mem_buffers')}</span><span>{mb('Buffers')}</span></div>"
                    f"<div class='kv'><span>{_i18n.tr('sys.mem_cached')}</span><span>{mb('Cached')}</span></div>"
                    f"<div class='kv'><span>{_i18n.tr('sys.mem_swap_total')}</span><span>{mb('SwapTotal')}</span></div>"
                    f"<div class='kv'><span>{_i18n.tr('sys.mem_swap_free')}</span><span>{mb('SwapFree')}</span></div>"
                    f"<div class='bar g'><i style='width:{pct}%'></i></div>")
        else:
            # поза Linux /proc/meminfo немає — загальні цифри через mem_info (psutil)
            total, used = mem_info()
            if total:
                pct = round(used / total * 100)
                rows = (f"<div class='kv'><span>{_i18n.tr('sys.mem_total')}</span><span>{total // 2**20} {_i18n.tr('unit.mb')}</span></div>"
                        f"<div class='kv'><span>{_i18n.tr('sys.mem_used2')}</span><span>{used // 2**20} {_i18n.tr('unit.mb')}</span></div>"
                        f"<div class='bar g'><i style='width:{pct}%'></i></div>")
            else:
                rows = f"<p class='mut'>{_i18n.tr('sys.mem_na')}</p>"
        mem_html = f"<div class='card'>{rows}</div>"
        top = run_cmd(["bash", "-lc", "ps aux --sort=-%mem | head -11"], 10)
        body = (_back() + head(_i18n.tr('sys.mem_title'), _i18n.tr('sys.mem_sub'))
                + mem_html + f"<h2>{_i18n.tr('sys.ram_top')}</h2><div class='card'>{_ps_table(top)}</div>")
    except Exception as ex:
        body = _back() + head(_i18n.tr('sys.mem_title'), "") + f"<p class='err'>{_i18n.tr('sys.gather_err').format(ex=e(ex))}</p>"
    return page(_i18n.tr('sys.mem_page'), body, "/")

@app.get("/system/gpu", response_class=HTMLResponse)
def sys_gpu(req: Request):
    g = _guard(req)
    if g: return g
    try:
        full = run_cmd(["nvidia-smi"], 15)
        gpu_html = (f"<div class='card'><pre>{e(full)}</pre></div>" if full.strip()
                    else f"<p class='mut'>{_i18n.tr('sys.gpu_na_drv')}</p>")
        apps_out = run_cmd(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory",
                            "--format=csv"], 10)
        if apps_out.strip():
            rows = ""
            for ln in apps_out.strip().splitlines()[1:]:
                pid, name, mem = (ln.split(",") + ["", "", ""])[:3]
                rows += (f"<tr><td>{e(pid.strip())}</td><td>{e(name.strip())}</td>"
                         f"<td>{e(mem.strip())}</td></tr>")
            apps_html = (f"<div class='card'><table><tr><th>PID</th><th>{_i18n.tr('sys.th_proc')}</th><th>{_i18n.tr('sys.th_vram')}</th></tr>"
                         f"{rows}</table></div>" if rows
                         else f"<p class='mut'>{_i18n.tr('sys.gpu_no_compute')}</p>")
        else:
            apps_html = f"<p class='mut'>{_i18n.tr('sys.gpu_no_compute')}</p>"
        ps = common.ollama_api("/api/ps") or {}
        mrows = ""
        for m in ps.get("models", []):
            if not isinstance(m, dict): continue
            try: sv = float(m.get("size_vram") or 0)
            except Exception: sv = 0
            mrows += f"<tr><td><b>{e(m.get('name', ''))}</b></td><td>{fmt_size(sv)}</td></tr>"
        models_html = (f"<div class='card'><table><tr><th>{_i18n.tr('sys.th_model')}</th><th>{_i18n.tr('sys.th_vram')}</th></tr>{mrows}</table></div>"
                       if mrows else f"<p class='mut'>{_i18n.tr('sys.gpu_models_na')}</p>")
        body = (_back() + head(_i18n.tr('sys.gpu_title'), _i18n.tr('sys.gpu_sub'))
                + gpu_html + f"<h2>{_i18n.tr('sys.gpu_compute_h')}</h2>{apps_html}"
                + f"<h2>{_i18n.tr('sys.gpu_models_h')}</h2>{models_html}")
    except Exception as ex:
        body = _back() + head(_i18n.tr('sys.gpu_title'), "") + f"<p class='err'>{_i18n.tr('sys.gather_err').format(ex=e(ex))}</p>"
    return page(_i18n.tr('sys.gpu_title'), body, "/")

@app.get("/system/uptime", response_class=HTMLResponse)
def sys_uptime(req: Request):
    g = _guard(req)
    if g: return g
    try:
        try:
            from zoneinfo import ZoneInfo
            kyiv = ZoneInfo("Europe/Kyiv")
        except Exception:
            kyiv = timezone(timedelta(hours=2))
        utc_now = datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M:%S")
        kyiv_now = datetime.now(kyiv).strftime("%d.%m.%Y %H:%M:%S")
        boot = run_cmd(["who", "-b"], 8)
        up_p = run_cmd(["uptime", "-p"], 8)
        last = run_cmd(["bash", "-lc", "last reboot | head -5"], 8)
        rows = (f"<div class='kv'><span>{_i18n.tr('sys.t_utc')}</span><span>{utc_now}</span></div>"
                f"<div class='kv'><span>{_i18n.tr('sys.t_kyiv')}</span><span>{kyiv_now}</span></div>"
                f"<div class='kv'><span>{_i18n.tr('sys.uptime_l2')}</span><span>{e(up_p.strip() or '—')}</span></div>"
                f"<div class='kv'><span>{_i18n.tr('sys.boot_l')}</span><span>{e(boot.strip() or '—')}</span></div>")
        last_html = f"<div class='card'><pre>{e(last)}</pre></div>" if last.strip() \
            else f"<p class='mut'>{_i18n.tr('sys.last_na')}</p>"
        body = (_back() + head(_i18n.tr('dash.uptime_l'), _i18n.tr('sys.uptime_sub'))
                + f"<div class='card'>{rows}</div>"
                + f"<h2>{_i18n.tr('sys.reboots_h')}</h2>{last_html}")
    except Exception as ex:
        body = _back() + head(_i18n.tr('dash.uptime_l'), "") + f"<p class='err'>{_i18n.tr('sys.gather_err').format(ex=e(ex))}</p>"
    return page(_i18n.tr('sys.uptime_l2'), body, "/")

@app.get("/system/docker", response_class=HTMLResponse)
def sys_docker(req: Request):
    g = _guard(req)
    if g: return g
    try:
        ps_a = run_cmd(["docker", "ps", "-a", "--format",
                        "{{.Names}}|{{.Image}}|{{.Status}}"], 15)
        rows = ""
        for line in ps_a.strip().splitlines():
            parts = line.split("|", 2)
            if len(parts) != 3: continue
            rows += (f"<tr><td><b>{e(parts[0])}</b></td><td class='mut'>{e(parts[1])}</td>"
                     f"<td>{e(parts[2])}</td></tr>")
        table = (f"<table><tr><th>{_i18n.tr('dash.th_container')}</th><th>{_i18n.tr('sys.th_image')}</th><th>{_i18n.tr('ui.status')}</th></tr>{rows}</table>"
                 if rows else f"<p class='mut'>{_i18n.tr('sys.docker_na2')}</p>")
        stats_out = run_cmd(["docker", "stats", "--no-stream"], 20)
        stats_html = f"<div class='card'><pre>{e(stats_out)}</pre></div>" if stats_out.strip() \
            else f"<p class='mut'>{_i18n.tr('sys.stats_na')}</p>"
        df_out = run_cmd(["docker", "system", "df"], 20)
        df_html = f"<div class='card'><pre>{e(df_out)}</pre></div>" if df_out.strip() \
            else f"<p class='mut'>{_i18n.tr('sys.df_na')}</p>"
        body = (_back() + head(_i18n.tr('page.docker'), _i18n.tr('sys.docker_sub'))
                + f"<div class='card'>{table}</div>"
                + f"<h2>docker stats --no-stream</h2>{stats_html}"
                + f"<h2>docker system df</h2>{df_html}")
    except Exception as ex:
        body = _back() + head(_i18n.tr('page.docker'), "") + f"<p class='err'>{_i18n.tr('sys.gather_err').format(ex=e(ex))}</p>"
    return page(_i18n.tr('page.docker'), body, "/")

@app.post("/lang")
def set_lang_route(code: str = Form("")):
    import i18n
    i18n.set_lang(code.strip())
    return RedirectResponse("/", 303)

if __name__ == "__main__":
    import uvicorn
    bind_host = os.environ.get('LOCALHUB_BIND_HOST') or common.HOST_IP
    config = uvicorn.Config(app, host=bind_host, port=int(os.environ.get('LOCALHUB_PORT', '8090')), log_level='warning')
    server = uvicorn.Server(config)
    if os.environ.get('LOCALHUB_STOP_FILE'):
        import threading
        def watch_stop():
            stop_file = Path(os.environ['LOCALHUB_STOP_FILE'])
            while not server.should_exit:
                if stop_file.exists():
                    server.should_exit = True
                    return
                time.sleep(.25)
        threading.Thread(target=watch_stop, daemon=True, name='lh-graceful-stop').start()
    server.run()
