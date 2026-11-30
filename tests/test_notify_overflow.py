#!/usr/bin/env python3
"""Регресійний тест N3: мобільний overflow сторінки /notify (320/375 px).

Діагноз: інпути й селекти сторінки сповіщень мали inline min-width у
пікселях без обмеження згори (min-width:320px і подібні), тому на вузьких
екранах елемент виходив за контейнер і рвав сітку.

Фікс: усі inline min-width у app_notify.py записані як min(Npx,100%) —
на десктопі мінімум лишається, на вузьких екранах елемент не виходить
за контейнер (патерн .dscard з app_datasets: min-width:0/max-width:100%).
overflow-x:hidden не використовується.
"""
import re
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import app_notify as N  # noqa: E402

notify_app = FastAPI()
notify_app.include_router(N.router)

_CLAMPED = re.compile(r"min-width:min\(\d+px,100%\)")
_BARE = re.compile(r"min-width:\d+px")
_SRC = (_REPO / "app_notify.py").read_text(encoding="utf-8")


def _is_clamped(val: str) -> bool:
    v = val.strip()
    if v in ("0", "100%"):
        return True
    return bool(re.fullmatch(r"min\(\d+px,\s*100%\)", v))


def _inline_styles(html: str) -> list:
    return re.findall(r"style='([^']*)'", html)


def _minwidth_values(styles: list) -> list:
    vals = []
    for s in styles:
        vals += re.findall(r"min-width:\s*([^;'\"]+)", s)
    return vals


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(N, "session_ok", lambda req: True)
    monkeypatch.setattr(N, "set_ip", lambda req: None)
    monkeypatch.setattr(N, "CHANNELS_FILE", tmp_path / "notify_channels.json")
    monkeypatch.setattr(N, "LOG_FILE", tmp_path / "notify_log.jsonl")
    monkeypatch.setattr(N, "HOOKS_FILE", tmp_path / "notify_hooks.json")
    monkeypatch.setattr(N, "HOOK_STATE", tmp_path / "notify_hook_state.json")
    return TestClient(notify_app)


class TestNotifyPageMobile:
    def test_page_renders_with_form(self, client):
        """Сторінка /notify рендериться і містить форму додавання каналу."""
        r = client.get("/notify")
        assert r.status_code == 200
        html = r.text
        assert "nt-type" in html, "немає селекта типу каналу"
        assert "/notify/add" in html, "немає форми додавання"
        assert "/notify/wizard" in html, "немає майстра ntfy"

    def test_inline_minwidth_all_clamped(self, client):
        """Кожен inline min-width на сторінці — min(Npx,100%), без голих px."""
        vals = _minwidth_values(_inline_styles(client.get("/notify").text))
        assert len(vals) >= 6, f"inline min-width менше очікуваного: {vals}"
        bad = [v for v in vals if not _is_clamped(v)]
        assert not bad, f"незатиснуті inline min-width на /notify: {bad}"

    def test_clamped_320_pattern_present(self, client):
        """Патерн min-width:min(320px,100%) реально потрапляє у рендер."""
        assert "min-width:min(320px,100%)" in client.get("/notify").text

    def test_no_overflow_x_hidden(self, client):
        # A sidebar may clip its own horizontal overflow; the notification
        # controls must stay reachable instead of hiding their content.
        assert "overflow-x:hidden" not in "".join(_inline_styles(client.get("/notify").text))


class TestNotifySource:
    def test_source_has_no_bare_320(self):
        """Старий патерн min-width:320px (без затиску) прибраний з шаблону."""
        assert "min-width:320px" not in _SRC, "у app_notify.py лишився голий min-width:320px"

    def test_source_minwidth_all_clamped(self):
        bare = _BARE.findall(_SRC)
        assert not bare, f"голі inline min-width у app_notify.py: {bare}"
        clamped = _CLAMPED.findall(_SRC)
        assert len(clamped) == 7, f"очікувалось 7 затиснутих min-width, є {len(clamped)}"

    def test_source_no_overflow_x_hidden(self):
        assert "overflow-x:hidden" not in _SRC
