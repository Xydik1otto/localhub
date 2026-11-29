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

import i18n as _i18n
from common import IS_MAC, IS_WINDOWS, audit, e, head, page, run_cmd, session_ok, set_ip

# ключі інтерфейсу консолі (uk — дослівні рядки з коду, решта — переклади);
# назви команд = ідентифікатори з ALLOWED, підказки полів = console.in_*
_i18n.register("console", {
    "overview":      {"uk": "Огляд: uptime, памʼять, диск", "en": "Overview: uptime, memory, disk", "zh": "概览：运行时间、内存、磁盘", "hi": "अवलोकन: अपटाइम, मेमोरी, डिस्क", "es": "Resumen: uptime, memoria, disco", "fr": "Aperçu : uptime, mémoire, disque", "ar": "نظرة عامة: مدة التشغيل، الذاكرة، القرص", "pt": "Visão geral: uptime, memória, disco", "de": "Überblick: Uptime, RAM, Festplatte", "ja": "概要: アップタイム、メモリ、ディスク"},
    "top-cpu":       {"uk": "Топ процесів за CPU", "en": "Top processes by CPU", "zh": "CPU 占用最高的进程", "hi": "CPU के टॉप प्रक्रियाएँ", "es": "Procesos principales por CPU", "fr": "Processus les plus gourmands en CPU", "ar": "أفضل العمليات وفق المعالج", "pt": "Principais processos por CPU", "de": "Top-Prozesse nach CPU", "ja": "CPU 使用率トップのプロセス"},
    "top-mem":       {"uk": "Топ процесів за памʼятю", "en": "Top processes by memory", "zh": "内存占用最高的进程", "hi": "मेमोरी के टॉप प्रक्रियाएँ", "es": "Procesos principales por memoria", "fr": "Processus les plus gourmands en mémoire", "ar": "أفضل العمليات وفق الذاكرة", "pt": "Principais processos por memória", "de": "Top-Prozesse nach RAM", "ja": "メモリ使用トップのプロセス"},
    "gpu":           {"uk": "nvidia-smi", "en": "nvidia-smi", "zh": "nvidia-smi", "hi": "nvidia-smi", "es": "nvidia-smi", "fr": "nvidia-smi", "ar": "nvidia-smi", "pt": "nvidia-smi", "de": "nvidia-smi", "ja": "nvidia-smi"},
    "ports":         {"uk": "Прослуховувані порти", "en": "Listening ports", "zh": "监听端口", "hi": "सुनने वाले पोर्ट", "es": "Puertos en escucha", "fr": "Ports en écoute", "ar": "المنافذ المستمعة", "pt": "Portas em escuta", "de": "Lauschende Ports", "ja": "リッスン中のポート"},
    "docker-ps":     {"uk": "docker ps", "en": "docker ps", "zh": "docker ps", "hi": "docker ps", "es": "docker ps", "fr": "docker ps", "ar": "docker ps", "pt": "docker ps", "de": "docker ps", "ja": "docker ps"},
    "docker-restart":{"uk": "Перезапустити контейнер", "en": "Restart container", "zh": "重启容器", "hi": "कंटेनर पुनरारंभ करें", "es": "Reiniciar contenedor", "fr": "Redémarrer le conteneur", "ar": "إعادة تشغيل الحاوية", "pt": "Reiniciar contêiner", "de": "Container neu starten", "ja": "コンテナを再起動"},
    "docker-logs":   {"uk": "Логи контейнера (останні 50)", "en": "Container logs (last 50)", "zh": "容器日志（最近 50 条）", "hi": "कंटेनर लॉग (अंतिम 50)", "es": "Registros del contenedor (últimos 50)", "fr": "Journaux du conteneur (50 derniers)", "ar": "سجلات الحاوية (آخر 50)", "pt": "Logs do contêiner (últimos 50)", "de": "Container-Logs (letzte 50)", "ja": "コンテナログ（直近50）"},
    "docker-stats":  {"uk": "docker stats (один знімок)", "en": "docker stats (one snapshot)", "zh": "docker stats（单次快照）", "hi": "docker stats (एक स्नैपशॉट)", "es": "docker stats (una instantánea)", "fr": "docker stats (un instantané)", "ar": "docker stats (لقطة واحدة)", "pt": "docker stats (um instantâneo)", "de": "docker stats (ein Schnappschuss)", "ja": "docker stats（1回のスナップショット）"},
    "journal":       {"uk": "journalctl юніта (останні 50)", "en": "Unit journalctl (last 50)", "zh": "单元 journalctl（最近 50 条）", "hi": "यूनिट का journalctl (अंतिम 50)", "es": "journalctl de la unidad (últimos 50)", "fr": "journalctl de l'unité (50 derniers)", "ar": "journalctl للوحدة (آخر 50)", "pt": "journalctl da unidade (últimos 50)", "de": "journalctl des Units (letzte 50)", "ja": "ユニットの journalctl（直近50）"},
    "journal-err":   {"uk": "Помилки юніта за добу", "en": "Unit errors in 24 h", "zh": "单元错误（24 小时内）", "hi": "24 घंटे में यूनिट की त्रुटियाँ", "es": "Errores de la unidad en 24 h", "fr": "Erreurs de l'unité sur 24 h", "ar": "أخطاء الوحدة خلال يوم", "pt": "Erros da unidade em 24 h", "de": "Unit-Fehler der letzten 24 Std.", "ja": "ユニットのエラー（24時間）"},
    "ip":            {"uk": "IP-адреси інтерфейсів", "en": "Interface IP addresses", "zh": "接口的 IP 地址", "hi": "इंटरफ़ेस के IP पते", "es": "Direcciones IP de las interfaces", "fr": "Adresses IP des interfaces", "ar": "عناوين IP للواجهات", "pt": "Endereços IP das interfaces", "de": "IP-Adressen der Schnittstellen", "ja": "インターフェースの IP アドレス"},
    "ping-gw":       {"uk": "Пінг шлюзу (3 пакети)", "en": "Gateway ping (3 packets)", "zh": "网关 ping（3 个包）", "hi": "गेटवे पिंग (3 पैकेट)", "es": "Ping a la pasarela (3 paquetes)", "fr": "Ping de la passerelle (3 paquets)", "ar": "فحص ping للبوابة (3 حزم)", "pt": "Ping ao gateway (3 pacotes)", "de": "Gateway-Ping (3 Pakete)", "ja": "ゲートウェイへの ping（3パケット）"},
    "panel-log":     {"uk": "Лог панелі (хвіст)", "en": "Panel log (tail)", "zh": "面板日志（末尾）", "hi": "पैनल लॉग (अंतिम भाग)", "es": "Registro del panel (final)", "fr": "Journal du panneau (fin)", "ar": "سجل اللوحة (النهاية)", "pt": "Log do painel (final)", "de": "Panel-Log (Ende)", "ja": "パネルログ（末尾）"},
    "who":           {"uk": "Хто в системі / останні входи", "en": "Who is on the system / recent logins", "zh": "谁在系统上 / 最近的登录", "hi": "सिस्टम पर कौन / हाल के लॉगिन", "es": "Quién está en el sistema / últimos accesos", "fr": "Qui est sur le système / dernières connexions", "ar": "من على النظام / آخر عمليات الدخول", "pt": "Quem está no sistema / acessos recentes", "de": "Wer am System ist / letzte Anmeldungen", "ja": "システムの利用者 / 最近のログイン"},
    "in_container":  {"uk": "імʼя контейнера", "en": "container name", "zh": "容器名称", "hi": "कंटेनर का नाम", "es": "nombre del contenedor", "fr": "nom du conteneur", "ar": "اسم الحاوية", "pt": "nome do contêiner", "de": "Containername", "ja": "コンテナ名"},
    "in_unit":       {"uk": "імʼя юніта", "en": "unit name", "zh": "单元名称", "hi": "यूनिट का नाम", "es": "nombre de la unidad", "fr": "nom de l'unité", "ar": "اسم الوحدة", "pt": "nome da unidade", "de": "Unit-Name", "ja": "ユニット名"},
    "in_unit_ex":    {"uk": "імʼя юніта, напр. ollama", "en": "unit name, e.g. ollama", "zh": "单元名称，例如 ollama", "hi": "यूनिट का नाम, जैसे ollama", "es": "nombre de la unidad, p. ej. ollama", "fr": "nom de l'unité, ex. ollama", "ar": "اسم الوحدة، مثل ollama", "pt": "nome da unidade, ex.: ollama", "de": "Unit-Name, z. B. ollama", "ja": "ユニット名（例: ollama）"},
    "run_btn":       {"uk": "Виконати", "en": "Run", "zh": "执行", "hi": "चलाएँ", "es": "Ejecutar", "fr": "Exécuter", "ar": "تشغيل", "pt": "Executar", "de": "Ausführen", "ja": "実行"},
    "danger":        {"uk": "(обережно)", "en": "(be careful)", "zh": "（小心）", "hi": "(सावधानी)", "es": "(cuidado)", "fr": "(attention)", "ar": "(بحذر)", "pt": "(cuidado)", "de": "(Vorsicht)", "ja": "（注意）"},
    "result_h2":     {"uk": "Результат", "en": "Result", "zh": "结果", "hi": "परिणाम", "es": "Resultado", "fr": "Résultat", "ar": "النتيجة", "pt": "Resultado", "de": "Ergebnis", "ja": "結果"},
    "ok_badge":      {"uk": "успішно", "en": "success", "zh": "成功", "hi": "सफल", "es": "éxito", "fr": "succès", "ar": "بنجاح", "pt": "com sucesso", "de": "erfolgreich", "ja": "成功"},
    "err_badge":     {"uk": "помилка", "en": "error", "zh": "错误", "hi": "त्रुटि", "es": "error", "fr": "erreur", "ar": "خطأ", "pt": "erro", "de": "Fehler", "ja": "エラー"},
    "quick_h2":      {"uk": "Швидкі команди", "en": "Quick commands", "zh": "快速命令", "hi": "त्वरित कमांड", "es": "Comandos rápidos", "fr": "Commandes rapides", "ar": "أوامر سريعة", "pt": "Comandos rápidos", "de": "Schnellbefehle", "ja": "クイックコマンド"},
    "history_h2":    {"uk": "Історія", "en": "History", "zh": "历史", "hi": "इतिहास", "es": "Historial", "fr": "Historique", "ar": "السجل", "pt": "Histórico", "de": "Verlauf", "ja": "履歴"},
    "history_last":  {"uk": "(останні 15)", "en": "(last 15)", "zh": "（最近 15 条）", "hi": "(अंतिम 15)", "es": "(últimos 15)", "fr": "(15 derniers)", "ar": "(آخر 15)", "pt": "(últimos 15)", "de": "(letzte 15)", "ja": "（直近15件）"},
    "empty_hist":    {"uk": "Ще нічого не виконували.", "en": "Nothing has been run yet.", "zh": "还没有执行过任何命令。", "hi": "अभी कुछ भी नहीं चलाया गया।", "es": "Todavía no se ha ejecutado nada.", "fr": "Rien n'a encore été exécuté.", "ar": "لم يُنفَّذ أي شيء بعد.", "pt": "Nada foi executado ainda.", "de": "Noch nichts ausgeführt.", "ja": "まだ何も実行していません。"},
    "note_bad":      {"uk": "Такої команди немає.", "en": "No such command.", "zh": "没有这样的命令。", "hi": "ऐसी कोई कमांड नहीं।", "es": "No existe ese comando.", "fr": "Une telle commande n'existe pas.", "ar": "لا يوجد أمر كهذا.", "pt": "Esse comando não existe.", "de": "Diesen Befehl gibt es nicht.", "ja": "そのようなコマンドはありません。"},
    "no_shell":      {"uk": "Швидкі команди потребують bash (Linux/macOS) або PowerShell (Windows).", "en": "Quick commands require bash (Linux/macOS) or PowerShell (Windows).", "zh": "快速命令需要 bash（Linux/macOS）或 PowerShell（Windows）。", "hi": "त्वरित कमांड को bash (Linux/macOS) या PowerShell (Windows) चाहिए।", "es": "Los comandos rápidos requieren bash (Linux/macOS) o PowerShell (Windows).", "fr": "Les commandes rapides exigent bash (Linux/macOS) ou PowerShell (Windows).", "ar": "الأوامر السريعة تتطلب bash (Linux/macOS) أو PowerShell (Windows).", "pt": "Os comandos rápidos exigem bash (Linux/macOS) ou PowerShell (Windows).", "de": "Schnellbefehle benötigen bash (Linux/macOS) oder PowerShell (Windows).", "ja": "クイックコマンドには bash（Linux/macOS）または PowerShell（Windows）が必要です。"},
    "empty_out":     {"uk": "(порожній вивід)", "en": "(no output)", "zh": "（无输出）", "hi": "(कोई आउटपुट नहीं)", "es": "(sin salida)", "fr": "(aucune sortie)", "ar": "(لا مخرجات)", "pt": "(sem saída)", "de": "(keine Ausgabe)", "ja": "（出力なし）"},
    "timeout":       {"uk": "таймаут {t} с", "en": "timeout {t} s", "zh": "超时 {t} 秒", "hi": "टाइमआउट {t} सेकंड", "es": "tiempo agotado {t} s", "fr": "délai dépassé {t} s", "ar": "انتهت المهلة {t} ث", "pt": "tempo esgotado {t} s", "de": "Timeout {t} s", "ja": "タイムアウト {t} 秒"},
})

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
    # назви команд і підказки — ключі console.* (реєстрація вище);
    # cmd/cmd_win — НЕ перекладаються (рядки shell)
    "overview":    {"cmd": "uptime && free -h | head -2 && df -h / | tail -1",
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
    "top-cpu":     {"cmd": "ps aux --sort=-%cpu | head -12",
                    "cmd_win": "Get-Process | Sort-Object CPU -Descending | "
                               "Select-Object -First 12 Name,Id,CPU | Format-Table -AutoSize",
                    "args": []},
    "top-mem":     {"cmd": "ps aux --sort=-%mem | head -12",
                    "cmd_win": "Get-Process | Sort-Object WorkingSet64 -Descending | "
                               "Select-Object -First 12 Name,Id,"
                               "@{n='MemMB';e={[math]::Round($_.WorkingSet64/1MB)}} | "
                               "Format-Table -AutoSize",
                    "args": []},
    "gpu":         {"argv": ["nvidia-smi"], "args": []},
    "ports":       {"cmd": "ss -tlnp | head -25",
                    "cmd_win": "Get-NetTCPConnection -State Listen | "
                               "Select-Object -First 25 LocalAddress,LocalPort,OwningProcess | "
                               "Format-Table -AutoSize",
                    "args": []},
    # --- docker ---
    "docker-ps":   {"argv": ["docker", "ps",
                    "--format", "{{.Names}} | {{.Status}} | {{.Image}}"], "args": []},
    "docker-restart": {"argv": ["docker", "restart", "{x}"],
                    "args": ["x"], "validate": {"x": _docker_name},
                    "input": {"x": "in_container"}, "danger": True},
    "docker-logs": {"argv": ["docker", "logs",
                    "--tail", "50", "{x}"], "args": ["x"],
                    "validate": {"x": _docker_name},
                    "input": {"x": "in_container"}},
    "docker-stats": {"argv": ["docker", "stats",
                    "--no-stream"], "args": []},
    # --- сервіси ---
    "journal":     {"argv": ["journalctl",
                    "-u", "{x}", "-n", "50", "--no-pager"], "args": ["x"],
                    "validate": {"x": _svc_name},
                    "input": {"x": "in_unit_ex"}},
    "journal-err": {"argv": ["journalctl", "-u", "{x}",
                    "--since", "-1day", "-p", "err", "--no-pager", "-n", "60"],
                    "args": ["x"], "validate": {"x": _svc_name},
                    "input": {"x": "in_unit"}},
    # --- мережа ---
    "ip":          {"cmd": "ip -brief addr",
                    "cmd_win": "Get-NetIPAddress -AddressFamily IPv4 | "
                               "Select-Object InterfaceAlias,IPAddress | Format-Table -AutoSize",
                    "args": []},
    "ping-gw":     {"argv": ["ping", "-c", "3", "-W", "2",
                    "8.8.8.8"], "argv_win": ["ping", "-n", "3", "-w", "2000", "8.8.8.8"],
                    "args": []},
    # --- панель ---
    "panel-log":   {"cmd": "tail -30 ~/localhub/panel.log",
                    "cmd_win": "if (Test-Path (Join-Path $HOME 'localhub/panel.log')) "
                               "{ Get-Content (Join-Path $HOME 'localhub/panel.log') -Tail 30 } "
                               "else { 'лог панелі не знайдено' }",
                    "args": []},
    "who":         {"cmd": "who -a | head -10 && last -8 -w",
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
        return out.returncode == 0, text[:OUT_CAP] or _i18n.tr("console.empty_out")
    except subprocess.TimeoutExpired:
        return False, _i18n.tr("console.timeout").format(t=TIMEOUT)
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
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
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
                hk = spec.get("input", {}).get(a, "")
                missing = tr("console." + hk) if hk else a
                break
            argv[argv.index("{%s}" % a)] = val
        if missing:
            return RedirectResponse(
                "/console?note=need&key=" + key + "&prompt=" + _q(missing), 303)
        ok, out = _run(key, argv)
        _add_history(key, (x or "").strip() if spec["args"] else "", ok, out)
        audit("console_run", f"{key} {' '.join(argv[2:])[:60]}: {'ok' if ok else 'fail'}")
        cls = "ok" if ok else "err"
        result = (f"<h2>{tr('console.result_h2')}</h2><div class='card'>"
                  f"<div style='margin-bottom:6px'><span class='badge {cls}'>"
                  f"{tr('console.ok_badge') if ok else tr('console.err_badge')}</span> "
                  f"<code>{e(' '.join(argv))}</code></div>"
                  f"<pre style='max-height:420px;overflow:auto'>{e(out)}</pre></div>")
    hist = ""
    for line in reversed(_history()[-15:]):
        import json as _j
        try:
            d = _j.loads(line)
        except Exception:
            continue
        cmd = d.get("cmd", "?")
        lbl = tr("console." + cmd) if cmd in ALLOWED else cmd
        hist += (f"<div class='kv'><span>{e(lbl)}"
                 + (f" <span class='mut'>[{e(str(d.get('arg', '')))}]</span>" if d.get("arg") else "")
                 + f"</span><span class='badge {'ok' if d.get('ok') else 'bad'}'>"
                   f"{'ok' if d.get('ok') else 'fail'}</span></div>")
    cards = ""
    for k, s in ALLOWED.items():
        arg_btn = ""
        if s.get("input"):
            xs = ",".join(tr("console." + v) for v in s["input"].values())
            arg_btn = (f"<form class='inline' method='get' action='/console' "
                       f"onsubmit=\"return true\">"
                       f"<input type='hidden' name='key' value='{k}'>"
                       f"<input name='x' placeholder='{e(xs)}' "
                       f"style='width:170px;display:inline-block;margin-right:6px'>"
                       f"<button class='gray' style='padding:5px 10px'>{tr('console.run_btn')}</button></form>")
        else:
            arg_btn = (f"<form class='inline' method='get' action='/console'>"
                       f"<input type='hidden' name='key' value='{k}'>"
                       f"<button class='gray' style='padding:5px 10px'>{tr('console.run_btn')}</button></form>")
        tip = (" " + tr("console.danger")) if s.get("danger") else ""
        cards += (f"<div class='card stat' style='min-width:270px'><b>{e(tr('console.' + k))}{tip}</b>"
                  f"<div style='margin-top:8px'>{arg_btn}</div></div>")
    note_html = {"bad": f"<div class='top-note'>{e(tr('console.note_bad'))}</div>"}.get(note, "")
    if not _HAS_SHELL:
        # немає ані bash (Linux/macOS), ані Windows — попереджаємо одразу
        note_html += f"<div class='top-note'>{e(tr('console.no_shell'))}</div>"
    body = f"""
{head(tr('page.console_title'), tr('page.console_sub'))}
{note_html}
<h2>{tr('console.quick_h2')}</h2>
<div class='row'>{cards}</div>
<h2>{tr('console.history_h2')} <span class='mut' style='font-size:12px'>{tr('console.history_last')}</span></h2>
<div class='card'>{hist or ("<span class='mut'>" + e(tr('console.empty_hist')) + "</span>")}</div>
{result}"""
    return page(tr('page.console'), body, active="/console")


def _q(s):
    from urllib.parse import quote
    return quote(s)
