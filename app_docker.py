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
import time

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from urllib.parse import quote
from common import DOCKER_WHITELIST, HOST_IP, audit, e, head, page, run_cmd, session_ok, set_ip

router = APIRouter()
PANEL_PORT = 8090
NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,60}$")
# короткий кеш read-викликів docker CLI для сторінки /docker (TTL у секундах)
DOCKER_CACHE_TTL = 15
_DCAP: dict = {}

# ключі інтерфейсу модуля (10 мов; uk — дослівні рядки з попереднього коду)
_i18n.register("docker", {
    "badge_service":  {"uk": "сервіс", "en": "service", "zh": "服务", "hi": "सेवा", "es": "servicio", "fr": "service", "ar": "خدمة", "pt": "serviço", "de": "Dienst", "ja": "サービス"},
    "logs_btn":       {"uk": "Логи", "en": "Logs", "zh": "日志", "hi": "लॉग", "es": "Registros", "fr": "Journaux", "ar": "السجلات", "pt": "Logs", "de": "Logs", "ja": "ログ"},
    "tip_stop":       {"uk": "Зупинити", "en": "Stop", "zh": "停止", "hi": "रोकें", "es": "Detener", "fr": "Arrêter", "ar": "إيقاف", "pt": "Parar", "de": "Anhalten", "ja": "停止"},
    "tip_start":      {"uk": "Запустити", "en": "Start", "zh": "启动", "hi": "शुरू करें", "es": "Iniciar", "fr": "Démarrer", "ar": "تشغيل", "pt": "Iniciar", "de": "Starten", "ja": "起動"},
    "tip_logs":       {"uk": "Логи (останні 80)", "en": "Logs (last 80)", "zh": "日志（最近 80 行）", "hi": "लॉग (अंतिम 80)", "es": "Registros (últimos 80)", "fr": "Journaux (80 derniers)", "ar": "السجلات (آخر 80)", "pt": "Logs (últimas 80)", "de": "Logs (letzte 80)", "ja": "ログ（直近80）"},
    "unavailable":    {"uk": "docker недоступний", "en": "docker unavailable", "zh": "docker 不可用", "hi": "docker अनुपलब्ध", "es": "docker no disponible", "fr": "docker indisponible", "ar": "docker غير متاح", "pt": "docker indisponível", "de": "docker nicht verfügbar", "ja": "docker 利用不可"},
    "unavailable_out":{"uk": "docker недоступний: {out}", "en": "docker unavailable: {out}", "zh": "docker 不可用：{out}", "hi": "docker अनुपलब्ध: {out}", "es": "docker no disponible: {out}", "fr": "docker indisponible : {out}", "ar": "docker غير متاح: {out}", "pt": "docker indisponível: {out}", "de": "docker nicht verfügbar: {out}", "ja": "docker 利用不可: {out}"},
    "no_images":      {"uk": "Немає образів", "en": "No images", "zh": "没有镜像", "hi": "कोई इमेज नहीं", "es": "No hay imágenes", "fr": "Aucune image", "ar": "لا توجد صور", "pt": "Sem imagens", "de": "Keine Images", "ja": "イメージがありません"},
    "not_found":      {"uk": "не знайдено", "en": "not found", "zh": "未找到", "hi": "नहीं मिला", "es": "no encontrado", "fr": "introuvable", "ar": "غير موجود", "pt": "não encontrado", "de": "nicht gefunden", "ja": "見つかりません"},
    "none_rules":     {"uk": "немає", "en": "none", "zh": "无", "hi": "कोई नहीं", "es": "ninguno", "fr": "aucun", "ar": "لا شيء", "pt": "nenhum", "de": "keine", "ja": "なし"},
    "save_hint":      {"uk": "auto-persist: додай у /etc/iptables/rules.v4 (iptables-persistent) або netfilter-persistent save", "en": "auto-persist: add to /etc/iptables/rules.v4 (iptables-persistent) or run netfilter-persistent save", "zh": "auto-persist：添加到 /etc/iptables/rules.v4（iptables-persistent）或执行 netfilter-persistent save", "hi": "auto-persist: /etc/iptables/rules.v4 में जोड़ें (iptables-persistent) या netfilter-persistent save चलाएँ", "es": "auto-persist: añade a /etc/iptables/rules.v4 (iptables-persistent) o ejecuta netfilter-persistent save", "fr": "auto-persist : ajoutez dans /etc/iptables/rules.v4 (iptables-persistent) ou lancez netfilter-persistent save", "ar": "auto-persist: أضِف إلى /etc/iptables/rules.v4 (iptables-persistent) أو نفّذ netfilter-persistent save", "pt": "auto-persist: adicione em /etc/iptables/rules.v4 (iptables-persistent) ou execute netfilter-persistent save", "de": "auto-persist: in /etc/iptables/rules.v4 ergänzen (iptables-persistent) oder netfilter-persistent save ausführen", "ja": "auto-persist: /etc/iptables/rules.v4 に追加（iptables-persistent）、または netfilter-persistent save を実行"},
    "note_restart":   {"uk": "Контейнер перезапущено.", "en": "Container restarted.", "zh": "容器已重启。", "hi": "कंटेनर पुनरारंभ हुआ।", "es": "Contenedor reiniciado.", "fr": "Conteneur redémarré.", "ar": "تمت إعادة تشغيل الحاوية.", "pt": "Contêiner reiniciado.", "de": "Container neu gestartet.", "ja": "コンテナを再起動しました。"},
    "note_stopped":   {"uk": "Контейнер зупинено.", "en": "Container stopped.", "zh": "容器已停止。", "hi": "कंटेनर रुक गया।", "es": "Contenedor detenido.", "fr": "Conteneur arrêté.", "ar": "تم إيقاف الحاوية.", "pt": "Contêiner parado.", "de": "Container gestoppt.", "ja": "コンテナを停止しました。"},
    "note_started":   {"uk": "Контейнер запущено.", "en": "Container started.", "zh": "容器已启动。", "hi": "कंटेनर शुरू हुआ।", "es": "Contenedor iniciado.", "fr": "Conteneur démarré.", "ar": "تم تشغيل الحاوية.", "pt": "Contêiner iniciado.", "de": "Container gestartet.", "ja": "コンテナを起動しました。"},
    "note_isol_ok":   {"uk": "Правило ізоляції застосовано (до ребуту).", "en": "Isolation rule applied (until reboot).", "zh": "隔离规则已应用（重启前有效）。", "hi": "आइसोलेशन नियम लागू हुआ (रीबूट तक)।", "es": "Regla de aislamiento aplicada (hasta el reinicio).", "fr": "Règle d'isolation appliquée (jusqu'au redémarrage).", "ar": "تم تطبيق قاعدة العزل (حتى إعادة التشغيل).", "pt": "Regra de isolamento aplicada (até a reinicialização).", "de": "Isolationsregel angewendet (bis zum Neustart).", "ja": "分離ルールを適用しました（再起動まで有効）。"},
    "note_isol_err":  {"uk": "Не вдалося застосувати правило (потрібен root: sudo або CAP_NET_ADMIN).", "en": "Could not apply the rule (root required: sudo or CAP_NET_ADMIN).", "zh": "未能应用规则（需要 root：sudo 或 CAP_NET_ADMIN）。", "hi": "नियम लागू नहीं हो सका (root चाहिए: sudo या CAP_NET_ADMIN)।", "es": "No se pudo aplicar la regla (se requiere root: sudo o CAP_NET_ADMIN).", "fr": "Impossible d'appliquer la règle (root requis : sudo ou CAP_NET_ADMIN).", "ar": "تعذر تطبيق القاعدة (يلزم root: sudo أو CAP_NET_ADMIN).", "pt": "Não foi possível aplicar a regra (requer root: sudo ou CAP_NET_ADMIN).", "de": "Regel konnte nicht angewendet werden (root nötig: sudo oder CAP_NET_ADMIN).", "ja": "ルールを適用できませんでした（root が必要：sudo または CAP_NET_ADMIN）。"},
    "note_act_err":   {"uk": "Операція «{v}» не виконана.", "en": "Operation “{v}” failed.", "zh": "操作“{v}”未执行。", "hi": "ऑपरेशन “{v}” विफल रहा।", "es": "La operación «{v}» falló.", "fr": "L'opération « {v} » a échoué.", "ar": "فشلت العملية «{v}».", "pt": "A operação «{v}» falhou.", "de": "Aktion „{v}“ fehlgeschlagen.", "ja": "操作「{v}」に失敗しました。"},
    "note_invalid":   {"uk": "Некоректне ім'я контейнера.", "en": "Invalid container name.", "zh": "容器名称无效。", "hi": "अमान्य कंटेनर नाम।", "es": "Nombre de contenedor no válido.", "fr": "Nom de conteneur invalide.", "ar": "اسم الحاوية غير صالح.", "pt": "Nome de contêiner inválido.", "de": "Ungültiger Containername.", "ja": "コンテナ名が無効です。"},
    "isol_title":     {"uk": "Ізоляція панелі від контейнерів", "en": "Panel isolation from containers", "zh": "面板与容器的隔离", "hi": "कंटेनरों से पैनल का आइसोलेशन", "es": "Aislamiento del panel de los contenedores", "fr": "Isolation du panneau vis-à-vis des conteneurs", "ar": "عزل اللوحة عن الحاويات", "pt": "Isolamento do painel dos contêineres", "de": "Isolierung des Panels von Containern", "ja": "パネルとコンテナの分離"},
    "isol_panel":     {"uk": "Панель: {ip}:{port}. Docker-підмережі: ", "en": "Panel: {ip}:{port}. Docker subnets: ", "zh": "面板：{ip}:{port}。Docker 子网：", "hi": "पैनल: {ip}:{port}. Docker सबनेट: ", "es": "Panel: {ip}:{port}. Subredes Docker: ", "fr": "Panneau : {ip}:{port}. Sous-réseaux Docker : ", "ar": "اللوحة: {ip}:{port}. شبكات Docker الفرعية: ", "pt": "Painel: {ip}:{port}. Sub-redes Docker: ", "de": "Panel: {ip}:{port}. Docker-Subnetze: ", "ja": "パネル: {ip}:{port}。Dockerサブネット: "},
    "isol_state":     {"uk": "Стан правила DOCKER-USER:", "en": "DOCKER-USER rule state:", "zh": "DOCKER-USER 规则状态：", "hi": "DOCKER-USER नियम की स्थिति:", "es": "Estado de la regla DOCKER-USER:", "fr": "État de la règle DOCKER-USER :", "ar": "حالة قاعدة DOCKER-USER:", "pt": "Estado da regra DOCKER-USER:", "de": "Status der DOCKER-USER-Regel:", "ja": "DOCKER-USERルールの状態:"},
    "isol_btn_check": {"uk": "Перевірити/додати правило", "en": "Check/add rule", "zh": "检查/添加规则", "hi": "नियम जाँचें/जोड़ें", "es": "Comprobar/añadir regla", "fr": "Vérifier/ajouter la règle", "ar": "تحقق/أضف القاعدة", "pt": "Verificar/adicionar regra", "de": "Regel prüfen/hinzufügen", "ja": "ルールを確認/追加"},
    "isol_btn_add":   {"uk": "Додати відсутні підмережі", "en": "Add missing subnets", "zh": "添加缺失的子网", "hi": "गायब सबनेट जोड़ें", "es": "Añadir subredes faltantes", "fr": "Ajouter les sous-réseaux manquants", "ar": "أضف الشبكات الفرعية الناقصة", "pt": "Adicionar sub-redes ausentes", "de": "Fehlende Subnetze hinzufügen", "ja": "不足するサブネットを追加"},
    "isol_reboot":    {"uk": "Правило живе до ребуту; ", "en": "The rule lives until reboot; ", "zh": "规则重启后失效；", "hi": "नियम रीबूट तक रहता है; ", "es": "La regla vive hasta el reinicio; ", "fr": "La règle vit jusqu'au redémarrage ; ", "ar": "القاعدة تعمل حتى إعادة التشغيل؛ ", "pt": "A regra vive até a reinicialização; ", "de": "Die Regel gilt bis zum Neustart; ", "ja": "ルールは再起動まで有効；"},
    "h_containers":   {"uk": "Контейнери (всі)", "en": "Containers (all)", "zh": "容器（全部）", "hi": "कंटेनर (सभी)", "es": "Contenedores (todos)", "fr": "Conteneurs (tous)", "ar": "الحاويات (الكل)", "pt": "Contêineres (todos)", "de": "Container (alle)", "ja": "コンテナ（すべて）"},
    "h_images":       {"uk": "Образи", "en": "Images", "zh": "镜像", "hi": "इमेज", "es": "Imágenes", "fr": "Images", "ar": "الصور", "pt": "Imagens", "de": "Images", "ja": "イメージ"},
    "h_volumes":      {"uk": "Томи", "en": "Volumes", "zh": "卷", "hi": "वॉल्यूम", "es": "Volúmenes", "fr": "Volumes", "ar": "الأحجام", "pt": "Volumes", "de": "Volumes", "ja": "ボリューム"},
    "th_name":        {"uk": "Імʼя", "en": "Name", "zh": "名称", "hi": "नाम", "es": "Nombre", "fr": "Nom", "ar": "الاسم", "pt": "Nome", "de": "Name", "ja": "名前"},
    "th_image":       {"uk": "Образ", "en": "Image", "zh": "镜像", "hi": "इमेज", "es": "Imagen", "fr": "Image", "ar": "الصورة", "pt": "Imagem", "de": "Image", "ja": "イメージ"},
    "th_size":        {"uk": "Розмір", "en": "Size", "zh": "大小", "hi": "आकार", "es": "Tamaño", "fr": "Taille", "ar": "الحجم", "pt": "Tamanho", "de": "Größe", "ja": "サイズ"},
    "th_id":          {"uk": "ID", "en": "ID", "zh": "ID", "hi": "ID", "es": "ID", "fr": "ID", "ar": "ID", "pt": "ID", "de": "ID", "ja": "ID"},
    "back":           {"uk": "До Docker", "en": "Back to Docker", "zh": "返回 Docker", "hi": "Docker पर वापस", "es": "Volver a Docker", "fr": "Retour à Docker", "ar": "العودة إلى Docker", "pt": "Voltar ao Docker", "de": "Zurück zu Docker", "ja": "Docker に戻る"},
    "logs_err":       {"uk": "помилка: {err}", "en": "error: {err}", "zh": "错误：{err}", "hi": "त्रुटि: {err}", "es": "error: {err}", "fr": "erreur : {err}", "ar": "خطأ: {err}", "pt": "erro: {err}", "de": "Fehler: {err}", "ja": "エラー: {err}"},
})


