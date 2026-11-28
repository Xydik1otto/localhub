#!/usr/bin/env python3
"""LocalHub v2 — головний модуль: логін, дашборд, підключення роутерів."""
import base64, json, os, secrets, shutil, subprocess, sys, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import common
from common import (CSS, audit, check_pw, e, fmt_size, get_services, gpu_info, head,
                    load_auth, mem_info, page, run_cmd, save_auth, session_ok, set_ip,
                    set_session, tcp_up, DOCKER_WHITELIST)

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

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
             "app_console", "app_creds", "app_docker", "app_menu", "app_genlog", "app_look"):
    try:
        _m = __import__(_mod)
        app.include_router(_m.router)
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
        return HTMLResponse(f"<!doctype html><meta charset='utf-8'><body style='background:#0e1013;color:#d7dce5;font:15px system-ui'>Заблоковано. Спроба через {left//60+1} хв.</body>")
    try:
        if a.get("totp_enabled") and pre_auth_ok(req):
            return RedirectResponse("/login/2fa", 303)
    except NameError:
        pass
    return HTMLResponse(f"<!doctype html><html lang='uk'><head><meta charset='utf-8'><title>LocalHub</title><style>{CSS}</style></head>"
        f"<body style='display:block'><div style='max-width:360px;margin:16vh auto' class='card'>"
        f"<h1>LocalHub</h1><p class='sub'>Вхід на сервер {e(common.HOST_IP)}</p>"
        f"<form method='post' action='/login'><input type='password' name='pw' placeholder='Пароль' style='width:100%' autofocus>"
        f"<br><br><button style='width:100%'>Увійти</button></form></div></body></html>")

@app.post("/login")
def login(pw: str = Form("")):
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
    return RedirectResponse("/login", 303)

# ============================== dashboard ==============================
@app.get("/", response_class=HTMLResponse)
def dash(req: Request):
    if not session_ok(req): return RedirectResponse("/login", 303)
    set_ip(req)
    svcs = get_services()
    groups = {}
    for s in svcs: groups.setdefault(s["group"], []).append(s)
    tiles = ""
    for g, items in groups.items():
        tiles += f"<h2>{e(g)}</h2><div class='grid'>"
        for s in items:
            up = tcp_up(s["port"])
            tiles += (f"<div class='card' data-tip='{e(s.get('desc',''))}'><span class='dot {'up' if up else 'down'}'></span>"
                      f"<b>{e(s['name'])}</b> <a href='{e(s['url'])}' style='float:right' title='Відкрити'>Відкрити</a>"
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
    gu, gmu, gmt = gpu_info()
    try:
        uptime = float(Path("/proc/uptime").read_text().split()[0])
        upt_s = f"{int(uptime//86400)}д {int(uptime%86400//3600)} год"
    except Exception:
        upt_s = "—"
    disk_html = ""
    for mp in ("/", "/media/user/DATA_HUB"):
        try:
            t, u, _ = shutil.disk_usage(mp); pct = round(u / t * 100)
            cls = "g" if pct < 80 else ("w" if pct < 92 else "b")
            disk_html += (f"<div class='kv'><span>{e(mp)}</span><span>{u//2**30} / {t//2**30} ГБ ({pct}%)</span></div>"
                          f"<div class='bar {cls}'><i style='width:{pct}%'></i></div>")
        except OSError:
            pass
    tags = common.ollama_api("/api/tags")
    n_models = len(tags.get("models", [])) if tags else 0
    sec = _ssh_ok_count()
    stats = f"""
<div class='row'>
<div class='card stat'><a href='/system/load'><div class='v'>{load_txt}</div><div class='l'>Load 1 хв / 8 ядер</div></a></div>
<div class='card stat'><a href='/system/mem'><div class='v'>{mem_pct}%</div><div class='l'>RAM {mem_u//2**20}/{mem_t//2**20} МБ</div><div class='bar g'><i style='width:{mem_pct}%'></i></div></a></div>
<div class='card stat'><a href='/system/gpu'><div class='v'>{'—' if gu is None else str(gu)+'%'}</div><div class='l'>GPU{' ' + str(gmu)+'/'+str(gmt)+' МБ' if gu is not None else ' недоступний'}</div></a></div>
<div class='card stat'><a href='/models' style='color:inherit;text-decoration:none'><div class='v'>{n_models}</div><div class='l'>Моделей Ollama</div></a></div>
<div class='card stat'><a href='/security' style='color:inherit;text-decoration:none'><div class='v' style="color:{'var(--ok)' if sec['failed']==0 else 'var(--warn)'}">{'0' if sec['failed']==0 else str(sec['failed'])}</div><div class='l'>Невдалих SSH за 24 год</div></a></div>
<div class='card stat'><a href='/system/uptime'><div class='v'>{upt_s}</div><div class='l'>Аптайм сервера</div></a></div></div>"""
    out = run_cmd(["docker", "ps", "--format", "{{.Names}}|{{.Status}}"], 8)
    rows = ""
    for line in out.strip().splitlines():
        if "|" not in line: continue
        n, s = line.split("|", 1)
        btn = (f"<form class='inline' method='post' action='/action/restart'><input type='hidden' name='name' value='{e(n)}'>"
               f"<button class='gray' {'disabled' if n not in DOCKER_WHITELIST else ''} title='Перезапустити'>Перезапустити</button></form>")
        rows += f"<tr><td>{e(n)}</td><td>{e(s)}</td><td>{btn}</td></tr>"
    ct = f"<table><tr><th>Контейнер</th><th>Статус</th><th></th></tr>{rows}</table>" if rows else "<p class='mut'>docker недоступний</p>"
    models_link = "<a href='/models'>Керувати моделями</a>" if n_models else ""
    body = (head("Дашборд", "Стан сервера, сервісів і безпеки. Наведений на плитку — опис.")
            + stats + tiles
            + f"<h2><a href='/system/docker' style='color:inherit;text-decoration:none'>Docker-контейнери</a> <span class='mut' data-tip='Перезапуск дозволений лише для сервісів із білого списку. Системні сервіси (ollama, ssh) — через Cockpit -> Services.'>деталі</span></h2><div class='card'>{ct}</div>"
            + (f"<div class='top-note'>Моделей Ollama: <b>{n_models}</b> · {models_link} · <a href='/datasets'>Датасети</a></div>"))
    return page("Дашборд", body, "/")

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
            "border:1px solid #333b4c;border-radius:9px;background:#232a37;color:#c6cdd9'>Дашборд</a></p>")

