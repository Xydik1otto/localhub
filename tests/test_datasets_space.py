#!/usr/bin/env python3
"""Регресія B12: /datasets/hf-start перевіряє місце під СУМУ вибраних файлів.

Баг: перевірка вільного місця порівнювала диск з лімітом ОДНОГО файлу (cap),
тож вибір до сотень файлів у mode=files проходив її і сумарно міг забити диск
(системний розділ). Фікс: до старту джоба сумуються розміри вибраних файлів
(та сама логіка _hf_size, що у воркері) і перевіряється free < сума + запас
(запас — cap, як для одиночного файлу); у mode=all сума відома з дерева.
Сума невідома — не блокуємо (стара поведінка), але warning в audit.

Мережі немає: _hf_size/_hf_all_rels підмінюються, threading.Thread — синхронна
заглушка, shutil.disk_usage — фейковий диск. Відмова локалізована новим ключем
datasets.err_space (10 мов).

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_datasets_space.py -q
"""
import os
import shutil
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

import common                                # noqa: E402,F401
import i18n                                  # noqa: E402
import app_datasets                          # noqa: E402
from fastapi import FastAPI                  # noqa: E402
from fastapi.testclient import TestClient    # noqa: E402

GB = 2**30
ERR_SPACE_UK = "Недостатньо вільного місця на диску для вибраних файлів."
LANGS = ("uk", "en", "zh", "hi", "es", "fr", "ar", "pt", "de", "ja")


class _Disk:
    """Підміна shutil.disk_usage: диск 10x від вільного, вільно free байт."""

    def __init__(self, free):
        self.free = free
        self.total = free * 10
        self.used = self.total - self.free


