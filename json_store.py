"""Atomic UTF-8 state writes: readers see either the old or the new document."""
import json
import os
import tempfile
import threading
from pathlib import Path

_LOCK = threading.RLock()


def write_json(path, value, private=False):
    return write_bytes(path, json.dumps(value, ensure_ascii=False, indent=2).encode('utf-8'), private)


def write_bytes(path, value, private=False):
    path = Path(path)
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='wb', dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(value)
                stream.flush()
                os.fsync(stream.fileno())
            if private:
                temporary.chmod(0o600)
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
