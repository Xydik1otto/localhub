"""Authenticated first-run setup. Existing installations stay configured."""
import hashlib
import json
import secrets
import shutil
from urllib.parse import urlsplit

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

import common
import i18n
from json_store import write_json

router = APIRouter()
_ROWS = {'title': {'uk': 'Перший запуск',
           'en': 'First run',
           'zh': '首次启动',
           'hi': 'पहला आरंभ',
           'es': 'Primer inicio',
           'fr': 'Premier démarrage',
           'ar': 'التشغيل الأول',
           'pt': 'Primeiro início',
           'de': 'Erster Start',
           'ja': '初回設定'},
 'intro': {'uk': 'Налаштуйте свою панель. Docker та Ollama необов’язкові.',
           'en': 'Set up your panel. Docker and Ollama are optional.',
           'zh': '设置面板。Docker 和 Ollama 是可选的。',
           'hi': 'अपना पैनल सेट करें। Docker और Ollama वैकल्पिक हैं।',
           'es': 'Configura tu panel. Docker y Ollama son opcionales.',
           'fr': 'Configurez le panneau. Docker et Ollama sont facultatifs.',
           'ar': 'أعدّ اللوحة. Docker وOllama اختياريان.',
           'pt': 'Configure o painel. Docker e Ollama são opcionais.',
           'de': 'Panel einrichten. Docker und Ollama sind optional.',
           'ja': 'パネルを設定します。Docker と Ollama は任意です。'},
 'label': {'uk': 'Назва сервера',
           'en': 'Server name',
           'zh': '服务器名称',
           'hi': 'सर्वर का नाम',
           'es': 'Nombre del servidor',
           'fr': 'Nom du serveur',
           'ar': 'اسم الخادم',
           'pt': 'Nome do servidor',
           'de': 'Servername',
           'ja': 'サーバー名'},
 'password': {'uk': 'Новий пароль адміністратора (від 12 символів)',
              'en': 'New admin password (12 characters or more)',
              'zh': '新管理员密码（至少12个字符）',
              'hi': 'नया व्यवस्थापक पासवर्ड (कम से कम 12 अक्षर)',
              'es': 'Nueva contraseña (12 caracteres o más)',
              'fr': 'Nouveau mot de passe (12 caractères minimum)',
              'ar': 'كلمة مرور جديدة للمسؤول (12 حرفًا على الأقل)',
              'pt': 'Nova senha (12 caracteres ou mais)',
              'de': 'Neues Admin-Passwort (mindestens 12 Zeichen)',
              'ja': '新しい管理者パスワード（12文字以上）'},
 'confirm': {'uk': 'Повторіть пароль',
             'en': 'Confirm password',
             'zh': '确认密码',
             'hi': 'पासवर्ड की पुष्टि करें',
             'es': 'Repite la contraseña',
             'fr': 'Confirmez le mot de passe',
             'ar': 'تأكيد كلمة المرور',
             'pt': 'Confirme a senha',
             'de': 'Passwort bestätigen',
             'ja': 'パスワードの確認'},
 'services': {'uk': 'Посилання на сервіси (необов’язково)',
              'en': 'Service links (optional)',
              'zh': '服务链接（可选）',
              'hi': 'सेवा लिंक (वैकल्पिक)',
              'es': 'Enlaces a servicios (opcional)',
              'fr': 'Liens des services (facultatif)',
              'ar': 'روابط الخدمات (اختياري)',
              'pt': 'Links dos serviços (opcional)',
              'de': 'Dienstlinks (optional)',
              'ja': 'サービスのリンク（任意）'},
 'format': {'uk': 'Один рядок на сервіс: Назва | http://адреса:порт. Можна додати пізніше.',
            'en': 'One service per line: Name | http://address:port. You can add these later.',
            'zh': '每行一个服务：名称 | http://地址:端口。可稍后添加。',
            'hi': 'प्रति पंक्ति: नाम | http://पता:पोर्ट। बाद में जोड़ सकते हैं।',
            'es': 'Un servicio por línea: Nombre | http://dirección:puerto. Puedes añadirlos después.',
            'fr': 'Un service par ligne : Nom | http://adresse:port. Ajout possible plus tard.',
            'ar': 'خدمة في كل سطر: الاسم | http://العنوان:المنفذ. يمكن الإضافة لاحقًا.',
            'pt': 'Um serviço por linha: Nome | http://endereço:porta. Pode adicionar depois.',
            'de': 'Ein Dienst je Zeile: Name | http://Adresse:Port. Später ergänzbar.',
            'ja': '1行に1件：名前 | http://アドレス:ポート。後で追加できます。'},
 'finish': {'uk': 'Завершити налаштування',
            'en': 'Finish setup',
            'zh': '完成设置',
            'hi': 'सेटअप पूरा करें',
            'es': 'Terminar configuración',
            'fr': 'Terminer la configuration',
            'ar': 'إكمال الإعداد',
            'pt': 'Concluir configuração',
            'de': 'Einrichtung abschließen',
            'ja': '設定を完了'},
 'invalid': {'uk': 'Перевірте назву, пароль і формат посилань. Паролі мають збігатися.',
             'en': 'Check the name, password and service links. Passwords must match.',
             'zh': '请检查名称、密码和链接。密码必须一致。',
             'hi': 'नाम, पासवर्ड और लिंक जाँचें। पासवर्ड समान होने चाहिए।',
             'es': 'Revisa el nombre, la contraseña y los enlaces. Las contraseñas deben coincidir.',
             'fr': 'Vérifiez le nom, le mot de passe et les liens. Les mots de passe doivent correspondre.',
             'ar': 'تحقق من الاسم وكلمة المرور والروابط. يجب تطابق كلمتي المرور.',
             'pt': 'Verifique o nome, a senha e os links. As senhas devem coincidir.',
             'de': 'Name, Passwort und Links prüfen. Passwörter müssen übereinstimmen.',
             'ja': '名前、パスワード、リンクを確認してください。パスワードは一致する必要があります。'}}
