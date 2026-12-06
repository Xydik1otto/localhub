"""Staged, journaled releases. Runtime data is never part of code rollback."""
import ast
import contextlib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid

from json_store import write_json

MAX_ARCHIVE = 32 * 1024 * 1024
MAX_UNPACKED = 128 * 1024 * 1024
MAX_MEMBERS = 4096
ACTIVE_STATES = {'staged', 'applying', 'verifying', 'rollback_requested'}


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return default


@contextlib.contextmanager
def file_lock(path):
    """OS releases the lock if the owner crashes; no stale PID lockfiles."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            if stream.read(1) == b'':
                stream.write(b'0')
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def safe_unpack(archive, destination):
    """Reject traversal, links, devices, collisions and decompression bombs."""
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    seen, total, count = set(), 0, 0
    with tarfile.open(archive, 'r:gz') as tf:
        for member in tf:
            count += 1
            name = member.name.rstrip('/')
            parts = PurePosixPath(name).parts
            if (not parts or name.startswith('/') or '\\' in name or ':' in name
                    or any(p in ('.', '..') for p in parts)
                    or member.size < 0 or not (member.isfile() or member.isdir())):
                raise ValueError('Unsafe release archive member')
            folded = name.casefold()
            if folded in seen:
                raise ValueError('Duplicate release archive member')
            seen.add(folded)
            total += member.size
            if count > MAX_MEMBERS or total > MAX_UNPACKED:
                raise ValueError('Release archive exceeds limits')
            target = destination.joinpath(*parts)
            if not target.resolve().is_relative_to(destination):
                raise ValueError('Release archive escapes staging directory')
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as out:
                    shutil.copyfileobj(tf.extractfile(member), out)
                target.chmod(0o755 if member.mode & 0o111 else 0o644)


def managed_files(root):
    root = Path(root)
    files = list(root.glob('*.py'))
    for pattern in ('fonts/*.woff2', 'fonts/OFL*', 'fonts/*LICENSE*',
                    'vendor/*.js', 'vendor/*LICENSE*', 'vendor/README*',
                    'directions/*.json',
                    'explorer/Cargo.toml', 'explorer/Cargo.lock',
                    'explorer/src/*.rs', 'explorer/tests/*.rs'):
        files.extend(root.glob(pattern))
    for name in ('requirements.txt', 'start.sh', 'start.bat', 'README.md',
                 'LICENSE', 'CHANGELOG.md'):
        if (root / name).is_file():
            files.append(root / name)
    return sorted({p.relative_to(root).as_posix() for p in files if p.is_file()})


def preflight(source, workspace):
    for name in managed_files(source):
        if name.endswith('.py'):
            ast.parse((source / name).read_text(encoding='utf-8'), filename=name)
    isolated = workspace / 'preflight'
    env = dict(os.environ, LOCALHUB_DATA_DIR=str(isolated / 'data'),
               HOME=str(isolated), USERPROFILE=str(isolated),
               LOCALHUB_CFG=str(isolated / 'no-config.cfg'), PYTHONDONTWRITEBYTECODE='1',
               LOCALHUB_PREFLIGHT='1')
    script = "import main; schema=main.app.openapi(); assert {'/', '/login', '/chat', '/datasets', '/setup', '/healthz', '/updates/panel', '/creds'} <= set(schema['paths'])"
    result = subprocess.run([sys.executable, '-c', script], cwd=source, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=45)
    (workspace / 'preflight.log').write_bytes(result.stdout)
    if result.returncode:
        raise RuntimeError('Candidate preflight failed; see private update log')


class Releases:
    def __init__(self, root, data):
        self.root, self.data = Path(root).resolve(), Path(data).resolve()
        self.home = self.data / 'updates'
        self.home.mkdir(parents=True, exist_ok=True)
        if os.name != 'nt':
            self.home.chmod(0o700)
        self.pending = self.home / 'pending.json'
        self.active = self.home / 'active.json'
        self.control = self.home / 'control.json'

    def status(self):
        return read_json(self.pending, {})

    def _workspace(self, transaction):
        ident = transaction['id']
        if len(ident) != 32 or any(c not in '0123456789abcdef' for c in ident):
            raise ValueError('Invalid update transaction')
        result = (self.home / ident).resolve()
        if result.parent != self.home.resolve():
            raise ValueError('Update directory is outside storage')
        return result

    def _save(self, transaction):
        write_json(self._workspace(transaction) / 'transaction.json', transaction, private=True)
        write_json(self.pending, transaction, private=True)

    def prepare(self, archive, tag):
        with file_lock(self.home / 'transaction.lock'):
            if Path(archive).stat().st_size > MAX_ARCHIVE:
                raise ValueError('Release download exceeds size limit')
            if self.status().get('state') in ACTIVE_STATES:
                raise RuntimeError('An update is already pending')
            transaction = {'id': uuid.uuid4().hex, 'tag': tag, 'state': 'preparing', 'created': time.time()}
            workspace = self._workspace(transaction)
            workspace.mkdir(mode=0o700)
            unpacked = workspace / 'unpacked'
            try:
                safe_unpack(archive, unpacked)
                roots = list(unpacked.iterdir())
                source = roots[0] if len(roots) == 1 and roots[0].is_dir() else unpacked
                if not all((source / name).is_file() for name in ('main.py', 'common.py', 'requirements.txt')):
                    raise ValueError('Release is missing core files')
                stage = workspace / 'stage'
                stage.mkdir()
                names = managed_files(source)
                for name in names:
                    target = stage / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source / name, target)
                preflight(stage, workspace)
                transaction.update(state='staged', files={name: sha256(stage / name) for name in names},
                                   archive_sha256=sha256(archive))
                self._save(transaction)
                return len(names)
            except BaseException:
                # Failed candidates are retained privately for diagnosis.
                transaction['state'] = 'rejected'
                write_json(workspace / 'transaction.json', transaction, private=True)
                raise

    def _target(self, name):
        rel = PurePosixPath(name)
        if rel.is_absolute() or '..' in rel.parts or not rel.parts or '\\' in name:
            raise ValueError('Invalid managed file path')
        dest = self.root.joinpath(*rel.parts)
        if not dest.resolve().is_relative_to(self.root) or dest.is_symlink():
            raise ValueError('Managed file escapes application directory')
        return dest

    @staticmethod
    def _copy(source, destination):
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix='.lh-update-', dir=destination.parent)
        os.close(fd)
        temporary = Path(name)
        try:
            shutil.copy2(source, temporary)
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

    def install(self, transaction):
        """Caller has stopped the only application process before entering."""
        workspace = self._workspace(transaction)
        stage, backup = workspace / 'stage', workspace / 'backup'
        names = transaction['files']
        for name, expected in names.items():
            self._target(name)
            if sha256(stage / name) != expected:
                raise ValueError('Staged release checksum mismatch')
        backup.mkdir()
        previous, backup_hashes = {}, {}
        for name in names:
            target = self._target(name)
            previous[name] = target.is_file()
            if previous[name]:
                self._copy(target, backup / name)
                backup_hashes[name] = sha256(backup / name)
        # Keep an emergency snapshot of configuration; never restore it over
        # newer user data during an automatic code rollback.
        with tarfile.open(workspace / 'settings-before.tar.gz', 'w:gz') as tf:
            for source in self.data.glob('*.json'):
                if source.is_file():
                    tf.add(source, arcname=source.name)
            for source in (self.data / 'secrets').glob('*'):
                if source.is_file() and not source.is_symlink():
                    tf.add(source, arcname='secrets/' + source.name)
        (workspace / 'settings-before.tar.gz').chmod(0o600)
        transaction.update(previous=previous, backup_hashes=backup_hashes, state='applying')
        self._save(transaction)  # durable intent BEFORE the first replacement
        for name in names:
            self._copy(stage / name, self._target(name))
        transaction['state'] = 'verifying'
        self._save(transaction)

    def accept(self, transaction):
        transaction.update(state='active', activated=time.time())
        self._save(transaction)
        write_json(self.active, transaction, private=True)

    def restore(self, transaction):
        workspace = self._workspace(transaction)
        for name, expected in transaction.get('backup_hashes', {}).items():
            if sha256(workspace / 'backup' / name) != expected:
                raise ValueError('Backup checksum mismatch; original files retained')
        for name, existed in transaction['previous'].items():
            target = self._target(name)
            if existed:
                self._copy(workspace / 'backup' / name, target)
            else:
                target.unlink(missing_ok=True)
        transaction.update(state='rolled_back', restored=time.time())
        self._save(transaction)
        active = read_json(self.active, {})
        if active.get('id') == transaction['id']:
            self.active.unlink(missing_ok=True)

    def request(self, operation):
        if operation not in ('restart', 'rollback'):
            raise ValueError('Invalid operation')
        with file_lock(self.home / 'transaction.lock'):
            if operation == 'rollback':
                transaction = read_json(self.active, {})
                if not transaction:
                    raise RuntimeError('No accepted release can be rolled back')
                transaction['state'] = 'rollback_requested'
                self._save(transaction)
            write_json(self.control, {'operation': operation}, private=True)

    def save_runner(self):
        """Independent recovery entry point survives replacement of app files."""
        runner = self.home / 'runner'
        runner.mkdir(exist_ok=True)
        for name in ('supervisor.py', 'release_manager.py', 'json_store.py'):
            self._copy(Path(__file__).parent / name, runner / name)
        return runner / 'supervisor.py'