def _docker(argv: list, timeout=25, ttl=0) -> tuple[bool, str]:
    """Виклик docker CLI. ttl>0 — короткий кеш для read-only викликів
    (сторінка /docker раніше робила 6+ subprocess-викликів за запит)."""
    key = tuple(argv)
    now = time.monotonic()
    if ttl:
        hit = _DCAP.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1], hit[2]
    try:
        r = subprocess.run(["docker"] + argv, capture_output=True, text=True,
                           timeout=timeout, errors="replace")
        res = (r.returncode == 0, ((r.stdout or "") + (r.stderr or "")).strip())
    except Exception as ex:
        res = (False, str(ex)[:200])
    if ttl:
        _DCAP[key] = (now, res[0], res[1])
    return res


def containers_with_ports() -> list:
    """(ім'я, перший хост-порт) запущених контейнерів — з docker ps (кеш)."""
    ok, out = _docker(["ps", "--format", "{{.Names}}|{{.Ports}}"], ttl=DOCKER_CACHE_TTL)
    res = []
    if ok:
        for line in out.splitlines():
            if "|" not in line:
                continue
            name, ports = line.split("|", 1)
            m = re.search(r":(\d+)->", ports)
            res.append((name.strip(), m.group(1) if m else ""))
    return res


def _isol_rule_cidrs() -> list:
    """Підмережі docker-мереж (bridge по замовчуванню + custom)."""
    ok, out = _docker(["network", "ls", "--format", "{{.Name}}"], ttl=DOCKER_CACHE_TTL)
    cidrs = []
    if ok:
        for net in [l.strip() for l in out.splitlines() if l.strip()]:
            if net in ("host", "none"):
                continue
            _ok2, out2 = _docker(["network", "inspect", "--format",
                                  "{{range .IPAM.Config}}{{.Subnet}} {{end}}", net],
                                 ttl=DOCKER_CACHE_TTL)
            if _ok2:
                cidrs += [c for c in out2.split() if c]
    return sorted(set(cidrs))