def _ps_table(out: str) -> str:
    """Таблиця .card з виводу `ps aux ... | head -11` (перший рядок — заголовок)."""
    try:
        lines = [ln for ln in (out or "").splitlines() if ln.strip()]
        if len(lines) < 2:
            return "<p class='mut'>Дані ps недоступні.</p>"
        rows = ""
        for ln in lines[1:11]:
            parts = ln.split(None, 10)
            if len(parts) < 11: continue
            user, pid, cpu, mem, _vsz, rss, _tty, _stat, _start, _tm, cmd = parts
            rows += (f"<tr><td>{e(user)}</td><td>{e(pid)}</td><td>{e(cpu)}</td><td>{e(mem)}</td>"
                     f"<td>{e(rss)}</td><td class='mut'>{e(cmd[:90])}</td></tr>")
        if not rows:
            return "<p class='mut'>Немає даних про процеси.</p>"
        return ("<table><tr><th>Користувач</th><th>PID</th><th>CPU %</th><th>MEM %</th>"
                "<th>RSS, КБ</th><th>Команда</th></tr>" + rows + "</table>")
    except Exception as ex:
        return f"<p class='mut'>Не вдалося розібрати вивід ps: {e(ex)}</p>"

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
            return "<p class='mut'>/proc/stat недоступний.</p>"
        return f"<div class='card'><h2 style='margin-top:0'>По-ядерний % (інтервал 0.5 с)</h2>{cells}</div>"
    except Exception as ex:
        return f"<p class='mut'>По-ядерне навантаження недоступне: {e(ex)}</p>"

