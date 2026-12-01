import base64
import json
import re
import time

import pytest
from fastapi import FastAPI, Request, UploadFile, File, Form
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.testclient import TestClient

import common
from web_security import WebSecurity


@pytest.fixture
def secure_app(tmp_path, monkeypatch):
    monkeypatch.setattr(common, 'DATA', tmp_path)
    monkeypatch.setattr(common, 'AUTH_FILE', tmp_path / 'auth.json')
    auth = common.load_auth()
    auth['setup_required'] = False
    common.save_auth(auth)
    app = FastAPI()
    app.add_middleware(WebSecurity)
    @app.get('/')
    @app.get('/chat/token')
    def index():
        return HTMLResponse('<html><head></head><body><form method="post" action="/settings/change"><input name="value"></form></body></html>')
    @app.get('/session')
    def session():
        return common.set_session(JSONResponse({'ok': True}))
    @app.post('/settings/change')
    def change(value: str = Form('')):
        return {'value': value}
    @app.post('/chat/send')
    async def send(req: Request):
        return await req.json()
    @app.post('/datasets/upload')
    async def upload(file: UploadFile = File(...)):
        return {'content': (await file.read()).decode()}
    return app


def signed_client(app, guest=False, base='http://testserver'):
    client = TestClient(app, base_url=base)
    if guest:
        (common.DATA / 'users.json').write_text(json.dumps({'users': [
            {'name': 'guest', 'enabled': True, 'allowed': ['/settings', '/chat', '/datasets']}]}), encoding='utf-8')
        payload = base64.urlsafe_b64encode(json.dumps({'who': 'guest', 'role': 'guest',
                                                     'exp': time.time()+60}).encode()).decode()
        client.cookies.set('lh_guest', payload + '.' + common.sign(payload, common.load_auth()['secret']))
    else:
        client.get('/session')
    return client


def token(client):
    response = client.get('/chat/token' if client.cookies.get('lh_guest') else '/')
    assert response.headers['cache-control'] == 'no-store'
    return re.search(r'csrf-token" content="([a-f0-9]+)', response.text).group(1)


def test_csrf_rejects_missing_and_cross_origin_and_accepts_real_form(secure_app):
    client = signed_client(secure_app)
    csrf = token(client)
    assert client.post('/settings/change', data={'value': 'bad'}).status_code == 403
    assert client.post('/settings/change', data={'_csrf': csrf, 'value': 'ok'}).json() == {'value': 'ok'}
    assert client.post('/settings/change', data={'_csrf': csrf}, headers={'Origin': 'http://evil.test'}).status_code == 403
    assert client.post('/settings/change', data={'_csrf': csrf}, headers={'Origin': 'null'}).status_code in (400, 403)
    assert client.post('/settings/change', data={'_csrf': csrf}, headers={'Origin': 'http://testserver:80'}).status_code == 200


def test_ajax_and_multipart_bodies_survive_security_validation(secure_app):
    client = signed_client(secure_app)
    csrf = token(client)
    assert client.post('/chat/send', json={'message': 'hello'}, headers={'X-CSRF-Token': csrf}).json() == {'message': 'hello'}
    response = client.post('/datasets/upload', data={'_csrf': csrf}, files={'file': ('test.txt', b'hello')})
    assert response.status_code == 200 and response.json() == {'content': 'hello'}


def test_hosts_cookies_and_response_headers(secure_app):
    assert TestClient(secure_app, base_url='http://evil.test').get('/').status_code == 400
    client = TestClient(secure_app, base_url='https://testserver')
    response = client.get('/session')
    cookie = response.headers['set-cookie'].lower()
    assert 'secure' in cookie and 'httponly' in cookie and 'samesite=strict' in cookie
    assert response.headers['x-frame-options'] == 'DENY'
    assert response.headers['x-content-type-options'] == 'nosniff'


def test_guest_is_not_an_administrator_even_with_legacy_settings_grant(secure_app):
    client = signed_client(secure_app, guest=True)
    assert client.post('/settings/change', data={}).status_code == 403
    csrf = token(client)
    assert client.post('/chat/send', json={'ok': True}, headers={'X-CSRF-Token': csrf}).status_code == 200
    (common.DATA / 'users.json').write_text('{broken', encoding='utf-8')
    response = client.post('/chat/send', json={}, headers={'X-CSRF-Token': csrf}, follow_redirects=False)
    assert response.status_code == 303 and response.headers['location'] == '/users/guest-login'


def test_csrf_token_is_bound_to_the_session(secure_app):
    first, second = signed_client(secure_app), signed_client(secure_app)
    # Sessions include expiry, so they have different signed values.
    assert second.post('/settings/change', data={'_csrf': token(first)}).status_code == 403


def test_renaming_guest_cookie_does_not_grant_admin_role(secure_app):
    client = signed_client(secure_app, guest=True)
    guest = client.cookies.get('lh_guest')
    client.cookies.clear()
    client.cookies.set('lh_session', guest)
    response = client.get('/settings/change', follow_redirects=False)
    assert response.status_code == 403
    response = client.post('/settings/change', data={}, follow_redirects=False)
    assert response.status_code == 403