def _isol_state() -> dict:
    ok, out = _docker(["ps", "--format", "{{.Names}}"], ttl=DOCKER_CACHE_TTL)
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
def docker_page(req: Request, note: str = "", v: str = "", d: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    # --- контейнери: ВСІ (docker ps -a) ---
    ok, out = _docker(["ps", "-a", "--format",
                       "{{.Names}}|{{.State}}|{{.Status}}|{{.Image}}"],
                      ttl=DOCKER_CACHE_TTL)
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
            mark = f" <span class='badge'>{e(_i18n.tr('docker.badge_service'))}</span>" if in_wl else ""
            acts = ""
            # рестарт: для всіх, крім критичних системних (dockge сам не чіпаємо?
            # ні — dockge теж можна, це зворотний звʼязок веб-панелі)
            acts += ("<form class='inline' method='post' action='/docker/restart'>"
                     f"<input type='hidden' name='name' value='{e(n)}'>"
                     f"<button class='gray' title='{e(_i18n.tr('ui.restart'))}'>{e(_i18n.tr('ui.restart'))}</button></form>")
            if running:
                acts += ("<form class='inline' method='post' action='/docker/stop'>"
                         f"<input type='hidden' name='name' value='{e(n)}'>"
                         f"<button class='gray' title='{e(_i18n.tr('docker.tip_stop'))}'>{e(_i18n.tr('ui.stop'))}</button></form>")
            else:
                acts += ("<form class='inline' method='post' action='/docker/start'>"
                         f"<input type='hidden' name='name' value='{e(n)}'>"
                         f"<button class='gray' title='{e(_i18n.tr('docker.tip_start'))}'>{e(_i18n.tr('ui.start'))}</button></form>")
            acts += ("<form class='inline' method='get' action='/docker/logs'>"
                     f"<input type='hidden' name='name' value='{e(n)}'>"
                     f"<button class='gray' title='{e(_i18n.tr('docker.tip_logs'))}'>{e(_i18n.tr('docker.logs_btn'))}</button></form>")
            crows += (f"<tr><td>{dot}<b>{e(n)}</b>{mark}</td><td>{e(status)}</td>"
                      f"<td class='mut'>{e(image[:42])}</td><td>{acts}</td></tr>")
    else:
        crows = f"<tr><td colspan='4' class='mut'>{_i18n.tr('docker.unavailable_out').format(out=e(out[:80]))}</td></tr>"

    # --- образи ---
    oki, outi = _docker(["images", "--format", "{{.Repository}}:{{.Tag}}|{{.Size}}|{{.ID}}"],
                        ttl=DOCKER_CACHE_TTL)
    irows = ""
    if oki:
        imgs = [l for l in outi.splitlines() if "|" in l]
        for line in imgs:
            rep, size, iid = line.split("|", 2)
            irows += f"<tr><td>{e(rep)}</td><td class='mut'>{e(size)}</td><td class='mut'>{e(iid[:12])}</td></tr>"
        if not imgs:
            irows = f"<tr><td colspan='3' class='mut'>{e(_i18n.tr('docker.no_images'))}</td></tr>"
    else:
        irows = f"<tr><td colspan='3' class='mut'>{e(_i18n.tr('docker.unavailable'))}</td></tr>"

    # --- томи ---
    okv, outv = _docker(["volume", "ls", "--format", "{{.Name}}"], ttl=DOCKER_CACHE_TTL)
    vols = sorted(outv.splitlines()) if okv else []

    # --- мережі + ізоляція ---
    st = _isol_state()
    nro = ""
    for cidr in st["cidrs"]:
        nro += f"<li><code>{e(cidr)}</code></li>"
    if not nro:
        nro = f"<li class='mut'>{e(_i18n.tr('docker.not_found'))}</li>"
    rules_txt = "<br>".join(f"<code>{e(r.strip())}</code>" for r in st["rules"]) or f"<span class='mut'>{e(_i18n.tr('docker.none_rules'))}</span>"
    isol_active = bool(st["rules"])

    note_html = {"restart_ok": f"<div class='top-note ok'>{e(_i18n.tr('docker.note_restart'))}</div>",
                 "stopped": f"<div class='top-note ok'>{e(_i18n.tr('docker.note_stopped'))}</div>",
                 "started": f"<div class='top-note ok'>{e(_i18n.tr('docker.note_started'))}</div>",
                 "isol_ok": f"<div class='top-note ok'>{e(_i18n.tr('docker.note_isol_ok'))}</div>",
                 "isol_err": f"<div class='top-note err'>{e(_i18n.tr('docker.note_isol_err'))}</div>",
                 "act_invalid": f"<div class='top-note err'>{e(_i18n.tr('docker.note_invalid'))}</div>",
                 "act_err": f"<div class='top-note err'>{e((_i18n.tr('docker.note_act_err') or '').format(v=v))}"
                            f"<br><span class='mut'>{e(d)}</span></div>"}.get(note, "")

    btn_isol = (_i18n.tr('docker.isol_btn_check') if not isol_active
                else _i18n.tr('docker.isol_btn_add'))
    flash_isol = (f"<div class='card'><b>{e(_i18n.tr('docker.isol_title'))}</b><br>"
                  f"<span class='mut'>{_i18n.tr('docker.isol_panel').format(ip=e(HOST_IP), port=PANEL_PORT)}"
                  f"</span><ul style='margin:6px 0'>{nro}</ul>"
                  f"<span class='mut'>{e(_i18n.tr('docker.isol_state'))}</span> {rules_txt}<br>"
                  f"<form class='inline' method='post' action='/docker/isol'>"
                  f"<button>{e(btn_isol)}</button></form> "
                  f"<span class='mut'>{_i18n.tr('docker.isol_reboot')}{e(_i18n.tr('docker.save_hint'))}</span></div>")

    body = (head(_i18n.tr('page.docker_title'), _i18n.tr('page.docker_sub'))
            + note_html
            + flash_isol
            + f"<h2>{e(_i18n.tr('docker.h_containers'))}</h2>"
            + f"<div class='card'><table><tr><th>{e(_i18n.tr('docker.th_name'))}</th><th>{e(_i18n.tr('ui.status'))}</th><th>{e(_i18n.tr('docker.th_image'))}</th><th>{e(_i18n.tr('ui.actions'))}</th></tr>{crows}</table></div>"
            + f"<h2>{e(_i18n.tr('docker.h_images'))}</h2>"
            + f"<div class='card'><table><tr><th>{e(_i18n.tr('docker.th_image'))}</th><th>{e(_i18n.tr('docker.th_size'))}</th><th>{e(_i18n.tr('docker.th_id'))}</th></tr>{irows}</table></div>"
            + f"<h2>{e(_i18n.tr('docker.h_volumes'))}</h2>"
            + "<div class='card'><div class='kv'>" + e(", ".join(vols)) + "</div></div>")
    return page(_i18n.tr('page.docker'), body, "/docker")


def _act(req: Request, name: str, verb: str, redirect_note: str):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    if not NAME_RE.match(name or ""):
        audit("docker_reject", f"{verb}:{name[:40]}")
        return RedirectResponse("/docker?note=act_invalid", 303)
    _DCAP.clear()          # дія змінює стан контейнерів — кеш застаріває
    ok, out = _docker([verb, name], timeout=90)
    audit(f"docker_{verb}", f"{name}: {'ok' if ok else out[:80]}")
    if not ok:
        # чесний результат: помилка замість фальшивого success-note
        return RedirectResponse(
            f"/docker?note=act_err&v={quote(verb)}&d={quote(out[:120])}", 303)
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
    pre = e(out[:12000]) if ok else _i18n.tr('docker.logs_err').format(err=e(out[:200]))
    back = f"<p style='margin:0 0 10px'><a class='gray' style='display:inline-block;padding:8px 14px;border:1px solid #333b4c;border-radius:9px;text-decoration:none' href='/docker'>{e(_i18n.tr('docker.back'))}</a></p>"
    body = head(_i18n.tr('page.docker_logs_title').format(name=name), "") + back + f"<div class='card'><pre style='max-height:520px;overflow:auto'>{pre}</pre></div>"
    return page(_i18n.tr('page.docker_logs').format(name=name), body, "/docker")


@router.post("/docker/isol")
def docker_isol(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    ok, msg = _apply_isol()
    audit("docker_isol", f"{'ok' if ok else 'fail'}: {msg[:80]}")
    return RedirectResponse(f"/docker?note={'isol_ok' if ok else 'isol_err'}", 303)
