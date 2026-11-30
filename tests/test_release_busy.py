#!/usr/bin/env python3
"""Регресія B10: app_release._busy() будує URL /api/ps з константи OLLAMA.

Баг: у f-string стояла імпортована ФУНКЦІЯ ollama_api, тож URL виходив як
repr функції, urlopen щоразу падав, except глитав виняток, і перевірка
«сервер зайнятий інференсом» ніколи не спрацьовувала. Наслідок: автооновлення
(os.execv-рестарт) могло перервати активну генерацію Ollama.

Мережі немає: app_release._urlopen підмінюється, job-словники трьох модулів
(app_models.pull_jobs, app_bench.BENCH_JOBS, app_datasets.ds_jobs) — порожні.

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_release_busy.py -q
"""
import json
import os
import sys
import tempfile
import urllib.error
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
import app_models                # noqa: E402,F401
import app_bench                 # noqa: E402,F401
import app_datasets              # noqa: E402,F401
import app_release as R          # noqa: E402


class _FakeResp:
    """Підміна відповіді urlopen: контекст-менеджер з тілом-байтами."""

    def __init__(self, body=b""):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture()
def idle_jobs(monkeypatch):
    """Жодного фонового джоба: усі три словники статусів порожні."""
    monkeypatch.setattr(app_models, "pull_jobs", {}, raising=False)
    monkeypatch.setattr(app_bench, "BENCH_JOBS", {}, raising=False)
    monkeypatch.setattr(app_datasets, "ds_jobs", {}, raising=False)


def test_busy_true_when_inference_running(monkeypatch, idle_jobs):
    """Тіло з непорожнім models — зайнятий (True), URL — з константи OLLAMA."""
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        return _FakeResp(json.dumps({"models": [{"name": "llama3"}]}).encode())

    monkeypatch.setattr(R, "_urlopen", fake_urlopen)
    assert R._busy() is True
    assert captured["url"] == f"{common.OLLAMA}/api/ps", (
        f"URL має будуватися з константи common.OLLAMA, отримали: {captured['url']}")
    assert "function" not in captured["url"], (
        "сану: у URL не має бути слова function (ознака repr функції замість адреси)")


def test_busy_false_on_network_error(monkeypatch, idle_jobs):
    """Помилка мережі — не зайнятий (False), виняток не випускається назовні."""

    def fake_urlopen(req, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(R, "_urlopen", fake_urlopen)
    assert R._busy() is False


def test_busy_false_when_no_models(monkeypatch, idle_jobs):
    """Порожній список models — не зайнятий (False)."""
    monkeypatch.setattr(R, "_urlopen",
                        lambda req, timeout=None: _FakeResp(b'{"models": []}'))
    assert R._busy() is False


def test_busy_false_on_unexpected_body(monkeypatch, idle_jobs):
    """Неочікуване тіло (не словник) — False, без необробленого винятку."""
    monkeypatch.setattr(R, "_urlopen", lambda req, timeout=None: _FakeResp(b'["m1"]'))
    assert R._busy() is False


def test_busy_true_from_running_job_skips_network(monkeypatch):
    """Активний ds-job — зайнятий ще до мережевого запиту (мок не викликається)."""
    monkeypatch.setattr(app_models, "pull_jobs", {}, raising=False)
    monkeypatch.setattr(app_bench, "BENCH_JOBS", {}, raising=False)
    monkeypatch.setattr(app_datasets, "ds_jobs", {"j1": {"status": "running"}})

    def no_network(req, timeout=None):
        raise AssertionError("мережа не має викликатись, коли джоб уже зайнятий")

    monkeypatch.setattr(R, "_urlopen", no_network)
    assert R._busy() is True
