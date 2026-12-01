#!/usr/bin/env python3
"""i18n-чистота сторінок доступу/сповіщень: /users (multi-select дозволених
розділів) та /alerts (глобальний статус-бейдж моніторинга).

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_access_i18n.py -q

Правила, дотримані в цьому сюїті:
- session_ok/_token патчаться АТРИБУТАМИ модулів (app_users/app_alerts);
- USERS_FILE/ALERTS_FILE/STATE_FILE/AUDIT_FILE — у tmp_path, справжні data/ не чіпаються;
- мова тестів — uk (автофіксатура conftest підміняє i18n.LANG_FILE);
- очікувані тексти беруться з i18n.tr(), а не хардкодяться — тест не ламається
  від правки перекладу.
"""
import json
import os
import re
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

import common                        # noqa: E402
import i18n                          # noqa: E402
import app_users as U                # noqa: E402
import app_alerts as A               # noqa: E402
from fastapi import FastAPI          # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

users_app = FastAPI()
users_app.include_router(U.router)
alerts_app = FastAPI()
alerts_app.include_router(A.router)


# ============================ інфраструктура ============================
@pytest.fixture
def users_env(tmp_path, monkeypatch):
    users_file = tmp_path / "users.json"
    users_file.write_text(json.dumps({"users": [
        {"id": "g1", "name": "guest1", "pin_hash": "x", "role": "guest",
         "allowed": ["/services"], "enabled": True, "created": "", "last_login": "",
         "fails": 0, "locked_until": 0},
    ]}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(U, "USERS_FILE", users_file)
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(U, "session_ok", lambda req: True)
    monkeypatch.setattr(U, "_token", lambda req: {"role": "admin", "who": "admin"})
    return users_file


@pytest.fixture
def alerts_env(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "ALERTS_FILE", tmp_path / "alerts.json")
    monkeypatch.setattr(A, "STATE_FILE", tmp_path / "alerts_state.json")
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(A, "session_ok", lambda req: True)

    def _cfg(enabled):
        (tmp_path / "alerts.json").write_text(json.dumps(
            {"enabled": enabled, "targets": [], "events": {}},
            ensure_ascii=False), encoding="utf-8")
        return TestClient(alerts_app).get("/alerts").text

    return _cfg


def _options(html: str):
    """(value, label) усіх <option> сторінки (будь-який select)."""
    return re.findall(r"<option value='([^']*)'>([^<]*)</option>", html)


def _allowed_options(html: str):
    """(value, label) ЛИШЕ multi-select дозволених розділів (name='allowed')."""
    m = re.search(r"<select name='allowed'[^>]*>(.*?)</select>", html, re.S)
    assert m, "multi-select 'allowed' не знайдено на /users"
    return re.findall(r"<option value='([^']*)'>([^<]*)</option>", m.group(1))


# ============================ /users: multi-select ============================
class TestUsersOptions:
    def test_no_raw_nav_keys_in_options(self, users_env):
        html = TestClient(users_app).get("/users").text
        opts = _options(html)
        assert opts, "на сторінці /users немає жодного <option>"
        for value, label in opts:
            assert "nav." not in value, f"сорий i18n-ключ у value: {value!r}"
            assert "nav." not in label, f"сорий i18n-ключ у label: {label!r}"

    def test_options_values_are_real_paths(self, users_env):
        html = TestClient(users_app).get("/users").text
        opts = _allowed_options(html)
        values = [v for v, _ in opts]
        assert values == U.NAV_PATHS, "опції не збігаються з NAV_PATHS"
        assert "/" not in values, "корінь '/' не можна видавати гостю"
        assert len(values) == len(set(values)), "дублікати шляхів у опціях"

    def test_option_labels_translated_uk(self, users_env):
        html = TestClient(users_app).get("/users").text
        labels = dict(_allowed_options(html))
        assert labels["/services"] == i18n.tr("nav.services")
        assert labels["/chat"] == i18n.tr("nav.chat")
        assert "/alerts" not in labels  # monitoring configuration is admin-only

    def test_option_labels_translated_ar(self, users_env, monkeypatch, tmp_path):
        lang_file = tmp_path / "lang_ar.json"
        lang_file.write_text(json.dumps({"lang": "ar"}), encoding="utf-8")
        monkeypatch.setattr(i18n, "LANG_FILE", lang_file)
        html = TestClient(users_app).get("/users").text
        opts = _allowed_options(html)
        assert opts, "multi-select 'allowed' порожній"
        for value, label in opts:
            assert "nav." not in value and "nav." not in label, \
                f"сорий ключ в ar: {value!r} / {label!r}"
        labels = dict(opts)
        assert labels["/services"] == i18n.tr("nav.services", "ar")
        assert labels["/chat"] == i18n.tr("nav.chat", "ar")
        assert "/alerts" not in labels

    def test_add_stores_paths_not_keys(self, users_env):
        c = TestClient(users_app)
        c.post("/users/add", data={"name": "guest2", "pin": "123456",
                                   "allowed": ["/services", "nav.services"]},
               follow_redirects=False)
        saved = json.loads(users_env.read_text(encoding="utf-8"))["users"]
        g2 = next(u for u in saved if u["name"] == "guest2")
        assert g2["allowed"] == ["/services"], "у allowed мають зберігатися шляхи, не ключі"

    def test_guest_allowed_path_matches_routes(self, users_env, monkeypatch):
        monkeypatch.setattr(U, "_token",
                            lambda req: {"role": "guest", "who": "guest1",
                                         "allowed": ["/services"]})
        assert U.require_path(None, "/services") is True  # type: ignore[arg-type]
        assert U.require_path(None, "/services/x") is True  # type: ignore[arg-type]
        assert U.require_path(None, "/stats") is False  # type: ignore[arg-type]


# ============================ /alerts: статус-бейдж ============================
class TestAlertsBadge:
    _ROW = "<span>{label}</span><span class='badge (?P<cls>[^']*)'>(?P<text>[^<]*)</span>"

    def _badge_text(self, html: str) -> str:
        label = re.escape(i18n.tr("alerts.stat_monitor"))
        m = re.search(self._ROW.format(label=label), html)
        assert m, "рядок stat_monitor зі статус-бейджем не знайдено на /alerts"
        return m.group("text")

    def test_badge_on_translated(self, alerts_env):
        html = alerts_env(True)
        assert self._badge_text(html) == i18n.tr("alerts.st_on")

    def test_badge_off_translated(self, alerts_env):
        html = alerts_env(False)
        assert self._badge_text(html) == i18n.tr("alerts.st_off")

    def test_no_raw_enabled_disabled_in_badges(self, alerts_env):
        for enabled in (True, False):
            html = alerts_env(enabled)
            for cls, text in re.findall(r"<span class='badge ([^']*)'>([^<]*)</span>", html):
                assert text not in ("enabled", "disabled"), \
                    f"сорий англ. статус у бейджі (enabled={enabled}): {text!r}"
