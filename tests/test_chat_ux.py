#!/usr/bin/env python3
"""Тести UX-фіксів /chat: локалізована помилка стріму замість сирого urlopen-тексту,
плейсхолдер порожнього стану (id=chatph), JS-маршрут маркера в бульбашку.

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_chat_ux.py -q

Правила сюїту:
- session_ok патчиться атрибутом модуля app_chat (код не ламається);
- мережі немає: _urlopen підмінюється (raise / фейкова відповідь Ollama);
- технічний детал помилки перевіряється в common.AUDIT_FILE (tmp_path);
- у відповіді /chat/send, яку фронт рендерить у бульбашку, НЕ має бути
  сирих технічних деталей (WinError/urlopen) — лише машинний маркер.
"""
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.error import URLError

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
import i18n                                  # noqa: E402
import app_chat as C                         # noqa: E402
from fastapi import FastAPI                  # noqa: E402
from fastapi.testclient import TestClient    # noqa: E402

app = FastAPI()
app.include_router(C.router)

# Точний текст із знахідки аудиту: сирий urlopen-рядок у бульбашці чату
_RAW_ERR = ("<urlopen error [WinError 10061] Підключення не встановлено, "
            "бо цільова машина відмовила у з'єднанні>")


class _FakeResp:
    """Мінімальний контекст-менеджер з ітератором рядків NDJSON."""

    def __init__(self, lines):
        self._lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(self._lines)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(C, "PRESETS_FILE", tmp_path / "chat_presets.json")
    monkeypatch.setattr(C, "HISTORY_FILE", tmp_path / "chat_history.json")
    monkeypatch.setattr(C, "ollama_api",
                        lambda path, method="GET", body=None, timeout=8:
                        {"models": [{"name": "fake:latest"}]})
    return tmp_path


@pytest.fixture
def client(env, monkeypatch):
    monkeypatch.setattr(C, "session_ok", lambda req: True)
    return TestClient(app)


def _post_send(client, monkeypatch, urlopen):
    monkeypatch.setattr(C, "_urlopen", urlopen)
    return client.post("/chat/send", json={
        "model": "fake:latest",
        "messages": [{"role": "user", "content": "привіт"}]})


def _ndjson(body):
    return [json.loads(x) for x in body.strip().splitlines() if x.strip()]


# ============================ локалізована помилка ============================
class TestSendErrorLocalized:
    def test_transport_error_bubble_is_localized(self, client, env, monkeypatch):
        """WinError/urlopen НЕ тікають у бульбашку: лише машинний маркер;
        технічний детал — у серверний аудит-лог."""
        def _raise(req, timeout=600):
            raise URLError(_RAW_ERR)

        r = _post_send(client, monkeypatch, _raise)
        assert r.status_code == 200
        body = r.text
        assert _ndjson(body) == [{"error": C._ERR_UPSTREAM}]
        # у відповіді (те, що рендериться в бульбашку) немає сирих деталей
        for needle in ("WinError", "urlopen", "10061"):
            assert needle not in body, needle
        # технічний детал — в аудит
        audit_text = (env / "audit.jsonl").read_text(encoding="utf-8")
        assert "chat_send_error" in audit_text and "WinError" in audit_text

    def test_ollama_error_line_masked(self, client, env, monkeypatch):
        """Помилковий рядок Ollama теж не проходить у бульбашку сирим текстом."""
        raw = json.dumps({"error": "model 'fake:latest' not found, try pulling it"},
                         ensure_ascii=False).encode()
        r = _post_send(client, monkeypatch,
                       lambda req, timeout=600: _FakeResp([raw]))
        assert r.status_code == 200
        body = r.text
        assert _ndjson(body) == [{"error": C._ERR_UPSTREAM}]
        assert "not found" not in body
        audit_text = (env / "audit.jsonl").read_text(encoding="utf-8")
        assert "chat_upstream_error" in audit_text and "not found" in audit_text

    def test_stream_normal_passthrough_and_usage(self, client, env, monkeypatch):
        """Стрімінг не зламаний: контент проходить як є, done-рядок записує токени."""
        import app_usage
        calls = []
        monkeypatch.setattr(app_usage, "record_usage",
                            lambda model, pt, et: calls.append((model, pt, et)))
        chunk = json.dumps({"message": {"content": "Привіт"}, "done": False}).encode()
        final = json.dumps({"done": True, "prompt_eval_count": 3,
                            "eval_count": 5}).encode()
        r = _post_send(client, monkeypatch,
                       lambda req, timeout=600: _FakeResp([chunk, final]))
        assert r.status_code == 200
        lines = _ndjson(r.text)
        assert lines[0] == {"message": {"content": "Привіт"}, "done": False}
        assert lines[1]["done"] is True
        assert calls == [("fake:latest", 3, 5)]

    def test_err_upstream_all_10_langs(self, client, env):
        """Ключ err_upstream непорожній в усіх 10 мовах; ar — жива арабська."""
        for lang in ("uk", "en", "zh", "hi", "es", "fr", "ar", "pt", "de", "ja"):
            t = i18n.tr("chat.err_upstream", lang)
            assert t and t != "chat.err_upstream", lang
        ar = i18n.tr("chat.err_upstream", "ar")
        assert any("\u0600" <= ch <= "\u06FF" for ch in ar)


# ============================ сторінка і JS ============================
class TestChatPageWiring:
    def test_page_has_placeholder_and_localized_error(self, client, env):
        r = client.get("/chat")
        html = r.text
        assert "id='chatph'" in html
        assert "Почніть розмову" in html
        # маркер і локалізований текст інжектяться у JS сторінки
        assert "upstream_unavailable" in html
        assert i18n.tr("chat.err_upstream", "uk") in html

    def test_addMsg_removes_placeholder(self, client, env):
        assert "getElementById('chatph')" in C._CHAT_JS_TMPL
        assert "ph.remove()" in C._CHAT_JS_TMPL

    def test_js_maps_marker_without_raw_text(self, client, env):
        """Гілка: маркер -> T_UPSTREAM (локалізований), інші помилки — як було."""
        assert "upstream_unavailable" in C._CHAT_JS_TMPL
        assert "ex.upstream ? T_UPSTREAM" in C._CHAT_JS_TMPL
