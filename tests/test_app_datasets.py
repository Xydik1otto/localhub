#!/usr/bin/env python3
"""Тести app_datasets.py (хаб датасетів LocalHub) — повне покриття, мережа замокана.

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_app_datasets.py -q

Правила, дотримані в цьому сюїті:
- session_ok НЕ ламається в app_datasets — патчиться атрибут модуля (lambda -> True/False);
- common.DATA/DATASETS_DIR/AUDIT_FILE та копії цих констант у app_models/app_datasets
  підміняються на tmp_path (META_FILE теж, бо він обчислюється з DATA при імпорті);
- threading.Thread підмінюється синхронним fake на час тестів стартових роутів;
- мережі немає: app_datasets._urlopen / app_datasets._http_json завжди замокані.
"""
import io
import json
import os
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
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
import app_models                # noqa: E402
import app_datasets              # noqa: E402
from fastapi import FastAPI      # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

app = FastAPI()
app.include_router(app_datasets.router)

GB = 2 ** 30


# ============================ інфраструктура ============================
class FakeResp:
    """Підміна http-відповіді для _urlopen: читається chunk-ами або целиком."""

    def __init__(self, data=b"", headers=None):
        self._data = data
        self._pos = 0
        self.headers = headers or {}

    def read(self, n=-1):
        if n is None or n < 0:
            chunk, self._pos = self._data[self._pos:], len(self._data)
            return chunk
        chunk = self._data[self._pos:self._pos + n]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _body_bytes(v):
    if isinstance(v, (bytes, bytearray)):
        return bytes(v)
    return json.dumps(v).encode()


def patch_urlopen(monkeypatch, routes, captured=None):
    """Патчить app_datasets._urlopen. routes: {підстрока URL: bytes|dict|Exception}."""
    def _open(req, timeout=None):
        url = getattr(req, "full_url", str(req))
        if captured is not None:
            captured.append(url)
        for key, val in routes.items():
            if key in url:
                if isinstance(val, Exception):
                    raise val
                return FakeResp(_body_bytes(val))
        raise AssertionError(f"unmocked URL: {url}")
    monkeypatch.setattr(app_datasets, "_urlopen", _open)
    return _open


def patch_http_json(monkeypatch, routes, captured=None):
    """Патчить app_datasets._http_json. routes: {підстрока URL: dict|list|Exception}."""
    def _fake(url, timeout=20):
        if captured is not None:
            captured.append(url)
        for key, val in routes.items():
            if key in url:
                if isinstance(val, Exception):
                    raise val
                return val
        raise AssertionError(f"unmocked JSON URL: {url}")
    monkeypatch.setattr(app_datasets, "_http_json", _fake)
    return _fake


class SyncThread:
    """Fake threading.Thread: виконує target синхронно у start()."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._target, self._args, self._kwargs = target, args, (kwargs or {})

    def start(self):
        self._target(*self._args, **self._kwargs)


def patch_sync_threads(monkeypatch):
    monkeypatch.setattr(app_datasets.threading, "Thread", SyncThread)


def seed_job(**over):
    jid = app_datasets._job_new("test", "тестова задача")
    app_datasets.ds_jobs[jid].update(over)
    return jid


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                    encoding="utf-8")


def mk_tar_gz(entries, top="repo-main"):
    """Справжній tar.gz у памʼяті: entries = [(відносний шлях, bytes), ...]."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel, data in entries:
            info = tarfile.TarInfo(f"{top}/{rel}")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def rows_payload(*rows):
    return {"rows": [{"row": r} for r in rows]}


@pytest.fixture
def tmp_env(tmp_path, monkeypatch):
    ds = tmp_path / "datasets"
    ds.mkdir()
    monkeypatch.setattr(common, "DATA", tmp_path)
    monkeypatch.setattr(common, "DATASETS_DIR", ds)
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(app_models, "DATA", tmp_path)
    monkeypatch.setattr(app_models, "DATASETS_DIR", ds)
    monkeypatch.setattr(app_datasets, "DATA", tmp_path)
    monkeypatch.setattr(app_datasets, "DATASETS_DIR", ds)
    monkeypatch.setattr(app_datasets, "META_FILE", tmp_path / "datasets_meta.json")
    app_datasets.ds_jobs.clear()
    return tmp_path


@pytest.fixture
def ds_dir(tmp_env):
    return tmp_env / "datasets"


@pytest.fixture
def client(tmp_env, monkeypatch):
    monkeypatch.setattr(app_datasets, "session_ok", lambda req: True)
    return TestClient(app)


# ============================ helpers ============================
class TestSafeStem:
    def test_replaces_unsafe_chars(self):
        assert app_datasets._safe_stem("my file!!.zip") == "my_file___zip"

    def test_strips_and_limits(self):
        assert app_datasets._safe_stem("  spaced  ") == "spaced"
        assert app_datasets._safe_stem("abcdefgh", limit=4) == "abcd"
        assert app_datasets._safe_stem("ok-name") == "ok-name"

    def test_empty_becomes_dataset(self):
        assert app_datasets._safe_stem("") == "dataset"
        assert app_datasets._safe_stem(None) == "dataset"
        assert app_datasets._safe_stem("!!!") == "dataset"  # лише підкреслення -> strip -> порожньо

    def test_unicode_kept(self):
        assert app_datasets._safe_stem("Мій Файл") == "Мій_Файл"


class TestSafeRel:
    def test_simple_and_backslash(self):
        assert app_datasets._safe_rel("a/b/c") == Path("a", "b", "c")
        assert app_datasets._safe_rel("a\\b") == Path("a", "b")

    def test_traversal_neutralized(self):
        assert app_datasets._safe_rel("../x") == Path("x")
        assert app_datasets._safe_rel("..\\..\\etc") == Path("etc")  # всі ".." викидаються

    def test_empty_variants(self):
        assert app_datasets._safe_rel("") is None
        assert app_datasets._safe_rel(".") is None
        assert app_datasets._safe_rel("..") is None
        assert app_datasets._safe_rel(None) is None


class TestFmtGb:
    def test_bytes_and_kb_integers(self):
        # Б і КБ форматуються як цілі (int), решта — з одним знаком
        assert app_datasets._fmt_gb(0) == "0 Б"
        assert app_datasets._fmt_gb(3) == "3 Б"
        assert app_datasets._fmt_gb(1023) == "1023 Б"
        assert app_datasets._fmt_gb(1024) == "1 КБ"
        assert app_datasets._fmt_gb(3072) == "3 КБ"

    def test_mb_gb_tb(self):
        assert app_datasets._fmt_gb(5 * 2 ** 20) == "5.0 МБ"
        assert app_datasets._fmt_gb(3 * GB) == "3.0 ГБ"
        assert app_datasets._fmt_gb(2 * 2 ** 40) == "2.0 ТБ"


class TestDirSizeWalk:
    def test_dir_size_sums_nested(self, tmp_env):
        f1 = tmp_env / "a.bin"; f1.write_bytes(b"x" * 10)
        sub = tmp_env / "sub"; sub.mkdir()
        (sub / "b.bin").write_bytes(b"y" * 20)
        (tmp_env / "empty").mkdir()
        assert app_datasets._dir_size(tmp_env) == 30

    def test_safe_walk_missing_dir(self, tmp_env):
        assert list(app_datasets._safe_walk(tmp_env / "нема")) == []

    def test_dir_size_missing_dir_zero(self, tmp_env):
        assert app_datasets._dir_size(tmp_env / "нема") == 0


class TestMeta:
    def test_load_missing_returns_empty(self, tmp_env):
        assert app_datasets.load_meta() == {}

    def test_save_load_roundtrip_unicode(self, tmp_env):
        app_datasets.save_meta({"імʼя": {"tags": ["тег-укр"]}})
        assert app_datasets.load_meta() == {"імʼя": {"tags": ["тег-укр"]}}

    def test_meta_for_default_empty(self, tmp_env):
        assert app_datasets.meta_for("нема") == {}

    def test_meta_update_merges(self, tmp_env):
        app_datasets._meta_update("d1", {"tags": ["a"]})
        app_datasets._meta_update("d1", {"examples": 2})
        assert app_datasets.meta_for("d1") == {"tags": ["a"], "examples": 2}


