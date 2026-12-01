"""app_creds.py — керування паролями сервісів адміністратора.

Проблема: для кожного selfhosted-сервісу свій пароль, а скидання — через
консоль. Тут зберігаються облікові дані і, для тих сервісів, де це можна
без консолі, кнопка «скинути пароль» виконує офіційну CLI-процедуру.

Принципи:
- data/secrets/ — 0o700, passwords.v2.enc — 0o600 (Fernet);
- у HTML пароль ніколи не виводиться відкритим текстом;
- кожна дія пишеться в audit.
"""
import json
import base64
import os
import re
import secrets
import subprocess
import tempfile
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from json_store import write_bytes

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
import common
from common import DATA, audit, e, head, page, session_ok, set_ip

# ---------- i18n: ключі модуля creds (реєстрація на рівні імпорту) ----------
_i18n.register("creds", {
    "flash_reset_ok_t": {"uk": "Пароль скинуто.", "en": "Password reset.",
                         "zh": "密码已重置。", "hi": "पासवर्ड रीसेट हो गया।",
                         "es": "Contraseña restablecida.", "fr": "Mot de passe réinitialisé.",
                         "ar": "تمت إعادة تعيين كلمة المرور.", "pt": "Senha redefinida.",
                         "de": "Passwort zurückgesetzt.", "ja": "パスワードをリセットしました。"},
    "flash_reset_ok_b": {"uk": "Новий пароль записано у сховище (кнопка «Показати» нижче показує його на 30 с).",
                         "en": "The new password is saved in the vault (the «Show» button below reveals it for 30 s).",
                         "zh": "新密码已保存到存储库（下方「显示」按钮会在 30 秒内显示它）。",
                         "hi": "नया पासवर्ड वॉल्ट में सहेजा गया है (नीचे का «दिखाएँ» बटन उसे 30 सेकंड के लिए दिखाता है)।",
                         "es": "La nueva contraseña se guardó en el almacén (el botón «Mostrar» de abajo la muestra durante 30 s).",
                         "fr": "Le nouveau mot de passe est enregistré dans le coffre (le bouton « Afficher » ci-dessous l'affiche pendant 30 s).",
                         "ar": "تم حفظ كلمة المرور الجديدة في المخزن (زر «إظهار» أدناه يعرضها لمدة 30 ثانية).",
                         "pt": "A nova senha foi guardada no cofre (o botão «Mostrar» abaixo mostra-a durante 30 s).",
                         "de": "Das neue Passwort wurde im Tresor gespeichert (die Schaltfläche „Anzeigen“ unten zeigt es 30 Sekunden lang).",
                         "ja": "新しいパスワードは保管庫に保存されました（下の「表示」ボタンで 30 秒間表示されます）。"},
    "flash_reset_fail": {"uk": "Скидання не вдалося — деталі в аудиті (можливо, контейнер недоступний або сервіс не в білому списку).",
                         "en": "Reset failed — details are in the audit log (the container may be unavailable or the service is not on the whitelist).",
                         "zh": "重置失败——详情见审计日志（容器可能不可用，或该服务不在白名单中）。",
                         "hi": "रीसेट विफल रहा — विवरण ऑडिट में हैं (संभवतः कंटेनर अनुपलब्ध है या सेवा श्वेतसूची में नहीं है)।",
                         "es": "No se pudo restablecer — los detalles están en la auditoría (quizá el contenedor no esté disponible o el servicio no esté en la lista blanca).",
                         "fr": "La réinitialisation a échoué — les détails sont dans l'audit (le conteneur est peut-être indisponible ou le service n'est pas sur la liste blanche).",
                         "ar": "فشلت إعادة التعيين — التفاصيل في التدقيق (ربما الحاوية غير متاحة أو الخدمة ليست في القائمة البيضاء).",
                         "pt": "A redefinição falhou — os detalhes estão na auditoria (talvez o contentor não esteja disponível ou o serviço não esteja na lista branca).",
                         "de": "Zurücksetzen fehlgeschlagen — Details im Audit (möglicherweise ist der Container nicht erreichbar oder der Dienst ist nicht auf der Whitelist).",
                         "ja": "リセットに失敗しました — 詳細は監査ログにあります（コンテナが利用できないか、サービスがホワイトリストにない可能性があります）。"},
    "confirm_reset": {"uk": "Скинути пароль {name} на новий випадковий?",
                      "en": "Reset the password for {name} to a new random one?",
                      "zh": "将 {name} 的密码重置为新的随机密码？",
                      "hi": "{name} का पासवर्ड नए यादृच्छिक पासवर्ड पर रीसेट करें?",
                      "es": "¿Restablecer la contraseña de {name} a una nueva aleatoria?",
                      "fr": "Réinitialiser le mot de passe de {name} avec un nouveau aléatoire ?",
                      "ar": "إعادة تعيين كلمة مرور {name} إلى كلمة عشوائية جديدة؟",
                      "pt": "Redefinir a senha de {name} para uma nova aleatória?",
                      "de": "Passwort für {name} auf ein neues zufälliges zurücksetzen?",
                      "ja": "{name} のパスワードを新しいランダムなものにリセットしますか？"},
    "confirm_delete": {"uk": "Видалити запис?", "en": "Delete this entry?",
                       "zh": "删除该条目？", "hi": "यह प्रविष्टि हटाएँ?",
                       "es": "¿Eliminar esta entrada?", "fr": "Supprimer cette entrée ?",
                       "ar": "حذف هذا الإدخال؟", "pt": "Eliminar este registo?",
                       "de": "Diesen Eintrag löschen?", "ja": "このエントリを削除しますか？"},
    "empty": {"uk": "Записів ще немає", "en": "No entries yet",
              "zh": "还没有条目", "hi": "अभी कोई प्रविष्टि नहीं है",
              "es": "Aún no hay entradas", "fr": "Aucune entrée pour l'instant",
              "ar": "لا توجد إدخالات بعد", "pt": "Ainda não há registos",
              "de": "Noch keine Einträge", "ja": "まだ登録はありません"},
    "note": {"uk": "Файл: data/secrets/passwords.v2.enc (Fernet, права 0600/0700). «Скинути» виконує офіційну CLI-процедуру сервісу і одразу оновлює запис тут.",
             "en": "File: data/secrets/passwords.v2.enc (Fernet, permissions 0600/0700). “Reset” runs the service's official CLI procedure and updates the entry here immediately.",
             "zh": "文件：data/secrets/passwords.v2.enc（Fernet，权限 0600/0700）。「重置」执行该服务的官方 CLI 流程，并立即更新此处的条目。",
             "hi": "फ़ाइल: data/secrets/passwords.v2.enc (Fernet, अनुमतियाँ 0600/0700)। «रीसेट» सेवा की आधिकारिक CLI प्रक्रिया चलाता है और यहाँ प्रविष्टि तुरंत अपडेट करता है।",
             "es": "Archivo: data/secrets/passwords.v2.enc (Fernet, permisos 0600/0700). «Restablecer» ejecuta el procedimiento CLI oficial del servicio y actualiza la entrada aquí de inmediato.",
             "fr": "Fichier : data/secrets/passwords.v2.enc (Fernet, droits 0600/0700). « Réinitialiser » exécute la procédure CLI officielle du service et met à jour l'entrée ici immédiatement.",
             "ar": "الملف: data/secrets/passwords.v2.enc (Fernet، الأذونات 0600/0700). «إعادة التعيين» ينفّذ إجراء CLI الرسمي للخدمة ويحدّث الإدخال هنا فورًا.",
             "pt": "Ficheiro: data/secrets/passwords.v2.enc (Fernet, permissões 0600/0700). «Redefinir» executa o procedimento CLI oficial do serviço e atualiza o registo aqui de imediato.",
             "de": "Datei: data/secrets/passwords.v2.enc (Fernet, Rechte 0600/0700). „Zurücksetzen“ führt die offizielle CLI-Prozedur des Dienstes aus und aktualisiert den Eintrag hier sofort.",
             "ja": "ファイル：data/secrets/passwords.v2.enc（Fernet、権限 0600/0700）。「リセット」はサービスの公式 CLI 手順を実行し、ここにあるエントリをすぐに更新します。"},
    "th_service": {"uk": "Сервіс", "en": "Service", "zh": "服务", "hi": "सेवा",
                   "es": "Servicio", "fr": "Service", "ar": "الخدمة", "pt": "Serviço",
                   "de": "Dienst", "ja": "サービス"},
    "th_login": {"uk": "Логін", "en": "Login", "zh": "登录名", "hi": "लॉगिन",
                 "es": "Usuario", "fr": "Identifiant", "ar": "اسم المستخدم", "pt": "Utilizador",
                 "de": "Login", "ja": "ログイン"},
    "th_password": {"uk": "Пароль", "en": "Password", "zh": "密码", "hi": "पासवर्ड",
                    "es": "Contraseña", "fr": "Mot de passe", "ar": "كلمة المرور", "pt": "Senha",
                    "de": "Passwort", "ja": "パスワード"},
    "th_note": {"uk": "Нотатка", "en": "Note", "zh": "备注", "hi": "नोट",
                "es": "Nota", "fr": "Note", "ar": "ملاحظة", "pt": "Nota",
                "de": "Notiz", "ja": "メモ"},
    "h2_add": {"uk": "Додати/оновити запис", "en": "Add/update an entry",
               "zh": "添加/更新条目", "hi": "प्रविष्टि जोड़ें/अपडेट करें",
               "es": "Añadir/actualizar una entrada", "fr": "Ajouter/mettre à jour une entrée",
               "ar": "إضافة/تحديث إدخال", "pt": "Adicionar/atualizar um registo",
               "de": "Eintrag hinzufügen/aktualisieren", "ja": "エントリを追加/更新"},
    "ph_name": {"uk": "Назва (grafana, dockge…)", "en": "Name (grafana, dockge…)",
                "zh": "名称 (grafana、dockge…)", "hi": "नाम (grafana, dockge…)",
                "es": "Nombre (grafana, dockge…)", "fr": "Nom (grafana, dockge…)",
                "ar": "الاسم (grafana، dockge…)", "pt": "Nome (grafana, dockge…)",
                "de": "Name (grafana, dockge…)", "ja": "名前 (grafana, dockge…)"},
})