for key, row in _ROWS.items():
    i18n.register('setup', {key: row})


def parse_services(text):
    result = []
    for line in text.splitlines():
        if not line.strip():
            continue
        name, url = (part.strip() for part in line.split('|', 1))
        address = urlsplit(url)
        if (not 1 <= len(name) <= 80 or address.scheme not in ('http', 'https')
                or not address.hostname or address.username or address.password):
            raise ValueError('invalid service')
        port = address.port or (443 if address.scheme == 'https' else 80)
        result.append(dict(name=name, url=url, port=port, group='Services', desc=''))
        if len(result) > 20:
            raise ValueError('too many services')
    return result


@router.get('/setup')
def setup_page(req: Request, error: str = ''):
    if not common.session_ok(req):
        return RedirectResponse('/login', 303)
    if not common.load_auth().get('setup_required', False):
        return RedirectResponse('/', 303)
    tr = i18n.tr
    e = common.e
    field = lambda key, content: f"<label style='display:block;margin:14px 0'>{e(tr('setup.'+key))}{content}</label>"
    body = common.head(tr('setup.title'), tr('setup.intro'))
    if error:
        body += f"<p class='err' role='alert'>{e(tr('setup.invalid'))}</p>"
    body += "<div class='card'><form method='post' action='/setup'>"
    body += field('label', f"<input name='label' required maxlength='80' value='{e(common.server_label())}' style='width:100%'>")
    body += f"<label>{e(tr('ui.language'))}<select name='language'>{common.LANGS_UI(i18n._user_lang())}</select></label>"
    body += field('password', "<input name='password' type='password' autocomplete='new-password' minlength='12' maxlength='128' required style='width:100%'>")
    body += field('confirm', "<input name='confirm' type='password' autocomplete='new-password' required style='width:100%'>")
    body += field('services', "<textarea name='services' rows='3' style='width:100%'></textarea>")
    body += f"<p class='mut'>{e(tr('setup.format'))}</p>"
    body += f"<button>{e(tr('setup.finish'))}</button></form></div>"
    return common.page(tr('setup.title'), body, '/setup')


@router.post('/setup')
def setup_save(req: Request, label: str = Form(''), language: str = Form('uk'),
               password: str = Form(''), confirm: str = Form(''), services: str = Form('')):
    if not common.session_ok(req):
        return RedirectResponse('/login', 303)
    with common.AUTH_LOCK:
        auth = common.load_auth()
        if not auth.get('setup_required', False):
            return RedirectResponse('/', 303)
        try:
            if not label.strip() or len(label) > 80 or not 12 <= len(password) <= 128 or password != confirm:
                raise ValueError('invalid setup')
            if language not in i18n.SUPPORTED:
                raise ValueError('invalid language')
            selected = parse_services(services)
        except ValueError:
            return RedirectResponse('/setup?error=invalid', 303)
        write_json(common.PROFILE_FILE, {'label': label.strip()})
        if not common.SERVICES_FILE.exists() or not common.get_services():
            common.save_services(selected)
        i18n.set_lang(language)
        salt = secrets.token_bytes(16)
        auth.update(salt=salt.hex(), hash=hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 200_000).hex(),
                    secret=secrets.token_hex(32), setup_required=False, fails=0, locked_until=0)
        common.save_auth(auth)
        (common.DATA / 'INITIAL_PASSWORD.txt').unlink(missing_ok=True)
        common.set_ip(req)
        common.audit('setup_complete')
        return common.set_session(RedirectResponse('/', 303))
