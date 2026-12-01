import io
import json
from pathlib import Path
import tarfile

import pytest
import release_manager as manager


def archive(path, files, special=None):
    with tarfile.open(path, 'w:gz') as tf:
        for name, content in files.items():
            content = content.encode() if isinstance(content, str) else content
            item = tarfile.TarInfo(name)
            item.size = len(content)
            tf.addfile(item, io.BytesIO(content))
        if special is not None:
            tf.addfile(special)
    return path


@pytest.mark.parametrize('name', ['../escape.py', '/absolute.py', 'release/../../escape', 'release/a\\b', 'release/a:b'])
def test_archive_paths_cannot_escape(tmp_path, name):
    source = archive(tmp_path/'bad.tar.gz', {name: 'bad'})
    with pytest.raises((ValueError, OSError)):
        manager.safe_unpack(source, tmp_path/'stage')
    assert not (tmp_path/'escape.py').exists()


@pytest.mark.parametrize('kind', [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.CHRTYPE])
def test_archive_rejects_links_and_devices(tmp_path, kind):
    item = tarfile.TarInfo('release/link')
    item.type, item.linkname = kind, '../outside'
    source = archive(tmp_path/'bad.tar.gz', {}, item)
    with pytest.raises(ValueError):
        manager.safe_unpack(source, tmp_path/'stage')


def test_archive_rejects_case_collisions_and_unpacked_limits(tmp_path, monkeypatch):
    source = archive(tmp_path/'bad.tar.gz', {'release/Main.py': 'x', 'release/main.py': 'x'})
    with pytest.raises(ValueError):
        manager.safe_unpack(source, tmp_path/'stage')
    monkeypatch.setattr(manager, 'MAX_UNPACKED', 4)
    source = archive(tmp_path/'large.tar.gz', {'large': '12345'})
    with pytest.raises(ValueError):
        manager.safe_unpack(source, tmp_path/'limited')


@pytest.fixture
def releases(tmp_path, monkeypatch):
    root, data = tmp_path/'app', tmp_path/'data'
    root.mkdir(); data.mkdir()
    (root/'main.py').write_text('old_main = True', encoding='utf-8')
    (root/'common.py').write_text('old_common = True', encoding='utf-8')
    (data/'auth.json').write_text('{"preserve":true}', encoding='utf-8')
    monkeypatch.setattr(manager, 'preflight', lambda *a: None)
    return manager.Releases(root, data)


def candidate(tmp_path):
    return archive(tmp_path/'candidate.tar.gz', {
        'repo/main.py': 'new_main=True', 'repo/common.py': 'new_common=True',
        'repo/new_module.py': 'new_module=True', 'repo/requirements.txt': '',
        'repo/data/auth.json': '{"malicious":true}', 'repo/data/evil.py': 'bad=True'})


def test_staging_preserves_running_code_and_blocks_overlapping_updates(releases, tmp_path):
    releases.prepare(candidate(tmp_path), 'v1')
    assert (releases.root/'main.py').read_text() == 'old_main = True'
    assert releases.status()['state'] == 'staged'
    assert 'data/evil.py' not in releases.status()['files']
    with pytest.raises(RuntimeError):
        releases.prepare(candidate(tmp_path), 'v2')


def test_partial_copy_failure_can_restore_code_without_overwriting_user_data(releases, tmp_path, monkeypatch):
    releases.prepare(candidate(tmp_path), 'v1')
    transaction = releases.status()
    copy = releases._copy
    def fail(source, destination):
        if destination == releases.root/'new_module.py':
            raise OSError('simulated disk failure')
        copy(source, destination)
    monkeypatch.setattr(releases, '_copy', fail)
    with pytest.raises(OSError):
        releases.install(transaction)
    assert releases.status()['state'] == 'applying'
    (releases.data/'auth.json').write_text('{"preserve":"newer"}', encoding='utf-8')
    monkeypatch.setattr(releases, '_copy', copy)
    releases.restore(releases.status())
    assert (releases.root/'main.py').read_text() == 'old_main = True'
    assert (releases.root/'common.py').read_text() == 'old_common = True'
    assert not (releases.root/'new_module.py').exists()
    assert json.loads((releases.data/'auth.json').read_text()) == {'preserve': 'newer'}


def test_staging_and_backup_checksums_are_verified_before_writing(releases, tmp_path):
    releases.prepare(candidate(tmp_path), 'v1')
    transaction = releases.status()
    stage = releases._workspace(transaction)/'stage/main.py'
    stage.write_text('tampered', encoding='utf-8')
    with pytest.raises(ValueError, match='checksum'):
        releases.install(transaction)
    assert (releases.root/'main.py').read_text() == 'old_main = True'
    stage.write_text('new_main=True', encoding='utf-8')
    releases.install(transaction)
    backup = releases._workspace(transaction)/'backup/main.py'
    backup.write_text('tampered', encoding='utf-8')
    with pytest.raises(ValueError, match='checksum'):
        releases.restore(releases.status())
    assert (releases.root/'main.py').read_text() == 'new_main=True'


def test_preflight_failure_keeps_running_code_intact(releases, tmp_path, monkeypatch):
    monkeypatch.setattr(manager, 'preflight', lambda *a: (_ for _ in ()).throw(RuntimeError('missing dependency')))
    with pytest.raises(RuntimeError):
        releases.prepare(candidate(tmp_path), 'v1')
    assert (releases.root/'main.py').read_text() == 'old_main = True'
    assert releases.status() == {}


def test_failed_backup_recovery_never_launches_unverified_code(releases, tmp_path, monkeypatch):
    import supervisor
    releases.prepare(candidate(tmp_path), 'v1')
    releases.install(releases.status())
    transaction = releases.status()
    (releases._workspace(transaction)/'backup/main.py').write_text('broken', encoding='utf-8')
    monkeypatch.setattr(supervisor, 'launch', lambda *a: pytest.fail('Unverified code must remain stopped'))
    with pytest.raises(supervisor.RecoveryError):
        supervisor.transition(releases, None, 'rollback')