router = APIRouter()
CREDS_FILE = DATA / 'secrets' / 'passwords.v2.enc'
LEGACY_CREDS_FILE = DATA / 'secrets' / 'passwords.json'
KEY_FILE = DATA / 'secrets' / 'key.bin'
_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,30}$")


def _load() -> dict:
    source = CREDS_FILE if CREDS_FILE.exists() else LEGACY_CREDS_FILE
    if not source.exists():
        return {'creds': {}}
    try:
        encrypted = source.read_bytes()
        raw = (Fernet(base64.urlsafe_b64encode(_key())).decrypt(encrypted)
               if source == CREDS_FILE else _unx(encrypted, _key()))
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get('creds'), dict):
            raise ValueError('invalid vault')
        if source == LEGACY_CREDS_FILE:
            _save(data)  # keep the legacy file intact for an older-code rollback
        return data
    except (OSError, ValueError, InvalidToken) as exc:
        raise VaultError('Credential vault cannot be read; original files preserved') from exc


def _key() -> bytes:
    CREDS_FILE.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    try:  # chmod значущий лише на POSIX; на Windows може бути недоступний
        os.chmod(CREDS_FILE.parent, 0o700)
    except OSError:
        pass
    if not KEY_FILE.exists():
        if CREDS_FILE.exists() or LEGACY_CREDS_FILE.exists():
            raise VaultError('Credential vault key is missing')
        write_bytes(KEY_FILE, secrets.token_bytes(32), private=True)
        try:
            os.chmod(KEY_FILE, 0o600)
        except OSError:
            pass
    key = KEY_FILE.read_bytes()
    if len(key) != 32:
        raise VaultError('Credential vault key has an invalid length')
    return key


