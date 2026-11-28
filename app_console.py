#!/usr/bin/env python3
"""LocalHub v2 — веб-консоль сервера: фіксований білий список безпечних
команд (статус/логи/docker/мережа), необмеженої shell-строки НІ — лише
параметризовані дії. Мета: не бігати за мишкою до сервера за дрібницею.
Shell-рядки йдуть через системний шелл: bash (Linux), zsh/bash (macOS),
PowerShell (Windows, з аналогами команд у cmd_win).

Безпека:
- виконуються ТІЛЬКИ елементи ALLOWED (кожен — готовий argv, без рядкових
  підстановок користувача всередину аргументів, крім явно дозволених
  цифрових/ідентифікаторних полів, що проходять власні валідатори);
- таймаут на кожну команду, обмежений вивід;
- кожен виклик пишеться в audit з IP і результатом.
"""
import shutil, subprocess, threading, time
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import IS_MAC, IS_WINDOWS, audit, e, head, page, run_cmd, session_ok, set_ip

router = APIRouter()
HIST_FILE = Path(__file__).resolve().parent / "data" / "console_history.jsonl"
HIST_CAP = 300
OUT_CAP = 8000          # символи виводу на сторінку
TIMEOUT = 20            # сек

# ---------- каталог команд ----------
# argv-шаблони; {x} — місце дозволеного аргументу з власним валідатором.
# Shell-команди зберігаються як рядок у "cmd" (bash-синтаксис), з опційним
# PowerShell-аналогом у "cmd_win"; небиблиотечні argv (docker тощо) — як "argv".
def _digits(v: str) -> bool:
    return v.isdigit() and 1 <= len(v) <= 4

def _docker_name(v: str) -> bool:
    import re
    return bool(re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,60}$", v))

def _svc_name(v: str) -> bool:
    import re
    return bool(re.match(r"^[a-zA-Z0-9_.@+-]{1,60}$", v))  # systemd unit

def _shell_argv(cmd: str) -> list:
    """argv для виконання shell-рядка: Windows — PowerShell (-NoProfile),
    macOS — zsh (за відсутності — bash), Linux — bash."""
    if IS_WINDOWS:
        # UTF-8 у виводі PowerShell — щоб кирилиця не перетворювалась на кракозябри
        return ["powershell", "-NoProfile", "-Command",
                "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; " + cmd]
    if IS_MAC and shutil.which("zsh"):
        return ["zsh", "-lc", cmd]
    return ["bash", "-lc", cmd]

def _spec_argv(spec: dict) -> list:
    """Готовий argv команди для поточної ОС: для shell-рядків вибирається
    системний шелл, для Windows діють явні аналоги (cmd_win/argv_win)."""
    if IS_WINDOWS:
        if spec.get("cmd_win"):
            return _shell_argv(spec["cmd_win"])
        if spec.get("argv_win"):
            return list(spec["argv_win"])
    if "cmd" in spec:
        return _shell_argv(spec["cmd"])
    return list(spec["argv"])

# bash є на Linux/macOS; на Windows шеллом слугує PowerShell
_HAS_SHELL = IS_WINDOWS or shutil.which("bash") is not None

