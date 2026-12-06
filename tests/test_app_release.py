#!/usr/bin/env python3
"""Тести app_release: версії, вікно автооновлення, зайнятість, state/auto-роути."""
import sys
import types
import io
import tarfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app_release as R
import release_manager


def test_apply_release_copies_offline_assets_and_preserves_data(tmp_path, monkeypatch):
    archive = io.BytesIO()
    files = {
        "main.py": b"# updated code",
        "common.py": b"# core",
        "data_paths.py": b"# shared paths",
        "vendor/qrcode.min.js": b"offline QR",
        "vendor/qrcodejs-LICENSE.txt": b"MIT notice",
        "vendor/README.md": b"provenance",
        "fonts/inter.woff2": b"font",
        "fonts/OFL.txt": b"font license",
        "requirements.txt": b"fastapi",
        "data/auth.json": b"do not install",
        "data/evil.py": b"do not install",
    }
    with tarfile.open(fileobj=archive, mode="w:gz") as tf:
        for name, content in files.items():
            info = tarfile.TarInfo("localhub-v1/" + name)
            info.size = len(content)
            tf.addfile(info, io.BytesIO(content))
    archive.seek(0)
    target = tmp_path / "app"
    (target / "data").mkdir(parents=True)
    (target / "data/auth.json").write_bytes(b"existing credentials")
    monkeypatch.setattr(R, "APP_DIR", target)
    monkeypatch.setattr(R, 'DATA', tmp_path / 'runtime')
    monkeypatch.setattr(release_manager, 'preflight', lambda *a: None)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(R, "_urlopen", lambda *a, **kw: archive)
    count, error = R._apply_tag("owner/repo", "v1")
    assert not error and count == 9
    transaction = R._manager().status()
    stage = R._manager()._workspace(transaction) / 'stage'
    assert not (target / 'main.py').exists()
    for name, content in files.items():
        if not name.startswith("data/"):
            assert (stage / name).read_bytes() == content
    assert (target / "data/auth.json").read_bytes() == b"existing credentials"
    assert not (target / "data/evil.py").exists()
    assert not list(tmp_path.glob("lh_release_*"))


@pytest.fixture
def tmp_env(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "SETTINGS_FILE", tmp_path / "release_settings.json")
    monkeypatch.setattr(R, "STATE_FILE", tmp_path / "release_check.json")
    app = FastAPI()
    app.include_router(R.router)
    return TestClient(app)


# ---------- версії ----------
def test_vparts_and_newer(monkeypatch):
    monkeypatch.setattr(R, 'APP_VERSION', '0.3.0')   # не прив'язана до поточної версії
    assert R._vparts("v0.2") == [0, 2]
    assert R._vparts("0.2.1") == [0, 2, 1]
    assert R._is_newer("v0.2") is False          # старіша за 0.3.0
    assert R._is_newer("v0.3") is False          # 0.3 == 0.3.0 — не новіша
    assert R._is_newer("v0.3.1") is True
    assert R._is_newer("v0.10") is True          # 0.10 > 0.3 числово
    assert R._is_newer("v0.1.9") is False
    assert R._is_newer("v1.0") is True


def test_prerelease_ordering(monkeypatch):
    monkeypatch.setattr(R, 'APP_VERSION', '0.3.0-beta.1')
    assert R._is_newer('v0.3.0')
    assert R._is_newer('v0.3.0-beta.2')
    assert R._is_newer('v0.3.0-rc.1')
    assert not R._is_newer('v0.3.0-alpha.9')
    assert not R._is_newer('v0.3.0-beta.1+build.2')
    assert not R._is_newer('invalid')


# ---------- вікно автооновлення ----------
def test_win_ok():
    assert R._win_ok("03:30-05:30")
    assert R._win_ok("23:00-01:00")
    assert R._win_ok("23:00–01:00")              # en-dash теж приймаємо
    assert not R._win_ok("abc")
    assert not R._win_ok("25:00-26:00")
    assert not R._win_ok("3:30")


