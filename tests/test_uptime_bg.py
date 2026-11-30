#!/usr/bin/env python3
"""Тести фонової force-перевірки /uptime/check-now (app_uptime.py).

Аудиторський кейс: синхронний check_all(force=True) у хендлері блокував
однопоточний сервер — http-монітор, що цілить саму панель, не отримував
відповіді до HTTP_TIMEOUT і ставав хибним down (у фоновому циклі той самий
монітор давав up · 2 ms). Тепер перевірка йде у daemon-потоці з
single-flight-локом, хендлер одразу редиректить назад з нотою.

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_uptime_bg.py -q

Правила, дотримані в цьому сюїті:
- session_ok патчиться атрибутом модуля (патерн tests/test_catalog_empty.py);
- check_all мокнеться (мережа не чіпається); repo data/uptime.json у тест-Домі
  відсутній, тож фоновий _loop-потік модуля працює по порожньому списку;
- мова тестів — uk (конфікстура tests/conftest.py фіксує LANG_FILE).
"""
import os
import sys
import tempfile
import threading
import time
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

import app_uptime as U  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

NOTE_STARTED_UK = "Перевірку запущено"

app = FastAPI()
app.include_router(U.router)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(U, "session_ok", lambda req: True)
    monkeypatch.setattr(U, "load_monitors", lambda: [])
    return TestClient(app, follow_redirects=False)


@pytest.fixture(autouse=True)
def _lock_clean():
    """Зомбі-потік попереднього тесту не має тримати single-flight лок."""
    assert _wait_lock_free(), "лок зайнятий на вході в тест"
    yield
    assert _wait_lock_free(), "лок має бути вільним на виході з тесту"


def _wait_lock_free(timeout=6.0):
    """Дочекатися, поки фоновий single-flight звільнить лок."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if U._CHECKALL_LOCK.acquire(blocking=False):
            U._CHECKALL_LOCK.release()
            return True
        time.sleep(0.05)
    return False


def test_check_now_returns_fast_not_blocking(monkeypatch, client):
    """Хендлер повертає 303 одразу, перевірка йде у фоні, лок звільняється."""
    calls = []

    def slow_check_all(force=False):
        calls.append(force)
        time.sleep(1.2)  # довше за хендлер: синхронний виклик би заблокував
        return []

    monkeypatch.setattr(U, "check_all", slow_check_all)
    t0 = time.time()
    r = client.post("/uptime/check-now")
    dt = time.time() - t0
    assert r.status_code == 303
    assert r.headers["location"].startswith("/uptime?ok=started")
    assert dt < 0.9, "хендлер не має чекати завершення фонової перевірки"
    assert calls == [True], "фоновий запуск рівно один"
    assert _wait_lock_free(), "лок має звільнитися після завершення"


def test_single_flight_skips_second_run(monkeypatch):
    """Другий запуск під час першого не дублює перевірку."""
    calls = []

    def slow_check_all(force=False):
        calls.append(force)
        time.sleep(0.8)
        return []

    monkeypatch.setattr(U, "check_all", slow_check_all)
    t = threading.Thread(target=U._check_all_bg, daemon=True)
    t.start()
    time.sleep(0.15)  # перший взяв лок і працює
    U._check_all_bg()  # має німко відпасти: лок зайнятий
    assert calls.count(True) == 1, "single-flight не пустив другий запуск"
    t.join(timeout=3)
    assert _wait_lock_free(), "лок звільнений після першого"
    U._check_all_bg()  # після звільнення знову працює
    assert calls.count(True) == 2
    assert _wait_lock_free()


def test_note_started_rendered_uk(client):
    r = client.get("/uptime?ok=started")
    assert r.status_code == 200
    assert NOTE_STARTED_UK in r.text