ALLOWED = {
    # --- огляд ---
    "overview":    {"label": "Огляд: uptime, памʼять, диск",
                    "cmd": "uptime && free -h | head -2 && df -h / | tail -1",
                    "cmd_win": "$os=Get-CimInstance Win32_OperatingSystem; "
                               "$up=(Get-Date)-$os.LastBootUpTime; "
                               "'uptime: {0} д {1} год {2} хв' -f $up.Days,$up.Hours,$up.Minutes; "
                               "'RAM: {0:N1} ГБ зайнято з {1:N1} ГБ' -f "
                               "(($os.TotalVisibleMemorySize-$os.FreePhysicalMemory)/1MB),"
                               "($os.TotalVisibleMemorySize/1MB); "
                               "Get-PSDrive -PSProvider FileSystem | ForEach-Object { "
                               "'Диск {0}: вільно {1:N1} ГБ з {2:N1} ГБ' -f $_.Name,"
                               "($_.Free/1GB),(($_.Used+$_.Free)/1GB) }",
                    "args": []},
    "top-cpu":     {"label": "Топ процесів за CPU",
                    "cmd": "ps aux --sort=-%cpu | head -12",
                    "cmd_win": "Get-Process | Sort-Object CPU -Descending | "
                               "Select-Object -First 12 Name,Id,CPU | Format-Table -AutoSize",
                    "args": []},
    "top-mem":     {"label": "Топ процесів за памʼяттю",
                    "cmd": "ps aux --sort=-%mem | head -12",
                    "cmd_win": "Get-Process | Sort-Object WorkingSet64 -Descending | "
                               "Select-Object -First 12 Name,Id,"
                               "@{n='MemMB';e={[math]::Round($_.WorkingSet64/1MB)}} | "
                               "Format-Table -AutoSize",
                    "args": []},
    "gpu":         {"label": "nvidia-smi", "argv": ["nvidia-smi"], "args": []},
    "ports":       {"label": "Прослуховувані порти",
                    "cmd": "ss -tlnp | head -25",
                    "cmd_win": "Get-NetTCPConnection -State Listen | "
                               "Select-Object -First 25 LocalAddress,LocalPort,OwningProcess | "
                               "Format-Table -AutoSize",
                    "args": []},
    # --- docker ---
    "docker-ps":   {"label": "docker ps", "argv": ["docker", "ps",
                    "--format", "{{.Names}} | {{.Status}} | {{.Image}}"], "args": []},
    "docker-restart": {"label": "Перезапустити контейнер", "argv": ["docker", "restart", "{x}"],
                    "args": ["x"], "validate": {"x": _docker_name},
                    "input": {"x": "імʼя контейнера"}, "danger": True},
    "docker-logs": {"label": "Логи контейнера (останні 50)", "argv": ["docker", "logs",
                    "--tail", "50", "{x}"], "args": ["x"],
                    "validate": {"x": _docker_name},
                    "input": {"x": "імʼя контейнера"}},
    "docker-stats": {"label": "docker stats (один знімок)", "argv": ["docker", "stats",
                    "--no-stream"], "args": []},
    # --- сервіси ---
    "journal":     {"label": "journalctl юніта (останні 50)", "argv": ["journalctl",
                    "-u", "{x}", "-n", "50", "--no-pager"], "args": ["x"],
                    "validate": {"x": _svc_name},
                    "input": {"x": "імʼя юніта, напр. ollama"}},
    "journal-err": {"label": "Помилки юніта за добу", "argv": ["journalctl", "-u", "{x}",
                    "--since", "-1day", "-p", "err", "--no-pager", "-n", "60"],
                    "args": ["x"], "validate": {"x": _svc_name},
                    "input": {"x": "імʼя юніта"}},
    # --- мережа ---
    "ip":          {"label": "IP-адреси інтерфейсів",
                    "cmd": "ip -brief addr",
                    "cmd_win": "Get-NetIPAddress -AddressFamily IPv4 | "
                               "Select-Object InterfaceAlias,IPAddress | Format-Table -AutoSize",
                    "args": []},
    "ping-gw":     {"label": "Пінг шлюзу (3 пакети)", "argv": ["ping", "-c", "3", "-W", "2",
                    "8.8.8.8"], "argv_win": ["ping", "-n", "3", "-w", "2000", "8.8.8.8"],
                    "args": []},
    # --- панель ---
    "panel-log":   {"label": "Лог панелі (хвіст)",
                    "cmd": "tail -30 ~/localhub/panel.log",
                    "cmd_win": "if (Test-Path (Join-Path $HOME 'localhub/panel.log')) "
                               "{ Get-Content (Join-Path $HOME 'localhub/panel.log') -Tail 30 } "
                               "else { 'лог панелі не знайдено' }",
                    "args": []},
    "who":         {"label": "Хто в системі / останні входи",
                    "cmd": "who -a | head -10 && last -8 -w",
                    "cmd_win": "$q = quser 2>&1; "
                               "if ($LASTEXITCODE -eq 0) { $q } else { "
                               "'(quser недоступний) активний користувач: ' + "
                               "(Get-CimInstance Win32_ComputerSystem).UserName }",
                    "args": []},
}

_cat_keys = list(ALLOWED)


def _run(key: str, argv: list) -> tuple[bool, str]:
    try:
        # на Windows PowerShell віддає UTF-8 (див. _shell_argv) — декодуємо ним же
        out = subprocess.run(argv, capture_output=True, text=True,
                             timeout=TIMEOUT, errors="replace",
                             encoding="utf-8" if IS_WINDOWS else None)
        text = ((out.stdout or "") + (out.stderr or "")).strip()
        return out.returncode == 0, text[:OUT_CAP] or "(порожній вивід)"
    except subprocess.TimeoutExpired:
        return False, f"таймаут {TIMEOUT} с"
    except Exception as ex:
        return False, str(ex)[:200]


