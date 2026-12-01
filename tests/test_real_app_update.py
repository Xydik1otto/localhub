"""Actual FastAPI process: setup, CSRF restart, acceptance and HTTP rollback."""
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time

import httpx
from release_manager import Releases, managed_files
from test_release_transactions import archive
from test_supervisor_integration import wait_for


def test_real_application_survives_update_and_preserves_login_on_rollback(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    root, data = tmp_path/'app', tmp_path/'private-data'
    root.mkdir(); data.mkdir()
    for name in managed_files(repo):
        target = root/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo/name, target)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    env = dict(os.environ, LOCALHUB_DATA_DIR=str(data), LOCALHUB_PORT=str(port),
        LOCALHUB_HOST_IP='127.0.0.1', LOCALHUB_ALLOWED_HOSTS='127.0.0.1',
        LOCALHUB_CFG=str(tmp_path/'no-config'), HOME=str(tmp_path), USERPROFILE=str(tmp_path),
        LOCALHUB_HEALTH_TIMEOUT='10', LOCALHUB_HEALTH_GRACE='.2')
    with (tmp_path/'guardian.log').open('wb') as log, httpx.Client(
            base_url=f'http://127.0.0.1:{port}', trust_env=False, timeout=8) as client:
        child = subprocess.Popen([sys.executable, str(root/'supervisor.py')],
                                 cwd=root, env=env, stdout=log, stderr=log)
        try:
            def health():
                try:
                    return client.get('/healthz').json()
                except httpx.TransportError:
                    return {}
            wait_for(lambda: health().get('status') == 'ok', timeout=20)
            old = health()['version']
            client.get('/login')
            initial = (data/'INITIAL_PASSWORD.txt').read_text().strip()
            assert client.post('/login', data={'pw':initial}).status_code == 303
            def csrf(path):
                return re.search(r'name="csrf-token" content="([a-f0-9]+)"', client.get(path).text)[1]
            response = client.post('/setup', data={'_csrf':csrf('/setup'), 'label':'Upgrade test',
                'language':'en', 'password':'disposable-test-password',
                'confirm':'disposable-test-password', 'services':''})
            assert response.status_code == 303
            manager = Releases(root, data)
            files = {f'repo/{n}':(root/n).read_bytes() for n in managed_files(root)}
            files['repo/common.py'] = files['repo/common.py'].replace(
                f'PANEL_VERSION = "{old}"'.encode(), b'PANEL_VERSION = "99.0.0-beta.1"')
            manager.prepare(archive(tmp_path/'candidate.tar.gz', files), '99.0.0-beta.1')
            token = csrf('/updates/panel')
            assert client.post('/updates/panel/restart', headers={'X-CSRF-Token':token}).status_code == 202
            wait_for(lambda: manager.status().get('state') == 'active', timeout=25)
            assert health()['version'] == '99.0.0-beta.1'
            assert client.get('/setup').headers['location'] == '/'
            assert b'Upgrade test' in (data/'profile.json').read_bytes()
            token = csrf('/updates/panel')
            assert client.post('/updates/panel/rollback', headers={'X-CSRF-Token':token}).status_code == 202
            wait_for(lambda: manager.status().get('state') == 'rolled_back', timeout=25)
            wait_for(lambda: health().get('version') == old)
            assert client.get('/setup').headers['location'] == '/'
            assert not (data/'INITIAL_PASSWORD.txt').exists()
        finally:
            (data/'updates'/'supervisor.stop').write_text('stop', encoding='ascii')
            child.wait(timeout=30)
