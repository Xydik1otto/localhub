#!/usr/bin/env python3
"""Регресійні тести B8: PIN гостя — версійна схема з пер-юзерним salt + pbkdf2.

Діагноз: PIN гостя (4-8 цифр) хешувався одинарним sha256 від ГЛОБАЛЬНОГО salt
панелі — злив users.json разом із salt робив офлайн-перебір миттєвим. Фікс:
нові записи pin_ver=2 (пер-юзерний secrets.token_hex(16) +
pbkdf2-hmac-sha256 200_000, схема як в адмін-пароля common.check_pw);
легасі-записи перевіряються старим шляхом і після успіху тихо ре-хешуються
у v2 (прозорий upgrade — існуючі гості не ламаються); мін-довжина 6 лише на
створення/зміну, існуючі 4-значні логіняться далі.

Правила сюїту: USERS_FILE і аудит — на tmp_path; is_admin патчиться атрибутом
модуля; load_auth лишається реальним (salt із фейкового HOME), мережевих
запитів немає. pbkdf2 200k ~0.1-0.2 с на виклик — прийнятно для сюїту.
"""
import hashlib
import json
import os
import sys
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

import common                                # noqa: E402
import app_users as U                        # noqa: E402
from fastapi import FastAPI                  # noqa: E402
from fastapi.testclient import TestClient    # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    users_file = tmp_path / "users.json"
    users_file.write_text(json.dumps({"users": []}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(U, "USERS_FILE", users_file)
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(U, "is_admin", lambda req: True)
    app = FastAPI()
    app.include_router(U.router)
    return TestClient(app, follow_redirects=False), users_file


def _legacy_record(salt: str, pin: str, name: str = "oldguest") -> dict:
    """Легасі-запис: одинарний sha256 від глобального salt (без pin_ver)."""
    return {"id": "g-legacy", "name": name,
            "pin_hash": hashlib.sha256((salt + pin).encode()).hexdigest(),
            "role": "guest", "allowed": ["/chat"], "enabled": True,
            "created": "", "last_login": "", "fails": 0, "locked_until": 0}


def _write_legacy(users_file: Path, salt: str, pin: str) -> None:
    users_file.write_text(
        json.dumps({"users": [_legacy_record(salt, pin)]}, ensure_ascii=False),
        encoding="utf-8")


def _read_users(users_file: Path) -> dict:
    return json.loads(users_file.read_text(encoding="utf-8"))


class TestNewGuestV2:
    def test_new_guest_uses_pbkdf2_with_per_user_salt(self, env):
        tc, users_file = env
        r = tc.post("/users/add", data={"name": "Guest1", "pin": "123456"})
        assert r.status_code == 303
        rec = _read_users(users_file)["users"][0]
        assert rec["pin_ver"] == 2, "новий гость має бути в схемі v2"
        assert len(rec["pin_salt"]) == 32 and len(rec["pin_hash"]) == 64
        assert rec["pin_hash"] == U._pin_hash_v2("123456", rec["pin_salt"])
        # пер-юзерний salt ≠ глобальний salt панелі; стара схема не відтворює хеш
        global_salt = common.load_auth()["salt"]
        assert rec["pin_salt"] != global_salt
        assert rec["pin_hash"] != hashlib.sha256(
            (global_salt + "123456").encode()).hexdigest()

    def test_short_pin_rejected_on_create(self, env):
        tc, users_file = env
        r = tc.post("/users/add", data={"name": "Guest2", "pin": "1234"})
        assert r.status_code == 303
        assert _read_users(users_file)["users"] == [], \
            "4-значний PIN не має проходити на створенні (мін 6)"

    def test_per_user_salts_differ(self, env):
        tc, users_file = env
        tc.post("/users/add", data={"name": "A", "pin": "111111"})
        tc.post("/users/add", data={"name": "B", "pin": "111111"})
        u1, u2 = _read_users(users_file)["users"]
        assert u1["pin_salt"] != u2["pin_salt"], "salt має бути пер-юзерним"
        assert u1["pin_hash"] != u2["pin_hash"]


class TestLegacyMigration:
    def test_legacy_login_ok_and_migrated(self, env):
        tc, users_file = env
        _write_legacy(users_file, common.load_auth()["salt"], "4321")
        r = tc.post("/users/login", data={"name": "oldguest", "pin": "4321"})
        assert r.status_code == 303 and r.headers["location"] == "/chat", \
            "легасі-гость має увійти старим шляхом"
        rec = _read_users(users_file)["users"][0]
        assert rec["pin_ver"] == 2, "після успішного легасі-логіна запис мігрував у v2"
        assert rec["pin_hash"] == U._pin_hash_v2("4321", rec["pin_salt"])
        # наступний вхід уже йде v2-шляхом і теж успішний
        r2 = tc.post("/users/login", data={"name": "oldguest", "pin": "4321"})
        assert r2.status_code == 303 and r2.headers["location"] == "/chat"

    def test_legacy_4digit_pin_still_logs_in(self, env):
        """Існуючі 4-значні гості не ламаються: мін-довжина 6 — лише на створення."""
        tc, users_file = env
        _write_legacy(users_file, common.load_auth()["salt"], "9911")
        r = tc.post("/users/login", data={"name": "oldguest", "pin": "9911"})
        assert r.status_code == 303 and r.headers["location"] == "/chat"
        assert _read_users(users_file)["users"][0]["pin_ver"] == 2

    def test_wrong_pin_rejected_and_not_migrated(self, env):
        tc, users_file = env
        _write_legacy(users_file, common.load_auth()["salt"], "4321")
        r = tc.post("/users/login", data={"name": "oldguest", "pin": "9999"})
        assert r.status_code == 303 and r.headers["location"].endswith("err=pin")
        rec = _read_users(users_file)["users"][0]
        assert "pin_ver" not in rec, "невірний PIN не має мігрувати запис"
        assert rec["fails"] == 1, "невдала спроба має рахуватися"

    def test_wrong_pin_on_v2_rejected(self, env):
        tc, users_file = env
        tc.post("/users/add", data={"name": "Guest1", "pin": "123456"})
        r = tc.post("/users/login", data={"name": "Guest1", "pin": "654321"})
        assert r.status_code == 303 and r.headers["location"].endswith("err=pin")
