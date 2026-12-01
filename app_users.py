#!/usr/bin/env python3
"""LocalHub v2 — мультикористувацькість з ролями: керування гостями (admin) + вхід гостя за PIN."""
import base64, hashlib, hmac, json, re, secrets, time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from common import (CSS, DATA, HOST_IP, NAV, audit, e, head, load_auth, page,
                    session_ok, set_ip, sign)

# ключі інтерфейсу модуля — реєструємо тут, у власному файлі (спільні i18n.py / common.py не чіпаємо)
_i18n.register("users", {
    "badge_default": {"uk": "чат + rag (за замовчуванням)", "en": "chat + rag (default)", "zh": "聊天 + rag（默认）", "hi": "चैट + rag (डिफ़ॉल्ट)", "es": "chat + rag (predeterminado)", "fr": "chat + rag (par défaut)", "ar": "الدردشة + rag (افتراضي)", "pt": "chat + rag (padrão)", "de": "Chat + rag (Standard)", "ja": "チャット + rag（デフォルト）"},
    "st_on": {"uk": "активний", "en": "active", "zh": "活跃", "hi": "सक्रिय", "es": "activo", "fr": "actif", "ar": "نشط", "pt": "ativo", "de": "aktiv", "ja": "有効"},
    "st_off": {"uk": "вимкнений", "en": "disabled", "zh": "停用", "hi": "अक्षम", "es": "desactivado", "fr": "désactivé", "ar": "معطل", "pt": "desativado", "de": "deaktiviert", "ja": "無効"},
    "tip_toggle": {"uk": "Увімкнути/вимкнути", "en": "Enable/disable", "zh": "启用/停用", "hi": "सक्षम करें/अक्षम करें", "es": "Activar/desactivar", "fr": "Activer/désactiver", "ar": "تفعيل/تعطيل", "pt": "Ativar/desativar", "de": "Aktivieren/Deaktivieren", "ja": "有効化/無効化"},
    "name": {"uk": "Ім'я", "en": "Name", "zh": "姓名", "hi": "नाम", "es": "Nombre", "fr": "Nom", "ar": "الاسم", "pt": "Nome", "de": "Name", "ja": "名前"},
    "th_role": {"uk": "Роль", "en": "Role", "zh": "角色", "hi": "भूमिका", "es": "Rol", "fr": "Rôle", "ar": "الدور", "pt": "Função", "de": "Rolle", "ja": "役割"},
    "th_allowed": {"uk": "Дозволені розділи", "en": "Allowed sections", "zh": "允许的栏目", "hi": "अनुमत अनुभाग", "es": "Secciones permitidas", "fr": "Sections autorisées", "ar": "الأقسام المسموحة", "pt": "Seções permitidas", "de": "Erlaubte Bereiche", "ja": "許可セクション"},
    "th_state": {"uk": "Стан", "en": "State", "zh": "状态", "hi": "स्थिति", "es": "Estado", "fr": "État", "ar": "الحالة", "pt": "Estado", "de": "Status", "ja": "状態"},
    "th_last": {"uk": "Останній вхід", "en": "Last sign-in", "zh": "上次登录", "hi": "अंतिम लॉगिन", "es": "Último acceso", "fr": "Dernière connexion", "ar": "آخر دخول", "pt": "Último acesso", "de": "Letzte Anmeldung", "ja": "最終ログイン"},
    "empty": {"uk": "Гостей ще немає. Додайте першого користувача нижче.", "en": "No guests yet. Add the first user below.", "zh": "还没有客人。请在下方添加第一位用户。", "hi": "अभी कोई अतिथि नहीं। पहला उपयोगकर्ता नीचे जोड़ें।", "es": "Aún no hay invitados. Añada el primer usuario abajo.", "fr": "Aucun invité pour l'instant. Ajoutez le premier utilisateur ci-dessous.", "ar": "لا يوجد ضيوف بعد. أضف المستخدم الأول أدناه.", "pt": "Ainda não há convidados. Adicione o primeiro usuário abaixo.", "de": "Noch keine Gäste. Legen Sie den ersten Benutzer unten an.", "ja": "ゲストはまだいません。下で最初のユーザーを追加してください。"},
    "add_h2": {"uk": "Додати користувача", "en": "Add user", "zh": "添加用户", "hi": "उपयोगकर्ता जोड़ें", "es": "Añadir usuario", "fr": "Ajouter un utilisateur", "ar": "إضافة مستخدم", "pt": "Adicionar usuário", "de": "Benutzer hinzufügen", "ja": "ユーザーを追加"},
    "ph_pin": {"uk": "PIN 6-8 цифр", "en": "PIN 6-8 digits", "zh": "PIN 6-8 位数字", "hi": "PIN 6-8 अंक", "es": "PIN de 6-8 dígitos", "fr": "PIN 6-8 chiffres", "ar": "رمز PIN من 6-8 أرقام", "pt": "PIN de 6-8 dígitos", "de": "PIN 6-8 Ziffern", "ja": "PIN 6-8桁の数字"},
    "ph_pin_short": {"uk": "PIN", "en": "PIN", "zh": "PIN", "hi": "PIN", "es": "PIN", "fr": "PIN", "ar": "PIN", "pt": "PIN", "de": "PIN", "ja": "PIN"},
    "allowed_hint": {"uk": "Дозволені розділи (Ctrl/Cmd + клік — вибір кількох; нічого не вибрано = чат і база знань):", "en": "Allowed sections (Ctrl/Cmd + click to select several; nothing selected = chat and knowledge base):", "zh": "允许的栏目（Ctrl/Cmd + 点击可选择多项；不选 = 聊天和知识库）：", "hi": "अनुमत अनुभाग (कई चुनने के लिए Ctrl/Cmd + क्लिक; कुछ न चुना = चैट और ज्ञान कोष):", "es": "Secciones permitidas (Ctrl/Cmd + clic para seleccionar varias; nada seleccionado = chat y base de conocimiento):", "fr": "Sections autorisées (Ctrl/Cmd + clic pour en sélectionner plusieurs ; rien de sélectionné = chat et base de connaissances) :", "ar": "الأقسام المسموحة (Ctrl/Cmd + نقر لاختيار عدة أقسام؛ بلا اختيار = الدردشة وقاعدة المعرفة):", "pt": "Seções permitidas (Ctrl/Cmd + clique para selecionar várias; nada selecionado = chat e base de conhecimento):", "de": "Erlaubte Bereiche (Ctrl/Cmd + Klick für Mehrfachauswahl; nichts ausgewählt = Chat und Wissensbasis):", "ja": "許可セクション（Ctrl/Cmd + クリックで複数選択。未選択 = チャットとナレッジベース）："},
    "note_1": {"uk": "Гость входить на сторінці", "en": "The guest signs in on the page", "zh": "客人通过页面登录", "hi": "अतिथि इस पृष्ठ पर लॉगिन करता है", "es": "El invitado entra en la página", "fr": "L'invité se connecte sur la page", "ar": "يدخل الضيف عبر الصفحة", "pt": "O convidado entra na página", "de": "Der Gast meldet sich auf der Seite", "ja": "ゲストは次のページからログインします"},
    "note_2": {"uk": "за ім'ям і PIN. Адміністратор бачить усі розділи; гость — лише вибрані.", "en": "by name and PIN. The administrator sees all sections; the guest — only the selected ones.", "zh": "凭名字和 PIN。管理员可见全部栏目；客人仅限所选栏目。", "hi": "नाम और PIN से। प्रशासक सभी अनुभाग देखता है; अतिथि केवल चुने हुए।", "es": "por nombre y PIN. El administrador ve todas las secciones; el invitado, solo las seleccionadas.", "fr": "par nom et PIN. L'administrateur voit toutes les sections ; l'invité, seulement celles choisies.", "ar": "بالاسم ورمز PIN. يرى المسؤول جميع الأقسام؛ والضيف — المحددة فقط.", "pt": "por nome e PIN. O administrador vê todas as seções; o convidado, apenas as selecionadas.", "de": "mit Name und PIN. Der Administrator sieht alle Bereiche; der Gast nur die ausgewählten.", "ja": "名前と PIN で。管理者は全セクションを見られます。ゲストは選択されたセクションのみです。"},
    "note_3": {"uk": "Всі дії фіксуються в аудиті.", "en": "All actions are written to the audit log.", "zh": "所有操作都会记录在审计日志中。", "hi": "सभी क्रियाएँ ऑडिट में दर्ज होती हैं।", "es": "Todas las acciones se registran en la auditoría.", "fr": "Toutes les actions sont consignées dans l'audit.", "ar": "تُسجَّل جميع الإجراءات في التدقيق.", "pt": "Todas as ações são registradas na auditoria.", "de": "Alle Aktionen werden auditiert.", "ja": "すべての操作は監査ログに記録されます。"},
    "sub": {"uk": "Ролі та доступи членів родини до розділів панелі.", "en": "Roles and access of family members to panel sections.", "zh": "家庭成员对面板栏目的角色与访问权限。", "hi": "परिवार के सदस्यों के पैनल अनुभागों तक भूमिकाएँ और पहुँच।", "es": "Roles y accesos de los miembros de la familia a las secciones del panel.", "fr": "Rôles et accès des membres de la famille aux sections du panneau.", "ar": "أدوار وصلاحيات أفراد العائلة للوصول إلى أقسام اللوحة.", "pt": "Papéis e acessos dos membros da família às seções do painel.", "de": "Rollen und Zugriffe der Familienmitglieder auf die Panel-Bereiche.", "ja": "家族メンバーの役割とパネルセクションへのアクセス権。"},
    "guests_h": {"uk": "Гості ({n})", "en": "Guests ({n})", "zh": "客人（{n}）", "hi": "अतिथि ({n})", "es": "Invitados ({n})", "fr": "Invités ({n})", "ar": "الضيوف ({n})", "pt": "Convidados ({n})", "de": "Gäste ({n})", "ja": "ゲスト（{n}）"},
    "err_locked": {"uk": "Заблоковано. Спробуйте пізніше.", "en": "Locked. Try again later.", "zh": "已锁定。请稍后再试。", "hi": "ब्लॉक है। बाद में पुनः प्रयास करें।", "es": "Bloqueado. Inténtelo más tarde.", "fr": "Verrouillé. Réessayez plus tard.", "ar": "محظور. حاول مرة أخرى لاحقًا.", "pt": "Bloqueado. Tente novamente mais tarde.", "de": "Gesperrt. Versuchen Sie es später erneut.", "ja": "ロックされています。後でもう一度お試しください。"},
    "err_pin": {"uk": "Невірне ім'я або PIN.", "en": "Wrong name or PIN.", "zh": "名字或 PIN 不正确。", "hi": "गलत नाम या PIN।", "es": "Nombre o PIN incorrectos.", "fr": "Nom ou PIN incorrect.", "ar": "الاسم أو رمز PIN غير صحيح.", "pt": "Nome ou PIN incorretos.", "de": "Falscher Name oder falscher PIN.", "ja": "名前または PIN が正しくありません。"},
    "guest_h1": {"uk": "Вхід гостя", "en": "Guest sign-in", "zh": "客人登录", "hi": "अतिथि लॉगिन", "es": "Acceso de invitado", "fr": "Connexion invité", "ar": "دخول الضيف", "pt": "Acesso de convidado", "de": "Gast-Anmeldung", "ja": "ゲストログイン"},
    "server_ip": {"uk": "Сервер {ip}", "en": "Server {ip}", "zh": "服务器 {ip}", "hi": "सर्वर {ip}", "es": "Servidor {ip}", "fr": "Serveur {ip}", "ar": "الخادم {ip}", "pt": "Servidor {ip}", "de": "Server {ip}", "ja": "サーバー {ip}"},
    "admin_login_link": {"uk": "Вхід адміністратора", "en": "Administrator sign-in", "zh": "管理员登录", "hi": "प्रशासक लॉगिन", "es": "Acceso de administrador", "fr": "Connexion administrateur", "ar": "دخول المسؤول", "pt": "Acesso de administrador", "de": "Administrator-Anmeldung", "ja": "管理者ログイン"},
    "denied_h1": {"uk": "Немає доступу", "en": "No access", "zh": "无权访问", "hi": "कोई पहुँच नहीं", "es": "Sin acceso", "fr": "Accès refusé", "ar": "لا يوجد وصول", "pt": "Sem acesso", "de": "Kein Zugriff", "ja": "アクセスできません"},
    "denied_sub": {"uk": "Немає доступу до цього розділу.", "en": "You don't have access to this section.", "zh": "没有访问此栏目的权限。", "hi": "इस अनुभाग तक पहुँच नहीं है।", "es": "No tiene acceso a esta sección.", "fr": "Vous n'avez pas accès à cette section.", "ar": "ليس لديك وصول إلى هذا القسم.", "pt": "Você não tem acesso a esta seção.", "de": "Kein Zugriff auf diesen Bereich.", "ja": "このセクションへのアクセス権がありません。"},
    "your_allowed": {"uk": "Дозволені вам розділи:", "en": "Sections allowed to you:", "zh": "允许您访问的栏目：", "hi": "आपके लिए अनुमत अनुभाग:", "es": "Secciones que tiene permitidas:", "fr": "Sections qui vous sont autorisées :", "ar": "الأقسام المسموحة لك:", "pt": "Seções permitidas para você:", "de": "Ihnen erlaubte Bereiche:", "ja": "許可されているセクション："},
    "ask_admin": {"uk": "Зверніться до адміністратора, щоб розширити доступ.", "en": "Contact the administrator to extend access.", "zh": "请联系管理员以扩展访问权限。", "hi": "पहुँच बढ़ाने के लिए प्रशासक से संपर्क करें।", "es": "Contacte al administrador para ampliar el acceso.", "fr": "Contactez l'administrateur pour élargir l'accès.", "ar": "اتصل بالمسؤول لتوسيع نطاق الوصول.", "pt": "Contate o administrador para ampliar o acesso.", "de": "Wenden Sie sich an den Administrator, um den Zugriff zu erweitern.", "ja": "アクセスを拡張するには管理者にお問い合わせください。"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)
GUEST_LOGIN = RedirectResponse("/users/guest-login", 303)
USERS_FILE = DATA / "users.json"
PIN_RE = re.compile(r"^\d{4,8}$")        # вхід: легасі-гості з 4-значними PIN логіняться далі
PIN_NEW_RE = re.compile(r"^\d{6,8}$")    # створення/зміна: мінімум 6 цифр (B8)
PIN_PBKDF2_ITERS = 200_000               # як в адмін-пароля (common.check_pw)
DEFAULT_ALLOWED = ["/chat", "/rag"]


def _pin_hash_v2(pin: str, salt_hex: str) -> str:
    """v2: пер-юзерний salt + pbkdf2-hmac-sha256 (200k). Глобальний salt панелі
    в схемі не бере участі, тому злив users.json не дає офлайн-перебору PIN."""
    return hashlib.pbkdf2_hmac("sha256", pin.encode(),
                               bytes.fromhex(salt_hex), PIN_PBKDF2_ITERS).hex()


def _pin_fields_v2(pin: str) -> dict:
    """Поля PIN-запису v2: версія + пер-юзерний salt + pbkdf2-хеш."""
    salt = secrets.token_hex(16)
    return {"pin_ver": 2, "pin_salt": salt, "pin_hash": _pin_hash_v2(pin, salt)}


def _pin_ok(u: dict, pin: str, auth_salt: str) -> tuple:
    """(ok, needs_upgrade). v2 -> pbkdf2 з пер-юзерним salt; легасі -> старий
    одинарний sha256 від глобального salt. Після успішної легасі-перевірки
    гостя тихо ре-хешуємо у v2 (прозорий upgrade, див. guest_login)."""
    try:
        if u.get("pin_ver") == 2:
            return (hmac.compare_digest(_pin_hash_v2(pin, u.get("pin_salt", "")),
                                        u.get("pin_hash", "")), False)
        legacy = hashlib.sha256((auth_salt + pin).encode()).hexdigest()
        return (hmac.compare_digest(legacy, u.get("pin_hash", "")), True)
    except ValueError:          # зіпсований pin_salt — як невірний PIN
        return (False, False)


# шляхи, які гость бачить навіть без дозволу (вхід, вихід, сторінка відмови, мова)
ALWAYS_OK = ("/users/guest-login", "/users/login", "/users/guest-denied", "/lang")
# NAV-кортеж = (шлях, ключ назви, іконка): беремо ШЛЯХ і пару шлях/ключ —
# сирі ключі 'nav.*' у value/label опцій і в allowed гостя не мають сенсу
_GUEST_SECTIONS = {'/services', '/disks', '/uptime', '/stats', '/models', '/swap',
                   '/catalog', '/bench', '/datasets', '/genlog', '/chat', '/rag', '/usage', '/pwa'}
NAV_ITEMS = [(p, k) for (p, k, _) in NAV if p in _GUEST_SECTIONS]
NAV_PATHS = [p for p, _ in NAV_ITEMS]
NAME_RE = re.compile(r"^[\w \-'.\u0400-\u04FF]{1,32}$")


# ---------- users.json ----------
def load_users() -> dict:
    if not USERS_FILE.exists():
        USERS_FILE.write_text(json.dumps({"users": []}, ensure_ascii=False, indent=1))
    try:
        d = json.loads(USERS_FILE.read_text())
    except Exception:
        return {"users": []}
    if not isinstance(d.get("users"), list): d["users"] = []
    return d

def save_users(d): USERS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1))

