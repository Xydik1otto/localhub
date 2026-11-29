"""Регресії Codex-review (ADDITIONAL-FINDINGS №1-2) на fake backend.

- app_docker._act ігнорував ok від _docker: невдалий start/stop/restart
  показував success-note. Тепер failure -> note=act_err з локалізованим
  текстом і деталлю; невалідне ім'я -> note=act_invalid; сесія -> /login.
  Реальних Docker-операцій немає: _docker/session_ok/audit замокані.
- app_stats.stats_page будував `cur` (поточні моделі/VRAM/unload), але
  ніколи не додавав його в body. Тепер блок у сторінці; перевірки 0/1/
  кілька моделей, Ollama offline, невалідний expires_at.
"""
from urllib.parse import quote, unquote

from starlette.requests import Request

import app_docker
import app_stats


def _req(query: bytes = b""):
    return Request({"type": "http", "method": "GET", "path": "/",
                    "headers": [], "query_string": query})


def _text(resp):
    # page() в цьому репо вертає HTMLResponse -> беремо body
    return resp if isinstance(resp, str) else resp.body.decode("utf-8")


# ---------------- Docker _act ----------------

def test_docker_act_success_keeps_success_note(monkeypatch):
    calls = []
    monkeypatch.setattr(app_docker, "session_ok", lambda r: True)
    monkeypatch.setattr(app_docker, "_docker",
                        lambda argv, timeout=0: calls.append(argv) or (True, "web"))
    monkeypatch.setattr(app_docker, "audit", lambda *a, **k: None)
    r = app_docker._act(_req(), "web", "start", "started")
    assert r.status_code == 303
    assert r.headers["location"] == "/docker?note=started"
    assert calls == [["start", "web"]]


def test_docker_act_failure_shows_error_not_success(monkeypatch):
    monkeypatch.setattr(app_docker, "session_ok", lambda r: True)
    monkeypatch.setattr(app_docker, "_docker",
                        lambda argv, timeout=0: (False, "Error: daemon unavailable"))
    monkeypatch.setattr(app_docker, "audit", lambda *a, **k: None)
    r = app_docker._act(_req(), "web", "restart", "restart_ok")
    loc = unquote(r.headers["location"])
    assert loc.startswith("/docker?note=act_err&v=restart&d=")
    assert "daemon unavailable" in loc
    # success-note зник: 'restart_ok' більше не повертається при невдачі
    assert "restart_ok" not in loc


def test_docker_act_all_three_verbs_report_failure(monkeypatch):
    monkeypatch.setattr(app_docker, "session_ok", lambda r: True)
    monkeypatch.setattr(app_docker, "_docker", lambda argv, timeout=0: (False, "boom"))
    monkeypatch.setattr(app_docker, "audit", lambda *a, **k: None)
    for verb, note in (("start", "started"), ("stop", "stopped"), ("restart", "restart_ok")):
        r = app_docker._act(_req(), "web", verb, note)
        loc = unquote(r.headers["location"])
        assert "note=act_err" in loc and f"v={verb}" in loc, (verb, loc)


def test_docker_act_invalid_name_rejected_without_docker_call(monkeypatch):
    called = []
    monkeypatch.setattr(app_docker, "session_ok", lambda r: True)
    monkeypatch.setattr(app_docker, "_docker",
                        lambda argv, timeout=0: called.append(argv) or (True, ""))
    monkeypatch.setattr(app_docker, "audit", lambda *a, **k: None)
    r = app_docker._act(_req(), "bad;name", "stop", "stopped")
    assert r.headers["location"] == "/docker?note=act_invalid"
    assert called == []  # жодного виклику docker


def test_docker_act_session_expired_goes_login(monkeypatch):
    seen = []
    monkeypatch.setattr(app_docker, "session_ok", lambda r: False)
    monkeypatch.setattr(app_docker, "_docker",
                        lambda argv, timeout=0: seen.append(argv) or (True, ""))
    r = app_docker._act(_req(), "web", "start", "started")
    assert r.headers["location"] == "/login"
    assert seen == []


def test_docker_error_notes_localized_and_quote_safe():
    msg = app_docker._i18n.tr("docker.note_act_err").format(v="start")
    assert msg == "Операція «start» не виконана."
    assert app_docker._i18n.tr("docker.note_invalid") == "Некоректне ім'я контейнера."
    # спецсимволи у detail не ламають редірект
    q = quote('dir>C:\\x&y')
    assert "&" not in q


# ---------------- app_stats cur-блок ----------------

def _stats_env(monkeypatch, models):
    monkeypatch.setattr(app_stats, "session_ok", lambda r: True)
    monkeypatch.setattr(app_stats, "_read_history", lambda: [])
    monkeypatch.setattr(app_stats, "gpu_info", lambda: (None, None, None))
    monkeypatch.setattr(app_stats, "ollama_api", lambda p: models)


def test_stats_page_shows_current_models_table(monkeypatch):
    _stats_env(monkeypatch, {"models": [
        {"name": "llama3:8b", "size_vram": 5_000_000_000, "expires_at": "2026-11-29T20:00:00Z"},
        {"name": "qwen2.5:7b", "size_vram": None, "expires_at": "не-iso-рядок"},
    ]})
    html = _text(app_stats.stats_page(_req()))
    assert "Завантажені моделі зараз" in html          # заголовок блоку
    assert "llama3:8b" in html and "qwen2.5:7b" in html
    assert "не-iso-рядок" in html                      # невалідний expires_at -> сирої рядок


def test_stats_page_zero_models(monkeypatch):
    _stats_env(monkeypatch, {"models": []})
    html = _text(app_stats.stats_page(_req()))
    assert "Завантажені моделі зараз" in html
    assert "Немає завантажених моделей." in html


def test_stats_page_ollama_offline(monkeypatch):
    _stats_env(monkeypatch, None)
    html = _text(app_stats.stats_page(_req()))
    assert "Завантажені моделі зараз" in html
    assert "Ollama недоступний." in html


def test_stats_page_single_model_invalid_expires_no_crash(monkeypatch):
    _stats_env(monkeypatch, {"models": [
        {"name": "mistral", "size_vram": "abc", "expires_at": 12345},
    ]})
    html = _text(app_stats.stats_page(_req()))
    assert "mistral" in html
    assert "12345" in html