@app.get("/system/load", response_class=HTMLResponse)
def sys_load(req: Request):
    g = _guard(req)
    if g: return g
    try:
        # load_avg() повертає tuple або None (на Windows getloadavg відсутній)
        avg = common.load_avg()
        if avg is None:
            loads = "<p class='mut'>Load average недоступний на цій платформі.</p>"
        else:
            l1, l5, l15 = avg
            loads = (f"<div class='kv'><span>Load 1 хв</span><span>{l1:.2f}</span></div>"
                     f"<div class='kv'><span>Load 5 хв</span><span>{l5:.2f}</span></div>"
                     f"<div class='kv'><span>Load 15 хв</span><span>{l15:.2f}</span></div>")
        top = run_cmd(["bash", "-lc", "ps aux --sort=-%cpu | head -11"], 10)
        body = (_back() + head("Навантаження CPU", "Load average, по-ядерний % і топ-10 процесів за CPU")
                + f"<div class='card'>{loads}</div>" + _cpu_cores_html()
                + f"<h2>Топ-10 процесів за CPU</h2><div class='card'>{_ps_table(top)}</div>")
    except Exception as ex:
        body = _back() + head("Навантаження CPU", "") + f"<p class='err'>Не вдалося зібрати дані: {e(ex)}</p>"
    return page("Навантаження CPU", body, "/")

@app.get("/system/mem", response_class=HTMLResponse)
def sys_mem(req: Request):
    g = _guard(req)
    if g: return g
    try:
        if common.IS_LINUX:
            mi = {}
            for line in Path("/proc/meminfo").read_text().splitlines():
                k, v, *_ = line.split(); mi[k.rstrip(":")] = int(v)
            mb = lambda k: f"{mi.get(k, 0) // 1024} МБ"
            total = mi.get("MemTotal", 0); used = total - mi.get("MemAvailable", 0)
            pct = round(used / total * 100) if total else 0
            rows = (f"<div class='kv'><span>Всього</span><span>{mb('MemTotal')}</span></div>"
                    f"<div class='kv'><span>Зайнято (Total − Available)</span><span>{used // 1024} МБ</span></div>"
                    f"<div class='kv'><span>Вільно (MemFree)</span><span>{mb('MemFree')}</span></div>"
                    f"<div class='kv'><span>Буфери</span><span>{mb('Buffers')}</span></div>"
                    f"<div class='kv'><span>Кеш</span><span>{mb('Cached')}</span></div>"
                    f"<div class='kv'><span>Swap всього</span><span>{mb('SwapTotal')}</span></div>"
                    f"<div class='kv'><span>Swap вільно</span><span>{mb('SwapFree')}</span></div>"
                    f"<div class='bar g'><i style='width:{pct}%'></i></div>")
        else:
            # поза Linux /proc/meminfo немає — загальні цифри через mem_info (psutil)
            total, used = mem_info()
            if total:
                pct = round(used / total * 100)
                rows = (f"<div class='kv'><span>Всього</span><span>{total // 2**20} МБ</span></div>"
                        f"<div class='kv'><span>Зайнято</span><span>{used // 2**20} МБ</span></div>"
                        f"<div class='bar g'><i style='width:{pct}%'></i></div>")
            else:
                rows = "<p class='mut'>Статистика пам'яті недоступна на цій платформі.</p>"
        mem_html = f"<div class='card'>{rows}</div>"
        top = run_cmd(["bash", "-lc", "ps aux --sort=-%mem | head -11"], 10)
        body = (_back() + head("Оперативна пам'ять", "RAM, swap і топ-10 процесів за пам'яттю")
                + mem_html + f"<h2>Топ-10 процесів за RAM</h2><div class='card'>{_ps_table(top)}</div>")
    except Exception as ex:
        body = _back() + head("Оперативна пам'ять", "") + f"<p class='err'>Не вдалося зібрати дані: {e(ex)}</p>"
    return page("Пам'ять", body, "/")

