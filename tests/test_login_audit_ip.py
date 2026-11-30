#!/usr/bin/env python3
"""Регресія B11: POST /login оновлює _last_ip через set_ip перед audit.

Баг: хендлер login(pw) не приймав Request і не викликав set_ip, тож
audit(login_ok/login_fail/login_lockout) писав IP, протухлу від ПОПЕРЕДНЬОГО
запиту (глобальна common._last_ip). Тест сідає в _last_ip свідомо чужу адресу
і перевіряє, що після POST /login в audit.jsonl — host тестового клієнта.

Правила сюїту: load_auth/save_auth/check_pw патчаться атрибутами main,
аудит — на tmp_path; set_ip НЕ патчиться (саме він — предмет тесту).
"""
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

# Ізольований HOME ДО імпорту common — імпорт не чіпає справжній ~/localhub/data
_FAKE_HOME = Path(tempfile.gettempdir()) / "lh_test_home"
_FAKE_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(_FAKE_HOME)
os.environ["USERPROFILE"] = str(_FAKE_HOME)

import common                                # noqa: E402
import main as main_mod                      # noqa: E402
from fastapi.testclient import TestClient    # noqa: E402

STALE_IP = "203.0.113.9"   # «IP попереднього запиту», яку audit мав би протухнути


def _auth(totp=False, fails_limit=5):
    return {"secret": "unit-test-secret", "salt": "00", "hash": "00",
            "fails": 0, "locked_until": 0.0, "fails_limit": fails_limit,
            "lockout_seconds": 900, "totp_enabled": totp, "totp_secret": "***",
            "totp_recovery": []}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(main_mod, "load_auth", _auth)
    monkeypatch.setattr(common, "load_auth", _auth)      # для set_session
    monkeypatch.setattr(main_mod, "save_auth", lambda a: None)
    # протухла IP від попереднього запиту — саме її не має підхопити audit
    monkeypatch.setattr(common, "_last_ip", [STALE_IP])
    return TestClient(main_mod.app, follow_redirects=False)


def _audit_rows(tmp_path):
    rows = []
    with open(tmp_path / "audit.jsonl", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def test_login_fail_audits_client_ip_not_stale(client, monkeypatch, tmp_path):
    """Невдалий логін: IP в audit — клієнт TestClient, не протухла адреса."""
    monkeypatch.setattr(main_mod, "check_pw", lambda pw, a: False)
    r = client.post("/login", data={"pw": "wrong"})
    assert r.status_code == 303 and r.headers["location"].endswith("err=1")
    rows = [x for x in _audit_rows(tmp_path) if x["action"] == "login_fail"]
    assert len(rows) == 1, f"має бути один запис login_fail, є: {rows}"
    assert rows[0]["ip"] == "testclient", (
        f"audit має писати IP клієнта тесту, а не протухлу: {rows[0]['ip']}")
    assert rows[0]["ip"] != STALE_IP


def test_login_ok_audits_client_ip_not_stale(client, monkeypatch, tmp_path):
    """Успішний логін без 2FA: IP в audit — клієнт TestClient."""
    monkeypatch.setattr(main_mod, "check_pw", lambda pw, a: True)
    r = client.post("/login", data={"pw": "correct"})
    assert r.status_code == 303 and r.headers["location"].endswith("/")
    rows = [x for x in _audit_rows(tmp_path) if x["action"] == "login_ok"]
    assert len(rows) == 1, f"має бути один запис login_ok, є: {rows}"
    assert rows[0]["ip"] == "testclient", (
        f"audit має писати IP клієнта тесту, а не протухлу: {rows[0]['ip']}")
    assert rows[0]["ip"] != STALE_IP


def test_login_lockout_audits_client_ip_not_stale(client, monkeypatch, tmp_path):
    """Локдаут: і login_lockout, і наступний login_fail — з IP клієнта."""
    monkeypatch.setattr(main_mod, "load_auth", lambda: _auth(fails_limit=1))
    monkeypatch.setattr(common, "load_auth", lambda: _auth(fails_limit=1))
    monkeypatch.setattr(main_mod, "check_pw", lambda pw, a: False)
    r = client.post("/login", data={"pw": "wrong"})
    assert r.status_code == 303 and r.headers["location"].endswith("err=1")
    rows = _audit_rows(tmp_path)
    acts = [x["action"] for x in rows]
    assert "login_lockout" in acts and "login_fail" in acts, f"події: {acts}"
    bad = [x for x in rows if x["ip"] != "testclient"]
    assert not bad, f"усі audit-записи мають мати IP клієнта тесту: {bad}"
