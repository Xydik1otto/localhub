import json
import subprocess

import pytest
import app_creds as vault


@pytest.fixture
def storage(tmp_path, monkeypatch):
    for name, filename in [('CREDS_FILE', 'passwords.v2.enc'),
                           ('LEGACY_CREDS_FILE', 'passwords.json'), ('KEY_FILE', 'key.bin')]:
        monkeypatch.setattr(vault, name, tmp_path / filename)
    return tmp_path


def test_vault_roundtrip_authenticated_ciphertext(storage):
    content = {'creds': {'example': {'password': 'private-example-secret'}}}
    vault._save(content)
    assert vault._load() == content
    encrypted = vault.CREDS_FILE.read_bytes()
    assert b'private-example-secret' not in encrypted
    vault.CREDS_FILE.write_bytes(encrypted[:-5] + b'AAAAA')
    with pytest.raises(vault.VaultError):
        vault._load()
    assert vault.CREDS_FILE.read_bytes() == encrypted[:-5] + b'AAAAA'


def test_legacy_migration_keeps_original_for_code_rollback(storage):
    key = bytes(range(32))
    content = {'creds': {'old': {'password': 'legacy-secret'}}}
    original = vault._unx(json.dumps(content).encode(), key)
    vault.KEY_FILE.write_bytes(key)
    vault.LEGACY_CREDS_FILE.write_bytes(original)
    assert vault._load() == content
    assert vault.CREDS_FILE.exists()
    assert vault.LEGACY_CREDS_FILE.read_bytes() == original
    vault.LEGACY_CREDS_FILE.write_bytes(b'broken older copy')
    assert vault._load() == content


@pytest.mark.parametrize('key', [None, b'', b'wrong'])
def test_unreadable_vault_never_replaces_files_or_key(storage, key):
    vault.LEGACY_CREDS_FILE.write_bytes(b'original encrypted data')
    if key is not None:
        vault.KEY_FILE.write_bytes(key)
    with pytest.raises(vault.VaultError):
        vault._load()
    assert vault.LEGACY_CREDS_FILE.read_bytes() == b'original encrypted data'
    assert not vault.CREDS_FILE.exists()
    assert vault.KEY_FILE.exists() == (key is not None)


def test_ambiguous_container_discovery_requires_explicit_selection(monkeypatch):
    monkeypatch.delenv('LOCALHUB_GRAFANA_CONTAINER', raising=False)
    monkeypatch.setattr(vault.common, '_cfg', __import__('configparser').ConfigParser())
    monkeypatch.setattr(vault.subprocess, 'run', lambda *a, **kw:
                        subprocess.CompletedProcess(a, 0, 'stack-a-grafana\nstack-b-grafana\n', ''))
    with pytest.raises(ValueError, match='explicit'):
        vault._container('grafana')
    monkeypatch.setenv('LOCALHUB_GRAFANA_CONTAINER', 'my-grafana')
    assert vault._container('grafana') == 'my-grafana'
    monkeypatch.setenv('LOCALHUB_GRAFANA_CONTAINER', 'grafana; dangerous')
    with pytest.raises(ValueError, match='Invalid'):
        vault._container('grafana')
