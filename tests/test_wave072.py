"""Хвиля 0.7.2 «Запуск із Сховища»: імпорт GGUF з будь-якого кореня
Сховища прямо в Ollama — розділ на /models і параметр path у import-gguf-raw.

Проблема юзера: анцензорений GGUF лежить у DATA_HUB-теці (корінь Сховища),
а кнопки імпорту в /models були лише для DATA/gguf — модель із Сховища
незапускабельна. Тепер файл імпортується на місці (Ollama копіює ваги
у власне сховище), без дублювання 36 ГБ у DATA/gguf.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import app_models as M  # noqa: E402
import i18n  # noqa: E402
import storage_core as SC  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

NEW_KEYS = ["h2_storage_gguf", "tip_storage_gguf", "storage_gguf_empty", "note_gguf_path"]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """Фейковий корінь Сховища + GGUF_DIR + клієнт роутера models."""
    root = tmp_path / "hub"
    root.mkdir()
    gguf = tmp_path / "gguf"
    gguf.mkdir()
    monkeypatch.setattr(M, "GGUF_DIR", gguf)
    monkeypatch.setattr(M, "session_ok", lambda req: True)
    monkeypatch.setattr(M, "set_ip", lambda req: None)
    monkeypatch.setattr(M, "ollama_api", lambda *a, **k: {"models": []})
    monkeypatch.setattr(SC, "root_paths", lambda: [root])
    M.DL_JOBS.clear()
    M.pull_jobs.clear()
    app = FastAPI()
    app.include_router(M.router)
    return SimpleNamespace(root=root, gguf=gguf,
                           client=TestClient(app, follow_redirects=False))


def _fake_search(monkeypatch, files):
    monkeypatch.setattr(SC, "search", lambda q="", ext="", limit=300: {"files": files})


# ---------- розділ на сторінці ----------

def test_storage_gguf_section_lists_root_file(env, monkeypatch):
    f = env.root / "model.gguf"
    f.write_bytes(b"x" * 10)
    local = env.gguf / "local.gguf"
    local.write_bytes(b"y" * 5)
    _fake_search(monkeypatch, [
        {"name": f.name, "path": str(f), "size": 10, "ext": "gguf"},
        {"name": local.name, "path": str(local), "size": 5, "ext": "gguf"},
    ])
    r = env.client.get("/models")
    assert r.status_code == 200
    html = r.text
    assert "GGUF з Сховища" in html
    # файл кореня — з прихованим path; файл DATA/gguf — НЕ дублюється тут
    assert f"name='path' value='{f}'" in html
    assert f"name='path' value='{local}'" not in html


def test_storage_gguf_section_empty(env, monkeypatch):
    _fake_search(monkeypatch, [])
    r = env.client.get("/models")
    assert r.status_code == 200
    assert i18n.tr("models.storage_gguf_empty", "uk") in r.text


def test_note_gguf_path_renders(env, monkeypatch):
    _fake_search(monkeypatch, [])
    r = env.client.get("/models", params={"err": "gguf_path"})
    assert r.status_code == 200
    assert i18n.tr("models.note_gguf_path", "uk") in r.text


# ---------- імпорт path / filename ----------

def test_import_gguf_raw_from_storage_root(env, monkeypatch):
    f = env.root / "m.gguf"
    f.write_bytes(b"x" * 10)
    recorded = []
    monkeypatch.setattr(M, "_gguf_ollama_create",
                        lambda src, name, system, template: recorded.append((str(src), name)) or True)
    r = env.client.post("/models/import-gguf-raw",
                        data={"path": str(f), "name": "my-model"})
    assert r.status_code == 303 and r.headers["location"] == "/models?ok=gguf"
    assert recorded == [(str(f), "my-model")]


def test_import_gguf_raw_path_outside_roots_rejected(env, monkeypatch):
    other = env.root.parent / "other"
    other.mkdir()
    f = other / "x.gguf"
    f.write_bytes(b"y" * 10)
    recorded = []
    monkeypatch.setattr(M, "_gguf_ollama_create",
                        lambda src, name, system, template: recorded.append(src) or True)
    r = env.client.post("/models/import-gguf-raw",
                        data={"path": str(f), "name": "x-model"})
    assert r.status_code == 303 and r.headers["location"] == "/models?err=gguf_path"
    assert recorded == []


def test_import_gguf_raw_filename_legacy_still_works(env, monkeypatch):
    f = env.gguf / "loc.gguf"
    f.write_bytes(b"z" * 10)
    recorded = []
    monkeypatch.setattr(M, "_gguf_ollama_create",
                        lambda src, name, system, template: recorded.append((str(src), name)) or True)
    r = env.client.post("/models/import-gguf-raw",
                        data={"filename": "loc.gguf", "name": "loc-model"})
    assert r.status_code == 303 and r.headers["location"] == "/models?ok=gguf"
    assert recorded == [(str(f), "loc-model")]


# ---------- i18n ----------

def test_new_keys_all_langs():
    for k in NEW_KEYS:
        for lang in i18n.NAMES:
            assert i18n.T["models." + k].get(lang), f"models.{k} без {lang}"
