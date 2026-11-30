#!/usr/bin/env python3
"""Регресійні тести P1: reflected XSS у /swap через msg/err із query.

Діагноз: _note() вставляв msg/err СИРИМ у HTML, тож вектор
/swap?msg=<img src=x onerror=alert(1)> виконувався в браузері. Фікс:
_note() екранує msg через common.e() (html.escape, quote=True) на межі
рендеру; суміжні рендери повідомлень (повідомлення ensure_model_loaded,
/swap/simulate) більше не мають власного e() і сирого HTML — екранування
одне, інакше легітимні повідомлення подвійно-ескейпляться.

Правила сюїту: session_ok і джерела даних патчаться атрибутами модуля
app_swap, журнал/аудит — на tmp_path.
"""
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
import app_swap as S                         # noqa: E402
from fastapi import FastAPI                  # noqa: E402
from fastapi.testclient import TestClient    # noqa: E402

XSS = "<img src=x onerror=alert(1)>"
XSS_ESC = "&lt;img src=x onerror=alert(1)&gt;"
UK_SAVED = "Налаштування swap збережено"     # дослівне uk-значення swap.saved


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(S, "session_ok", lambda req: True)
    monkeypatch.setattr(S, "load_settings",
                        lambda: {"enabled": False, "pinned": [], "reserve_mb": 2000,
                                 "max_loaded": 2, "proxy": False})
    monkeypatch.setattr(S, "loaded_models", lambda: [])
    monkeypatch.setattr(S, "free_vram_mb", lambda: None)
    monkeypatch.setattr(S, "gpu_info_cached", lambda: (None, None, None))
    monkeypatch.setattr(S, "ollama_models_cached", lambda: {"models": []})
    monkeypatch.setattr(S, "read_log", lambda limit=50: [])
    monkeypatch.setattr(S, "tcp_up_cached", lambda *a, **k: False)
    monkeypatch.setattr(S, "log_event", lambda *a, **k: None)
    app = FastAPI()
    app.include_router(S.router)
    return TestClient(app)


# ============================ одиничні: _note ============================
class TestNoteEscape:
    def test_note_escapes_img_onerror(self):
        out = S._note(XSS)
        assert "<img src=x onerror" not in out, "сирий вектор у HTML note"
        assert XSS_ESC in out, "payload не ескейпований"

    def test_note_err_class_escapes_too(self):
        out = S._note(XSS, "err")
        assert "<img src=x onerror" not in out
        assert XSS_ESC in out

    def test_note_plain_uk_text_renders_unescaped(self):
        out = S._note(UK_SAVED)
        assert f"<span class='ok'>{UK_SAVED}</span>" in out, \
            "легітимне uk-повідомлення пошкоджене екрануванням"
        assert "&lt;" not in out and "&amp;" not in out

    def test_note_empty_is_empty(self):
        assert S._note("") == ""


# ============================ інтеграція: GET /swap ============================
class TestSwapPageQuery:
    def test_msg_query_not_raw_html(self, client):
        r = client.get("/swap", params={"msg": XSS})
        assert r.status_code == 200
        assert "<img src=x onerror" not in r.text, "reflected XSS у msg"
        assert XSS_ESC in r.text, "payload рендериться як ескейпований текст"

    def test_err_query_not_raw_html(self, client):
        r = client.get("/swap", params={"err": "<svg onload=alert(2)>"})
        assert r.status_code == 200
        assert "<svg onload" not in r.text, "reflected XSS у err"
        assert "&lt;svg onload=alert(2)&gt;" in r.text

    def test_legit_uk_message_renders_as_text(self, client):
        r = client.get("/swap", params={"msg": UK_SAVED})
        assert r.status_code == 200
        assert f"<span class='ok'>{UK_SAVED}</span>" in r.text, \
            "легітимне uk-повідомлення не рендериться як текст"
        assert "&amp;lt;" not in r.text, "подвійне екранування легітимного рядка"


# ============================ суміжний рендер: /swap/simulate ============================
class TestSimulateNoteNoRawHtml:
    def test_simulate_note_single_escaped(self, client, monkeypatch):
        monkeypatch.setattr(S, "ensure_model_loaded",
                            lambda model: (True, "готово <x>", ["дія <y>"]))
        r = client.post("/swap/simulate", data={"model": "test:1b"},
                        follow_redirects=False)
        assert r.status_code == 303
        page = client.get(r.headers["location"])
        assert page.status_code == 200
        # вміст повідомлення ескейпований РІВНО ОДИН разів
        assert "&lt;x&gt;" in page.text and "&lt;y&gt;" in page.text
        assert "&amp;lt;" not in page.text, "подвійне ескейпування note simulate"
        # сирі теги старого note-шаблону більше не рендеряться
        assert "<b>Симуляція" not in page.text
        assert "Симуляція для test:1b" in page.text

    def test_simulate_note_no_actions_fallback(self, client, monkeypatch):
        monkeypatch.setattr(S, "ensure_model_loaded", lambda model: (False, "помилка", []))
        r = client.post("/swap/simulate", data={"model": "test:1b"},
                        follow_redirects=False)
        page = client.get(r.headers["location"])
        assert "дій не знадобилось" in page.text, "fallback no_actions втрачено"
