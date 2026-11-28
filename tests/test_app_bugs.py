#!/usr/bin/env python3
"""Тести app_bugs.py (баг-репорти) — сторінка /bugs, статуси, видалення, XSS.

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_app_bugs.py -q

Правила, дотримані в цьому сюїті:
- session_ok НЕ ламається в app_bugs — патчиться атрибут модуля (lambda -> True/False);
- файл звітів R.BUGS_FILE та common.AUDIT_FILE підміняються на tmp_path;
- мережі немає: GitHub-посилання лише формується в HTML, нікуди не ходить.
"""
import html
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

# Ізольований HOME ДО імпорту common — імпорт не чіпає справжній ~/localhub/data
_FAKE_HOME = Path(tempfile.gettempdir()) / "lh_test_home"
_FAKE_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(_FAKE_HOME)
os.environ["USERPROFILE"] = str(_FAKE_HOME)

import common                    # noqa: E402
import i18n                      # noqa: E402
import app_bugs as R             # noqa: E402
from fastapi import FastAPI      # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

app = FastAPI()
app.include_router(R.router)


# ============================ інфраструктура ============================
@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "BUGS_FILE", tmp_path / "bugreports.jsonl")
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    return tmp_path / "bugreports.jsonl"


@pytest.fixture
def client(env, monkeypatch):
    monkeypatch.setattr(R, "session_ok", lambda req: True)
    return TestClient(app)


def _new(client, title="Тестовий звіт", **over):
    data = {"title": title, "body": "опис проблеми", "kind": "bug", "context": ""}
    data.update(over)
    return client.post("/bugs/new", data=data, follow_redirects=False)


def _write_rows(path, rows):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                    encoding="utf-8")