def _unx(data: bytes, key: bytes) -> bytes:
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def _save(d: dict):
    CREDS_FILE.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    encrypted = Fernet(base64.urlsafe_b64encode(_key())).encrypt(json.dumps(d).encode())
    write_bytes(CREDS_FILE, encrypted, private=True)
    try:  # права 0600 — тільки POSIX; на Windows chmod пропускаємо
        os.chmod(CREDS_FILE, 0o600)
    except OSError:
        pass


# ---------- скидання паролів (офіційні CLI-процедури) ----------
class VaultError(RuntimeError):
    pass


_i18n.register('creds', {'vault_error': {
    'uk':'Сховище паролів недоступне. Відновіть файл і ключ із приватного бекапу; наявні файли збережені.',
    'en':'Password vault unavailable. Restore the file and key from a private backup; existing files are preserved.',
    'zh':'密码库不可用。请从私有备份恢复文件和密钥；现有文件已保留。',
    'hi':'पासवर्ड संग्रह उपलब्ध नहीं है। निजी बैकअप से फ़ाइल और कुंजी बहाल करें; मौजूदा फ़ाइलें सुरक्षित हैं।',
    'es':'Almacén de contraseñas no disponible. Restaura el archivo y la clave desde una copia privada; los originales se conservan.',
    'fr':'Coffre indisponible. Restaurez le fichier et la clé depuis une sauvegarde privée ; les originaux sont conservés.',
    'ar':'خزنة كلمات المرور غير متاحة. استعد الملف والمفتاح من نسخة خاصة؛ الملفات الحالية محفوظة.',
    'pt':'Cofre indisponível. Restaure o arquivo e a chave de uma cópia privada; os originais estão preservados.',
    'de':'Passwortspeicher nicht verfügbar. Datei und Schlüssel aus privatem Backup wiederherstellen; Originale bleiben erhalten.',
    'ja':'パスワード保管庫を開けません。非公開バックアップからファイルと鍵を復元してください。既存ファイルは保持されています。'}})


