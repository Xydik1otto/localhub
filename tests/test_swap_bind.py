#!/usr/bin/env python3
"""Регресійні тести B9: OpenAI-проксі :11436 біндиться на 127.0.0.1 за
замовчуванням; LAN — лише свідомий opt-in, і сторінка /swap це показує.

Діагноз: проксі слухав 0.0.0.0:11436 БЕЗ автентифікації — LAN-пристрій міг
генерувати запити і примусово вантажити/вивантажувати моделі через _take
(DoS VRAM). Фікс: _proxy_bind_host() читає секцію [swap], ключ host, з
машинного конфізу ($LOCALHUB_CFG має пріоритет, далі ~/.config/localhub.cfg —
патерн common._load_cfg); дефолт 127.0.0.1. API-ключ свідомо не вводиться
(рішення власника), тому небезпечний дефолт замінено безпечним. Сторінка
/swap показує поточний бінд і попередження при LAN.

Правила сюїту: конфіг — на tmp_path через $LOCALHUB_CFG; uvicorn підмінюється
фейковим модулем (реального сокета немає); джерела даних сторінки /swap
патчаться атрибутами app_swap; мережевих запитів немає.
"""
import os
import sys
import tempfile
import types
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

UK_BIND_LABEL = "Адреса прослуховування проксі"       # swap.px_bind_label (uk)
UK_LAN_WARN = "Увага: проксі слухає"                  # початок swap.px_lan_warn (uk)
UK_LOCAL_HINT = "Лише локальні запити (127.0.0.1)"    # swap.px_bind_hint (uk)


@pytest.fixture(autouse=True)
def _no_real_cfg(monkeypatch, tmp_path):
    """$LOCALHUB_CFG -> неіснуючий tmp-файл: читалка падає в дефолт і ніколи
    не чіпає справжній ~/.config/localhub.cfg машини."""
    monkeypatch.setenv("LOCALHUB_CFG", str(tmp_path / "absent.cfg"))


class TestBindHost:
    def test_default_is_loopback(self):
        """Дефолт (без конфіга) — 127.0.0.1, а не 0.0.0.0."""
        assert S._proxy_bind_host() == "127.0.0.1"

    def test_cfg_lan_optin(self, tmp_path, monkeypatch):
        cfg = tmp_path / "localhub.cfg"
        cfg.write_text("[swap]\nhost = 0.0.0.0\n", encoding="utf-8")
        monkeypatch.setenv("LOCALHUB_CFG", str(cfg))
        assert S._proxy_bind_host() == "0.0.0.0", "явний opt-in має перемогти дефолт"
        assert S._bind_is_lan("0.0.0.0")

    def test_bind_is_lan_classification(self):
        assert not S._bind_is_lan("127.0.0.1")
        assert not S._bind_is_lan("localhost")
        assert not S._bind_is_lan("::1")
        assert S._bind_is_lan("0.0.0.0")
        assert S._bind_is_lan("192.168.1.10")


class TestStartProxyBindArg:
    @staticmethod
    def _fake_uvicorn(monkeypatch, captured):
        fake = types.ModuleType("uvicorn")

        def _config(app, **kw):
            captured.update(kw)
            return ("cfg",)

        class _Server:
            def __init__(self, cfg):
                pass

            def run(self):
                pass

        fake.Config = _config
        fake.Server = _Server
        # setattr, а не атрибут-присвоєння: ModuleType без динаміки дратує тайпчекер
        setattr(fake, "Config", _config)
        setattr(fake, "Server", _Server)
        monkeypatch.setitem(sys.modules, "uvicorn", fake)

    def test_default_bind_arg_is_loopback(self, monkeypatch):
        captured = {}
        self._fake_uvicorn(monkeypatch, captured)
        monkeypatch.setattr(S, "_proxy_thread", None)
        monkeypatch.setattr(S, "_px_app", object())
        ok, msg = S.start_proxy()
        assert ok
        assert captured.get("host") == "127.0.0.1", \
            "uvicorn.Config має отримати loopback-хост за замовчуванням"
        assert captured.get("port") == 11436

    def test_bind_arg_follows_cfg_lan(self, tmp_path, monkeypatch):
        cfg = tmp_path / "localhub.cfg"
        cfg.write_text("[swap]\nhost = 0.0.0.0\n", encoding="utf-8")
        monkeypatch.setenv("LOCALHUB_CFG", str(cfg))
        captured = {}
        self._fake_uvicorn(monkeypatch, captured)
        monkeypatch.setattr(S, "_proxy_thread", None)
        monkeypatch.setattr(S, "_px_app", object())
        ok, msg = S.start_proxy()
        assert ok
        assert captured.get("host") == "0.0.0.0", "бінд має йти з [swap] host"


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
    app = FastAPI()
    app.include_router(S.router)
    return TestClient(app)


class TestSwapPageBind:
    def test_page_shows_local_bind_without_warning(self, client):
        r = client.get("/swap")
        assert r.status_code == 200
        assert UK_BIND_LABEL in r.text, "сторінка має показувати поточний бінд"
        assert "127.0.0.1" in r.text
        assert UK_LAN_WARN not in r.text, "для loopback попередження зайве"
        assert UK_LOCAL_HINT in r.text, "підказка про opt-in має бути видно"

    def test_page_warns_when_lan(self, client, monkeypatch):
        monkeypatch.setattr(S, "_proxy_bind_host", lambda: "0.0.0.0")
        r = client.get("/swap")
        assert r.status_code == 200
        assert UK_LAN_WARN in r.text, "при LAN-бінді має бути попередження"
        assert "0.0.0.0" in r.text
        assert "LAN</span>" in r.text, "бінд має бути позначений як LAN"
        assert UK_LOCAL_HINT not in r.text