def test_in_window(monkeypatch):
    class FakeDT:
        @staticmethod
        def now():
            return types.SimpleNamespace(hour=0, minute=30)   # 00:30
    monkeypatch.setattr(R, "datetime", FakeDT)
    assert R._in_window("23:00-01:00") is True    # через північ
    assert R._in_window("03:30-05:30") is False   # поза вікном

    class FakeDT2:
        @staticmethod
        def now():
            return types.SimpleNamespace(hour=4, minute=0)    # 04:00
    monkeypatch.setattr(R, "datetime", FakeDT2)
    assert R._in_window("03:30-05:30") is True
    assert R._in_window("бридь") is False


# ---------- зайнятість ----------
def _net_down(req, timeout=None):
    raise OSError("мережа недоступна")


def test_busy_empty(monkeypatch):
    monkeypatch.setattr(R, "_urlopen", _net_down)   # мережа недоступна
    assert R._busy() is False


def test_busy_running_job(monkeypatch):
    fake = types.ModuleType("app_models")
    setattr(fake, "pull_jobs", {"j1": {"status": "running"}})
    monkeypatch.setitem(sys.modules, "app_models", fake)
    assert R._busy() is True
    setattr(fake, "pull_jobs", {"j1": {"status": "done"}})
    monkeypatch.setattr(R, "_urlopen", _net_down)
    assert R._busy() is False


# ---------- роути ----------
def test_state_requires_auth(tmp_env, monkeypatch):
    monkeypatch.setattr(R, "session_ok", lambda req: False)
    r = tmp_env.get("/updates/panel/state")
    assert r.status_code == 401


def test_state_ok(tmp_env, monkeypatch, tmp_path):
    monkeypatch.setattr(R, "session_ok", lambda req: True)
    R._save_state({"tag_name": "v0.3", "newer": True, "checked": "01.12 03:00 UTC"})
    r = tmp_env.get("/updates/panel/state")
    d = r.json()
    assert r.status_code == 200
    assert d["tag"] == "v0.3" and d["newer"] is True
    assert d["repo"] == R.DEFAULT_REPO           # дефолтний репозиторій
    assert d["auto"] == "off"


def test_state_bad_tag_ignored(tmp_env, monkeypatch):
    monkeypatch.setattr(R, "session_ok", lambda req: True)
    R._save_state({"tag_name": "bad tag!", "newer": True})
    d = tmp_env.get("/updates/panel/state").json()
    assert d["tag"] == "" and d["newer"] is False


def test_auto_route_saves(tmp_env, monkeypatch):
    monkeypatch.setattr(R, "session_ok", lambda req: True)
    r = tmp_env.post("/updates/panel/auto",
                     data={"auto": "on", "auto_window": "02:00-04:00",
                           "auto_interval": "3"}, follow_redirects=False)
    assert r.status_code == 303 and "autosaved=1" in r.headers["location"]
    st = R._load_settings()
    assert st["auto"] == "on" and st["auto_window"] == "02:00-04:00" and st["auto_interval"] == 3


def test_auto_route_bad_window(tmp_env, monkeypatch):
    monkeypatch.setattr(R, "session_ok", lambda req: True)
    r = tmp_env.post("/updates/panel/auto",
                     data={"auto": "on", "auto_window": "не-вікно", "auto_interval": "3"},
                     follow_redirects=False)
    assert "err=window" in r.headers["location"]
    assert R._load_settings()["auto"] == "off"


def test_bg_tick_skips_when_not_due(tmp_env, monkeypatch):
    import time as _time
    monkeypatch.setattr(R, "session_ok", lambda req: True)
    calls = []
    monkeypatch.setattr(R, "_fetch_release", lambda repo: calls.append(repo) or {})
    R._save_state({"ts": int(_time.time())})     # щойно перевірено
    R._bg_tick()
    assert calls == []                           # інтервал не вийшов — мережу не чіпаємо


def test_bg_tick_checks_and_saves(tmp_env, monkeypatch):
    monkeypatch.setattr(R, "session_ok", lambda req: True)
    monkeypatch.setattr(R, "_fetch_release",
                        lambda repo: {"tag_name": "v0.9", "name": "", "published_at": "", "body": ""})
    monkeypatch.setattr(R, "APP_VERSION", "0.2")
    R._save_state({"ts": 0})
    R._bg_tick()
    st = R._load_state()
    assert st["tag_name"] == "v0.9" and st["newer"] is True and st["ts"] > 0