# ============================ auth ============================
class TestAuth:
    def test_page_redirects_without_session(self, env, monkeypatch):
        monkeypatch.setattr(R, "session_ok", lambda req: False)
        r = TestClient(app).get("/bugs", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"

    def test_actions_redirect_without_session(self, env, monkeypatch):
        monkeypatch.setattr(R, "session_ok", lambda req: False)
        c = TestClient(app)
        for path, data in (("/bugs/new", {"title": "x"}),
                           ("/bugs/status", {"id": "a", "status": "closed"}),
                           ("/bugs/delete", {"id": "a"})):
            r = c.post(path, data=data, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"] == "/login"


# ============================ створення ============================
class TestCreate:
    def test_create_shows_in_list(self, env, client):
        r = _new(client, title="Падає /datasets", body="500 на завантаженні",
                 kind="bug", context="Traceback ...")
        assert r.status_code == 303 and r.headers["location"] == "/bugs?saved=1"
        rows = R._load_bugs()
        assert len(rows) == 1
        rep = rows[0]
        assert rep["title"] == "Падає /datasets" and rep["status"] == "new"
        assert rep["kind"] == "bug" and rep["body"] == "500 на завантаженні"
        assert rep["version"] == common.PANEL_VERSION
        assert rep["platform"] == common.PLATFORM_NAME
        assert rep["id"] and rep["ts"]  # id та час створює панель
        page = client.get("/bugs")
        assert page.status_code == 200
        assert "Падає /datasets" in page.text and "500 на завантаженні" in page.text
        assert "Traceback ..." in page.text

    def test_fields_capped_server_side(self, env, client):
        _new(client, title="t" * 300, body="b" * 5000, context="c" * 3000)
        rep = R._load_bugs()[0]
        assert len(rep["title"]) == R.TITLE_MAX
        assert len(rep["body"]) == R.BODY_MAX
        assert len(rep["context"]) == R.CONTEXT_MAX

    def test_unknown_kind_falls_back_to_bug(self, env, client):
        _new(client, kind="spam")
        assert R._load_bugs()[0]["kind"] == "bug"

    def test_empty_title_rejected_with_err(self, env, client):
        r = _new(client, title="   ")
        assert r.status_code == 303 and "err=title" in r.headers["location"]
        assert R._load_bugs() == []
        page = client.get("/bugs?err=title")   # редирект веде саме з цим query
        assert "Вкажіть заголовок" in page.text


# ============================ статуси ============================
class TestStatus:
    def test_status_changes(self, env, client):
        _new(client)
        bid = R._load_bugs()[0]["id"]
        r = client.post("/bugs/status", data={"id": bid, "status": "reported"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/bugs"
        assert R._load_bugs()[0]["status"] == "reported"
        client.post("/bugs/status", data={"id": bid, "status": "closed"},
                    follow_redirects=False)
        assert R._load_bugs()[0]["status"] == "closed"

    def test_bad_status_rejected(self, env, client):
        _new(client)
        bid = R._load_bugs()[0]["id"]
        r = client.post("/bugs/status", data={"id": bid, "status": "hacked"},
                        follow_redirects=False)
        assert r.headers["location"] == "/bugs"
        assert R._load_bugs()[0]["status"] == "new"

    def test_unknown_id_no_crash(self, env, client):
        r = client.post("/bugs/status", data={"id": "нема", "status": "closed"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/bugs"


# ============================ видалення ============================
class TestDelete:
    def test_delete_removes_report(self, env, client):
        _new(client, title="Зайвий звіт")
        bid = R._load_bugs()[0]["id"]
        r = client.post("/bugs/delete", data={"id": bid}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/bugs"
        assert R._load_bugs() == []
        page = client.get("/bugs")
        assert "Зайвий звіт" not in page.text
        assert "Звітів ще немає" in page.text

    def test_unknown_id_no_crash(self, env, client):
        r = client.post("/bugs/delete", data={"id": "нема"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/bugs"


# ============================ список: порядок, ліміт ============================
class TestListOrder:
    @staticmethod
    def _row(bid, ts, title):
        return {"id": bid, "ts": ts, "title": title, "body": "b", "kind": "bug",
                "version": "0.2.1", "platform": "Linux", "context": "", "status": "new"}

    def test_newest_first(self, env, client):
        _write_rows(env, [self._row("old", "2026-01-02T03:04:05.000001+00:00", "старий"),
                          self._row("new", "2026-01-03T03:04:05.000001+00:00", "новіший")])
        text = client.get("/bugs").text
        assert text.index("новіший") < text.index("старий")

    def test_last_50_only(self, env, client):
        rows = [self._row(f"id{i}", f"2026-01-01T00:00:{i % 60:02d}.{i:06d}+00:00", f"звіт {i}")
                for i in range(55)]
        _write_rows(env, rows)
        text = client.get("/bugs").text
        assert text.count("action='/bugs/delete'") == R.LIST_LIMIT
        assert "звіт 0" not in text and "звіт 54" in text  # найстаріший відкинуто


# ============================ GitHub-посилання ============================
class TestGithubLink:
    def test_url_encoded_title_and_body(self, env, client):
        _new(client, title="Тест & <питання>?", body="рядок 1\nрядок 2",
             context="лог", kind="bug")
        text = client.get("/bugs").text
        m = re.search(r"href='(https://github\.com/Xydik1otto/localhub/issues/new\?[^']*)'", text)
        assert m, "посилання на issues/new відсутнє"
        url = html.unescape(m.group(1))            # e() екранує & як &amp;
        q = parse_qs(urlparse(url).query)
        assert q["title"] == ["Тест & <питання>?"]
        body = q["body"][0]
        assert "рядок 1\nрядок 2" in body and "лог" in body
        assert common.PANEL_VERSION in body and common.PLATFORM_NAME in body
        assert "target='_blank'" in text

    def test_reported_button_beside_link(self, env, client):
        _new(client)
        text = client.get("/bugs").text
        assert "Передати на GitHub" in text
        assert re.search(r"name='status' value='reported'", text)


# ============================ XSS ============================
class TestXss:
    def test_script_title_escaped(self, env, client):
        _new(client, title="<script>alert(1)</script>", body="<img src=x onerror=alert(2)>")
        text = client.get("/bugs").text
        assert "<script>alert" not in text          # сирого тега немає
        assert "&lt;script&gt;alert(1)" in text     # екранований вигляд на місці
        assert "&lt;img" in text

    def test_title_attribute_injection_escaped(self, env, client):
        # спроба вилізти з атрибута value='...' через лапку
        _new(client, title="' onmouseover='alert(3)", body="")
        text = client.get("/bugs").text
        assert "' onmouseover='alert(3)" not in text
        assert "&#x27; onmouseover=&#x27;alert(3)" in text


# ============================ i18n ============================
class TestI18n:
    def test_all_bugs_keys_translated_to_all_langs(self):
        need = [k for k in i18n.T if k == "nav.bugs" or k == "/bugs" or k.startswith("bugs.")]
        assert "nav.bugs" in need and len(need) >= 20
        for k in need:
            assert set(i18n.T[k]) == set(i18n.SUPPORTED), f"{k}: не всі 10 мов"