def find_user(d, name):
    for u in d["users"]:
        if u.get("name") == name: return u
    return None

def eff_allowed(u, payload_allowed=None):
    """Ефективний список дозволених шляхів гостя (пусто = тільки чат і rag)."""
    a = u.get("allowed") if u is not None else None
    if a is None: a = payload_allowed or []
    return a or DEFAULT_ALLOWED


# ---------- токени ----------
def _token(req: Request):
    """Декодує підписаний токен (lh_session або lh_guest) -> dict | None."""
    for cname in ("lh_session", "lh_guest"):
        tok = req.cookies.get(cname, "")
        if not tok or "." not in tok: continue
        payload, sig = tok.rsplit(".", 1)
        try:
            a = load_auth()
            if not sign(payload, a["secret"]) == sig: continue
            return json.loads(base64.urlsafe_b64decode(payload))
        except Exception:
            continue
    return None

def is_admin(req: Request) -> bool:
    d = _token(req)
    return bool(d) and session_ok(req) and d.get("role") != "guest"

def require_path(req: Request, path: str) -> bool:
    """admin -> True; гость -> шлях у allowed (префіксно); неавторизований -> False."""
    d = _token(req)
    if d is None: return False
    if d.get("role") != "guest": return True
    u = find_user(load_users(), d.get("who", ""))
    if u and not u.get("enabled", True): return False
    for p in eff_allowed(u, d.get("allowed")):
        if path == p or path.startswith(p.rstrip("/") + "/"): return True
    return False