class _FakeThread:
    """Синхронна підміна threading.Thread: target викликається у start()."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._target = target or (lambda *a, **k: None)
        self._args = args

    def start(self):
        self._target(*self._args)


@pytest.fixture()
def ctx(tmp_path, monkeypatch):
    """Тільки роутер app_datasets; аудит — у список, воркер — заглушка."""
    ds_dir = tmp_path / "datasets"
    ds_dir.mkdir()
    monkeypatch.setattr(app_datasets, "DATASETS_DIR", ds_dir)
    monkeypatch.setattr(app_datasets, "session_ok", lambda r: True)
    monkeypatch.setattr(app_datasets, "set_ip", lambda r: None)
    audit_calls = []
    monkeypatch.setattr(app_datasets, "audit",
                        lambda action, detail="": audit_calls.append((action, detail)))
    monkeypatch.setattr(app_datasets, "ds_jobs", {})
    started = []
    monkeypatch.setattr(app_datasets, "_hf_files_worker", lambda *a: started.append(a))
    monkeypatch.setattr(app_datasets.threading, "Thread", _FakeThread)
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: _Disk(free=19 * GB))
    app = FastAPI()
    app.include_router(app_datasets.router)
    return TestClient(app, follow_redirects=False), audit_calls, started


def _audit_actions(audit_calls):
    return [a for a, _d in audit_calls]


def test_files_checkbox_rejected_when_sum_exceeds_free(ctx, monkeypatch):
    """Два файли по 15 ГБ (сума 30 ГБ) при 19 ГБ вільних — відмова err=space."""
    client, audit_calls, started = ctx
    monkeypatch.setattr(app_datasets, "_hf_size", lambda repo, rel: 15 * GB)
    r = client.post("/datasets/hf-start",
                    data={"repo": "org/ds", "mode": "files",
                          "f": ["a.csv", "b.csv"], "cap_gb2": "10"})
    assert r.status_code == 303, r.text[:300]
    assert r.headers["location"].endswith("err=space"), r.headers.get("location")
    assert app_datasets.ds_jobs == {}, "джоб не має стартувати при браку місця"
    assert started == [], "воркер не має запускатись при браку місця"
    assert "dataset_start_reject" in _audit_actions(audit_calls)


def test_files_checkbox_single_file_allowed(ctx, monkeypatch):
    """Один файл 5 ГБ при 19 ГБ вільних (cap 10 ГБ) — дозволений, джоб стартує."""
    client, audit_calls, started = ctx
    monkeypatch.setattr(app_datasets, "_hf_size", lambda repo, rel: 5 * GB)
    r = client.post("/datasets/hf-start",
                    data={"repo": "org/ds", "mode": "files",
                          "f": ["one.csv"], "cap_gb2": "10"})
    assert r.status_code == 303, r.text[:300]
    assert r.headers["location"].endswith("/datasets"), r.headers.get("location")
    assert len(app_datasets.ds_jobs) == 1, "джоб має стартувати"
    assert len(started) == 1 and started[0][1] == "org/ds"
    assert started[0][2] == ["one.csv"]
    assert "dataset_space_unknown" not in _audit_actions(audit_calls)


def test_all_mode_rejected_by_total_sum(ctx, monkeypatch):
    """mode=all: сума з дерева 30 ГБ при 19 ГБ вільних — відмова err=space."""
    client, audit_calls, started = ctx
    monkeypatch.setattr(app_datasets, "_hf_all_rels",
                        lambda repo, cap: [("x/a.parquet", 15 * GB),
                                           ("x/b.parquet", 15 * GB)])
    r = client.post("/datasets/hf-start",
                    data={"repo": "org/ds", "mode": "all", "cap_gb": "10"})
    assert r.status_code == 303, r.text[:300]
    assert r.headers["location"].endswith("err=space"), r.headers.get("location")
    assert app_datasets.ds_jobs == {}, "джоб не має стартувати при браку місця"
    assert started == [], "воркер не має запускатись при браку місця"
    assert "dataset_start_reject" in _audit_actions(audit_calls)


def test_all_mode_allowed_when_sum_fits(ctx, monkeypatch):
    """mode=all: сума 8 ГБ при 19 ГБ вільних (cap 10 ГБ) — дозволений."""
    client, audit_calls, started = ctx
    monkeypatch.setattr(app_datasets, "_hf_all_rels",
                        lambda repo, cap: [("x/a.parquet", 4 * GB),
                                           ("x/b.parquet", 4 * GB)])
    r = client.post("/datasets/hf-start",
                    data={"repo": "org/ds", "mode": "all", "cap_gb": "10"})
    assert r.status_code == 303, r.text[:300]
    assert r.headers["location"].endswith("/datasets"), r.headers.get("location")
    assert len(app_datasets.ds_jobs) == 1, "джоб має стартувати"


def test_files_mask_rejected_by_total_sum(ctx, monkeypatch):
    """mode=files маска: 8 файлів по 5 ГБ (сума 40 ГБ) при 19 ГБ — відмова."""
    client, audit_calls, started = ctx
    monkeypatch.setattr(app_datasets, "_hf_all_rels",
                        lambda repo, cap: [(f"d/f{i}.csv", 5 * GB) for i in range(8)])
    r = client.post("/datasets/hf-start",
                    data={"repo": "org/ds", "mode": "files", "which": "mask",
                          "pattern": "*.csv", "cap_gb": "15"})
    assert r.status_code == 303, r.text[:300]
    assert r.headers["location"].endswith("err=space"), r.headers.get("location")
    assert app_datasets.ds_jobs == {}, "джоб не має стартувати при браку місця"


def test_unknown_sizes_not_blocked_but_warned(ctx, monkeypatch):
    """Розміри невідомі (_hf_size 0) — не блокуємо, але warning в audit."""
    client, audit_calls, started = ctx
    monkeypatch.setattr(app_datasets, "_hf_size", lambda repo, rel: 0)
    r = client.post("/datasets/hf-start",
                    data={"repo": "org/ds", "mode": "files",
                          "f": ["a.csv", "b.csv"], "cap_gb2": "10"})
    assert r.status_code == 303, r.text[:300]
    assert r.headers["location"].endswith("/datasets"), r.headers.get("location")
    assert len(app_datasets.ds_jobs) == 1, "без відомих розмірів джоб дозволений"
    assert "dataset_space_unknown" in _audit_actions(audit_calls)


def test_disk_usage_failure_not_blocking_but_warned(ctx, monkeypatch):
    """Диск непрочитаний — не блокуємо (стара поведінка), warning в audit."""
    client, audit_calls, started = ctx

    def boom(_p):
        raise OSError("disk unreadable")

    monkeypatch.setattr(shutil, "disk_usage", boom)
    monkeypatch.setattr(app_datasets, "_hf_size", lambda repo, rel: 5 * GB)
    r = client.post("/datasets/hf-start",
                    data={"repo": "org/ds", "mode": "files",
                          "f": ["one.csv"], "cap_gb2": "10"})
    assert r.status_code == 303, r.text[:300]
    assert r.headers["location"].endswith("/datasets"), r.headers.get("location")
    assert len(app_datasets.ds_jobs) == 1, "без даних про диск джоб дозволений"
    assert "dataset_space_unknown" in _audit_actions(audit_calls)


def test_single_file_precheck_size_still_rejects(ctx, monkeypatch):
    """Стара одиночна перевірка жива: вільно 5 ГБ, cap 10 ГБ — err=size."""
    client, audit_calls, started = ctx
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: _Disk(free=5 * GB))
    monkeypatch.setattr(app_datasets, "_hf_size", lambda repo, rel: 5 * GB)
    r = client.post("/datasets/hf-start",
                    data={"repo": "org/ds", "mode": "files",
                          "f": ["one.csv"], "cap_gb2": "10"})
    assert r.status_code == 303, r.text[:300]
    assert r.headers["location"].endswith("err=size"), r.headers.get("location")
    assert app_datasets.ds_jobs == {}, "джоб не має стартувати"


def test_err_space_localized_on_datasets_page(ctx):
    """Новий err-код space рендериться локалізованим текстом (uk)."""
    client, _audit_calls, _started = ctx
    r = client.get("/datasets?err=space")
    assert r.status_code == 200, r.text[:300]
    assert ERR_SPACE_UK in r.text, "на сторінці немає локалізованого err_space"


def test_err_space_registered_in_all_10_langs():
    """Ключ datasets.err_space існує і непорожний в усіх 10 мовах."""
    for lang in LANGS:
        val = i18n.tr("datasets.err_space", lang)
        assert val and val != "datasets.err_space", f"порожний переклад: {lang}"
