#!/usr/bin/env python3
"""LocalHub v2 — встановлення сервісів: docker-compose з файлу, за посиланням або з GitHub."""
import base64, io, json, re, shutil, subprocess, tarfile, urllib.request, zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DATA, audit, e, head, page, session_ok, set_ip

router = APIRouter()

INSTALLS_DIR = DATA / "installs"
INSTALLS_DIR.mkdir(parents=True, exist_ok=True)
INDEX_FILE = INSTALLS_DIR / "index.json"
from common import HOST_HOME  # база для infra-стеків (не репозиторій)
INFRA_DIR = HOST_HOME / "infra" / "installs"
MAX_UPLOAD = 5 * 2**20  # 5 МБ
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
REPO_RE = re.compile(r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")
COMPOSE_NAMES = {"compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml"}
UA = {"User-Agent": "LocalHub/2.0 (LAN panel)"}
STATUS_BADGE = {"deployed": "ok", "saved": "", "error": "bad"}
STATUS_TXT = {"deployed": "встановлено", "saved": "завантажено", "error": "помилка"}


# ---------- валідація compose ----------
def _vol_problems(doc):
    """Absolute host paths у volumes поза ~ — список порушень."""
    bad = []
    for sname, svc in (doc.get("services") or {}).items():
        if not isinstance(svc, dict):
            continue
        vols = svc.get("volumes") or []
        if not isinstance(vols, list):
            continue
        for vol in vols:
            if isinstance(vol, str):
                src = vol.split(":", 1)[0].strip()
            elif isinstance(vol, dict):
                src = str(vol.get("source", "") or "").strip()
            else:
                continue
            if not src.startswith("/") or src.startswith("~/"):
                continue
            bad.append(f"{sname}: {src}")
    return bad


def validate_compose(text):
    """(ok, message): валідація YAML compose + захист від небезпечних host-шляхів."""
    try:
        import yaml
    except ImportError:
        # PyYAML відсутній — простий regex-check наявності розділу services:
        if not re.search(r"(?m)^\s*services\s*:", text):
            return False, "PyYAML недоступний, у файлі не знайдено розділу 'services:'."
        return True, "PyYAML недоступний — виконано лише спрощену перевірку наявності 'services:'."
    try:
        doc = yaml.safe_load(text)
    except Exception as ex:
        return False, f"Помилка розбору YAML: {e(str(ex)[:200])}"
    if not isinstance(doc, dict):
        return False, "YAML має бути мапою (словником) верхнього рівня."
    svcs = doc.get("services")
    if not isinstance(svcs, dict) or not svcs:
        return False, "У compose-файлі немає розділу 'services' з сервісами."
    bad = _vol_problems(doc)
    if bad:
        return False, ("Заборонені абсолютні шляхи хоста поза ~ у volumes: "
                       + "; ".join(bad[:8])
                       + ". Використайте named volumes або шляхи під ~/.")
    return True, ""


def _compose_uses_volumes(text):
    """Чи оголошує compose томи (обережне видалення: з томами папку не чіпаємо)."""
    try:
        import yaml
        doc = yaml.safe_load(text)
    except Exception:
        doc = None
    if isinstance(doc, dict):
        if doc.get("volumes"):
            return True
        for svc in (doc.get("services") or {}).values():
            if isinstance(svc, dict) and svc.get("volumes"):
                return True
        return False
    return "volumes:" in text  # не вдалося розібрати — обережно вважаємо, що є


# ---------- індекс встановлень ----------
def _load_index():
    try:
        return json.loads(INDEX_FILE.read_text())
    except Exception:
        return []


def _save_index(lst):
    INDEX_FILE.write_text(json.dumps(lst, ensure_ascii=False, indent=1))


def _index_set(name, source, compose_path, status):
    lst = [x for x in _load_index() if x.get("name") != name]
    lst.append({"name": name, "source": source,
                "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "compose_path": str(compose_path), "status": status})
    _save_index(lst)


def _index_pop(name):
    _save_index([x for x in _load_index() if x.get("name") != name])


def _index_source(name, default="файл"):
    rec = next((x for x in _load_index() if x.get("name") == name), None)
    return (rec or {}).get("source") or default


# ---------- розгортання / видалення ----------
def _do_deploy(name, source):
    src = INSTALLS_DIR / name / "compose.yaml"
    if not src.is_file():
        return f"Для «{name}» немає збереженого compose.yaml."
    try:
        target = INFRA_DIR / name
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target / "compose.yaml")
        env_src = INSTALLS_DIR / name / ".env"
        if env_src.is_file():
            shutil.copyfile(env_src, target / ".env")
    except OSError as ex:
        audit("service_install_fail", f"{name}: {ex}")
        return f"Не вдалося підготувати {INFRA_DIR / name}: {ex}"
    try:
        p = subprocess.run(["docker", "compose", "-p", name, "-f", str(target / "compose.yaml"), "up", "-d"],
                           capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        audit("service_install_fail", f"{name}: timeout 300с")
        return "docker compose up перевищив таймаут 300 с."
    except FileNotFoundError:
        audit("service_install_fail", f"{name}: docker недоступний")
        return "Команда docker недоступна на сервері."
    out = ((p.stdout or "") + (p.stderr or "")).strip() or f"код виходу {p.returncode}"
    ok = p.returncode == 0
    audit("service_install" if ok else "service_install_fail", f"{name}: {out[-200:]}")
    _index_set(name, source, target / "compose.yaml", "deployed" if ok else "error")
    # пост-статус: що реально запустилося (контейнери проєкту + їх стани/порти)
    extra = ["", "Пост-перевірка:"]
    try:
        ps = subprocess.run(["docker", "compose", "-p", name, "ps", "--format",
                             "{{.Name}}|{{.State}}|{{.Status}}|{{.Publishers}}"],
                            capture_output=True, text=True, timeout=30)
        lines = [l for l in (ps.stdout or "").splitlines() if l.strip()]
        if lines:
            extra += [f"  {l}" for l in lines]
        else:
            extra.append("  контейнерів проєкту не видно — див. лог вище")
    except Exception as ex:
        extra.append(f"  пост-перевірка недоступна: {ex}")
    return out + "\n".join(extra)


def _do_remove(name):
    target = INFRA_DIR / name
    compose = target / "compose.yaml"
    if compose.is_file():
        try:
            p = subprocess.run(["docker", "compose", "-p", name, "-f", str(compose), "down"],
                               capture_output=True, text=True, timeout=180)
            out = ((p.stdout or "") + (p.stderr or "")).strip() or f"код виходу {p.returncode}"
        except Exception as ex:
            out = f"docker compose down: {ex}"
    else:
        out = "compose.yaml у ~/infra не знайдено — контейнери не зупиняли."
    keep = True
    if compose.is_file():
        keep = _compose_uses_volumes(compose.read_text(errors="replace"))
    if not keep:
        shutil.rmtree(target, ignore_errors=True)
        shutil.rmtree(INSTALLS_DIR / name, ignore_errors=True)
        out += " Папки видалено (томів у compose немає)."
    else:
        out += " Папку збережено: у compose є volumes (дані не чіпаємо; повне видалення — вручну)."
    _index_pop(name)
    audit("service_remove", f"{name}: {'з томами, папку збережено' if keep else 'повністю'}")
    return out


# ---------- завантаження URL ----------
def _fetch(url, timeout=30, limit=MAX_UPLOAD):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = resp.headers.get("Content-Type", "")
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"відповідь більша за {MAX_UPLOAD // 2**20} МБ")
    return data, ctype


def _render(req, note=""):
    return page("Встановлення сервісів", _install_body(note), active="/install")


# ---------- сторінка /install ----------
def _install_body(note=""):
    idx = {x.get("name"): x for x in _load_index()}
    saved = sorted(p.parent.name for p in INSTALLS_DIR.glob("*/compose.yaml"))
    names = sorted(set(saved) | set(idx), key=str.lower)
    rows = ""
    for name in names:
        rec = idx.get(name) or {}
        status = rec.get("status") or "saved"
        source = rec.get("source") or "файл"
        date = (rec.get("date") or "")[:19].replace("T", " ")
        path = rec.get("compose_path") or str(INSTALLS_DIR / name / "compose.yaml")
        if status != "deployed":
            acts = (f"<form class='inline' method='post' action='/install/deploy'>"
                    f"<input type='hidden' name='name' value='{e(name)}'>"
                    f"<button data-tip='docker compose up -d у ~/infra/installs/{e(name)}'>Встановити</button></form> ")
        else:
            acts = (f"<form class='inline' method='post' action='/install/redeploy'>"
                    f"<input type='hidden' name='name' value='{e(name)}'>"
                    f"<button class='gray' data-tip='Повторний docker compose up -d'>Перевстановити</button></form> ")
        acts += (f"<form class='inline' method='post' action='/install/remove'>"
                 f"<input type='hidden' name='name' value='{e(name)}'>"
                 f"<button class='danger' data-tip='docker compose down (без -v); папка лишається, якщо є volumes' "
                 f"onclick=\"return confirm('Зупинити та прибрати «{e(name)}»?')\">Видалити</button></form>")
        rows += (f"<tr><td><b>{e(name)}</b></td><td>{e(source)}</td><td class='mut'>{e(date)}</td>"
                 f"<td><span class='badge {STATUS_BADGE.get(status, '')}'>{STATUS_TXT.get(status, e(status))}</span></td>"
                 f"<td class='mut' style='font-size:12px'>{e(path)}</td><td>{acts}</td></tr>")
    if not rows:
        rows = "<tr><td colspan='6' class='mut'>Ще нічого не встановлено.</td></tr>"

    preset_buttons = _preset_buttons()
    forms = f"""
<h2>1 · Файлом</h2>
<div class='card'>
<form method='post' action='/install/upload' enctype='multipart/form-data'>
<div class='row'>
<input name='name' placeholder='назва сервісу, напр. uptime-kuma' maxlength='40' required
       data-tip='Назва стеку: літери, цифри, - _ . (до 40 символів)'>
<input type='file' name='file' accept='.yaml,.yml,.env,.zip,.tar.gz,.tgz' required
       data-tip='docker-compose.yaml/yml, .env або архів .zip/.tar.gz з compose всередині (до 5 МБ)'>
</div><br><button>Завантажити</button>
<span class='mut' style='margin-left:12px'>Після завантаження зʼявиться кнопка «Встановити» у списку нижче.</span>
</form></div>
<h2>2 · З посилання</h2>
<div class='card'>
<form method='post' action='/install/from-url' style='display:flex;gap:10px;flex-wrap:wrap'>
<input name='url' placeholder='https://… raw-посилання на compose (github/gitlab raw, будь-який https)'
       style='flex:1;min-width:280px' required>
<button>Перевірити та показати превʼю</button></form>
<p class='mut' style='font-size:12px'>Лише https, до 5 МБ. Перед встановленням буде показано перші 40 рядків.</p>
</div>
<h2>3 · З каталогу готових (в один клік)</h2>
<div class='card'>
<p class='mut' style='margin-top:0'>Популярні selfhosted-сервіси з офіційними minimal-compose (містять only required mounts). Обираєш → відкривається превʼю → «Підтвердити встановлення».</p>
<div class='row'>{preset_buttons}</div>
</div>
<h2>4 · З GitHub-репозиторію</h2>
<div class='card'>
<form method='post' action='/install/scan' style='display:flex;gap:10px;flex-wrap:wrap'>
<input name='repo' placeholder='https://github.com/user/repo' style='flex:1;min-width:280px' required>
<button>Знайти compose-файли</button></form>
<p class='mut' style='font-size:12px'>Без авторизації, через GitHub API: пошук compose.yaml / docker-compose.yml / compose.yml у корені.</p>
</div>
<h2>Встановлені <span class='mut' style='font-size:12px'>({len(names)})</span></h2>
<div class='card'><table>
<tr><th>Назва</th><th>Джерело</th><th>Дата</th><th>Статус</th><th>Compose</th><th>Дії</th></tr>
{rows}</table></div>"""
    top = f"<div class='top-note'>{note}</div>" if note else ""
    docs = """
<h2>Як це працює</h2>
<div class='card'>
<p>1. <b>Завантажуєш</b> compose (файлом / посиланням / з репозиторію / з каталогу) → валідація (YAML, захист від небезпечних host-шляхів поза <code>~</code>, попередження про небезпечні пункти).</p>
<p>2. <b>«Встановити»</b> = <code>docker compose -p &lt;назва&gt; up -d</code> у <code>~/infra/installs/&lt;назва&gt;</code>. Після встановлення показується вивід команди + пост-перевірка (які контейнери піднялися і на яких портах).</p>
<p>3. <b>«Видалити»</b> = <code>docker compose down</code> (без -v). Якщо у compose є іменовані томи — папка лишається (дані не чіпаємо).</p>
<p class='mut'>Порти, з яких стукотять сервіси після встановлення, зʼявляться у пост-перевірці; щоб додати ярличок у розділ «Сервіси» — «Додати сервіс» там же.</p>
</div>"""
    return (head("Встановлення сервісів", "Додавання docker-compose-сервісів: файлом, за посиланням, з GitHub або з каталогу готових")
            + top + docs + forms)


@router.get("/install", response_class=HTMLResponse)
def install_page(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    return _render(req)




# ---------- каталог готових мінімальних compose ----------
PRESETS = {
    "uptime-kuma": {"desc": "Uptime-моніторинг (аналог Uptime Kuma)",
                    "yaml": """services:
  uptime-kuma:
    image: louislam/uptime-kuma:1
    container_name: uptime-kuma
    ports:
      - "3001:3001"
    volumes:
      - ~/infra/installs/uptime-kuma/data:/app/data
    restart: unless-stopped"""},
    "adguard": {"desc": "AdGuard Home — блокування реклами (DNS)",
                "yaml": """services:
  adguard:
    image: adguard/adguardhome:latest
    container_name: adguard
    ports:
      - "53:53/tcp"
      - "53:53/udp"
      - "3000:3000/tcp"
    volumes:
      - ~/infra/installs/adguard/work:/opt/adguardhome/work
      - ~/infra/installs/adguard/conf:/opt/adguardhome/conf
    restart: unless-stopped"""},
    "vaultwarden": {"desc": "Менеджер паролів (Bitwarden-сумісний)",
                    "yaml": """services:
  vaultwarden:
    image: vaultwarden/server:latest
    container_name: vaultwarden
    environment:
      - WEBSOCKET_ENABLED=true
    ports:
      - "8222:80"
    volumes:
      - ~/infra/installs/vaultwarden/data:/data
    restart: unless-stopped"""},
    "navidrome": {"desc": "Музичний сервер (Subsonic-сумісний)",
                  "yaml": """services:
  navidrome:
    image: deluan/navidrome:latest
    container_name: navidrome
    ports:
      - "4533:4533"
    volumes:
      - ~/infra/installs/navidrome/data:/data
      - ~/music:/music:ro
    restart: unless-stopped"""},
    "_syncthing": {"desc": "Синхронізація файлів між пристроями",
                   "yaml": """services:
  syncthing:
    image: syncthing/syncthing:latest
    container_name: syncthing
    hostname: localhub-syncthing
    environment:
      - PUID=1000
      - PGID=1000
    ports:
      - "8384:8384"
      - "22000:22000/tcp"
      - "22000:22000/udp"
    volumes:
      - ~/infra/installs/syncthing:/var/syncthing
    restart: unless-stopped"""},
    "dozzle": {"desc": "Веб-переглядач логів усіх контейнерів",
               "yaml": """services:
  dozzle:
    image: amir20/dozzle:latest
    container_name: dozzle
    ports:
      - "9999:8080"
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
    restart: unless-stopped"""},
}

def _preset_buttons() -> str:
    items = ""
    for name, pr in PRESETS.items():
        if name.startswith("_"):
            continue
        items += (f"<form class='inline' method='post' action='/install/preset'>"
                  f"<input type='hidden' name='preset' value='{e(name)}'>"
                  f"<button class='gray' data-tip='{e(pr['desc'])}'>{e(name)} ⇢</button></form> ")
    return items


@router.post("/install/preset")
async def install_preset(req: Request, preset: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    pr = PRESETS.get(preset)
    if pr is None:
        return _render(req, "<span class='err'>Невідомий пресет.</span>")
    text = pr["yaml"]
    ok, msg = validate_compose(text)
    if not ok:
        return _render(req, f"<span class='err'>Внутрішня помилка пресету: {e(msg)}</span>")
    b64 = base64.b64encode(text.encode()).decode()
    body = (head(f"Пресет: {e(preset)}", f"{e(pr['desc'])} — перевір compose перед встановленням")
            + f"<div class='card'><pre>{e(text)}</pre>"
              f"<form method='post' action='/install/deploy'>"
              f"<input type='hidden' name='content_b64' value='{b64}'>"
              f"<div class='row' style='margin-top:10px'>"
              f"<input name='name' value='{e(preset)}' maxlength='40' required>"
              f"<button>Підтвердити встановлення</button></div></form></div>"
              "<p><a href='/install'>← До встановлення</a></p>")
    return page("Встановлення сервісів", body, active="/install")


# ---------- спосіб 1: файл ----------
@router.post("/install/upload")
async def install_upload(req: Request, name: str = Form(""), file: UploadFile = File(None)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name.strip())[:40].strip("._-")
    fname = file.filename if file and file.filename else ""
    low = fname.lower()
    if not safe or not fname:
        audit("service_upload_reject", f"{name[:40]}/{fname[:40]}")
        return _render(req, "<span class='err'>Потрібні назва сервісу та файл (.yaml/.yml/.env).</span>")
    chunks, total = [], 0
    while chunk := await file.read(2**20):
        total += len(chunk)
        if total > MAX_UPLOAD:
            audit("service_upload_reject", f"{safe}: >5 МБ")
            return _render(req, f"<span class='err'>{e(fname)} більший за 5 МБ.</span>")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        return _render(req, "<span class='err'>Файл порожній.</span>")
    d = INSTALLS_DIR / safe
    d.mkdir(parents=True, exist_ok=True)
    if low.endswith(".env"):
        (d / ".env").write_bytes(data)
        audit("service_upload", f"{safe}: .env ({total} Б)")
        return _render(req, f"<span class='ok'>.env збережено для «{e(safe)}» (буде скопійовано при встановленні).</span>")
    if low.endswith(".zip") or low.endswith(".tar.gz") or low.endswith(".tgz"):
        # архів: шукаємо compose.yaml/yml у корені або на 1 рівень вкладеності
        try:
            members = {}
            if low.endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    for info in z.infolist():
                        if info.is_dir():
                            continue
                        parts = [x for x in info.filename.split("/") if x]
                        if len(parts) == 1 or (len(parts) == 2 and parts[0] == parts[0]):
                            members["/".join(parts)] = z.read(info)
            else:
                with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as t:
                    for info in t.getmembers():
                        if not info.isfile():
                            continue
                        parts = [x for x in info.name.split("/") if x and x != "."]
                        if len(parts) <= 2:
                            members["/".join(parts)] = t.extractfile(info).read()
        except Exception as ex:
            shutil.rmtree(d, ignore_errors=True)
            audit("service_upload_reject", f"{safe}: archive {ex}")
            return _render(req, f"<span class='err'>Архів не читається: {e(str(ex)[:150])}</span>")
        cands = [k for k in members if k.rsplit("/", 1)[-1] in COMPOSE_NAMES]
        if not cands:
            shutil.rmtree(d, ignore_errors=True)
            return _render(req, "<span class='err'>В архіві немає compose.yaml/docker-compose.yml (у корені або одній папці).</span>")
        envs = [k for k in members if k.rsplit("/", 1)[-1].lower() == ".env"]
        cands.sort(key=lambda k: (k.count("/"), len(k)))
        text = members[cands[0]].decode("utf-8", errors="replace")
        ok, msg = validate_compose(text)
        if not ok:
            shutil.rmtree(d, ignore_errors=True)
            audit("service_upload_reject", f"{safe}: archive compose {msg[:120]}")
            return _render(req, f"<span class='err'>Відмовлено: {e(msg)}</span>")
        (d / "compose.yaml").write_text(text)
        note = f"Compose взято з архіву: {e(cands[0])}. "
        if envs:
            envk = sorted(envs, key=lambda k: (k.count("/"), len(k)))[0]
            (d / ".env").write_bytes(members[envk])
            note += f".env теж збережено ({e(envk)}). "
        audit("service_upload", f"{safe}: archive {total // 1024} КБ")
        extra = f" <span class='mut'>{e(msg)}</span>" if msg else ""
        return _render(req, f"<span class='ok'>compose.yaml збережено для «{e(safe)}».{extra}</span> {note}Натисніть «Встановити» у списку нижче.")
    if not (low.endswith(".yaml") or low.endswith(".yml")):
        shutil.rmtree(d, ignore_errors=True)
        audit("service_upload_reject", f"{safe}: {fname[:40]}")
        return _render(req, "<span class='err'>Очікується docker-compose.yaml/yml, .env або архів .zip/.tar.gz з compose всередині.</span>")
    text = data.decode("utf-8", errors="replace")
    ok, msg = validate_compose(text)
    if not ok:
        shutil.rmtree(d, ignore_errors=True)
        audit("service_upload_reject", f"{safe}: {msg[:120]}")
        return _render(req, f"<span class='err'>Відмовлено: {msg}</span>")
    (d / "compose.yaml").write_text(text)
    audit("service_upload", f"{safe} ({total // 1024} КБ)")
    extra = f" <span class='mut'>{e(msg)}</span>" if msg else ""
    return _render(req, f"<span class='ok'>compose.yaml збережено для «{e(safe)}».{extra}</span>"
                        " Натисніть «Встановити» у списку нижче.")


# ---------- спосіб 2: посилання ----------
@router.post("/install/from-url")
async def install_from_url(req: Request, url: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    url = url.strip()
    if not url.startswith("https://") or len(url) > 500:
        audit("service_fromurl_reject", url[:100])
        return _render(req, "<span class='err'>Потрібне https-посилання на raw compose-файл.</span>")
    try:
        data, _ct = _fetch(url)
    except Exception as ex:
        audit("service_fromurl_fail", f"{url[:100]}: {ex}")
        return _render(req, f"<span class='err'>Не вдалося завантажити: {e(str(ex)[:200])}</span>")
    text = data.decode("utf-8", errors="replace")
    ok, msg = validate_compose(text)
    if not ok:
        audit("service_fromurl_reject", f"{url[:100]}: {msg[:120]}")
        return _render(req, f"<span class='err'>Відмовлено: {msg}</span>")
    stem = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(url.split("?")[0]).stem)[:40].strip("._-") or "service"
    b64 = base64.b64encode(text.encode()).decode()
    preview = "\n".join(text.splitlines()[:40])
    warn = f"<div class='top-note'><span class='mut'>{e(msg)}</span></div>" if msg else ""
    body = (head("Перевірка compose", f"Превʼю перших 40 рядків з {e(url)}")
            + warn
            + f"<div class='card'><pre>{e(preview)}</pre>"
              f"<form method='post' action='/install/deploy'>"
              f"<input type='hidden' name='content_b64' value='{b64}'>"
              f"<div class='row' style='margin-top:10px'>"
              f"<input name='name' value='{e(stem)}' maxlength='40' required "
              f"data-tip='Назва стеку для встановлення'>"
              f"<button>Підтвердити встановлення</button></div></form></div>"
              "<p><a href='/install'>← До встановлення</a></p>")
    audit("service_fromurl_preview", url[:120])
    return page("Встановлення сервісів", body, active="/install")


# ---------- спосіб 3: GitHub-репозиторій ----------
@router.post("/install/scan")
async def install_scan(req: Request, repo: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    m = REPO_RE.search(repo.strip())
    if not m:
        audit("service_scan_reject", repo[:100])
        return _render(req, "<span class='err'>Не схоже на посилання github.com/user/repo.</span>")
    u, r = m.group(1), m.group(2).removesuffix(".git")
    api = f"https://api.github.com/repos/{u}/{r}/contents/"
    try:
        data, _ct = _fetch(api, limit=2 * 2**20)
        listing = json.loads(data.decode("utf-8"))
    except Exception as ex:
        audit("service_scan_fail", f"{u}/{r}: {ex}")
        return _render(req, f"<span class='err'>GitHub API недоступний: {e(str(ex)[:200])}</span>")
    if not isinstance(listing, list):
        return _render(req, f"<span class='err'>GitHub відповів несподівано: {e(str(listing)[:200])}</span>")
    composes = [f for f in listing if isinstance(f, dict) and f.get("type") == "file"
                and f.get("name") in COMPOSE_NAMES]
    files_html = "<p class='err'>У корені репозиторія немає compose.yaml/docker-compose.yml/compose.yml.</p>"
    if composes:
        items = ""
        for f in composes:
            raw = f.get("download_url") or f"https://raw.githubusercontent.com/{u}/{r}/HEAD/{f['name']}"
            items += (f"<div class='kv'><span><b>{e(f['name'])}</b>"
                      f"<span class='mut'> · {(f.get('size') or 0) // 1024} КБ</span></span>"
                      f"<span><form class='inline' method='post' action='/install/from-url'>"
                      f"<input type='hidden' name='url' value='{e(raw)}'>"
                      f"<button data-tip='Завантажити raw, перевірити та показати превʼю'>Встановити</button>"
                      f"</form></span></div>")
        files_html = f"<div class='card'>{items}</div>"
    readme_html = ""
    for f in listing:
        if isinstance(f, dict) and f.get("type") == "file" \
                and f.get("name", "").lower().startswith("readme"):
            try:
                rdata, _ct = _fetch(f["download_url"], limit=2**20)
                lines = rdata.decode("utf-8", errors="replace").splitlines()[:60]
                readme_html = ("<h2>README (перші 60 рядків)</h2>"
                               f"<div class='card'><pre>{e(chr(10).join(lines))}</pre></div>")
            except Exception:
                pass
            break
    body = (head(f"GitHub: {e(u)}/{e(r)}", "Знайдені compose-файли в корені репозиторія")
            + files_html + readme_html
            + "<p><a href='/install'>← До встановлення</a></p>")
    audit("service_scan", f"{u}/{r}: {len(composes)} compose-файлів")
    return page("Встановлення сервісів", body, active="/install")


# ---------- розгортання / перевстановлення / видалення ----------
@router.post("/install/deploy")
async def install_deploy(req: Request, name: str = Form(""), content_b64: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name.strip())[:40].strip("._-")
    if not NAME_RE.match(safe):
        audit("service_install_reject", name[:40])
        return _render(req, "<span class='err'>Некоректна назва сервісу.</span>")
    source = _index_source(safe)
    if content_b64:
        try:
            text = base64.b64decode(content_b64, validate=True).decode("utf-8", errors="replace")
        except Exception as ex:
            audit("service_install_reject", f"{safe}: b64 {ex}")
            return _render(req, "<span class='err'>Некоректні дані compose (b64).</span>")
        ok, msg = validate_compose(text)
        if not ok:
            audit("service_install_reject", f"{safe}: {msg[:120]}")
            return _render(req, f"<span class='err'>Відмовлено: {msg}</span>")
        d = INSTALLS_DIR / safe
        d.mkdir(parents=True, exist_ok=True)
        (d / "compose.yaml").write_text(text)
        source = source if source != "файл" else "посилання"
    out = _do_deploy(safe, source)
    return _render(req, f"<b>Встановлення «{e(safe)}»:</b><pre>{e(str(out)[-4000:])}</pre>")


@router.post("/install/redeploy")
async def install_redeploy(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    safe = name.strip()
    if not NAME_RE.match(safe):
        audit("service_redeploy_reject", name[:40])
        return _render(req, "<span class='err'>Некоректна назва.</span>")
    out = _do_deploy(safe, _index_source(safe))
    return _render(req, f"<b>Перевстановлення «{e(safe)}»:</b><pre>{e(str(out)[-4000:])}</pre>")


@router.post("/install/remove")
async def install_remove(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    safe = name.strip()
    if not NAME_RE.match(safe):
        audit("service_remove_reject", name[:40])
        return _render(req, "<span class='err'>Некоректна назва.</span>")
    out = _do_remove(safe)
    return _render(req, f"<b>Видалення «{e(safe)}»:</b><pre>{e(str(out)[-4000:])}</pre>")
