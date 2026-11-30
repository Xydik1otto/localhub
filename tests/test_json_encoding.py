#!/usr/bin/env python3
"""Тести encoding-стійкості JSON-даних каталогу (app_catalog.py).

Блокер: data/catalog.json / data/services_catalog.json, записані legacy
cp1251 (Windows-записи до фікса UTF-8; байт 0x96 = тире), читалися
read_text() БЕЗ encoding і на Windows падали UnicodeDecodeError -> 500
сторінки /catalog. Фікс: write завжди encoding='utf-8'; читання через
common.read_json_compat (строгий UTF-8, у разі UnicodeDecodeError - cp1251);
якщо і це не парситься - seed, без 500.

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_json_encoding.py -q

Правила, дотримані в цьому сюїті:
- ізольований HOME ДО імпорту common (патерн tests/test_catalog_empty.py):
  справжній ~/localhub/data не чіпається;
- CATALOG_FILE / SERVICES_CATALOG_FILE патчаться на атрибутах модуля
  app_catalog - усі файли в tmp_path;
- session_ok/ollama_api/_load_index патчаться на модулі - без мережі й auth;
- мова тестів - uk (tests/conftest.py фіксує LANG_FILE).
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

_FAKE_HOME = Path(tempfile.gettempdir()) / "lh_test_json_enc_home"
_FAKE_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(_FAKE_HOME)
os.environ["USERPROFILE"] = str(_FAKE_HOME)

import common                  # noqa: E402,F401  (фіксує DATA під фейковим HOME)
import app_catalog as C        # noqa: E402
from fastapi import FastAPI    # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

app = FastAPI()
app.include_router(C.router)


def _mk_model(name):
    """Мінімальний запис каталогу моделей; тире - саме той байт 0x96 у cp1251."""
    return {"name": name, "family": "qwen3", "params": "8B",
            "sizes": ["8b"], "desc": "тестове опис – тире", "category": "chat",
            "uncensored": False}


def _mk_service(slug):
    """Мінімальний запис каталогу сервісів для рендеру _svc_details()."""
    return {"name": slug, "slug": slug, "category": "media", "port": 1234,
            "site": "https://example.com", "github": "https://example.com",
            "desc": "тестове опис – тире", "why": "коли варто – тире",
            "compose_yaml": "services: {}\n"}


def _cp1251(obj):
    return json.dumps(obj, ensure_ascii=False, indent=1).encode("cp1251")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(C, "session_ok", lambda req: True)
    monkeypatch.setattr(C, "ollama_api", lambda path: {"models": []})
    monkeypatch.setattr(C, "_load_index", lambda: [])
    return TestClient(app)


# ============================ catalog.json ============================
class TestCatalogJsonEncoding:
    def test_get_catalog_reads_legacy_cp1251(self, tmp_path, monkeypatch):
        """Legacy cp1251-файл читається ПОВНІСТЮ (не підміняється seed-ом)."""
        data = [_mk_model("legacy-model-9x")]
        f = tmp_path / "catalog.json"
        f.write_bytes(_cp1251(data))
        monkeypatch.setattr(C, "CATALOG_FILE", f)
        assert C.get_catalog() == data

    def test_catalog_page_200_with_poisoned_json(self, client, tmp_path, monkeypatch):
        """/catalog не 500 на cp1251-отруєному catalog.json; модель зі старого
        файлу на сторінці (доказ: прочитано legacy-файл, а не seed)."""
        f = tmp_path / "catalog.json"
        f.write_bytes(_cp1251([_mk_model("legacy-page-7q")]))
        monkeypatch.setattr(C, "CATALOG_FILE", f)
        r = client.get("/catalog?all=1")
        assert r.status_code == 200
        assert "legacy-page-7q" in r.text

    def test_seed_write_strict_utf8_roundtrip(self, tmp_path, monkeypatch):
        """Відсутній файл: seed пишється strict-UTF-8, читання віддає ті самі дані."""
        f = tmp_path / "fresh.json"
        monkeypatch.setattr(C, "CATALOG_FILE", f)
        assert not f.exists()
        assert C.get_catalog() == C.CATALOG_SEED
        raw = f.read_bytes()
        uk = raw.decode("utf-8")              # строгий utf-8: валідний декод
        assert "Гібридне мислення" in uk      # кирилиця жива (ensure_ascii=False)
        assert json.loads(uk) == C.CATALOG_SEED   # roundtrip write -> read
        assert C.get_catalog() == C.CATALOG_SEED

    def test_undecodable_bytes_fall_back_to_seed(self, tmp_path, monkeypatch):
        """Байт 0x98 не існує ні в utf-8, ні в cp1251 -> seed, БЕЗ 500."""
        f = tmp_path / "broken.json"
        f.write_bytes(b'{"a": "\x98"}')
        monkeypatch.setattr(C, "CATALOG_FILE", f)
        assert C.get_catalog() == C.CATALOG_SEED

    def test_broken_json_falls_back_to_seed(self, tmp_path, monkeypatch):
        """Валідний utf-8, але невалідний JSON -> seed (JSONDecodeError)."""
        f = tmp_path / "junk.json"
        f.write_text("{це не json", encoding="utf-8")
        monkeypatch.setattr(C, "CATALOG_FILE", f)
        assert C.get_catalog() == C.CATALOG_SEED


# ============================ services_catalog.json ============================
class TestServicesCatalogJsonEncoding:
    def test_get_services_reads_legacy_cp1251(self, tmp_path, monkeypatch):
        data = [_mk_service("legacy-srv-5k")]
        f = tmp_path / "services_catalog.json"
        f.write_bytes(_cp1251(data))
        monkeypatch.setattr(C, "SERVICES_CATALOG_FILE", f)
        assert C.get_services_catalog() == data

    def test_services_page_200_with_poisoned_json(self, client, tmp_path, monkeypatch):
        """Сторінка /catalog з cp1251-отруєним services_catalog.json не 500."""
        f = tmp_path / "services_catalog.json"
        f.write_bytes(_cp1251([_mk_service("legacy-srv-page")]))
        monkeypatch.setattr(C, "SERVICES_CATALOG_FILE", f)
        r = client.get("/catalog")
        assert r.status_code == 200
        assert "legacy-srv-page" in r.text

    def test_services_seed_write_strict_utf8_roundtrip(self, tmp_path, monkeypatch):
        f = tmp_path / "fresh_services.json"
        monkeypatch.setattr(C, "SERVICES_CATALOG_FILE", f)
        assert not f.exists()
        assert C.get_services_catalog() == C.SERVICES_SEED
        raw = f.read_bytes()
        uk = raw.decode("utf-8")
        assert "Медіасервер" in uk
        assert json.loads(uk) == C.SERVICES_SEED
        assert C.get_services_catalog() == C.SERVICES_SEED

    def test_services_undecodable_fall_back_to_seed(self, tmp_path, monkeypatch):
        f = tmp_path / "broken_services.json"
        f.write_bytes(b'{"a": "\x98"}')
        monkeypatch.setattr(C, "SERVICES_CATALOG_FILE", f)
        assert C.get_services_catalog() == C.SERVICES_SEED


# ============================ обидва файли разом ============================
class TestBothPoisonedPage:
    def test_page_200_with_both_files_poisoned(self, client, tmp_path, monkeypatch):
        """Обидва legacy-файли отруєні: сторінка 200, обидва записи видно."""
        (tmp_path / "catalog.json").write_bytes(_cp1251([_mk_model("legacy-both-m")]))
        (tmp_path / "services_catalog.json").write_bytes(_cp1251([_mk_service("legacy-both-s")]))
        monkeypatch.setattr(C, "CATALOG_FILE", tmp_path / "catalog.json")
        monkeypatch.setattr(C, "SERVICES_CATALOG_FILE", tmp_path / "services_catalog.json")
        r = client.get("/catalog?all=1")
        assert r.status_code == 200
        assert "legacy-both-m" in r.text
        assert "legacy-both-s" in r.text


# ============================ читач read_json_compat ============================
class TestReadJsonCompat:
    def test_compat_accepts_utf8_and_cp1251(self, tmp_path):
        """Спільний read_json_compat: строгий utf-8 + legacy cp1251."""
        data = {"title": "Привіт – тире", "n": 1}
        f = tmp_path / "new.json"
        f.write_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"))
        assert json.loads(common.read_json_compat(f)) == data
        g = tmp_path / "legacy.json"
        g.write_bytes(json.dumps(data, ensure_ascii=False).encode("cp1251"))
        assert json.loads(common.read_json_compat(g)) == data
