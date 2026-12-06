"""Хвиля 0.7.0 «Розгром-закриття»: закриття пунктів аудиту.

- ШІ-група навігації розбита на три підрозділи (моделі/лабораторія/чат);
- пункт /docs у групі «Панель» + увімкнена специфікація (openapi.json);
- фільтр розділів у сайдбарі (#navfilter);
- TTL-кеш викликів docker CLI та його інвалідація після дій;
- containers_with_ports() для картки Open WebUI на /chat;
- картка «Віддалений доступ» на /settings.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

import app_chat
import app_docker
import common
import i18n
import main

AI_GROUPS = ("nav.group_ai_models", "nav.group_ai_lab", "nav.group_ai_chat")


def _req() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/docker",
                    "headers": [], "query_string": b"", "scheme": "http",
                    "server": ("test", 80), "client": ("test", 1)})


# ---------- навігація ----------

def test_ai_nav_split_into_three_groups():
    groups = [g for g, _ in common.NAV_GROUPS]
    for name in AI_GROUPS:
        assert name in groups, f"група {name} відсутня у NAV_GROUPS"
    assert "nav.group_ai" not in groups, "стара монолітна ШІ-група лишилась"


def test_ai_nav_items_preserved():
    items = []
    for g, its in common.NAV_GROUPS:
        if g in AI_GROUPS:
            items.extend(href for href, _, _ in its)
    assert len(items) == 15 and len(set(items)) == 15  # + /agent у 0.7.1


def test_docs_nav_item():
    panel = next(its for g, its in common.NAV_GROUPS if g == "nav.group_panel")
    assert "/docs" in [href for href, _, _ in panel]


def test_nav_filter_translated_all_langs():
    for key in ("nav.filter", "nav.docs", *AI_GROUPS):
        for lang in i18n.NAMES:
            assert i18n.tr(key, lang), f"{key} без {lang}"


# ---------- docker-кеш ----------

def test_docker_ttl_cache(monkeypatch):
    calls = []

    def fake_run(argv, **kw):
        calls.append(tuple(argv))
        return type("R", (), {"returncode": 0, "stdout": "x", "stderr": ""})()

    monkeypatch.setattr(app_docker.subprocess, "run", fake_run)
    app_docker._DCAP.clear()
    app_docker._docker(["ps"], ttl=60)
    app_docker._docker(["ps"], ttl=60)
    assert len(calls) == 1, "другий виклик мав взяти кеш"
    app_docker._docker(["ps"])  # без ttl — завжди реальний виклик
    assert len(calls) == 2
    app_docker._DCAP.clear()


def test_act_clears_docker_cache(monkeypatch):
    monkeypatch.setattr(app_docker, "session_ok", lambda r: True)
    monkeypatch.setattr(app_docker, "audit", lambda *a, **k: None)
    monkeypatch.setattr(app_docker, "_docker",
                        lambda argv, timeout=0, ttl=0: (True, "ok"))
    app_docker._DCAP[("ps",)] = (0.0, True, "x")
    app_docker._act(_req(), "web", "start", "started")
    assert not app_docker._DCAP, "дія мала скинути застарілий кеш"


def test_containers_with_ports(monkeypatch):
    monkeypatch.setattr(
        app_docker, "_docker",
        lambda argv, timeout=0, ttl=0:
        (True, "open-webui|0.0.0.0:3000->3000/tcp\nother|"))
    assert app_docker.containers_with_ports() == [
        ("open-webui", "3000"), ("other", "")]


# ---------- HTTP ----------

@pytest.fixture(scope="module")
def client():
    c = TestClient(main.app, follow_redirects=False)
    c.get("/login")  # first-run: гарантує INITIAL_PASSWORD.txt
    pw = (common.DATA / "INITIAL_PASSWORD.txt").read_text(encoding="utf-8").strip()
    c.post("/login", data={"pw": pw})
    return c


def test_openapi_spec_enabled(client):
    assert main.app.docs_url == "/docs"
    spec = client.get("/openapi.json").json()
    assert len(spec["paths"]) >= 100, "специфікація маршрутів занадто мала"


def test_docs_page(client):
    assert client.get("/docs").status_code == 200


def test_sidebar_has_nav_filter(client):
    html = client.get("/").text
    assert "navfilter" in html


def test_settings_remote_access_card(client):
    html = client.get("/settings").text
    assert "Tailscale" in html
    assert "cloudflared tunnel" in html


def test_chat_owui_card(client, monkeypatch):
    monkeypatch.setattr(app_docker, "containers_with_ports",
                        lambda: [("open-webui", "3000")])
    monkeypatch.setattr(app_chat, "ollama_api", lambda *a, **k: {})
    html = client.get("/chat").text
    assert ":3000" in html, "посилання на Open WebUI не знайдено"