class TestEntries:
    def test_files_folders_hidden_ignored(self, ds_dir):
        (ds_dir / "b.jsonl").write_text("{}\n")
        (ds_dir / "a.jsonl").write_text("{}\n")
        (ds_dir / "repodir").mkdir()
        (ds_dir / "notes.txt").write_text("x")
        (ds_dir / ".hidden").mkdir()
        out = app_datasets._entries()
        # дані-файли (jsonl/json/csv/txt/parquet) показуються, службові/приховані — ні
        assert [(e["name"], e["kind"]) for e in out] == \
            [("a.jsonl", "file"), ("b.jsonl", "file"), ("notes.txt", "file"),
             ("repodir", "folder")]


class TestEntryExamples:
    def test_file_counts_examples_and_updates_meta(self, ds_dir):
        write_jsonl(ds_dir / "faq.jsonl", [{"instruction": "q1", "output": "a1"},
                                           {"instruction": "q2", "output": "a2"}])
        en = {"name": "faq.jsonl", "kind": "file", "path": ds_dir / "faq.jsonl"}
        assert app_datasets._entry_examples(en) == 2
        assert app_datasets.meta_for("faq.jsonl")["examples"] == 2
        assert app_datasets.meta_for("faq.jsonl")["kind"] == "file"

    def test_folder_sums_nested_jsonl(self, ds_dir):
        write_jsonl(ds_dir / "repo" / "sub" / "x.jsonl", [{"instruction": "q", "output": "a"}] * 2)
        write_jsonl(ds_dir / "repo" / "y.jsonl", [{"instruction": "q", "output": "a"}])
        (ds_dir / "repo" / "broken.jsonl").write_text("не json")
        en = {"name": "repo", "kind": "folder", "path": ds_dir / "repo"}
        assert app_datasets._entry_examples(en) == 3
        assert app_datasets.meta_for("repo")["kind"] == "folder"

    def test_cached_value_short_circuits(self, ds_dir, monkeypatch):
        app_datasets.save_meta({"faq.jsonl": {"examples": 9, "kind": "file"}})
        (ds_dir / "faq.jsonl").write_text("{}\n")

        def boom(*a, **k):
            raise AssertionError("dataset_examples не мав викликатися при кеші")
        monkeypatch.setattr(app_datasets, "dataset_examples", boom)
        en = {"name": "faq.jsonl", "kind": "file", "path": ds_dir / "faq.jsonl"}
        assert app_datasets._entry_examples(en) == 9

    def test_kind_mismatch_recounts(self, ds_dir):
        write_jsonl(ds_dir / "faq.jsonl", [{"instruction": "q", "output": "a"}])
        app_datasets.save_meta({"faq.jsonl": {"examples": 99, "kind": "folder"}})
        en = {"name": "faq.jsonl", "kind": "file", "path": ds_dir / "faq.jsonl"}
        assert app_datasets._entry_examples(en) == 1  # kind не збігається -> перерахунок

    def test_invalid_file_zero(self, ds_dir):
        (ds_dir / "bad.jsonl").write_text("сміття")
        en = {"name": "bad.jsonl", "kind": "file", "path": ds_dir / "bad.jsonl"}
        assert app_datasets._entry_examples(en) == 0


# ============================ job-механіка ============================
class TestJobHelpers:
    def test_job_new_defaults_and_uuid(self):
        jid = app_datasets._job_new("sample", "label", total=5)
        assert len(jid) == 12 and all(c in "0123456789abcdef" for c in jid)
        j = app_datasets.ds_jobs[jid]
        assert j["status"] == "running" and j["total"] == 5 and j["cancel"] is False

    def test_job_finish_and_progress(self):
        jid = seed_job()
        app_datasets._job_progress(jid, 3, 7, "f.jsonl")
        j = app_datasets.ds_jobs[jid]
        assert (j["done"], j["total"], j["file"]) == (3, 7, "f.jsonl")
        app_datasets._job_progress(jid, 5)  # total/file не змінюються
        assert app_datasets.ds_jobs[jid]["total"] == 7
        app_datasets._job_finish(jid, "done", "готово")
        assert app_datasets.ds_jobs[jid]["status"] == "done"

    def test_unknown_jid_is_noop(self):
        app_datasets._job_finish("ніколи-не-існував", "done")
        app_datasets._job_progress("ніколи-не-існував", 1)
        assert app_datasets._cancelled("ніколи-не-існував") is False


class TestJobsApi:
    def test_401_without_session(self, tmp_env, monkeypatch):
        monkeypatch.setattr(app_datasets, "session_ok", lambda req: False)
        c = TestClient(app)
        r = c.get("/datasets/jobs")
        assert r.status_code == 401
        assert r.json() == {"jobs": {}}

    def test_lists_jobs_without_cancel_key(self, client):
        app_datasets.ds_jobs["j1"] = {"kind": "sample", "label": "L1", "status": "running",
                                      "done": 1, "total": 2, "file": "f.jsonl", "msg": "m",
                                      "t0": time.time(), "cancel": False}
        app_datasets.ds_jobs["j2"] = {"kind": "url", "label": "L2", "status": "done",
                                      "done": 9, "total": 9, "file": "", "msg": "ok",
                                      "t0": time.time(), "cancel": False}
        r = client.get("/datasets/jobs")
        assert r.status_code == 200
        jobs = r.json()["jobs"]
        assert set(jobs) == {"j1", "j2"}
        assert "cancel" not in jobs["j1"] and "cancel" not in jobs["j2"]
        assert jobs["j1"]["status"] == "running" and jobs["j1"]["done"] == 1
        assert jobs["j2"]["msg"] == "ok"

    def test_stale_finished_jobs_purged(self, client):
        app_datasets.ds_jobs["old"] = {"kind": "url", "label": "", "status": "done",
                                       "done": 1, "total": 1, "file": "", "msg": "",
                                       "t0": time.time() - 1900, "cancel": False}
        app_datasets.ds_jobs["fresh"] = {"kind": "url", "label": "", "status": "done",
                                         "done": 1, "total": 1, "file": "", "msg": "",
                                         "t0": time.time(), "cancel": False}
        app_datasets.ds_jobs["oldrun"] = {"kind": "gh", "label": "", "status": "running",
                                          "done": 0, "total": 0, "file": "", "msg": "",
                                          "t0": time.time() - 1900, "cancel": False}
        # running без воркера (наприклад, процес убитий) чиститься після 2 год
        app_datasets.ds_jobs["deadrun"] = {"kind": "gh", "label": "", "status": "running",
                                           "done": 0, "total": 0, "file": "", "msg": "",
                                           "t0": time.time() - 7201, "cancel": False}
        jobs = client.get("/datasets/jobs").json()["jobs"]
        assert set(jobs) == {"fresh", "oldrun"}  # finished>30хв і running>2год видалено

    def test_empty_jobs(self, client):
        assert client.get("/datasets/jobs").json() == {"jobs": {}}


