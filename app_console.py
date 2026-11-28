#!/usr/bin/env python3
"""LocalHub v2 — веб-консоль сервера: фіксований білий список безпечних
команд (статус/логи/docker/мережа), необмеженої shell-строки НІ — лише
параметризовані дії. Мета: не бігати за мишкою до сервера за дрібницею.

Безпека:
- виконуються ТІЛЬКИ елементи ALLOWED (кожен — готовий argv, без рядкових
  підстановок користувача всередину аргументів, крім явно дозволених
  цифрових/ідентифікаторних полів, що проходять власні валідатори);
- таймаут на кожну команду, обмежений вивід;
- кожен виклик пишеться в audit з IP і результатом.
"""
import subprocess, threading, time
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import audit, e, head, page, run_cmd, session_ok, set_ip

router = APIRouter()
HIST_FILE = Path(__file__).resolve().parent / "data" / "console_history.jsonl"
HIST_CAP = 300
OUT_CAP = 8000          # символи виводу на сторінку
TIMEOUT = 20            # сек

# ---------- каталог команд ----------
# argv-шаблони; {x} — місце дозволеного аргументу з власним валідатором
def _digits(v: str) -> bool:
    return v.isdigit() and 1 <= len(v) <= 4

def _docker_name(v: str) -> bool:
    import re
    return bool(re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,60}$", v))

def _svc_name(v: str) -> bool:
    import re
    return bool(re.match(r"^[a-zA-Z0-9_.@+-]{1,60}$", v))  # systemd unit

ALLOWED = {
    # --- огляд ---
    "overview":    {"label": "Огляд: uptime, памʼять, диск", "argv": ["bash", "-lc",
                    "uptime && free -h | head -2 && df -h / | tail -1"], "args": []},
    "top-cpu":     {"label": "Топ процесів за CPU", "argv": ["bash", "-lc",
                    "ps aux --sort=-%cpu | head -12"], "args": []},
    "top-mem":     {"label": "Топ процесів за памʼяттю", "argv": ["bash", "-lc",
                    "ps aux --sort=-%mem | head -12"], "args": []},
    "gpu":         {"label": "nvidia-smi", "argv": ["nvidia-smi"], "args": []},
    "ports":       {"label": "Прослуховувані порти", "argv": ["bash", "-lc",
                    "ss -tlnp | head -25"], "args": []},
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
    "ip":          {"label": "IP-адреси інтерфейсів", "argv": ["bash", "-lc",
                    "ip -brief addr"], "args": []},
    "ping-gw":     {"label": "Пінг шлюзу (3 пакети)", "argv": ["ping", "-c", "3", "-W", "2",
                    "8.8.8.8"], "args": []},
    # --- панель ---
    "panel-log":   {"label": "Лог панелі (хвіст)", "argv": ["bash", "-lc",
                    "tail -30 ~/localhub/panel.log"], "args": []},
    "who":         {"label": "Хто в системі / останні входи", "argv": ["bash", "-lc",
                    "who -a | head -10 && last -8 -w"], "args": []},
}

_cat_keys = list(ALLOWED)


def _run(key: str, argv: list) -> tuple[bool, str]:
    try:
        out = subprocess.run(argv, capture_output=True, text=True,
                             timeout=TIMEOUT, errors="replace")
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
        argv = list(spec["argv"])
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
                  f"{'✓ успішно' if ok else '✗ помилка'}</span> "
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
        tip = " ⚠️" if s.get("danger") else ""
        cards += (f"<div class='card stat' style='min-width:270px'><b>{e(s['label'])}{tip}</b>"
                  f"<div style='margin-top:8px'>{arg_btn}</div></div>")
    note_html = {"bad": "<div class='top-note'><span class='err'>✗</span> Такої команди немає.</div>"}.get(note, "")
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
