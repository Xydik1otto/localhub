#!/usr/bin/env python3
"""Тести empty-state каталогу моделей (app_catalog.py).

Сценарій аудиту: при 0 результатів пошуку/фільтра сторінка /catalog не має
деградувати до голих заголовків секцій — має бути empty-state картка з
повідомленням і підказкою (змінити запит / імпорт з Hugging Face).

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_catalog_empty.py -q

Правила, дотримані в цьому сюїті:
- session_ok НЕ ламається в app_catalog — патчиться атрибут модуля (lambda);
- get_catalog/ollama_api/_load_index патчаться на модулі — мережі й файлів
  справжнього HOME немає;
- мова тестів — uk (конфікстура tests/conftest.py фіксує LANG_FILE).
"""
import os
import re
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

import common                  # noqa: E402
import i18n                    # noqa: E402
import app_catalog as C        # noqa: E402
from fastapi import FastAPI    # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

app = FastAPI()
app.include_router(C.router)

EMPTY_LIST_UK = "У каталозі поки немає моделей"
EMPTY_SEARCH_UK = "За цим запитом нічого не знайдено"
STATE_CARD = "<div class='card' style='grid-column:1/-1'><p class='mut'>"


def _mk(name="qwen3", category="chat", uncensored=False):
    """Мінімальний запис каталогу для рендеру _card()."""
    return {"name": name, "family": "qwen3", "params": "8B",
            "sizes": ["8b"], "desc": "тестовий опис", "category": category,
            "uncensored": uncensored}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(C, "session_ok", lambda req: True)
    monkeypatch.setattr(C, "ollama_api", lambda path: {"models": []})
    monkeypatch.setattr(C, "_load_index", lambda: [])
    return TestClient(app)


# ============================ порожній список ============================
class TestEmptyList:
    def test_empty_catalog_all_shows_state_card(self, client, monkeypatch):
        """Порожній каталог (?all=1): empty-state картка, а не голі заголовки."""
        monkeypatch.setattr(C, "get_catalog", lambda: [])
        r = client.get("/catalog?all=1")
        assert r.status_code == 200
        assert EMPTY_LIST_UK in r.text
        assert "Hugging Face" in r.text          # підказка про імпорт з HF
        assert STATE_CARD + EMPTY_LIST_UK in r.text  # повідомлення саме в картці

    def test_empty_catalog_default_view_shows_state(self, client, monkeypatch):
        """Порожній каталог (дефолтний вигляд рекомендованих): той самий стан."""
        monkeypatch.setattr(C, "get_catalog", lambda: [])
        r = client.get("/catalog")
        assert r.status_code == 200
        assert STATE_CARD + EMPTY_LIST_UK in r.text

    def test_empty_category_shows_state_card(self, client, monkeypatch):
        """Категорія без моделей: empty-state картка замість голого заголовка."""
        monkeypatch.setattr(C, "get_catalog", lambda: [])
        r = client.get("/catalog?cat=chat")
        assert r.status_code == 200
        assert EMPTY_LIST_UK in r.text
        assert STATE_CARD + EMPTY_LIST_UK in r.text

    def test_nonempty_catalog_has_no_empty_list(self, client, monkeypatch):
        """Є моделі — empty_list не рендериться; hidden empty-search картка є."""
        monkeypatch.setattr(C, "get_catalog", lambda: [_mk()])
        r = client.get("/catalog")
        assert r.status_code == 200
        assert EMPTY_LIST_UK not in r.text
        assert "id='cat-empty'" in r.text


# ============================ порожній пошук/фільтр ============================
class TestEmptySearch:
    def test_empty_search_state_in_markup(self, client):
        """Hidden empty-state картка (показує CAT_JS при 0 збігів фільтра) в HTML."""
        r = client.get("/catalog")
        assert r.status_code == 200
        assert "id='cat-empty'" in r.text
        assert EMPTY_SEARCH_UK in r.text
        assert "Змініть запит" in r.text          # підказка: змінити запит
        assert "Hugging Face" in r.text           # ...або імпорт з HF

    def test_empty_search_toggle_in_cat_js(self, client):
        """CAT_JS рахує видимі картки і перемикає #cat-empty."""
        r = client.get("/catalog")
        assert "function filterCards" in r.text
        assert "cat-empty" in C.CAT_JS
        assert "vis" in C.CAT_JS

    def test_search_state_hidden_by_default(self, client, monkeypatch):
        """Без запиту картка в розмітці, але display:none (не плутається з вмістом)."""
        monkeypatch.setattr(C, "get_catalog", lambda: [_mk()])
        r = client.get("/catalog")
        assert "id='cat-empty' style='display:none" in r.text


# ============================ auth ============================
class TestAuth:
    def test_page_redirects_without_session(self, monkeypatch):
        monkeypatch.setattr(C, "session_ok", lambda req: False)
        r = TestClient(app).get("/catalog", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"


# ============================ i18n ============================
class TestI18nKeys:
    def test_keys_registered_for_all_10_langs(self):
        for key in ("catalog.empty_search", "catalog.empty_list"):
            row = i18n.T[key]
            for lang in i18n.SUPPORTED:
                assert (row.get(lang) or "").strip(), f"{key} [{lang}] порожній"

    def test_placeholders_match_uk(self):
        ph = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
        for key in ("catalog.empty_search", "catalog.empty_list"):
            row = i18n.T[key]
            need = set(ph.findall(row["uk"]))
            for lang in i18n.SUPPORTED:
                assert need <= set(ph.findall(row.get(lang, ""))), \
                    f"{key} [{lang}] втрачає плейсхолдери uk"

    def test_no_emoji_in_new_keys(self):
        emoji = re.compile(
            "[\u2190-\u21ff\u2300-\u23ff\u2600-\u27bf\u2b00-\u2bff\ufeff"
            "\U0001f000-\U0001faff]")
        for key in ("catalog.empty_search", "catalog.empty_list"):
            for lang, text in i18n.T[key].items():
                assert not emoji.search(text), f"{key} [{lang}]: смайли/піктограми"