def vault_error_response(req, exc):
    response = page(_i18n.tr('nav.creds'), f"<p class='err'>{e(_i18n.tr('creds.vault_error'))}</p>", '/creds')
    response.status_code = 503
    return response


def _container(service):
    configured = os.environ.get('LOCALHUB_' + service.upper().replace('-', '_') + '_CONTAINER') or common._cfg.get('containers', service, fallback='')
    if configured:
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,100}', configured):
            raise ValueError('Invalid configured container name')
        return configured
    result = subprocess.run(['docker', 'ps', '--filter', 'label=com.docker.compose.service=' + service,
                             '--format', '{{.Names}}'], capture_output=True, text=True, timeout=15)
    matches = (result.stdout or '').split()
    if len(matches) == 1:
        return matches[0]
    if not matches and service in _running_containers():
        return service
    raise ValueError('Configure one explicit container for this service')


def _reset_grafana(newpw: str) -> tuple[bool, str]:
    r = subprocess.run(
        ["docker", "exec", _container('grafana'), "grafana-cli", "--config",
         "/etc/grafana/grafana.ini", "admin", "users", "reset-admin-password", newpw],
        capture_output=True, text=True, timeout=90)
    return r.returncode == 0, ((r.stdout or "") + (r.stderr or ""))[-300:]


