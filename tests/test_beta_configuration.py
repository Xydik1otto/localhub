import json
import os
from pathlib import Path
import subprocess
import sys


def configuration(home, **overrides):
    env = {k: v for k, v in os.environ.items() if not k.startswith('LOCALHUB_')}
    env.update(HOME=str(home), USERPROFILE=str(home), LOCALHUB_DATA_DIR=str(home/'state'), **overrides)
    script = """import json,common,app_release,app_backup,app_installer
print(json.dumps(dict(host=common.HOST_IP,label=common.server_label(),ollama=common.OLLAMA,
 whitelist=sorted(common.DOCKER_WHITELIST),services=common.get_services(),
 backup=app_backup.DEFAULT_DEST,stacks=str(app_installer.INFRA_DIR),app=str(app_release.APP_DIR))))"""
    result = subprocess.run([sys.executable, '-c', script], env=env, capture_output=True, text=True, check=True, timeout=20)
    return json.loads(result.stdout)


def test_clean_install_has_no_assumed_services_or_container_permissions(tmp_path):
    state = configuration(tmp_path)
    assert state['host'] == '127.0.0.1'
    assert state['services'] == [] and state['whitelist'] == []
    assert Path(state['backup']) == tmp_path/'localhub_backups'
    assert Path(state['app']) == Path(__file__).resolve().parents[1]
    if os.name != 'nt':
        assert (tmp_path/'state').stat().st_mode & 0o777 == 0o700


def test_legacy_configuration_and_explicit_overrides_remain_supported(tmp_path):
    cfg = tmp_path/'.config/localhub.cfg'
    cfg.parent.mkdir()
    cfg.write_text('[server]\nhost_ip=10.20.0.8\nlabel=My NAS\ndocker_whitelist=photos,files\nollama_url=http://10.20.0.9:11434\n', encoding='utf-8')
    state = configuration(tmp_path, LOCALHUB_STACKS_DIR=str(tmp_path/'my stacks'))
    assert state['host'] == '10.20.0.8' and state['label'] == 'My NAS'
    assert state['whitelist'] == ['files', 'photos']
    assert state['ollama'] == 'http://10.20.0.9:11434'
    assert Path(state['stacks']) == tmp_path/'my stacks'/'installs'
