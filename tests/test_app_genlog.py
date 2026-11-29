#!/usr/bin/env python3
"""Тести app_genlog.py (журнал генерацій) — міграція UI на i18n.tr.

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_app_genlog.py -q

Правила, дотримані в цьому сюїті:
- session_ok/audit НЕ ламаються — патчаться атрибути модуля/common на tmp_path;
- GENLOG_FILE/STATE_FILE підміняються на tmp_path — справжній data/ не чіпається;
- мова фіксується monkeypatch i18n._user_lang (без запису data/lang.json);
- записи логів генерацій НЕ перекладаються — у тестах вони лишаються сирими.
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

import common                    # noqa: E402
import i18n                      # noqa: E402
import app_genlog as R           # noqa: E402
from fastapi import FastAPI      # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

app = FastAPI()
app.include_router(R.router)

LANGS = i18n.SUPPORTED

# Дослівні uk-значення міграції (контract: uk = старий рядок з коду)
UK_HINT = ("Журнал генерацій через journalctl доступний на Linux; "
           "на цій платформі журналювання залежить від налаштування сервісу. "
           "Якщо ollama пише лог у файл — вкажи шлях у блоці «Джерело» нижче.")
UK_EMPTY = ("Записів немає — генерації ще не було, "
            "або журнал недоступний (перевір імʼя сервісу нижче).")


# ============================ інфраструктура ============================
@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "GENLOG_FILE", tmp_path / "genlog.jsonl")
    monkeypatch.setattr(R, "STATE_FILE", tmp_path / "genlog_state.json")
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(i18n, "_user_lang", lambda: "uk")
    return tmp_path


@pytest.fixture
def client(env, monkeypatch):
    monkeypatch.setattr(R, "session_ok", lambda req: True)
    monkeypatch.setattr(R, "set_ip", lambda req: None)
    # детерміновано: гілка «без journalctl» незалежно від платформи тесту
    monkeypatch.setattr(R, "IS_WINDOWS", True)
    return TestClient(app)


# ============================ i18n ============================
class TestI18nKeys:
    def test_all_genlog_keys_translated_to_all_langs(self):
        keys = [k for k in i18n.T if k.startswith("genlog.")]
        assert len(keys) >= 40, f"забагато ключів genlog.*: {len(keys)}"
        for k in keys:
            assert set(i18n.T[k]) == set(LANGS), f"{k}: не всі 10 мов"
            for l in LANGS:
                assert (i18n.T[k][l] or "").strip(), f"{k}[{l}]: порожньо"

    def test_hint_uk_is_literal(self):
        assert i18n.tr("genlog.hint", "uk") == UK_HINT

    def test_empty_uk_is_literal(self):
        assert i18n.tr("genlog.empty", "uk") == UK_EMPTY

    def test_shared_keys_reused_not_redefined(self):
        # спільні ключі не перевизначаються модулем
        assert i18n.tr("ui.save", "uk") == "Зберегти"
        assert i18n.tr("time.sec", "uk") == "с"

    def test_page_keys_exist(self):
        assert i18n.tr("page.genlog", "uk") == "Журнал генерацій"
        assert i18n.tr("page.genlog_title", "uk") == "Журнал генерацій"
        assert i18n.tr("page.genlog_sub", "uk").strip() != ""


class TestPlural:
    def test_added_family_uk_forms(self):
        assert i18n.plural(1, "genlog.added", "uk").format(n=1) == "додано 1 запис"
        assert i18n.plural(2, "genlog.added", "uk").format(n=2) == "додано 2 записи"
        assert i18n.plural(5, "genlog.added", "uk").format(n=5) == "додано 5 записів"

    def test_added_family_resolves_in_all_langs(self):
        for lang in LANGS:
            for n in (0, 1, 2, 3, 5, 11, 100, 101):
                s = i18n.plural(n, "genlog.added", lang).format(n=n)
                assert "genlog." not in s, f"{lang}/{n}: фолбек на сирий ключ"
                assert "{n}" not in s, f"{lang}/{n}: незаповнений плейсхолдер"


# ============================ parse/refresh ============================
SAMPLE_LOG = (
    'model="qwen2.5:7b"\n'
    '[GIN] 2026/01/15 - 10:00:01 | 200 |  1.234567ms |  192.168.0.50 | POST     "/api/chat"\n'
    'timings: prompt eval count=12, prompt eval rate=100.0 tokens/s,'
    ' eval count=33, eval rate=55.5 tokens/s\n'
)


class TestParse:
    def test_parse_journal_builds_record(self):
        recs = R.parse_journal(SAMPLE_LOG)
        assert len(recs) == 1
        r = recs[0]
        assert r["path"] == "/api/chat"
        assert r["model"] == "qwen2.5:7b"
        assert r["gtok"] == 33
        assert abs(r["grate"] - 55.5) < 0.01


class TestRefresh:
    def test_platform_without_journalctl_returns_hint(self, env, monkeypatch):
        monkeypatch.setattr(R, "IS_WINDOWS", True)
        added, total, msg = R.refresh(force=True)
        assert added == 0
        assert msg == UK_HINT

    def test_logfile_error_message_translated(self, env, monkeypatch):
        monkeypatch.setattr(R, "IS_WINDOWS", False)
        st = {"service": "ollama", "last_ts": "", "log_file": str(env / "nope.log")}
        (env / "genlog_state.json").write_text(json.dumps(st), encoding="utf-8")
        _a, _t, msg = R.refresh(force=True)
        assert msg.startswith("файл логу недоступний:")


# ============================ сторінка ============================
class TestPage:
    def test_renders_uk_ui(self, client):
        html = client.get("/genlog").text
        for s in ("Журнал генерацій", "генерацій у журналі даних", "Фільтрувати",
                  "Дочитати журнал", "Сервіс:", "Джерело", "(останні 120)"):
            assert s in html, f"немає: {s}"

    def test_hint_shown_in_top_note(self, client):
        html = client.get("/genlog").text
        assert "Журнал генерацій через journalctl доступний на Linux" in html

    def test_empty_state(self, client):
        html = client.get("/genlog").text
        assert UK_EMPTY in html

    def test_row_uses_translated_second_suffix(self, client, env):
        rec = {"ts": "2026/01/15 10:00:01", "status": 200, "dur_s": 5.2,
               "ip": "192.168.0.50", "method": "POST", "path": "/api/chat",
               "model": "qwen2.5:7b", "ptok": 12, "prate": 100.0,
               "gtok": 33, "grate": 55.5}
        (env / "genlog.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
        html = client.get("/genlog").text
        assert "qwen2.5:7b" in html
        assert "5.2с" in html  # uk «с» зі спільного time.sec

    def test_placeholders_translated_in_attributes(self, client):
        html = client.get("/genlog").text
        assert "імʼя systemd-сервісу (ollama)" in html
        assert "(опційно) шлях до файлу логу, якщо не journald" in html

    def test_manual_command_hidden_without_journalctl(self, client):
        html = client.get("/genlog").text
        assert "Команда вручну:" not in html  # IS_WINDOWS=True у фікстурі
        assert "Дані панелі: <code>data/genlog.jsonl</code> (до 8000 записів, інкрементально)." in html

    def test_manual_command_shown_with_journalctl(self, client, monkeypatch):
        monkeypatch.setattr(R, "IS_WINDOWS", False)
        monkeypatch.setattr(R.shutil, "which", lambda name: "/usr/bin/journalctl")
        html = client.get("/genlog").text
        assert "Команда вручну: <code>journalctl -u ollama --since -24 hours</code>" in html

    def test_refresh_route_redirects(self, client):
        r = client.post("/genlog/refresh", follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/genlog?refresh_act=1"

    def test_settings_route_saves_state(self, client, env):
        r = client.post("/genlog/settings", data={"service": "ollama", "log_file": ""},
                        follow_redirects=False)
        assert r.status_code == 303
        st = json.loads((env / "genlog_state.json").read_text(encoding="utf-8"))
        assert st["service"] == "ollama"

    def test_settings_rejects_bad_service(self, client, env):
        r = client.post("/genlog/settings", data={"service": "bad service!", "log_file": ""},
                        follow_redirects=False)
        assert r.status_code == 303
        assert not (env / "genlog_state.json").exists() or \
            json.loads((env / "genlog_state.json").read_text(encoding="utf-8"))["service"] != "bad service!"

    def test_page_redirects_without_session(self, env, monkeypatch):
        monkeypatch.setattr(R, "session_ok", lambda req: False)
        c = TestClient(app)
        r = c.get("/genlog", follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/login"