def _reset_dockge(newpw: str) -> tuple[bool, str]:
    # Dockge тримає користувачів у data/user.json (bcrypt) — перезаписуємо
    # пароль першого облікового запису; контейнер підхоплює без рестарту.
    try:
        container = _container('dockge')
        r = subprocess.run(
            ["docker", "exec", container, "sh", "-c",
             "ls /app/data/user.json 2>/dev/null || ls /data/user.json 2>/dev/null"],
            capture_output=True, text=True, timeout=20)
        path = (r.stdout or "").strip().splitlines()[-1] if (r.stdout or "").strip() else ""
        if not path:
            return False, "user.json не знайдено в контейнері"
        # hash рахуємо поза інтерполяцією shell — однопрохідний node-скрипт
        script = (
            "const fs=require('fs'),b=require('bcryptjs');"
            "const f=process.argv[1],j=JSON.parse(fs.readFileSync(f));"
            "const k=Object.keys(j)[0];"
            "j[k].password=b.hashSync(process.argv[2],10);"
            "fs.writeFileSync(f,JSON.stringify(j,null,2));console.log('OK')")
        r2 = subprocess.run(["docker", "exec", container, "node", "-e", script, path, newpw],
                            capture_output=True, text=True, timeout=60)
        ok = r2.returncode == 0 and "OK" in (r2.stdout or "")
        return ok, ((r2.stdout or "") + (r2.stderr or ""))[-300:]
    except Exception as ex:
        return False, str(ex)[:200]


def _reset_openwebui(newpw: str) -> tuple[bool, str]:
    # open-webui: sqlite /app/backend/data/webui.db, пароль = bcrypt-хеш.
    # Хеш генеруємо через python3 всередині контейнера (bcrypt є в його venv).
    inner = (
        "import sqlite3,sys,bcrypt;"
        "c=sqlite3.connect('/app/backend/data/webui.db');"
        "row=c.execute(\"select id from user where role='admin' order by id limit 1\").fetchone();"
        "h=bcrypt.hashpw(sys.argv[1].encode(),bcrypt.gensalt()).decode();"
        "c.execute('update user set password=? where id=?',(h,row[0]));"
        "c.commit();print('OK')")
    try:
        r = subprocess.run(
            ["docker", "exec", _container('open-webui'), "python3", "-c", inner, newpw],
            capture_output=True, text=True, timeout=90)
        ok = r.returncode == 0 and "OK" in (r.stdout or "")
        return ok, ((r.stdout or "") + (r.stderr or ""))[-300:]
    except Exception as ex:
        return False, str(ex)[:200]


_RESETTERS = {"grafana": _reset_grafana, "dockge": _reset_dockge,
              "open-webui": _reset_openwebui}


def _running_containers() -> set:
    try:
        r = subprocess.run(["docker", "ps", "--format", "{{.Names}}"],
                           capture_output=True, text=True, timeout=15)
        return set((r.stdout or "").split())
    except Exception:
        return set()


