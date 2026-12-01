"""LocalHub process owner: verify releases and recover from interrupted updates."""
import argparse
import configparser
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import urllib.request
import uuid

from release_manager import Releases, file_lock, read_json
from json_store import write_json


class RecoveryError(RuntimeError):
    """Do not restart application code after an incomplete recovery."""


def health_url():
    cfg = configparser.ConfigParser()
    path = Path(os.environ.get('LOCALHUB_CFG') or Path.home() / '.config/localhub.cfg')
    cfg.read(path, encoding='utf-8')
    host = os.environ.get('LOCALHUB_HOST_IP') or cfg.get('server', 'host_ip', fallback='127.0.0.1')
    if host in ('0.0.0.0', '::'):
        host = '127.0.0.1'
    if ':' in host:
        host = '[' + host + ']'
    return f"http://{host}:{int(os.environ.get('LOCALHUB_PORT', '8090'))}"


def launch(releases):
    boot = uuid.uuid4().hex
    stop_file = releases.home / (boot + '.stop')
    env = dict(os.environ, LOCALHUB_SUPERVISED='1', LOCALHUB_BOOT_ID=boot,
               LOCALHUB_STOP_FILE=str(stop_file), LOCALHUB_DATA_DIR=str(releases.data))
    with (releases.data / 'localhub.log').open('ab') as log:
        child = subprocess.Popen([sys.executable, str(releases.root / 'main.py')],
                                 cwd=releases.root, env=env, stdout=log, stderr=log)
    child.lh_stop_file, child.lh_boot = stop_file, boot
    return child


def stop(child):
    if child is None or child.poll() is not None:
        return
    child.lh_stop_file.write_text('stop', encoding='ascii')
    # The private stop file asks uvicorn to drain requests on every platform.
    # SIGTERM also supports rollback to older Linux versions without that hook.
    if os.name != 'nt':
        child.send_signal(signal.SIGTERM)
    try:
        child.wait(timeout=25)
    except subprocess.TimeoutExpired:
        raise RuntimeError('Application did not stop gracefully; update was not applied')
    finally:
        child.lh_stop_file.unlink(missing_ok=True)


def healthy(child, legacy=False):
    deadline = time.monotonic() + float(os.environ.get('LOCALHUB_HEALTH_TIMEOUT', '30'))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.monotonic() < deadline:
        if child.poll() is not None:
            return False
        try:
            request = urllib.request.Request(health_url() + ('/login' if legacy else '/healthz'))
            allowed = os.environ.get('LOCALHUB_ALLOWED_HOSTS', '').split(',')[0].strip()
            if allowed:
                request.add_header('Host', allowed)
            with opener.open(request, timeout=2) as response:
                body = response.read(32768)
                if legacy:
                    ready = response.status == 200 and b'LocalHub' in body
                else:
                    state = json.loads(body)
                    # Windows venv launchers can have a different PID from the
                    # interpreter they own. The per-boot nonce identifies it.
                    ready = state.get('boot_id') == child.lh_boot and isinstance(state.get('pid'), int) and state.get('status') == 'ok'
                if ready:
                    grace = float(os.environ.get('LOCALHUB_HEALTH_GRACE', '3'))
                    until = time.monotonic() + grace
                    while time.monotonic() < until:
                        if child.poll() is not None:
                            return False
                        time.sleep(.1)
                    return child.poll() is None
        except (OSError, ValueError, TypeError):
            pass
        time.sleep(.25)
    return False


def transition(releases, child, operation):
    """Keep the known-good process alive if graceful stop cannot finish."""
    stop(child)
    child = None
    with file_lock(releases.home / 'transaction.lock'):
        transaction = releases.status()
        try:
            if operation == 'rollback':
                releases.restore(transaction)
            elif transaction.get('state') == 'staged':
                releases.install(transaction)
            child = launch(releases)
            if not healthy(child, legacy=operation == 'rollback'):
                raise RuntimeError('Candidate failed its startup health check')
            if transaction.get('state') == 'verifying':
                releases.accept(transaction)
            return child
        except Exception as exc:
            if child is not None:
                stop(child)
            durable = releases.status()
            if durable.get('state') in ('applying', 'verifying'):
                try:
                    releases.restore(durable)
                except Exception as recovery:
                    raise RecoveryError('Recovery failed; application remains stopped and backup retained') from recovery
            elif operation == 'rollback':
                raise RecoveryError('Rollback failed; application remains stopped and backup retained') from exc
            else:
                durable.update(state='rejected', error=str(exc))
                if durable.get('id'):
                    releases._save(durable)
            restored = launch(releases)
            if not healthy(restored, legacy=True):
                stop(restored)
                raise RecoveryError('Recovery requires operator attention; backup retained') from exc
            write_json(releases.home / 'last_error.json', {'error': str(exc), 'time': time.time()}, private=True)
            return restored


def run(root, data):
    releases = Releases(root, data)
    stopping = False
    child = None
    def shutdown(*_):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    with file_lock(releases.home / 'supervisor.lock'):
        releases.save_runner()
        pending = releases.status()
        if pending.get('state') in ('applying', 'verifying', 'rollback_requested'):
            # A previous guardian died between intent and acceptance.
            releases.restore(pending)
        try:
            control = read_json(releases.control, {})
            if control:
                releases.control.unlink(missing_ok=True)
                child = transition(releases, None, control['operation'])
            else:
                child = launch(releases)
            failures = 0
            while not stopping and not (releases.home / 'supervisor.stop').exists():
                control = read_json(releases.control, {})
                if control:
                    releases.control.unlink(missing_ok=True)
                    try:
                        child = transition(releases, child, control['operation'])
                    except RecoveryError:
                        raise
                    except RuntimeError as exc:
                        write_json(releases.home / 'last_error.json', {'error': str(exc)}, private=True)
                if child.poll() is not None:
                    active = read_json(releases.active, {})
                    if active and time.time() - active.get('activated', 0) < 60:
                        with file_lock(releases.home / 'transaction.lock'):
                            releases.restore(active)
                    failures += 1
                    if failures > 5:
                        raise RuntimeError('Repeated application failure; inspect localhub.log')
                    time.sleep(min(failures, 5))
                    child = launch(releases)
                time.sleep(.25)
        finally:
            stop(child)
            (releases.home / 'supervisor.stop').unlink(missing_ok=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', default=str(Path(__file__).resolve().parent))
    parser.add_argument('--data', default=os.environ.get('LOCALHUB_DATA_DIR') or str(Path.home() / 'localhub/data'))
    args = parser.parse_args()
    run(args.root, args.data)
