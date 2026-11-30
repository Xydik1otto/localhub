#!/usr/bin/env python3
"""Тести хабу датасетів на ЗБРАНОМУ застосунку (main.app) — route shadowing.

Сенс сюїту: app_models монтується в main.py ПЕРЕД app_datasets і раніше
затуляв його роути /datasets, /datasets/view, /datasets/upload,
/datasets/delete. FastAPI монтує роутери ліниво (_IncludedRouter), тому
наївний скан path/method по роутерах дає хибні «0 дублів» — тут
перевіряється поведінка ЗІБРАНОГО main.app: легасі-роути видалено, ті самі
шляхи відповідає хаб, лічильник на сторінці хабу коректний при 0 і 2
датасетах, хаб-видалення чистить datasets_meta.json. Додатково: дефолт
моделі в «новому запуску» /bench — найменша за розміром, прихований
порожній контейнер jobs на /models і /bench, переклад GGUF-плейсхолдера.

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_datasets_hub.py -q
"""
import json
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

import common                    # noqa: E402,F401  (порядок імпорту важливий)
import i18n                      # noqa: E402
import app_models                # noqa: E402
import app_datasets              # noqa: E402
import app_bench                 # noqa: E402
import main as main_mod          # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

# маркери хабу на GET /datasets (теги/сортування/jobs/пошук)
HUB_MARKERS = ("Знайдені датасети", "Фільтрувати", "id='dsjobs'",
               "action='/datasets/url-start'", "action='/datasets/search'",
               "sort=name")
# маркери видаленої легасі-сторінки датасетів з app_models («Приклади рядків» —
# фраза саме легасі-підказки; у хабу свій варіант рядка формату)
LEGACY_MARKERS = ("Навчальні приклади для створення власних моделей Ollama",
                  "Приклади рядків",
                  "Датасетів немає. Завантажте перший")

LANGS = ("uk", "en", "zh", "hi", "es", "fr", "ar", "pt", "de", "ja")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """TestClient над ЗБРАНИМ main.app; session_ok патчиться ОБОМ модулям
    (app_models і app_datasets), бо кожен роутер замикається на своє
    module-level ім'я. Дані — у tmp_path, мережі немає."""
    ds_dir = tmp_path / "datasets"
    ds_dir.mkdir()
    monkeypatch.setattr(app_datasets, "DATASETS_DIR", ds_dir)
    monkeypatch.setattr(app_models, "DATASETS_DIR", ds_dir)
    monkeypatch.setattr(app_datasets, "META_FILE", tmp_path / "datasets_meta.json")
    monkeypatch.setattr(app_models, "session_ok", lambda r: True)
    monkeypatch.setattr(app_datasets, "session_ok", lambda r: True)
    monkeypatch.setattr(app_bench, "session_ok", lambda r: True)
    for mod in (app_models, app_datasets, app_bench):
        monkeypatch.setattr(mod, "set_ip", lambda r: None)
        monkeypatch.setattr(mod, "audit", lambda *a, **k: None)
    monkeypatch.setattr(app_models, "ollama_api", lambda path, **kw: {"models": []})
    monkeypatch.setattr(app_bench, "ollama_api", lambda path, **kw: {"models": []})
    return TestClient(main_mod.app)


def _counter(html):
    """Лічильник у заголовку списку хабу: «Знайдені датасети (N)»."""
    m = re.search(r"Знайдені датасети <span[^>]*>\((\d+)\)</span>", html)
    assert m, "лічильник хабу не знайдено на сторінці /datasets"
    return int(m.group(1))


# ============================ route shadowing ============================

def test_datasets_hub_serves_after_shadowing_removed(client):
    """GET /datasets через ЗБРАНИЙ main.app віддає саме хаб: маркери хабу є,
    маркери видаленої легасі-сторінки app_models — ні."""
    r = client.get("/datasets")
    assert r.status_code == 200
    for mk in HUB_MARKERS:
        assert mk in r.text, f"нема маркера хабу: {mk}"
    for mk in LEGACY_MARKERS:
        assert mk not in r.text, f"легасі-маркер досі на сторінці: {mk}"


