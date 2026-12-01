"""Real loopback processes: successful update, failed boot and interrupted update."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

import pytest
from release_manager import Releases
from test_release_transactions import archive

REPO = Path(__file__).resolve().parents[1]
PROGRAM = r'''
import json,os,threading,time,signal
from pathlib import Path
from http.server import BaseHTTPRequestHandler,HTTPServer
VERSION=__VERSION__
class App:
 def openapi(self):
  return {'paths':dict.fromkeys(['/', '/login', '/chat', '/datasets', '/setup', '/healthz', '/updates/panel','/creds'])}
app=App()
if __name__=='__main__':
 if __FAIL__: raise RuntimeError('candidate startup failed')
 class Handler(BaseHTTPRequestHandler):
  def log_message(self,*a): pass
  def do_GET(self):
   self.send_response(200);self.end_headers()
   self.wfile.write(b'LocalHub' if self.path=='/login' else json.dumps({'status':'ok','boot_id':os.environ.get('LOCALHUB_BOOT_ID'),'pid':os.getpid(),'version':VERSION}).encode())
 server=HTTPServer(('127.0.0.1',int(os.environ['LOCALHUB_PORT'])),Handler)
 def stop(*args): threading.Thread(target=server.shutdown,daemon=True).start()
 signal.signal(signal.SIGTERM,stop)
 def watch():
  while not Path(os.environ['LOCALHUB_STOP_FILE']).exists(): time.sleep(.05)
  stop()
 threading.Thread(target=watch,daemon=True).start()
 server.serve_forever(poll_interval=.1)
'''


def program(version, fail=False):
    return PROGRAM.replace('__VERSION__', repr(version)).replace('__FAIL__', repr(fail))


def wait_for(fn, timeout=15):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        try:
            result=fn()
            if result: return result
        except (OSError, ValueError): pass
        time.sleep(.1)
    pytest.fail('Condition did not become true')


@pytest.fixture
def instance(tmp_path, request):
    root, data = tmp_path/'app', tmp_path/'data'
    root.mkdir(); data.mkdir()
    (root/'main.py').write_text(program('old'),encoding='utf-8')
    (root/'common.py').write_text('# old',encoding='utf-8')
    (root/'requirements.txt').write_text('',encoding='utf-8')
    (data/'auth.json').write_text('{"keep":true}',encoding='utf-8')
    if getattr(request, 'param', None) == 'interrupted':
        releases = Releases(root, data)
        releases.prepare(archive(tmp_path/'interrupted.tar.gz', {
            'repo/main.py': program('unfinished'), 'repo/common.py': '# new',
            'repo/requirements.txt': '', 'repo/added.py': 'added=True'}), 'interrupted')
        releases.install(releases.status())
        # Simulate a guardian crash after copying code, before accepting it.
        assert releases.status()['state'] == 'verifying'
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0)); port=listener.getsockname()[1]
    env=dict(os.environ,LOCALHUB_PORT=str(port),LOCALHUB_HOST_IP='127.0.0.1',
             LOCALHUB_ALLOWED_HOSTS='127.0.0.1',LOCALHUB_HEALTH_TIMEOUT='3',LOCALHUB_HEALTH_GRACE='.2',
             LOCALHUB_CFG=str(tmp_path/'no-config'))
    log=(tmp_path/'supervisor.log').open('wb')
    child=subprocess.Popen([sys.executable,str(REPO/'supervisor.py'),'--root',str(root),'--data',str(data)],env=env,stdout=log,stderr=log)
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def health():
        with opener.open(f'http://127.0.0.1:{port}/healthz',timeout=1) as response:
            return json.load(response)
    try:
        wait_for(lambda: health()['version']=='old')
        yield Releases(root,data), health
    finally:
        # Ask the guardian to stop through its normal signal path. Windows
        # terminate does not forward signals, so stop the owned child first.
        (data/'updates'/'supervisor.stop').write_text('stop',encoding='ascii')
        child.wait(timeout=8)
        log.close()


@pytest.mark.parametrize('fails', [False, True])
def test_real_guardian_applies_or_rolls_back_candidate(instance,tmp_path,fails):
    releases, health=instance
    source=archive(tmp_path/'release.tar.gz',{'repo/main.py':program('new',fails),
        'repo/common.py':'# new','repo/requirements.txt':'','repo/new_module.py':'x=1'})
    releases.prepare(source,'v1')
    releases.request('restart')
    state='rolled_back' if fails else 'active'
    wait_for(lambda: releases.status().get('state')==state)
    assert wait_for(health)['version']==('old' if fails else 'new')
    assert json.loads((releases.data/'auth.json').read_text())=={'keep':True}
    if not fails:
        (releases.data/'auth.json').write_text('{"keep":"newer"}',encoding='utf-8')
        releases.request('rollback')
        wait_for(lambda: releases.status().get('state')=='rolled_back')
        assert wait_for(health)['version']=='old'
        assert json.loads((releases.data/'auth.json').read_text())=={'keep':'newer'}
    assert not (releases.root/'new_module.py').exists()


@pytest.mark.parametrize('instance', ['interrupted'], indirect=True)
def test_guardian_recovers_unaccepted_release_before_starting_application(instance):
    releases, health = instance
    assert releases.status()['state'] == 'rolled_back'
    assert health()['version'] == 'old'
    assert not (releases.root/'added.py').exists()
    assert json.loads((releases.data/'auth.json').read_text()) == {'keep': True}