class TestJobCancel:
    def test_cancels_running_job(self, client):
        jid = seed_job()
        r = client.post("/datasets/job-cancel", data={"id": jid}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        assert app_datasets.ds_jobs[jid]["cancel"] is True

    def test_finished_job_not_touched_and_unknown_ok(self, client):
        jid = seed_job(status="done")
        r = client.post("/datasets/job-cancel", data={"id": jid}, follow_redirects=False)
        assert r.status_code == 303
        assert app_datasets.ds_jobs[jid]["cancel"] is False
        r2 = client.post("/datasets/job-cancel", data={"id": "німа"}, follow_redirects=False)
        assert r2.status_code == 303

    def test_redirects_to_login_without_session(self, tmp_env, monkeypatch):
        monkeypatch.setattr(app_datasets, "session_ok", lambda req: False)
        c = TestClient(app)
        r = c.post("/datasets/job-cancel", data={"id": "x"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"


# ============================ _download_to ============================
class TestDownloadTo:
    def test_success_with_known_total(self, tmp_env, monkeypatch):
        jid = seed_job()
        dest = tmp_env / "out.bin"
        patch_urlopen(monkeypatch, {"http://x/file": b"hello world"})
        got = app_datasets._download_to("http://x/file", dest, jid, 0, known_total=11)
        assert got == 11 and dest.read_bytes() == b"hello world"
        j = app_datasets.ds_jobs[jid]
        assert (j["done"], j["total"], j["file"]) == (11, 11, "out.bin")

    def test_content_length_used_as_total(self, tmp_env, monkeypatch):
        jid = seed_job()
        dest = tmp_env / "out2.bin"
        routes = {"http://x/cl": FakeResp(b"12345", headers={"Content-Length": "5"})}
        monkeypatch.setattr(app_datasets, "_urlopen",
                            lambda req, timeout=None: routes["http://x/cl"])
        got = app_datasets._download_to("http://x/cl", dest, jid, 0)
        assert got == 5 and app_datasets.ds_jobs[jid]["total"] == 5

    def test_cap_exceeded_raises(self, tmp_env, monkeypatch):
        jid = seed_job()
        dest = tmp_env / "big.bin"
        patch_urlopen(monkeypatch, {"http://x/big": b"x" * 100})
        with pytest.raises(ValueError, match="перевищено"):
            app_datasets._download_to("http://x/big", dest, jid, cap=10)
        assert dest.read_bytes() == b""  # chunk, що перевищує ліміт, не записано

    def test_cancelled_midway(self, tmp_env, monkeypatch):
        jid = seed_job(cancel=True)
        dest = tmp_env / "c.bin"
        patch_urlopen(monkeypatch, {"http://x/c": b"abc"})
        with pytest.raises(InterruptedError, match="скасовано"):
            app_datasets._download_to("http://x/c", dest, jid, 0)
        # скасування ДО першого запису: файл може існувати порожнім (open("wb"))
        assert not dest.exists() or dest.read_bytes() == b""

    def test_http_error_propagates(self, tmp_env, monkeypatch):
        jid = seed_job()
        err = urllib.error.HTTPError("http://x/e", 500, "boom", None, None)
        patch_urlopen(monkeypatch, {"http://x/e": err})
        with pytest.raises(urllib.error.HTTPError):
            app_datasets._download_to("http://x/e", tmp_env / "e.bin", jid, 0)


# ============================ _rows_sample_worker ============================
class TestRowsSampleWorker:
    def test_success_two_pages_writes_jsonl_and_meta(self, ds_dir, monkeypatch):
        jid = seed_job()
        urls = []
        patch_http_json(monkeypatch, {
            "offset=0": rows_payload({"instruction": "q1", "output": "a1"},
                                     {"instruction": "q2", "output": "a2"}),
            "offset=2": rows_payload({"instruction": "q3", "output": "a3"},
                                     {"instruction": "q4", "output": "a4"}),
        }, captured=urls)
        dest = ds_dir / "s.jsonl"
        app_datasets._rows_sample_worker(jid, "own/rep", "cfg", "train", 3, dest)
        lines = dest.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 3
        assert json.loads(lines[0]) == {"instruction": "q1", "output": "a1"}
        assert json.loads(lines[2]) == {"instruction": "q3", "output": "a3"}
        # пагінація: перша сторінка offset=0, друга offset=2 (по len(rows));
        # urllib.parse.quote не кодує "/" — dataset лишається "own/rep"
        assert "offset=0&length=100" in urls[0] and "offset=2&length=100" in urls[1]
        assert "dataset=own/rep" in urls[0] and "config=cfg" in urls[0] \
            and "split=train" in urls[0]
        m = app_datasets.meta_for("s.jsonl")
        assert m["examples"] == 3 and m["kind"] == "file"
        assert m["source"] == f"{app_datasets.HF}/datasets/own/rep"
        assert m["tags"] == ["hf", "зразок"] and m["comment"] == "зразок cfg/train з own/rep"
        j = app_datasets.ds_jobs[jid]
        assert j["status"] == "done" and "3 рядків" in j["msg"] and j["total"] == 3

    def test_error_from_datasets_server(self, ds_dir, monkeypatch):
        jid = seed_job()
        patch_http_json(monkeypatch, {"offset=0": {"error": "viewer недоступний"}})
        dest = ds_dir / "bad.jsonl"
        app_datasets._rows_sample_worker(jid, "own/rep", "c", "s", 10, dest)
        j = app_datasets.ds_jobs[jid]
        assert j["status"] == "error" and "viewer недоступний" in j["msg"]
        assert not dest.exists()

    def test_cancelled(self, ds_dir, monkeypatch):
        jid = seed_job(cancel=True)
        patch_http_json(monkeypatch, {})  # до мережі справа не дійде
        dest = ds_dir / "cc.jsonl"
        app_datasets._rows_sample_worker(jid, "own/rep", "c", "s", 10, dest)
        assert app_datasets.ds_jobs[jid]["status"] == "cancelled"
        assert not dest.exists()

    def test_empty_pages_finishes_with_zero(self, ds_dir, monkeypatch):
        jid = seed_job()
        patch_http_json(monkeypatch, {"offset=0": {"rows": []}})
        dest = ds_dir / "empty.jsonl"
        app_datasets._rows_sample_worker(jid, "own/rep", "c", "s", 5, dest)
        assert app_datasets.ds_jobs[jid]["status"] == "done"
        assert dest.exists() and app_datasets.meta_for("empty.jsonl")["examples"] == 0


# ============================ _hf_files_worker / _hf_size / _hf_all_rels ============================
class TestHfFilesWorker:
    def test_success_downloads_into_subpaths(self, ds_dir, monkeypatch):
        jid = seed_job()
        patch_http_json(monkeypatch, {"tree/main/a.jsonl": {"size": 3},
                                      "tree/main/sub/b.jsonl": {"size": 4}})
        patch_urlopen(monkeypatch, {"resolve/main/a.jsonl": b"AAA",
                                    "resolve/main/sub/b.jsonl": b"BBBB"})
        base = ds_dir / "hfrep"
        app_datasets._hf_files_worker(jid, "own/rep", ["a.jsonl", "sub/b.jsonl"], 0, base)
        assert (base / "a.jsonl").read_bytes() == b"AAA"
        assert (base / "sub" / "b.jsonl").read_bytes() == b"BBBB"
        m = app_datasets.meta_for("hfrep")
        assert m["kind"] == "folder" and m["tags"] == ["hf"]
        assert m["source"] == f"{app_datasets.HF}/datasets/own/rep"
        j = app_datasets.ds_jobs[jid]
        assert j["status"] == "done" and "2 файл(ів) -> hfrep/" in j["msg"]

    def test_cap_overflow_rejects_before_download(self, ds_dir, monkeypatch):
        jid = seed_job()
        patch_http_json(monkeypatch, {"tree/main/a.jsonl": {"size": 100},
                                      "tree/main/b.jsonl": {"size": 100}})
        patch_urlopen(monkeypatch, {})  # будь-який виклик -> AssertionError (не має бути)
        base = ds_dir / "big"
        app_datasets._hf_files_worker(jid, "own/rep", ["a.jsonl", "b.jsonl"], 50, base)
        j = app_datasets.ds_jobs[jid]
        assert j["status"] == "error" and "ліміт" in j["msg"]
        assert not base.exists()

    def test_cancelled_during_size_probe(self, ds_dir, monkeypatch):
        jid = seed_job(cancel=True)
        patch_http_json(monkeypatch, {"tree/main/a.jsonl": {"size": 5}})
        patch_urlopen(monkeypatch, {})
        base = ds_dir / "cc"
        app_datasets._hf_files_worker(jid, "own/rep", ["a.jsonl", "b.jsonl"], 0, base)
        assert app_datasets.ds_jobs[jid]["status"] == "cancelled"
        assert not base.exists()


class TestHfSize:
    def test_reads_size(self, monkeypatch):
        patch_http_json(monkeypatch, {"tree/main/a.jsonl": {"size": 123}})
        assert app_datasets._hf_size("own/rep", "a.jsonl") == 123

    def test_failure_and_missing_size_give_zero(self, monkeypatch):
        patch_http_json(monkeypatch, {"tree/main/a.jsonl": RuntimeError("x"),
                                      "tree/main/b.jsonl": {}})
        assert app_datasets._hf_size("own/rep", "a.jsonl") == 0
        assert app_datasets._hf_size("own/rep", "b.jsonl") == 0


class TestHfAllRels:
    def test_filters_dirs_oversize_and_bad_rel(self, monkeypatch):
        items = [{"type": "file", "path": "a.jsonl", "size": 100},
                 {"type": "directory", "path": "sub", "size": 0},
                 {"type": "file", "path": "big.bin", "size": 2 * GB},
                 {"type": "file", "path": "../evil", "size": 5},
                 {"type": "file", "path": ".", "size": 1}]
        urls = []
        # дерево пагінується через _urlopen (потрібен заголовок Link)
        patch_urlopen(monkeypatch, {"tree/main?recursive": items}, captured=urls)
        rels = app_datasets._hf_all_rels("own/rep", GB)
        assert rels == [("a.jsonl", 100), ("../evil", 5)]
        assert "tree/main?recursive=true&expand=false&limit=1000" in urls[0]

    def test_non_list_response_raises(self, monkeypatch):
        patch_urlopen(monkeypatch, {"tree/main?recursive": {"unexpected": 1}})
        with pytest.raises(ValueError, match="неочікувана відповідь дерева HF"):
            app_datasets._hf_all_rels("own/rep", None)


# ============================ _gh_worker ============================
class TestGhWorker:
    def test_success_with_branch_in_url(self, ds_dir, monkeypatch):
        jid = seed_job()
        tar = mk_tar_gz([("train.jsonl", b'{"instruction":"a","output":"b"}\n'),
                         ("data/x.jsonl", b'{"instruction":"c","output":"d"}\n')])
        patch_urlopen(monkeypatch, {"codeload.github.com": tar})
        url = "https://github.com/own/rep/tree/main"
        app_datasets._gh_worker(jid, url, 20 * GB)
        base = ds_dir / "own__rep-main"
        assert (base / "train.jsonl").exists() and (base / "data" / "x.jsonl").exists()
        m = app_datasets.meta_for("own__rep-main")
        assert m["source"] == url and m["tags"] == ["github"] and m["kind"] == "folder"
        assert m["comment"] == "файлів-даних усередині: 2"
        j = app_datasets.ds_jobs[jid]
        assert j["status"] == "done" and "файлів-даних: 2" in j["msg"]

    def test_default_branch_from_api(self, ds_dir, monkeypatch):
        jid = seed_job()
        tar = mk_tar_gz([("only.jsonl", b"{}\n")], top="rep-dev")
        patch_urlopen(monkeypatch, {"codeload.github.com": tar})
        urls = []
        patch_http_json(monkeypatch, {"api.github.com/repos/own/rep":
                                      {"default_branch": "dev"}}, captured=urls)
        app_datasets._gh_worker(jid, "https://github.com/own/rep", 20 * GB)
        assert (ds_dir / "own__rep-dev" / "only.jsonl").exists()
        j = app_datasets.ds_jobs[jid]
        assert j["status"] == "done" and "own/rep@dev" in j["msg"]

    def test_bad_url_gives_error_job(self, monkeypatch):
        jid = seed_job()
        patch_urlopen(monkeypatch, {})
        app_datasets._gh_worker(jid, "https://gitlab.com/a/b", 20 * GB)
        j = app_datasets.ds_jobs[jid]
        assert j["status"] == "error" and "не схоже на репозиторій GitHub" in j["msg"]

    def test_existing_dir_rejected(self, ds_dir, monkeypatch):
        (ds_dir / "own__rep-main").mkdir()
        jid = seed_job()
        patch_urlopen(monkeypatch, {})
        app_datasets._gh_worker(jid, "https://github.com/own/rep/tree/main", 20 * GB)
        j = app_datasets.ds_jobs[jid]
        assert j["status"] == "error" and "вже існує" in j["msg"]


# ============================ _url_worker ============================
class TestUrlWorker:
    def test_success_counts_examples(self, ds_dir, monkeypatch):
        jid = seed_job()
        patch_urlopen(monkeypatch, {"http://f/x.jsonl": b'{"instruction":"i","output":"o"}\n'})
        app_datasets._url_worker(jid, "http://f/x.jsonl", "w.jsonl", 0)
        assert (ds_dir / "w.jsonl").read_bytes() == b'{"instruction":"i","output":"o"}\n'
        m = app_datasets.meta_for("w.jsonl")
        assert m["examples"] == 1 and m["source"] == "http://f/x.jsonl" and m["kind"] == "file"
        j = app_datasets.ds_jobs[jid]
        assert j["status"] == "done" and "w.jsonl" in j["msg"]

    def test_non_jsonl_skips_example_count(self, ds_dir, monkeypatch):
        jid = seed_job()
        patch_urlopen(monkeypatch, {"http://f/data.bin": b"\x00\xff"})
        app_datasets._url_worker(jid, "http://f/data.bin", "data.bin", 0)
        assert (ds_dir / "data.bin").exists()
        assert app_datasets.meta_for("data.bin")["examples"] == 0

    def test_network_error_removes_partial(self, ds_dir, monkeypatch):
        jid = seed_job()
        patch_urlopen(monkeypatch, {"http://f/y.jsonl": urllib.error.URLError("fail")})
        app_datasets._url_worker(jid, "http://f/y.jsonl", "y.jsonl", 0)
        j = app_datasets.ds_jobs[jid]
        assert j["status"] == "error" and "fail" in j["msg"]
        assert not (ds_dir / "y.jsonl").exists()

    def test_cancelled(self, ds_dir, monkeypatch):
        jid = seed_job(cancel=True)
        patch_urlopen(monkeypatch, {"http://f/z.jsonl": b"data"})
        app_datasets._url_worker(jid, "http://f/z.jsonl", "z.jsonl", 0)
        assert app_datasets.ds_jobs[jid]["status"] == "cancelled"
        assert not (ds_dir / "z.jsonl").exists()


# ============================ _hf_search / _gh_search ============================
HF_ROWS = [{"id": "u/d", "likes": 5, "downloads": 1000, "trendingScore": 7,
            "lastModified": "2026-05-06T07:08:09Z",
            "tags": ["format:parquet", "task_categories:text-generation",
                     "task_categories:question-answering", "task_categories:translation",
                     "task_categories:summarization", "language:uk", "plain-tag"],
            "gated": 1, "description": "line1\nline2\t spaced "},
           {"id": "u/priv", "gated": False, "private": True, "tags": []},
           {"id": "u/open", "tags": []}]


class TestHfSearch:
    def test_url_has_format_when_fmt_set(self, monkeypatch):
        urls = []
        patch_http_json(monkeypatch, {"api/datasets": []}, captured=urls)
        app_datasets._hf_search("q", fmt="parquet")
        assert "format=parquet" in urls[0]

    def test_url_has_type_for_known_type(self, monkeypatch):
        urls = []
        patch_http_json(monkeypatch, {"api/datasets": []}, captured=urls)
        app_datasets._hf_search("q", dtype="benchmark")
        assert "type=benchmark" in urls[0]

    def test_url_has_task_filter_for_task_dtype(self, monkeypatch):
        urls = []
        patch_http_json(monkeypatch, {"api/datasets": []}, captured=urls)
        app_datasets._hf_search("q", dtype="text-generation")
        assert "filter=task_categories:text-generation" in urls[0]

    def test_no_filters_by_default_and_invalid_fmt(self, monkeypatch):
        urls = []
        patch_http_json(monkeypatch, {"api/datasets": []}, captured=urls)
        app_datasets._hf_search("q")                       # fmt=None, dtype=None
        app_datasets._hf_search("q", fmt="bogus", dtype="")  # невідомий формат / порожній тип
        for u in urls:
            assert "format=" not in u and "type=" not in u and "filter=" not in u
        assert "sort=downloads&direction=-1&full=false" in urls[0]
        assert "limit=20" in urls[0]

    def test_parses_new_fields(self, monkeypatch):
        patch_http_json(monkeypatch, {"api/datasets": HF_ROWS})
        out = app_datasets._hf_search("q")
        r = out[0]
        assert r["id"] == "u/d" and r["likes"] == 5 and r["downloads"] == 1000
        assert r["trend"] == 7 and r["modified"] == "2026-05-06"
        assert r["fmt"] == "parquet"
        assert r["tasks"] == ["text-generation", "question-answering", "translation"]  # максимум 3
        assert r["tags"] == ["plain-tag"]  # теги з ":" відфільтровано
        assert r["gated"] is True
        assert r["desc"] == "line1 line2 spaced"

    def test_gated_via_private_and_false(self, monkeypatch):
        patch_http_json(monkeypatch, {"api/datasets": HF_ROWS})
        out = app_datasets._hf_search("q")
        assert out[1]["gated"] is True   # private
        assert out[2]["gated"] is False

    def test_non_list_response_gives_empty(self, monkeypatch):
        patch_http_json(monkeypatch, {"api/datasets": {"unexpected": True}})
        assert app_datasets._hf_search("q") == []


class TestGhSearch:
    def test_parses_fields(self, monkeypatch):
        urls = []
        patch_urlopen(monkeypatch, {"search/repositories": {"items": [
            {"full_name": "a/b", "stargazers_count": 12, "description": "d  d",
             "language": "Python", "pushed_at": "2026-01-02T03:04:05Z"}]}},
            captured=urls)
        out = app_datasets._gh_search("test q", limit=7)
        assert out == [{"full": "a/b", "stars": 12, "desc": "d d",
                        "lang": "Python", "pushed": "2026-01-02"}]
        assert "search/repositories?q=test%20q" in urls[0]
        assert "per_page=7" in urls[0] and "sort=stars" in urls[0]


# ============================ GET /datasets ============================
class TestDatasetsPage:
    def test_empty_state(self, client):
        r = client.get("/datasets")
        assert r.status_code == 200
        assert "Датасети" in r.text
        assert "Нічого не знайдено" in r.text
        assert "Завантаж перший датасет" in r.text

    def test_lists_files_and_folders(self, ds_dir, client):
        write_jsonl(ds_dir / "faq.jsonl", [{"instruction": "q", "output": "a"}])
        (ds_dir / "repo").mkdir()
        r = client.get("/datasets")
        assert "faq.jsonl" in r.text and "repo" in r.text
        assert "/datasets/view?f=faq.jsonl" in r.text

    def test_q_filters_name_tag_and_comment(self, ds_dir, client):
        write_jsonl(ds_dir / "faq.jsonl", [{"instruction": "q", "output": "a"}])
        (ds_dir / "other.jsonl").write_text("{}\n")
        app_datasets.save_meta({"faq.jsonl": {"tags": ["tool"], "comment": "моя нотатка про котів"}})
        assert "other.jsonl" not in client.get("/datasets", params={"q": "faq"}).text
        assert "faq.jsonl" in client.get("/datasets", params={"q": "faq"}).text
        # збіг за тегом
        assert "other.jsonl" not in client.get("/datasets", params={"q": "tool"}).text
        # збіг за коментарем (нечутливо до регістру)
        assert "faq.jsonl" in client.get("/datasets", params={"q": "КОТІВ"}).text
        r = client.get("/datasets", params={"q": "нічогісінько"})
        assert "Нічого не знайдено" in r.text and "Спробуй інший фільтр" in r.text

    def test_tag_filter_requires_all(self, ds_dir, client):
        write_jsonl(ds_dir / "a.jsonl", [{"instruction": "q", "output": "a"}])
        write_jsonl(ds_dir / "b.jsonl", [{"instruction": "q", "output": "a"}])
        write_jsonl(ds_dir / "c.jsonl", [{"instruction": "q", "output": "a"}])
        app_datasets.save_meta({"a.jsonl": {"tags": ["hf"]},
                                "b.jsonl": {"tags": ["hf", "tool"]},
                                "c.jsonl": {"tags": []}})
        r = client.get("/datasets", params={"tag": "hf"})
        assert "a.jsonl" in r.text and "b.jsonl" in r.text and "c.jsonl" not in r.text
        r = client.get("/datasets", params={"tag": "hf,tool"})
        assert "b.jsonl" in r.text and "a.jsonl" not in r.text

    def test_tag_chips_with_counts_and_toggle(self, ds_dir, client):
        write_jsonl(ds_dir / "a.jsonl", [{"instruction": "q", "output": "a"}])
        write_jsonl(ds_dir / "b.jsonl", [{"instruction": "q", "output": "a"}])
        app_datasets.save_meta({"a.jsonl": {"tags": ["hf"]},
                                "b.jsonl": {"tags": ["hf", "tool"]}})
        r = client.get("/datasets", params={"tag": "hf"})
        assert "hf ×2" in r.text and "tool ×1" in r.text
        # активний чіп "hf" (клас ok) веде на tag=hf, неактивний "tool" додає тег
        # (кома в href не кодується — html.escape не чіпає її)
        assert "badge ok" in r.text and "tag=hf,tool" in r.text

    def test_sort_name_asc_desc(self, ds_dir, client):
        for n in ("b.jsonl", "a.jsonl", "c.jsonl"):
            (ds_dir / n).write_text("{}\n")
        asc = client.get("/datasets", params={"sort": "name", "d": "asc"}).text
        desc = client.get("/datasets", params={"sort": "name", "d": "desc"}).text
        ia, ib, ic = (asc.index(f"f={n}.jsonl") for n in ("a", "b", "c"))
        assert ia < ib < ic
        da, db, dc = (desc.index(f"f={n}.jsonl") for n in ("a", "b", "c"))
        assert da > db > dc

    def test_sort_size_and_date(self, ds_dir, client):
        (ds_dir / "big.jsonl").write_bytes(b"x" * 1000)
        (ds_dir / "small.jsonl").write_bytes(b"x" * 10)
        t_old, t_new = 1_000_000_000, 1_000_000_500
        os.utime(ds_dir / "big.jsonl", (t_old, t_old))
        os.utime(ds_dir / "small.jsonl", (t_new, t_new))
        size_asc = client.get("/datasets", params={"sort": "size", "d": "asc"}).text
        assert size_asc.index("f=small.jsonl") < size_asc.index("f=big.jsonl")
        date_desc = client.get("/datasets", params={"sort": "date", "d": "desc"}).text
        assert date_desc.index("f=small.jsonl") < date_desc.index("f=big.jsonl")

    def test_sort_examples_direction(self, ds_dir, client):
        # d=asc — від менших до більших (як в інших колонках), d=desc — навпаки
        write_jsonl(ds_dir / "one.jsonl", [{"instruction": "q", "output": "a"}])
        write_jsonl(ds_dir / "five.jsonl", [{"instruction": "q", "output": "a"}] * 5)
        app_datasets.save_meta({"one.jsonl": {"examples": 1, "kind": "file"},
                                "five.jsonl": {"examples": 5, "kind": "file"}})
        asc = client.get("/datasets", params={"sort": "examples", "d": "asc"}).text
        assert asc.index("f=one.jsonl") < asc.index("f=five.jsonl")    # 1 першою
        desc = client.get("/datasets", params={"sort": "examples", "d": "desc"}).text
        assert desc.index("f=five.jsonl") < desc.index("f=one.jsonl")  # 5 першою

    def test_err_notes(self, client):
        assert "Файл більший за 50 МБ" in client.get("/datasets", params={"err": "size"}).text
        assert "або вміст" in client.get("/datasets", params={"err": "empty"}).text
        assert "Некоректне" in client.get("/datasets", params={"err": "name"}).text
        assert "Мережа/HF недоступні" in client.get("/datasets", params={"err": "net"}).text
        assert "Некоректне" not in client.get("/datasets").text

    def test_redirects_to_login_without_session(self, tmp_env, monkeypatch):
        monkeypatch.setattr(app_datasets, "session_ok", lambda req: False)
        r = TestClient(app).get("/datasets", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"


# ============================ POST /datasets/meta ============================
class TestMetaPost:
    def test_saves_tags_and_comment(self, client):
        r = client.post("/datasets/meta", data={"name": "d1", "tags": "T1, t2;t3",
                                                "comment": "нотатка"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        m = app_datasets.meta_for("d1")
        assert m["tags"] == ["T1", "t2", "t3"] and m["comment"] == "нотатка"
        assert "edited" in m

    def test_truncates_tags(self, client):
        long_tag = "t" * 30
        client.post("/datasets/meta", data={"name": "d2", "tags": f"{long_tag},{long_tag}2",
                                            "comment": ""})
        m = app_datasets.meta_for("d2")
        assert m["tags"] == ["t" * 24, "t" * 24]  # кожен тег обрізано до 24 символів

    def test_invalid_name_redirects_err(self, client):
        r = client.post("/datasets/meta", data={"name": "a/b", "tags": "", "comment": ""},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=name"
        r = client.post("/datasets/meta", data={"name": "", "tags": "", "comment": ""},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=name"


# ============================ GET /datasets/search ============================
def fake_hf_rows():
    return [{"id": "u/d", "likes": 1, "downloads": 2, "trend": 0,
             "modified": "2026-01-01", "tags": ["t1"], "fmt": "parquet",
             "tasks": ["text-generation"], "gated": True, "desc": "d"}]


class TestSearchPage:
    def test_renders_results_with_new_fields(self, client, monkeypatch):
        monkeypatch.setattr(app_datasets, "_hf_search", lambda *a, **k: fake_hf_rows())
        monkeypatch.setattr(app_datasets, "_gh_search", lambda *a, **k: [])
        r = client.get("/datasets", params={})  # гріємо fixture; реальний запит нижче
        r = client.get("/datasets/search", params={"q": "cats"})
        assert r.status_code == 200
        assert "u/d" in r.text and "badge warn'>gated" in r.text
        assert "parquet" in r.text and "text-generation" in r.text
        assert "Огляд і завантаження" in r.text

    def test_github_card_and_query_passthrough(self, client, monkeypatch):
        monkeypatch.setattr(app_datasets, "_hf_search", lambda *a, **k: [])
        calls = []
        def fake_gh(q, limit=10):
            calls.append(q)
            return [{"full": "gh/one", "stars": 9, "desc": "d", "lang": "Go",
                     "pushed": "2026-02-04"}]
        monkeypatch.setattr(app_datasets, "_gh_search", fake_gh)
        r = client.get("/datasets/search", params={"q": "cats"})
        assert "gh/one" in r.text and "Клонувати як датасет" in r.text
        assert calls == ["cats dataset"]
        # без q GitHub-пошук не викликається
        client.get("/datasets/search", params={"preset": "top"})
        assert calls == ["cats dataset"]

    def test_presets_choose_sort(self, client, monkeypatch):
        calls = []
        def fake_hf(q, sort="downloads", limit=20, fmt=None, dtype=None):
            calls.append((q, sort))
            return []
        monkeypatch.setattr(app_datasets, "_hf_search", fake_hf)
        monkeypatch.setattr(app_datasets, "_gh_search", lambda *a, **k: [])
        client.get("/datasets/search", params={"preset": "new"})
        client.get("/datasets/search", params={"preset": "trend"})
        client.get("/datasets/search", params={"preset": "top"})
        assert [s for _q, s in calls] == ["lastModified", "trendingScore", "downloads"]
        assert all(q == "dataset" for q, _s in calls)  # порожній q -> "dataset"

    def test_preset_titles(self, client, monkeypatch):
        monkeypatch.setattr(app_datasets, "_hf_search", lambda *a, **k: [])
        monkeypatch.setattr(app_datasets, "_gh_search", lambda *a, **k: [])
        assert "Що нового на HuggingFace" in client.get(
            "/datasets/search", params={"preset": "new"}).text
        assert "Тренди HuggingFace" in client.get(
            "/datasets/search", params={"preset": "trend"}).text
        assert "Найпопулярніші" in client.get(
            "/datasets/search", params={"preset": "top"}).text
        assert "Результати: mysrch" in client.get(
            "/datasets/search", params={"q": "mysrch"}).text

    def test_network_mocked_full_page(self, client, monkeypatch):
        patch_urlopen(monkeypatch, {
            "api/datasets?search=": [{"id": "ds/one", "likes": 2, "downloads": 5000,
                                      "trendingScore": 0,
                                      "lastModified": "2026-02-03T00:00:00Z",
                                      "tags": ["format:csv", "task_categories:summarization"],
                                      "gated": False, "description": "A  B"}],
            "search/repositories": {"items": [{"full_name": "gh/one", "stargazers_count": 9,
                                               "description": "repo d", "language": "Go",
                                               "pushed_at": "2026-02-04T10:00:00Z"}]}})
        r = client.get("/datasets/search", params={"q": "cats"})
        assert r.status_code == 200
        assert "ds/one" in r.text and "5 000" in r.text and "csv" in r.text
        assert "summarization" in r.text
        assert "gh/one" in r.text and "Зірок: 9" in r.text

    def test_network_errors_shown_as_note(self, client, monkeypatch):
        err = urllib.error.URLError("мережа недоступна")
        patch_urlopen(monkeypatch, {"api/datasets": err, "search/repositories": err})
        r = client.get("/datasets/search", params={"q": "cats"})
        assert "Нічого не знайдено" in r.text
        assert "HF:" in r.text and "GitHub:" in r.text

    def test_fmt_and_type_bars_active_selection(self, client, monkeypatch):
        urls = []
        patch_urlopen(monkeypatch, {"api/datasets": []}, captured=urls)
        r = client.get("/datasets/search", params={"fmt": "csv", "type": "benchmark"})
        assert r.status_code == 200
        assert "Формат:" in r.text and "Тип:" in r.text and "Завдання:" in r.text
        assert "csv ×" in r.text          # активний формат (badge ok + ×)
        assert "Benchmark ×" in r.text    # активний тип
        assert "imagefolder" in r.text    # решта форматів у барі
        # параметри дійшли до _hf_search
        hf_url = [u for u in urls if "api/datasets" in u][0]
        assert "format=csv" in hf_url and "type=benchmark" in hf_url

    def test_task_bar_active(self, client, monkeypatch):
        patch_urlopen(monkeypatch, {"api/datasets": []})
        r = client.get("/datasets/search", params={"type": "text-generation"})
        assert "Генерація тексту ×" in r.text


# ============================ GET /datasets/hf ============================
TREE = [{"type": "file", "path": "train.jsonl", "size": 1024},
        {"type": "directory", "path": "sub", "size": 0},
        {"type": "file", "path": "sub/b.jsonl", "size": 2048}]
INFO = {"id": "own/repo", "likes": 3, "downloads": 1234,
        "lastModified": "2026-01-02T00:00:00Z", "cardData": {"license": "mit"}}
SPLITS = {"splits": [{"config": "default", "split": "train"},
                     {"config": "s2", "split": "test"}]}


def hf_routes(tree=TREE, info=INFO, splits=SPLITS):
    return {"tree/main?recursive": tree,
            "splits?dataset": splits,
            "/api/datasets/own/repo": info}


class TestHfPage:
    def test_full_render(self, client, monkeypatch):
        patch_http_json(monkeypatch, hf_routes())
        r = client.get("/datasets/hf", params={"repo": "own/repo"})
        assert r.status_code == 200
        assert "Огляд: own/repo" in r.text
        assert "Ліцензія: mit" in r.text
        assert "train.jsonl" in r.text and "sub/b.jsonl" in r.text
        assert "value='train.jsonl'" in r.text and "value='sub/b.jsonl'" in r.text
        assert "1 КБ" in r.text                  # розмір train.jsonl (КБ — цілі)
        assert "3 КБ" in r.text                  # сумарний обсяг (1024+2048)
        assert "default / train" in r.text and "s2 / test" in r.text
        assert "Витягнути зразок" in r.text
        assert "Завантажити за маскою" in r.text
        assert "Завантажити ВЕСЬ репозиторій" in r.text

    def test_path_filter_limits_tree(self, client, monkeypatch):
        patch_http_json(monkeypatch, hf_routes())
        r = client.get("/datasets/hf", params={"repo": "own/repo", "path": "sub"})
        assert "sub/b.jsonl" in r.text
        assert "train.jsonl" not in r.text

    def test_invalid_repo_redirects(self, client, monkeypatch):
        r = client.get("/datasets/hf", params={"repo": "noslash"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"

    def test_all_network_failures(self, client, monkeypatch):
        # info і дерево падають: обидві причини показуються через "; "
        patch_http_json(monkeypatch, {"splits?dataset": {"splits": []}})
        r = client.get("/datasets/hf", params={"repo": "own/repo"})
        assert "Репозиторій недоступний" in r.text
        assert "Дерево файлів недоступне" in r.text
        assert r.text.index("Репозиторій недоступний") < r.text.index("Дерево файлів недоступне")
        assert "Переглядач рядків" in r.text       # fallback замість sample-форми
        assert "0 Б" in r.text                      # порожній сумарний обсяг

    def test_tree_failure_only_shows_tree_error(self, client, monkeypatch):
        routes = hf_routes()
        routes["tree/main?recursive"] = RuntimeError("дерево впало")
        patch_http_json(monkeypatch, routes)
        r = client.get("/datasets/hf", params={"repo": "own/repo"})
        assert "Дерево файлів недоступне" in r.text
        assert "Ліцензія: mit" in r.text            # картка info при цьому малюється


# ============================ POST /datasets/hf-start ============================
class TestHfStart:
    def test_sample_mode_runs_worker(self, ds_dir, client, monkeypatch):
        patch_sync_threads(monkeypatch)
        # ліміт проходить кламп 10..100000 без змін; обрив точно на межі ліміту
        patch_http_json(monkeypatch, {
            "offset=0": rows_payload(*[{"instruction": f"q{i}", "output": "a"}
                                       for i in range(1, 11)]),
            "offset=10": rows_payload({"instruction": "q11", "output": "a"},
                                      {"instruction": "q12", "output": "a"})})
        r = client.post("/datasets/hf-start",
                        data={"repo": "own/name", "mode": "sample",
                              "cfg_split": "default|train", "limit": "12"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        dest = ds_dir / "own__name__default_train_sample.jsonl"
        lines = dest.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 12
        assert json.loads(lines[0]) == {"instruction": "q1", "output": "a"}
        assert json.loads(lines[10]) == {"instruction": "q11", "output": "a"}
        job = next(j for j in app_datasets.ds_jobs.values() if j["kind"] == "sample")
        assert job["status"] == "done" and job["total"] == 12 and job["done"] == 12
        assert app_datasets.meta_for(dest.name)["examples"] == 12

    def test_files_mode_with_pattern(self, ds_dir, client, monkeypatch):
        patch_sync_threads(monkeypatch)
        tree = [{"type": "file", "path": "a.jsonl", "size": 10},
                {"type": "file", "path": "b.txt", "size": 10},
                {"type": "file", "path": "big.jsonl", "size": 2 ** 40},
                {"type": "file", "path": "nested/c.jsonl", "size": 10}]
        patch_http_json(monkeypatch, {"tree/main/a.jsonl": {"size": 10},
                                      "tree/main/nested/c.jsonl": {"size": 10}})
        patch_urlopen(monkeypatch, {"tree/main?recursive": tree,
                                    "resolve/main/a.jsonl": b"A" * 10,
                                    "resolve/main/nested/c.jsonl": b"C" * 10})
        r = client.post("/datasets/hf-start",
                        data={"repo": "own/name", "mode": "files",
                              "pattern": "*.jsonl", "cap_gb": "1"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        base = ds_dir / "own__name"
        assert (base / "a.jsonl").exists() and (base / "nested" / "c.jsonl").exists()
        assert not (base / "b.txt").exists()       # маска не підійшла
        job = next(j for j in app_datasets.ds_jobs.values() if j["kind"] == "files")
        assert job["status"] == "done" and "2 файл(ів) -> own__name/" in job["msg"]

    def test_files_mode_with_checkboxes_skips_unsafe(self, ds_dir, client, monkeypatch):
        patch_sync_threads(monkeypatch)
        patch_http_json(monkeypatch, {"tree/main/a.jsonl": {"size": 3},
                                      "tree/main/b.jsonl": {"size": 3}})
        patch_urlopen(monkeypatch, {"resolve/main/a.jsonl": b"AAA",
                                    "resolve/main/b.jsonl": b"BBB"})
        r = client.post("/datasets/hf-start",
                        data={"repo": "own/name", "mode": "files", "cap_gb2": "1",
                              "f": ["a.jsonl", "b.jsonl", ".."]},  # ".." відфільтрується
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        base = ds_dir / "own__name"
        assert (base / "a.jsonl").exists() and (base / "b.jsonl").exists()
        job = next(j for j in app_datasets.ds_jobs.values() if j["kind"] == "files")
        assert "2 файл(ів)" in job["msg"]

    def test_all_mode_downloads_everything(self, ds_dir, client, monkeypatch):
        patch_sync_threads(monkeypatch)
        tree = [{"type": "file", "path": "only.jsonl", "size": 5}]
        patch_http_json(monkeypatch, {"tree/main/only.jsonl": {"size": 5}})
        patch_urlopen(monkeypatch, {"tree/main?recursive": tree,
                                    "resolve/main/only.jsonl": b"12345"})
        r = client.post("/datasets/hf-start",
                        data={"repo": "own/name", "mode": "all", "cap_gb": "1"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        assert (ds_dir / "own__name" / "only.jsonl").read_bytes() == b"12345"
        job = next(j for j in app_datasets.ds_jobs.values() if j["kind"] == "files")
        assert "1 файл(ів) -> own__name/" in job["msg"]

    def test_all_mode_existing_dir_redirects_err_name(self, ds_dir, client, monkeypatch):
        (ds_dir / "own__name").mkdir()
        tree = [{"type": "file", "path": "only.jsonl", "size": 5}]
        patch_urlopen(monkeypatch, {"tree/main?recursive": tree})
        patch_sync_threads(monkeypatch)
        r = client.post("/datasets/hf-start",
                        data={"repo": "own/name", "mode": "all"},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=name"
        assert not app_datasets.ds_jobs  # job не створено

    def test_empty_selection_redirects_back_to_hf(self, ds_dir, client, monkeypatch):
        patch_sync_threads(monkeypatch)
        patch_urlopen(monkeypatch, {"tree/main?recursive":
                                    [{"type": "file", "path": "a.jsonl", "size": 5}]})
        r = client.post("/datasets/hf-start",
                        data={"repo": "own/name", "mode": "files", "pattern": "zzz*"},
                        follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/datasets/hf?repo=own/name"  # "/" не кодується
        assert not app_datasets.ds_jobs

    def test_invalid_repo_or_mode(self, client, monkeypatch):
        patch_sync_threads(monkeypatch)
        r = client.post("/datasets/hf-start", data={"repo": "bad", "mode": "sample"},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=name"
        r = client.post("/datasets/hf-start", data={"repo": "own/name", "mode": "bogus"},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=name"

    def test_redirects_to_login_without_session(self, tmp_env, monkeypatch):
        monkeypatch.setattr(app_datasets, "session_ok", lambda req: False)
        r = TestClient(app).post("/datasets/hf-start", data={"repo": "own/name",
                                                             "mode": "sample"},
                                 follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"


# ============================ POST /datasets/gh-start ============================
class TestGhStart:
    def test_starts_and_extracts_repo(self, ds_dir, client, monkeypatch):
        patch_sync_threads(monkeypatch)
        tar = mk_tar_gz([("train.jsonl", b'{"instruction":"a","output":"b"}\n'),
                         ("data/x.jsonl", b'{"instruction":"c","output":"d"}\n')])
        patch_urlopen(monkeypatch, {"codeload.github.com": tar})
        r = client.post("/datasets/gh-start",
                        data={"url": "https://github.com/own/rep/tree/main", "cap_gb": "20"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        base = ds_dir / "own__rep-main"
        assert (base / "train.jsonl").exists() and (base / "data" / "x.jsonl").exists()
        job = next(j for j in app_datasets.ds_jobs.values() if j["kind"] == "gh")
        assert job["status"] == "done" and "файлів-даних: 2" in job["msg"]
        assert app_datasets.meta_for("own__rep-main")["tags"] == ["github"]

    def test_branch_resolved_via_api(self, ds_dir, client, monkeypatch):
        patch_sync_threads(monkeypatch)
        tar = mk_tar_gz([("only.jsonl", b"{}\n")], top="rep-dev")
        patch_urlopen(monkeypatch, {"codeload.github.com": tar})
        patch_http_json(monkeypatch, {"api.github.com/repos/own/rep":
                                      {"default_branch": "dev"}})
        r = client.post("/datasets/gh-start", data={"url": "https://github.com/own/rep"},
                        follow_redirects=False)
        assert r.status_code == 303
        assert (ds_dir / "own__rep-dev" / "only.jsonl").exists()

    def test_non_github_url_rejected(self, client, monkeypatch):
        patch_sync_threads(monkeypatch)
        patch_urlopen(monkeypatch, {})
        r = client.post("/datasets/gh-start", data={"url": "https://gitlab.com/a/b"},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=name"
        assert not app_datasets.ds_jobs


# ============================ POST /datasets/url-start ============================
class TestUrlStart:
    def test_starts_download_from_url(self, ds_dir, client, monkeypatch):
        patch_sync_threads(monkeypatch)
        patch_urlopen(monkeypatch, {"https://example.com/data/rows.jsonl":
                                    b'{"instruction":"i","output":"o"}\n'})
        r = client.post("/datasets/url-start",
                        data={"url": "https://example.com/data/rows.jsonl"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        # імʼя з URL: "rows.jsonl" -> _safe_stem -> "rows_jsonl" + ".jsonl"
        assert (ds_dir / "rows_jsonl.jsonl").exists()
        assert app_datasets.meta_for("rows_jsonl.jsonl")["examples"] == 1
        job = next(j for j in app_datasets.ds_jobs.values() if j["kind"] == "url")
        assert job["status"] == "done"

    def test_name_param_wins_including_unicode(self, ds_dir, client, monkeypatch):
        patch_sync_threads(monkeypatch)
        patch_urlopen(monkeypatch, {"https://example.com/x": b'{"prompt":"p","response":"r"}\n'})
        r = client.post("/datasets/url-start",
                        data={"url": "https://example.com/x", "name": "Мій Файл"},
                        follow_redirects=False)
        assert (ds_dir / "Мій_Файл.jsonl").exists()
        job = next(j for j in app_datasets.ds_jobs.values() if j["kind"] == "url")
        assert job["status"] == "done" and "Мій_Файл.jsonl" in job["msg"]

    def test_non_http_rejected(self, client, monkeypatch):
        patch_sync_threads(monkeypatch)
        r = client.post("/datasets/url-start", data={"url": "ftp://example.com/f"},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=name"
        assert not app_datasets.ds_jobs


# ============================ GET/POST /datasets/view ============================
class TestView:
    def test_jsonl_preview_and_meta(self, ds_dir, client):
        (ds_dir / "v.jsonl").write_text(
            '{"instruction": "q", "output": "a"}\n'
            'garbage\n'
            '{"messages": [{"role": "user", "content": "u1"},'
            ' {"role": "assistant", "content": "a2"}]}\n', encoding="utf-8")
        r = client.get("/datasets/view", params={"f": "v.jsonl"})
        assert r.status_code == 200
        assert "Приклади (2)" in r.text
        assert "USER:" in r.text and "ASSISTANT:" in r.text
        assert app_datasets.meta_for("v.jsonl")["examples"] == 2

    def test_jsonl_no_examples_note(self, ds_dir, client):
        (ds_dir / "junk.jsonl").write_text("не json\n", encoding="utf-8")
        r = client.get("/datasets/view", params={"f": "junk.jsonl"})
        assert "Не розпізнано прикладів" in r.text

    def test_folder_listing_with_flatten_form(self, ds_dir, client):
        write_jsonl(ds_dir / "repo" / "train.jsonl", [{"instruction": "q", "output": "a"}])
        (ds_dir / "repo" / "readme.txt").write_text("hi")
        r = client.get("/datasets/view", params={"f": "repo"})
        assert "Файли (2)" in r.text
        assert "/datasets/flatten" in r.text
        assert "value='train.jsonl'" in r.text
        assert "value='repo'" in r.text

    def test_missing_or_unsafe_redirects(self, ds_dir, client):
        r = client.get("/datasets/view", params={"f": "нема.jsonl"}, follow_redirects=False)
        assert r.headers["location"] == "/datasets"
        r = client.get("/datasets/view", params={"f": "../x"}, follow_redirects=False)
        assert r.headers["location"] == "/datasets"


# ============================ POST /datasets/flatten ============================
class TestFlatten:
    def test_success_copies_and_copies_meta(self, ds_dir, client):
        write_jsonl(ds_dir / "rep" / "data" / "t.jsonl",
                    [{"instruction": "q", "output": "a"}] * 2)
        app_datasets.save_meta({"rep": {"source": "https://example.org/rep",
                                        "tags": ["gh"]}})
        r = client.post("/datasets/flatten", data={"folder": "rep", "rel": "data/t.jsonl"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        dest = ds_dir / "rep__t.jsonl"
        assert dest.exists()
        m = app_datasets.meta_for("rep__t.jsonl")
        assert m["source"] == "https://example.org/rep" and m["tags"] == ["gh"]
        assert m["examples"] == 2 and m["comment"] == "витягнуто з rep/data/t.jsonl"

    def test_traversal_rejected_and_outside_untouched(self, ds_dir, client):
        (ds_dir / "outside.jsonl").write_text("таємний файл поза каталогом")
        (ds_dir / "rep2").mkdir()
        r = client.post("/datasets/flatten",
                        data={"folder": "rep2", "rel": "../outside.jsonl"},
                        follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/datasets/view?f=rep2"
        # файл поза каталогом не скопійовано і в списку не зʼявився
        assert (ds_dir / "outside.jsonl").exists()
        assert not (ds_dir / "rep2__outside.jsonl").exists()
        assert not (ds_dir / "rep2" / "outside.jsonl").exists()

    def test_missing_rel_rejected(self, ds_dir, client):
        (ds_dir / "rep3").mkdir()
        r = client.post("/datasets/flatten", data={"folder": "rep3", "rel": "нема.jsonl"},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets/view?f=rep3"

    def test_missing_folder_redirects_to_list(self, ds_dir, client):
        r = client.post("/datasets/flatten", data={"folder": "нема", "rel": "x.jsonl"},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets"


# ============================ POST /datasets/upload ============================
class TestUpload:
    def test_file_upload_with_tags(self, ds_dir, client):
        r = client.post("/datasets/upload",
                        data={"name": "", "tags": "a, b;;c", "text": ""},
                        files={"file": ("faq set.txt", b'{"instruction":"i","output":"o"}\n')},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        # імʼя з stem файлу: "faq set" -> "faq_set"
        assert (ds_dir / "faq_set.jsonl").read_bytes() == b'{"instruction":"i","output":"o"}\n'
        m = app_datasets.meta_for("faq_set.jsonl")
        assert m["tags"] == ["a", "b", "c"] and m["examples"] == 1 and m["kind"] == "file"

    def test_text_only_upload(self, ds_dir, client):
        r = client.post("/datasets/upload",
                        data={"name": "notes", "tags": "",
                              "text": '{"prompt": "p", "response": "r"}'},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets"
        assert (ds_dir / "notes.jsonl").exists()
        assert app_datasets.meta_for("notes.jsonl")["examples"] == 1

    def test_text_overrides_file(self, ds_dir, client):
        client.post("/datasets/upload",
                    data={"name": "both", "text": '{"instruction":"t","output":"u"}'},
                    files={"file": ("ignored.txt", b"file-bytes")})
        assert (ds_dir / "both.jsonl").read_bytes() == b'{"instruction":"t","output":"u"}'

    def test_oversize_rejected_err_size(self, ds_dir, client):
        big = b"x" * (app_datasets.MAX_UPLOAD + 1)
        r = client.post("/datasets/upload",
                        data={"name": "big", "tags": "", "text": ""},
                        files={"file": ("big.txt", big)},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=size"
        assert not (ds_dir / "big.jsonl").exists()
        assert "Файл більший за 50 МБ" in client.get("/datasets", params={"err": "size"}).text

    def test_empty_upload_rejected(self, ds_dir, client):
        r = client.post("/datasets/upload", data={"name": "", "tags": "", "text": ""},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=empty"
        assert not list(ds_dir.glob("*.jsonl"))


# ============================ POST /datasets/delete ============================
class TestDelete:
    def test_deletes_file_and_meta(self, ds_dir, client):
        (ds_dir / "gone.jsonl").write_text("{}\n")
        app_datasets.save_meta({"gone.jsonl": {"tags": ["x"], "examples": 1, "kind": "file"}})
        r = client.post("/datasets/delete", data={"name": "gone.jsonl"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        assert not (ds_dir / "gone.jsonl").exists()
        assert app_datasets.meta_for("gone.jsonl") == {}

    def test_deletes_folder_recursively(self, ds_dir, client):
        sub = ds_dir / "repodir" / "sub"
        sub.mkdir(parents=True)
        (sub / "f.jsonl").write_text("{}\n")
        app_datasets.save_meta({"repodir": {"tags": ["y"]}})
        r = client.post("/datasets/delete", data={"name": "repodir"}, follow_redirects=False)
        assert r.headers["location"] == "/datasets"
        assert not (ds_dir / "repodir").exists()
        assert app_datasets.meta_for("repodir") == {}

    def test_path_traversal_rejected(self, ds_dir, client):
        r = client.post("/datasets/delete", data={"name": "a/b"}, follow_redirects=False)
        assert r.headers["location"] == "/datasets"
        r = client.post("/datasets/delete", data={"name": ".."}, follow_redirects=False)
        assert r.headers["location"] == "/datasets"

    def test_missing_name_no_crash(self, ds_dir, client):
        r = client.post("/datasets/delete", data={"name": "нема.jsonl"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