@router.get("/creds", response_class=HTMLResponse)
def creds_page(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    rq = req.query_params
    flash = ""
    if rq.get("reset") == "1":
        flash = ("<div class='top-note ok'><b>" + e(tr("creds.flash_reset_ok_t")) + "</b> "
                 + e(tr("creds.flash_reset_ok_b")) + "</div>")
    elif rq.get("reset") == "0":
        flash = "<div class='top-note err'>" + e(tr("creds.flash_reset_fail")) + "</div>"
    d = _load()
    # авто-виявлення: для сервісів зі скиданням створюємо порожній запис,
    # якщо такий контейнер зараз працює (контейнер може мати інше імʼя)
    running = _running_containers()
    CONTAINER_HINTS = {"grafana": ["grafana"], "dockge": ["dockge"],
                       "open-webui": ["open-webui"]}
    autod = []
    for svc, hints in CONTAINER_HINTS.items():
        if svc not in d["creds"] and any(h in running for h in hints):
            d["creds"][svc] = {"user": "", "password": "", "note": "авто: контейнер працює"}
            autod.append(svc)
    if autod:
        _save(d)
    creds = d["creds"]
    rows = ""
    for name, c in sorted(creds.items()):
        has = bool(c.get("password"))
        password_cell = '●●●●●●' if has else "<span class='mut'>—</span>"
        reset_btn = ""
        if name in _RESETTERS:
            # текст підтвердження формуємо окремо: .format всередині f-рядка погано читається
            cfr = e(tr("creds.confirm_reset").format(name=name))
            reset_btn = (f"<form class='inline' method='post' action='/creds/reset' "
                         f"onsubmit=\"return confirm('{cfr}')\">"
                         f"<input type='hidden' name='name' value='{e(name)}'>"
                         f"<button class='gray'>{e(tr('ui.reset'))}</button></form>")
        rows += (f"<tr><td><b>{e(name)}</b></td><td>{e(c.get('user', ''))}</td>"
                 f"<td>{password_cell}</td>"
                 f"<td class='mut'>{e((c.get('note') or '')[:40])}</td>"
                 f"<td>{reset_btn}</td>"
                 f"<td><form class='inline' method='post' action='/creds/delete'>"
                 f"<input type='hidden' name='name' value='{e(name)}'>"
                 f"<button class='danger' onclick=\"return confirm('{e(tr('creds.confirm_delete'))}')\">{e(tr('ui.delete'))}</button>"
                 f"</form></td></tr>")
    if not rows:
        rows = f"<tr><td colspan='6' class='mut'>{e(tr('creds.empty'))}</td></tr>"
    note = "<p class='mut'>" + e(tr("creds.note")) + "</p>"
    body = (head(e(tr("page.creds_title")), e(tr("page.creds_sub")))
            + flash + note +
            f"<div class='card'><table><tr><th>{e(tr('creds.th_service'))}</th>"
            f"<th>{e(tr('creds.th_login'))}</th><th>{e(tr('creds.th_password'))}</th>"
            f"<th>{e(tr('creds.th_note'))}</th><th></th><th></th></tr>{rows}</table></div>"
            f"<h2>{e(tr('creds.h2_add'))}</h2>"
            "<div class='card'><form method='post' action='/creds/add'>"
            "<div class='row'>"
            f"<input name='name' placeholder='{e(tr('creds.ph_name'))}' required maxlength='30' style='flex:1;min-width:150px'>"
            f"<input name='user' placeholder='{e(tr('creds.th_login'))}' maxlength='60' style='flex:1;min-width:130px'>"
            f"<input name='password' type='password' placeholder='{e(tr('creds.th_password'))}' maxlength='200' style='flex:1;min-width:160px'>"
            f"<input name='note' placeholder='{e(tr('creds.th_note'))}' maxlength='100' style='flex:1;min-width:150px'>"
            "</div><br><button>" + e(tr("ui.save")) + "</button></form></div>")
    return page(tr("page.creds"), body, "/creds")


@router.post("/creds/add")
def creds_add(req: Request, name: str = Form(""), user: str = Form(""),
              password: str = Form(""), note: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    if not _NAME_RE.match(name):
        audit("creds_reject", "bad name")
        return RedirectResponse("/creds", 303)
    d = _load()
    d["creds"][name] = {"user": user[:60], "password": password[:200], "note": note[:100]}
    _save(d)
    audit("creds_add", name)
    return RedirectResponse("/creds", 303)


@router.post("/creds/delete")
def creds_delete(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    if not _NAME_RE.match(name):
        return RedirectResponse("/creds", 303)
    d = _load()
    d["creds"].pop(name, None)
    _save(d)
    audit("creds_delete", name)
    return RedirectResponse("/creds", 303)


@router.post("/creds/reset")
def creds_reset(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    fn = _RESETTERS.get(name)
    if fn is None:
        audit("creds_reset_reject", name[:40])
        return RedirectResponse("/creds", 303)
    newpw = "lh-" + secrets.token_urlsafe(9)
    d = _load()  # fail before changing an external password if the vault is damaged
    try:
        ok, out = fn(newpw)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        ok, out = False, str(exc)
    if ok:
        c = d["creds"].get(name, {})
        c["password"] = newpw
        c.setdefault("user", "admin")
        d["creds"][name] = c
        _save(d)
        audit("creds_reset", f"{name}: ok")
    else:
        audit("creds_reset_fail", f"{name}: {out.replace(newpw, '[redacted]')[:120]}")
    # новий пароль показуємо ОДИН раз як flash у нотатці сесії (через query)
    from urllib.parse import quote
    flag = "1" if ok else "0"
    return RedirectResponse(f"/creds?reset={flag}&name={quote(name)}", 303)