def test_legacy_view_path_served_by_hub(client):
    """Старий deep-link /datasets/view?f=... тепер відповідає хаб-сторінкою
    (теги/нотатки + превʼю прикладів), без редиректу-заглушки."""
    (app_datasets.DATASETS_DIR / "faq.jsonl").write_text(
        '{"instruction": "q", "output": "a"}\n', encoding="utf-8")
    r = client.get("/datasets/view", params={"f": "faq.jsonl"})
    assert r.status_code == 200
    assert "action='/datasets/meta'" in r.text      # хаб-форма тегів/нотаток
    assert "USER:" in r.text                         # превʼю прикладів
    # некоректні/відсутні файли — 303 назад у хаб
    for bad in ({"f": "нема.jsonl"}, {"f": "../x"}, {"f": ""}):
        rr = client.get("/datasets/view", params=bad, follow_redirects=False)
        assert rr.status_code == 303, bad
        assert rr.headers["location"] == "/datasets", bad


def test_legacy_upload_post_lands_in_hub(client):
    """POST /datasets/upload у легасі-форматі (без tags) проходить через хаб:
    файл створено, метадані записані."""
    r = client.post("/datasets/upload",
                    data={"name": "faq", "text": '{"instruction": "q", "output": "a"}\n'},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/datasets"
    assert (app_datasets.DATASETS_DIR / "faq.jsonl").is_file()
    meta = json.loads(app_datasets.META_FILE.read_text(encoding="utf-8"))
    assert meta["faq.jsonl"]["kind"] == "file"
    assert meta["faq.jsonl"]["examples"] == 1


# ============================ лічильник ============================

def test_counter_zero_and_two(client):
    """Лічильник хабу показує реальну кількість: 0 при порожньому списку,
    2 при двох датасетах (легасі-баг «завжди 1» не відтворюється)."""
    assert _counter(client.get("/datasets").text) == 0
    d = app_datasets.DATASETS_DIR
    (d / "a.jsonl").write_text('{"instruction": "q1", "output": "a1"}\n', encoding="utf-8")
    (d / "b.jsonl").write_text('{"instruction": "q2", "output": "a2"}\n', encoding="utf-8")
    assert _counter(client.get("/datasets").text) == 2


# ============================ видалення і метадані ============================

def test_delete_removes_file_and_meta_entry(client):
    """Хаб-видалення чистить і файл, і запис у datasets_meta.json."""
    (app_datasets.DATASETS_DIR / "gone.jsonl").write_text(
        '{"instruction": "q", "output": "a"}\n', encoding="utf-8")
    app_datasets._meta_update("gone.jsonl", {"tags": ["x"], "added": "2026-01-01T00:00:00+00:00",
                                             "examples": 1, "kind": "file",
                                             "comment": "", "source": ""})
    r = client.post("/datasets/delete", data={"name": "gone.jsonl"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/datasets"
    assert not (app_datasets.DATASETS_DIR / "gone.jsonl").exists()
    meta = json.loads(app_datasets.META_FILE.read_text(encoding="utf-8"))
    assert "gone.jsonl" not in meta


def test_upload_with_tags_writes_meta(client):
    r = client.post("/datasets/upload",
                    data={"name": "faq", "tags": "qa, тест",
                          "text": '{"instruction": "q", "output": "a"}\n'},
                    follow_redirects=False)
    assert r.status_code == 303
    meta = json.loads(app_datasets.META_FILE.read_text(encoding="utf-8"))
    assert meta["faq.jsonl"]["tags"] == ["qa", "тест"]


# ============================ мобільний оверфлоу /datasets/search ============================

def test_search_cards_shrinkable_css(client, monkeypatch):
    """Картки пошуку більше не мають інлайн min-width(floor): клас dscard
    дозволяє стиснення, довгі HF-ID переносяться (overflow-wrap), без
    overflow-x:hidden."""
    row = {"id": "longorg/very-long-dataset-name-" + "x" * 60,
           "downloads": 1234, "likes": 5, "modified": "2026-01-01", "desc": "d",
           "trend": 0, "fmt": "parquet", "tags": ["t"], "tasks": [], "gated": False}
    monkeypatch.setattr(app_datasets, "_hf_search",
                        lambda q, sort="downloads", fmt="", dtype="": [row])
    r = client.get("/datasets/search")
    assert r.status_code == 200
    assert "class='card stat dscard'" in r.text
    assert "overflow-wrap:anywhere" in r.text
    assert "style='min-width:min(340px,100%)'" not in r.text
    # заборона overflow-x:hidden стосується самих карток: у спільному CSS
    # сайдбара він був і до цього — перевіряємо лише наш style-блок
    block = re.search(r"<style>\s*\.dscard.*?</style>", r.text, re.S)
    assert block, "style-блок dscard не знайдено"
    assert "overflow-x" not in block.group(0)


# ============================ /models і /bench: порожні jobs ============================

def test_models_jobs_card_hidden_when_empty(client):
    """Порожній контейнер jobs на /models рендериться прихованим; JS вміє
    показати його при появі задач і знову сховати, коли задач немає."""
    r = client.get("/models")
    assert r.status_code == 200
    assert "<div class='card' id='jobs' style='display:none'></div>" in r.text
    assert "box.style.display='none'" in r.text
    assert "box.style.display=''" in r.text


def test_bench_jobs_card_hidden_when_empty(client):
    r = client.get("/bench")
    assert r.status_code == 200
    assert "<div class='card' id='benchjobs' style='display:none'></div>" in r.text
    assert "box.style.display='none'" in r.text
    assert "box.style.display=''" in r.text


# ============================ /bench: дефолт моделі ============================

def test_bench_default_model_is_smallest(client, monkeypatch):
    """У «новому запуску» дефолтно обрана НАЙМЕНША за розміром модель
    (перша опція select з атрибутом selected)."""
    models = [{"name": "qwen3:30b", "size": 20 * 2**30},
              {"name": "llama3:8b", "size": 4_700_000_000},
              {"name": "qwen2.5:0.5b", "size": 400_000_000}]
    monkeypatch.setattr(app_bench, "ollama_api", lambda path, **kw: {"models": models})
    r = client.get("/bench")
    assert r.status_code == 200
    sel = re.search(r"<select name='model'[^>]*>(.*?)</select>", r.text, re.S)
    assert sel, "select моделі не знайдено на /bench"
    opts = re.findall(r"<option value='([^']+)'( selected)?>", sel.group(1))
    assert [o[0] for o in opts] == ["qwen2.5:0.5b", "llama3:8b", "qwen3:30b"]
    assert opts[0] == ("qwen2.5:0.5b", " selected"), opts
    assert all(not s for _, s in opts[1:])


def test_bench_default_model_single(client, monkeypatch):
    """Одна модель — вона ж і дефолт;select не ламається."""
    monkeypatch.setattr(app_bench, "ollama_api",
                        lambda path, **kw: {"models": [{"name": "only:1b", "size": 7}]})
    r = client.get("/bench")
    assert "<option value='only:1b' selected>" in r.text


# ============================ i18n ============================

def test_ph_system_gguf_translated_all_langs():
    """GGUF-плейсхолдер системної інструкції перекладений (uk без
    неперекладеного «System prompt»), усі 10 мов непорожні."""
    row = i18n.T["models.ph_system_gguf"]
    assert not row["uk"].startswith("System prompt")
    assert row["uk"].startswith("Системна інструкція")
    for lang in LANGS:
        assert row.get(lang), f"порожня мова: {lang}"
    # en лишається канонічним терміном Ollama
    assert row["en"].startswith("System prompt")
