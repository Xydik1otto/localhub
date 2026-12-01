import json
import re

import pytest
from fastapi.testclient import TestClient

import common
import i18n
import main


@pytest.fixture
def first_run(tmp_path, monkeypatch):
    for name, path in {'DATA': tmp_path, 'AUTH_FILE': tmp_path/'auth.json',
                       'SERVICES_FILE': tmp_path/'services.json', 'PROFILE_FILE': tmp_path/'profile.json',
                       'AUDIT_FILE': tmp_path/'audit.jsonl'}.items():
        monkeypatch.setattr(common, name, path)
    monkeypatch.setattr(i18n, 'LANG_FILE', tmp_path / 'lang.json')
    return TestClient(main.app), tmp_path


def csrf(client):
    return re.search(r'csrf-token" content="([a-f0-9]+)', client.get('/setup').text).group(1)


def test_clean_first_run_requires_login_then_setup_and_rotates_initial_password(first_run):
    client, data = first_run
    assert client.get('/setup', follow_redirects=False).headers['location'] == '/login'
    client.get('/login')
    initial = (data/'INITIAL_PASSWORD.txt').read_text(encoding='utf-8').strip()
    client.post('/login', data={'pw': initial}, follow_redirects=False)
    assert client.get('/', follow_redirects=False).headers['location'] == '/setup'
    form = {'_csrf': csrf(client), 'label': 'My NAS', 'password': 'new-password-1234',
            'confirm': 'new-password-1234', 'language': 'en',
            'services': 'Photos | http://192.168.50.3:2283'}
    assert client.post('/setup', data=form, follow_redirects=False).status_code == 303
    auth = common.load_auth()
    assert not auth['setup_required'] and common.check_pw(form['password'], auth)
    assert not common.check_pw(initial, auth)
    assert not (data/'INITIAL_PASSWORD.txt').exists()
    assert common.server_label() == 'My NAS'
    assert common.get_services()[0]['port'] == 2283
    assert client.get('/setup', follow_redirects=False).headers['location'] == '/'
    assert i18n._user_lang() == 'en'


def test_invalid_setup_keeps_initial_credentials_and_user_data(first_run):
    client, data = first_run
    client.get('/login')
    initial = (data/'INITIAL_PASSWORD.txt').read_text(encoding='utf-8').strip()
    client.post('/login', data={'pw': initial}, follow_redirects=False)
    response = client.post('/setup', data={'_csrf': csrf(client), 'label': 'test',
                                         'password': 'short', 'confirm': 'different'}, follow_redirects=False)
    assert response.headers['location'] == '/setup?error=invalid'
    assert common.check_pw(initial, common.load_auth()) and common.load_auth()['setup_required']
    assert not common.PROFILE_FILE.exists()


def test_existing_installation_is_not_sent_through_setup(first_run):
    client, data = first_run
    auth = common.load_auth()
    auth.pop('setup_required')
    common.save_auth(auth)
    password = (data/'INITIAL_PASSWORD.txt').read_text(encoding='utf-8').strip()
    client.post('/login', data={'pw': password}, follow_redirects=False)
    assert client.get('/setup', follow_redirects=False).headers['location'] == '/'
    assert client.post('/setup', data={'_csrf': re.search(r'csrf-token" content="([a-f0-9]+)', client.get('/login').text).group(1)}, follow_redirects=False).headers['location'] == '/'