@app.get("/system/gpu", response_class=HTMLResponse)
def sys_gpu(req: Request):
    g = _guard(req)
    if g: return g
    try:
        full = run_cmd(["nvidia-smi"], 15)
        gpu_html = (f"<div class='card'><pre>{e(full)}</pre></div>" if full.strip()
                    else "<p class='mut'>nvidia-smi недоступний — GPU не знайдено або драйвер відсутній.</p>")
        apps_out = run_cmd(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory",
                            "--format=csv"], 10)
        if apps_out.strip():
            rows = ""
            for ln in apps_out.strip().splitlines()[1:]:
                pid, name, mem = (ln.split(",") + ["", "", ""])[:3]
                rows += (f"<tr><td>{e(pid.strip())}</td><td>{e(name.strip())}</td>"
                         f"<td>{e(mem.strip())}</td></tr>")
            apps_html = (f"<div class='card'><table><tr><th>PID</th><th>Процес</th><th>VRAM</th></tr>"
                         f"{rows}</table></div>" if rows
                         else "<p class='mut'>Немає процесів, що використовують GPU для обчислень.</p>")
        else:
            apps_html = "<p class='mut'>Немає процесів, що використовують GPU для обчислень.</p>"
        ps = common.ollama_api("/api/ps") or {}
        mrows = ""
        for m in ps.get("models", []):
            if not isinstance(m, dict): continue
            try: sv = float(m.get("size_vram") or 0)
            except Exception: sv = 0
            mrows += f"<tr><td><b>{e(m.get('name', ''))}</b></td><td>{fmt_size(sv)}</td></tr>"
        models_html = (f"<div class='card'><table><tr><th>Модель</th><th>VRAM</th></tr>{mrows}</table></div>"
                       if mrows else "<p class='mut'>Немає завантажених моделей Ollama.</p>")
        body = (_back() + head("GPU", "nvidia-smi, compute-процеси та завантажені моделі Ollama")
                + gpu_html + f"<h2>Compute-процеси</h2>{apps_html}"
                + f"<h2>Завантажені моделі Ollama (VRAM)</h2>{models_html}")
    except Exception as ex:
        body = _back() + head("GPU", "") + f"<p class='err'>Не вдалося зібрати дані: {e(ex)}</p>"
    return page("GPU", body, "/")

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
        rows = (f"<div class='kv'><span>Час UTC</span><span>{utc_now}</span></div>"
                f"<div class='kv'><span>Час (Київ)</span><span>{kyiv_now}</span></div>"
                f"<div class='kv'><span>Аптайм</span><span>{e(up_p.strip() or '—')}</span></div>"
                f"<div class='kv'><span>Останнє завантаження (who -b)</span><span>{e(boot.strip() or '—')}</span></div>")
        last_html = f"<div class='card'><pre>{e(last)}</pre></div>" if last.strip() \
            else "<p class='mut'>Команда last недоступна.</p>"
        body = (_back() + head("Аптайм сервера", "Час роботи, завантаження системи та перезавантаження")
                + f"<div class='card'>{rows}</div>"
                + f"<h2>Останні перезавантаження (last reboot)</h2>{last_html}")
    except Exception as ex:
        body = _back() + head("Аптайм сервера", "") + f"<p class='err'>Не вдалося зібрати дані: {e(ex)}</p>"
    return page("Аптайм", body, "/")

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
        table = (f"<table><tr><th>Контейнер</th><th>Образ</th><th>Статус</th></tr>{rows}</table>"
                 if rows else "<p class='mut'>docker недоступний або контейнерів немає.</p>")
        stats_out = run_cmd(["docker", "stats", "--no-stream"], 20)
        stats_html = f"<div class='card'><pre>{e(stats_out)}</pre></div>" if stats_out.strip() \
            else "<p class='mut'>docker stats недоступний.</p>"
        df_out = run_cmd(["docker", "system", "df"], 20)
        df_html = f"<div class='card'><pre>{e(df_out)}</pre></div>" if df_out.strip() \
            else "<p class='mut'>docker system df недоступний.</p>"
        body = (_back() + head("Docker", "Контейнери, споживання ресурсів і займане місце")
                + f"<div class='card'>{table}</div>"
                + f"<h2>docker stats --no-stream</h2>{stats_html}"
                + f"<h2>docker system df</h2>{df_html}")
    except Exception as ex:
        body = _back() + head("Docker", "") + f"<p class='err'>Не вдалося зібрати дані: {e(ex)}</p>"
    return page("Docker", body, "/")

@app.post("/lang")
def set_lang_route(code: str = Form("")):
    import i18n
    i18n.set_lang(code.strip())
    return RedirectResponse("/", 303)

if __name__ == "__main__":
    import uvicorn
    # на Windows прив'язка до конкретного LAN-IP може не вдатися (брандмауер,
    # відсутність адреси на інтерфейсі) — слухаємо всі інтерфейси; те саме,
    # якщо IP не налаштовано (дефолт 127.0.0.1)
    bind_host = ("0.0.0.0" if (common.IS_WINDOWS or common.HOST_IP == "127.0.0.1")
                 else common.HOST_IP)
    uvicorn.run(app, host=bind_host, port=8090, log_level="warning")