def _history() -> list:
    try:
        return HIST_FILE.read_text().splitlines()[-80:]
    except OSError:
        return []


def _add_history(key, arg, ok, out):
    import json
    try:
        with HIST_FILE.open("a") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                "cmd": key, "arg": arg, "ok": ok}) + "\n")
        lines = HIST_FILE.read_text().splitlines()
        if len(lines) > HIST_CAP:
            HIST_FILE.write_text("\n".join(lines[-HIST_CAP:]) + "\n")
    except OSError:
        pass


@router.get("/console", response_class=HTMLResponse)
def console_page(req: Request, key: str = "", x: str = "", note: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    result = ""
    if key:
        spec = ALLOWED.get(key)
        if spec is None:
            audit("console_reject", f"невідома команда {key[:40]}")
            return RedirectResponse("/console?note=bad", 303)
        argv = _spec_argv(spec)
        missing = ""
        for a in spec["args"]:
            val = (x or "").strip()
            v = spec.get("validate", {}).get(a)
            if v is None or not v(val):
                missing = spec.get("input", {}).get(a, a)
                break
            argv[argv.index("{%s}" % a)] = val
        if missing:
            return RedirectResponse(
                "/console?note=need&key=" + key + "&prompt=" + _q(missing), 303)
        ok, out = _run(key, argv)
        _add_history(key, (x or "").strip() if spec["args"] else "", ok, out)
        audit("console_run", f"{key} {' '.join(argv[2:])[:60]}: {'ok' if ok else 'fail'}")
        cls = "ok" if ok else "err"
        result = (f"<h2>Результат</h2><div class='card'>"
                  f"<div style='margin-bottom:6px'><span class='badge {cls}'>"
                  f"{'успішно' if ok else 'помилка'}</span> "
                  f"<code>{e(' '.join(argv))}</code></div>"
                  f"<pre style='max-height:420px;overflow:auto'>{e(out)}</pre></div>")
    hist = ""
    for line in reversed(_history()[-15:]):
        import json as _j
        try:
            d = _j.loads(line)
        except Exception:
            continue
        lbl = ALLOWED.get(d.get("cmd"), {}).get("label", d.get("cmd", "?"))
        hist += (f"<div class='kv'><span>{e(lbl)}"
                 + (f" <span class='mut'>[{e(str(d.get('arg', '')))}]</span>" if d.get("arg") else "")
                 + f"</span><span class='badge {'ok' if d.get('ok') else 'bad'}'>"
                   f"{'ok' if d.get('ok') else 'fail'}</span></div>")
    cards = ""
    for k, s in ALLOWED.items():
        arg_btn = ""
        if s.get("input"):
            xs = ",".join(s["input"].values())
            arg_btn = (f"<form class='inline' method='get' action='/console' "
                       f"onsubmit=\"return true\">"
                       f"<input type='hidden' name='key' value='{k}'>"
                       f"<input name='x' placeholder='{e(xs)}' "
                       f"style='width:170px;display:inline-block;margin-right:6px'>"
                       f"<button class='gray' style='padding:5px 10px'>Виконати</button></form>")
        else:
            arg_btn = (f"<form class='inline' method='get' action='/console'>"
                       f"<input type='hidden' name='key' value='{k}'>"
                       f"<button class='gray' style='padding:5px 10px'>Виконати</button></form>")
        tip = " (обережно)" if s.get("danger") else ""
        cards += (f"<div class='card stat' style='min-width:270px'><b>{e(s['label'])}{tip}</b>"
                  f"<div style='margin-top:8px'>{arg_btn}</div></div>")
    note_html = {"bad": "<div class='top-note'>Такої команди немає.</div>"}.get(note, "")
    if not _HAS_SHELL:
        # немає ані bash (Linux/macOS), ані Windows — попереджаємо одразу
        note_html += ("<div class='top-note'>Швидкі команди потребують bash (Linux/macOS) "
                      "або PowerShell (Windows).</div>")
    body = f"""
{head('Консоль сервера', 'Безпечні команди з білого списку — щоб не переключати мишку. Кожен виклик пишеться в аудит.')}
{note_html}
<h2>Швидкі команди</h2>
<div class='row'>{cards}</div>
<h2>Історія <span class='mut' style='font-size:12px'>(останні 15)</span></h2>
<div class='card'>{hist or "<span class='mut'>Ще нічого не виконували.</span>"}</div>
{result}"""
    return page("Консоль", body, active="/console")


def _q(s):
    from urllib.parse import quote
    return quote(s)
