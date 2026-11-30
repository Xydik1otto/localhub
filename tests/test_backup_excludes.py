#!/usr/bin/env python3
"""Регресійні тести B7: архів бекапу не містить секретних файлів.

Діагноз: tar бекапу включав data/auth.json (pbkdf2-хеш адмін-пароля +
HMAC-секрет сесій) і data/INITIAL_PASSWORD.txt (відкритий початковий пароль)
— архів на спільному диску означав офлайн-викрадення секретів. Фікс:
--exclude обох файлів у tar-команді панелі та в шаблоні WORKER_SRC
(cron-воркер); у фолбеку без зовнішнього tar — tarfile з тим самим фільтром.
RESTORE: після рестору без auth.json перший load_auth() відтворює початковий
стан — генерує нові auth.json + INITIAL_PASSWORD.txt (логіка першого запуску
common.load_auth), детальніше в звіті фікса.

Правила сюїту: тарування викликається прямо на tmp-структурі (реальний
tar.exe/bsdtar або python-фолбек — обидва локальні); мережевих запитів немає.
"""
import json
import os
import sys
import tarfile
import tempfile
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

_FAKE_HOME = Path(tempfile.gettempdir()) / "lh_test_home"
_FAKE_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(_FAKE_HOME)
os.environ["USERPROFILE"] = str(_FAKE_HOME)

import app_backup as B                        # noqa: E402

SECRET_MEMBERS = ("localhub/data/auth.json",
                  "localhub/data/INITIAL_PASSWORD.txt")


def _mk_fake_data(home: Path) -> None:
    """Фейкові data/: два секретні файли + звичайні файли, які МАЮТЬ лишитися."""
    data = home / "localhub" / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "auth.json").write_text(
        json.dumps({"salt": "aa", "hash": "bb", "secret": "***"}), encoding="utf-8")
    (data / "INITIAL_PASSWORD.txt").write_text("lh-secret\n", encoding="utf-8")
    (data / "notes.txt").write_text("keep me", encoding="utf-8")
    sub = data / "rag"
    sub.mkdir(exist_ok=True)
    (sub / "chunk.json").write_text("{}", encoding="utf-8")


def _members(path: Path):
    with tarfile.open(path, "r:gz") as tf:
        return tf.getnames()


def _assert_exclusions(names):
    for m in SECRET_MEMBERS:
        assert m not in names, f"секретний файл {m} не має потрапляти в архів"
    assert "localhub/data/notes.txt" in names, "звичайні data-файли мають лишитися"
    assert "localhub/data/rag/chunk.json" in names, "піддиректорії мають лишитися"


class TestArchiveExcludes:
    def test_build_archive_excludes_secrets(self, tmp_path):
        """Пряме тарування (виробничий шлях через tar-бінарник): секретів немає."""
        home = tmp_path / "home"
        _mk_fake_data(home)
        dest = tmp_path / "out.tar.gz"
        ok, err = B._build_backup_archive(home, dest)
        assert ok, f"архів мав зібратися: {err}"
        _assert_exclusions(_members(dest))

    def test_python_fallback_excludes_secrets(self, tmp_path, monkeypatch):
        """Фолбек без зовнішнього tar (tarfile) має той самий фільтр."""
        home = tmp_path / "home"
        _mk_fake_data(home)
        dest = tmp_path / "out2.tar.gz"
        monkeypatch.setattr(B, "_tar_bin", lambda: None)
        ok, err = B._build_backup_archive(home, dest)
        assert ok, f"фолбек мав зібратися: {err}"
        _assert_exclusions(_members(dest))

    def test_make_backup_production_path(self, tmp_path, monkeypatch):
        """_make_backup цілком: HOME і диск призначення — на tmp."""
        home = tmp_path / "home"
        _mk_fake_data(home)
        bdir = tmp_path / "backups"
        bdir.mkdir()
        monkeypatch.setattr(B, "HOME", home)
        monkeypatch.setattr(B, "DATA", home / "localhub/data")
        monkeypatch.setattr(B, "_backup_dir", lambda: bdir)
        ok, name = B._make_backup()
        assert ok, name
        _assert_exclusions(_members(bdir / name))


class TestWorkerSrc:
    def test_worker_tar_has_excludes(self):
        """Cron-воркер теж не архівує секрети (окремий tar у WORKER_SRC)."""
        assert "--exclude=localhub/data/auth.json" in B.WORKER_SRC
        assert "--exclude=localhub/data/INITIAL_PASSWORD.txt" in B.WORKER_SRC

    def test_worker_fallback_has_no_make_archive(self):
        """Фолбек воркера — tarfile з фільтром, а не make_archive (не вмів виключати)."""
        assert "make_archive" not in B.WORKER_SRC
        assert "SECRET_MEMBERS" in B.WORKER_SRC

    def test_worker_src_compiles(self):
        compile(B.WORKER_SRC, "backup_worker.py", "exec")


@pytest.mark.parametrize("use_tar", [False, True])
def test_cron_worker_executes_settings_and_archive(tmp_path, use_tar):
    """Execute the generated program: compilation alone misses undefined helpers."""
    home = tmp_path / "home"
    _mk_fake_data(home)
    data = home / "localhub/data"
    dest = tmp_path / "out"
    (data / "backup_settings.json").write_text(
        json.dumps({"keep": 9, "dest": str(dest)}), encoding="utf-8")
    scope = {"__name__": "worker_test"}
    exec(compile(B.WORKER_SRC, "backup_worker.py", "exec"), scope)
    scope.update(HOME=home, DATA=data, SETTINGS=data / "backup_settings.json")
    if not use_tar:
        scope["_tar_bin"] = lambda: None
    assert scope["load_settings"]() == (9, str(dest))
    scope["main"]()
    archives = list(dest.glob("localhub-*.tar.gz"))
    assert len(archives) == 1
    _assert_exclusions(_members(archives[0]))


def test_custom_instance_backup_uses_its_own_data(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _mk_fake_data(home)
    data = tmp_path / "isolated"
    data.mkdir()
    (data / "auth.json").write_text("private", encoding="utf-8")
    (data / "own.txt").write_text("instance", encoding="utf-8")
    dest = tmp_path / "out.tar.gz"
    assert B._build_backup_archive(home, dest, data)[0]
    names = _members(dest)
    assert names == ["localhub/data/own.txt"]
    worker = data / "backup_worker.py"
    monkeypatch.setattr(B, "DATA", data)
    monkeypatch.setattr(B, "WORKER_FILE", worker)
    B._ensure_worker()
    scope = {"__name__": "worker_test"}
    exec(compile(worker.read_text(encoding="utf-8"), str(worker), "exec"), scope)
    assert scope["DATA"] == data