# ---------- cookie гостя ----------
def set_guest(resp, u):
    a = load_auth()
    payload = base64.urlsafe_b64encode(json.dumps({
        "who": u["name"], "role": "guest", "allowed": eff_allowed(u),
        "exp": time.time() + 12 * 3600}).encode()).decode()
    resp.set_cookie("lh_guest", f"{payload}.{sign(payload, a['secret'])}",
                    httponly=True, samesite="strict", max_age=12 * 3600)
    resp.delete_cookie("lh_session")  # спільний ПК: гость не успадковує адмінську сесію
    return resp


# ---------- сторінка керування (тільки admin) ----------
def _badges(paths):
    if not paths: return f"<span class='badge'>{e(_i18n.tr('users.badge_default'))}</span>"
    return " ".join(f"<span class='badge'>{e(p)}</span>" for p in paths)

@router.get("/users", response_class=HTMLResponse)
def users_page(req: Request):
    if not is_admin(req): return LOGIN
    set_ip(req)
    d = load_users()
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    rows = ""
    for u in d["users"]:
        on = u.get("enabled", True)
        last = u.get("last_login", "—")
        rows += (f"<tr><td><b>{e(u['name'])}</b></td>"
                 f"<td><span class='badge {'ok' if u.get('role') == 'admin' else ''}'>{e(u.get('role', 'guest'))}</span></td>"
                 f"<td>{_badges(eff_allowed(u))}</td>"
                 f"<td><span class='badge {'ok' if on else 'bad'}'>{e(tr('users.st_on' if on else 'users.st_off'))}</span></td>"
                 f"<td class='mut'>{e(str(last))}</td>"
                 f"<td><form class='inline' method='post' action='/users/toggle'>"
                 f"<input type='hidden' name='id' value='{e(u['id'])}'>"
                 f"<button class='gray' title='{e(tr('users.tip_toggle'))}'>{e(tr('ui.disable' if on else 'ui.enable'))}</button></form> "
                 f"<form class='inline' method='post' action='/users/delete'>"
                 f"<input type='hidden' name='id' value='{e(u['id'])}'>"
                 f"<button class='danger' title='{e(tr('ui.delete'))}'>{e(tr('ui.delete'))}</button></form></td></tr>")
    table = (f"<table><tr><th>{e(tr('users.name'))}</th><th>{e(tr('users.th_role'))}</th><th>{e(tr('users.th_allowed'))}</th><th>{e(tr('users.th_state'))}</th>"
             f"<th>{e(tr('users.th_last'))}</th><th></th></tr>{rows}</table>"
             if rows else f"<p class='mut'>{e(tr('users.empty'))}</p>")
    opts = "".join(f"<option value='{e(p)}'>{e(tr(k))}</option>" for p, k in NAV_ITEMS)
    form = (f"<h2>{e(tr('users.add_h2'))}</h2><div class='card'>"
            f"<form method='post' action='/users/add'>"
            f"<input name='name' placeholder=\"{e(tr('users.name'))}\" maxlength='32' required style='width:220px'> "
            f"<input name='pin' type='password' inputmode='numeric' pattern='\\d{{6,8}}' "
            f"placeholder='{e(tr('users.ph_pin'))}' required style='width:170px'>"
            f"<br><br><label class='mut'>{e(tr('users.allowed_hint'))}</label><br>"
            f"<select name='allowed' multiple size='7' style='width:100%;max-width:420px'>{opts}</select>"
            f"<br><br><button>{e(tr('ui.add'))}</button></form></div>")
    note = (f"<div class='top-note'>{e(tr('users.note_1'))} <a href='/users/guest-login'>/users/guest-login</a> "
            f"{e(tr('users.note_2'))} {e(tr('users.note_3'))}</div>")
    return page(tr("nav.users"), head(e(tr("nav.users")), e(tr("users.sub")))
                + note + f"<h2>{e(tr('users.guests_h').format(n=len(d['users'])))}</h2><div class='card'>{table}</div>" + form, "/users")


@router.post("/users/add")
def users_add(req: Request, name: str = Form(""), pin: str = Form(""),
              allowed: list[str] = Form([])):
    if not is_admin(req): return LOGIN
    set_ip(req)
    name = name.strip()
    if not NAME_RE.match(name) or not PIN_NEW_RE.match(pin):
        audit("users_add_reject", name); return RedirectResponse("/users", 303)
    d = load_users()
    if find_user(d, name):
        audit("users_add_dup", name); return RedirectResponse("/users", 303)
    ok_paths = [p for p in allowed if p in NAV_PATHS]
    # B8: новий гость одразу у схемі v2 (пер-юзерний salt + pbkdf2 200k)
    d["users"].append({"id": secrets.token_hex(4), "name": name, **_pin_fields_v2(pin),
                       "role": "guest", "allowed": ok_paths, "enabled": True,
                       "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "last_login": "", "fails": 0, "locked_until": 0})
    save_users(d); audit("users_add", f"{name}; allowed={','.join(ok_paths) or 'default'}")
    return RedirectResponse("/users", 303)


@router.post("/users/toggle")
def users_toggle(req: Request, id: str = Form("")):
    if not is_admin(req): return LOGIN
    set_ip(req)
    d = load_users()
    for u in d["users"]:
        if u["id"] == id:
            u["enabled"] = not u.get("enabled", True)
            save_users(d); audit("users_toggle", f"{u['name']}: {'on' if u['enabled'] else 'off'}")
            break
    return RedirectResponse("/users", 303)


@router.post("/users/delete")
def users_delete(req: Request, id: str = Form("")):
    if not is_admin(req): return LOGIN
    set_ip(req)
    d = load_users()
    for u in list(d["users"]):
        if u["id"] == id:
            d["users"].remove(u); save_users(d); audit("users_delete", u["name"])
            break
    return RedirectResponse("/users", 303)


# ---------- вхід гостя ----------
def _guest_shell(title: str, inner: str) -> HTMLResponse:
    return HTMLResponse(f"<!doctype html><html lang='{_i18n._user_lang()}'{_i18n.dir_attr()}><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{title} · LocalHub</title>"
        f"<style>{CSS}</style></head><body style='display:block'>"
        f"<div style='max-width:360px;margin:16vh auto' class='card'>{inner}</div></body></html>")

@router.get("/users/guest-login", response_class=HTMLResponse)
def guest_login_form(req: Request):
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    err = ""
    q = req.query_params.get("err", "")
    if q == "locked": err = f"<p class='err'>{e(tr('users.err_locked'))}</p>"
    elif q == "pin": err = f"<p class='err'>{e(tr('users.err_pin'))}</p>"
    inner = (f"<h1>{e(tr('users.guest_h1'))}</h1><p class='sub'>{e(tr('users.server_ip').format(ip=HOST_IP))}</p>{err}"
             f"<form method='post' action='/users/login'>"
             f"<input name='name' placeholder=\"{e(tr('users.name'))}\" maxlength='32' required style='width:100%' autofocus>"
             f"<br><input name='pin' type='password' inputmode='numeric' pattern='\\d{{4,8}}' "
             f"placeholder='{e(tr('users.ph_pin_short'))}' required style='width:100%'>"
             f"<br><br><button style='width:100%'>{e(tr('login.enter'))}</button></form>"
             f"<p class='mut' style='font-size:12px'><a href='/login'>{e(tr('users.admin_login_link'))}</a></p>")
    return _guest_shell(e(tr("users.guest_h1")), inner)


@router.post("/users/login")
def guest_login(name: str = Form(""), pin: str = Form("")):
    name = name.strip()
    a = load_auth()
    fails_limit = int(a.get("fails_limit", 5))
    lockout_seconds = int(a.get("lockout_seconds", 900))
    d = load_users()
    u = find_user(d, name)
    if u and u.get("locked_until", 0) > time.time():
        audit("guest_login_locked", name)
        return RedirectResponse("/users/guest-login?err=locked", 303)
    # B8: хешуємо лише коли гость існує і активний (pbkdf2 — не для пустих
    # спроб); довжину обмежуємо, бо схеми зберігають лише 4-8-цифрові PIN.
    ok, upgrade = False, False
    if u and u.get("enabled", True) and pin.isdigit() and len(pin) <= 8:
        ok, upgrade = _pin_ok(u, pin, a["salt"])
    if u and ok:
        if upgrade:
            # тихий прозорий upgrade легасі-запису до v2 (пер-юзерний salt)
            u.update(_pin_fields_v2(pin))
            audit("guest_pin_rehash", name)
        u["fails"] = 0; u["locked_until"] = 0
        u["last_login"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        save_users(d); audit("guest_login_ok", name)
        return set_guest(RedirectResponse(eff_allowed(u)[0], 303), u)
    if u:
        u["fails"] = int(u.get("fails", 0)) + 1
        if u["fails"] >= fails_limit:
            u["locked_until"] = time.time() + lockout_seconds; u["fails"] = 0
            audit("guest_login_lockout", name)
        save_users(d)
    audit("guest_login_fail", name)
    return RedirectResponse("/users/guest-login?err=pin", 303)


@router.get("/users/guest-denied", response_class=HTMLResponse)
def guest_denied(req: Request):
    d = _token(req)
    if d is None: return GUEST_LOGIN
    if d.get("role") != "guest": return RedirectResponse("/", 303)
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    u = find_user(load_users(), d.get("who", ""))
    links = "".join(f"<a href='{e(p)}'>{e(p)}</a> " for p in eff_allowed(u, d.get("allowed")))
    audit("guest_denied", req.query_params.get("from", ""))
    inner = (f"<h1>{e(tr('users.denied_h1'))}</h1><p class='sub'>{e(tr('users.denied_sub'))}</p>"
             f"<p>{e(tr('users.your_allowed'))}<br>{links}</p>"
             f"<p class='mut' style='font-size:12px'>{e(tr('users.ask_admin'))}</p>")
    return _guest_shell(e(tr("users.denied_h1")), inner)
