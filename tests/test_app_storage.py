#!/usr/bin/env python3
"""Тести app_storage («Сховище»): корені, огляд, пошук по коренях, HuggingFace,
скачування у теку, імпорт/перейменування/видалення, задачі /storage/jobs."""
import io
import sys
import time
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import app_storage as S  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


class FakeResp:
    def __init__(self, data: bytes, total=None):
        self._buf = io.BytesIO(data)
        self.headers = {} if total is None else {"Content-Length": str(total)}

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture()
def roots(tmp_path, monkeypatch):
    d = tmp_path / "gguf"
    d.mkdir()
    monkeypatch.setattr(S, "GGUF_DIR", d)
    monkeypatch.setattr(S, "ROOTS_FILE", tmp_path / "storage_roots.json")
    monkeypatch.setattr(S.SC, "ROOTS_FILE", tmp_path / "storage_roots.json")
    monkeypatch.setattr(S.SC, "AUTOSCAN_FILE", tmp_path / "explorer_autoscan.json")
    monkeypatch.setattr(S.SC, "HOME", tmp_path)
    monkeypatch.setattr(S.SC, "DATA", tmp_path / "data")
    monkeypatch.setattr(S.SC, "DAEMON_PORT", 1)   # демон off — детермінований py-фолбек
    S.ST_JOBS.clear()
    return d


@pytest.fixture()
def client(monkeypatch, roots):
    monkeypatch.setattr(S, "session_ok", lambda req: True)
    monkeypatch.setattr(S, "set_ip", lambda req: None)
    monkeypatch.setattr(S, "ollama_api", lambda *a, **k: {"models": [
        {"name": "llama3.2:1b", "size": 1321098329, "modified_at": "2026-11-28T13:43:00Z"}]})
    app = FastAPI()
    app.include_router(S.router)
    return TestClient(app)


class TestRoots:
    def test_default_root_created(self, roots):
        rr = S._roots_raw()
        assert len(rr) == 1
        assert rr[0]["name"] == "gguf" and rr[0]["path"] == str(roots)
        assert rr[0]["kind"] == "weights"
        assert S.ROOTS_FILE.is_file()

    def test_add_creates_dir(self, logged, tmp_path):
        newp = tmp_path / "models" / "deep"
        r = logged.post("/storage/root-add", data={"path": str(newp), "name": ""},
                        follow_redirects=False)
        assert r.status_code == 303
        assert newp.is_dir()
        assert any(Path(x["path"]) == newp for x in S._roots_raw())

    def test_add_dedups(self, logged, tmp_path):
        logged.post("/storage/root-add", data={"path": str(tmp_path / "x"), "name": ""})
        logged.post("/storage/root-add", data={"path": str(tmp_path / "x"), "name": "again"})
        assert sum(1 for r in S._roots_raw() if Path(r["path"]) == tmp_path / "x") == 1

    def test_del_keeps_last(self, logged, roots):
        logged.post("/storage/root-del", data={"path": str(roots)})
        assert len(S._roots_raw()) == 1


def _mk_app():
    app = FastAPI()
    app.include_router(S.router)
    return app


@pytest.fixture()
def logged(monkeypatch, roots):
    monkeypatch.setattr(S, "session_ok", lambda req: True)
    monkeypatch.setattr(S, "set_ip", lambda req: None)
    monkeypatch.setattr(S, "ollama_api", lambda *a, **k: {"models": []})
    return TestClient(_mk_app())


class TestResolveDir:
    def test_fallback_root(self, roots):
        assert S._resolve_dir("") == roots.resolve()
        assert S._resolve_dir("/nonexistent/xx") == roots.resolve()

    def test_subdir_ok(self, roots):
        sub = roots / "sub"
        sub.mkdir()
        assert S._resolve_dir(str(sub)) == sub.resolve()

    def test_outside_roots_ok(self, roots, tmp_path):
        # повний доступ до ФС: будь-яка існуюча тека відкривається
        other = tmp_path / "other"
        other.mkdir()
        assert S._resolve_dir(str(other)) == other.resolve()


class TestSearch:
    def test_local_search_case_insensitive(self, roots):
        (roots / "Qwen4-Q4_K_M.gguf").write_bytes(b"x")
        (roots / "notes.txt").write_bytes(b"x")
        got = S._search_local("qwen")
        assert [g["path"].name for g in got] == ["Qwen4-Q4_K_M.gguf"]

    def test_local_search_nested(self, roots):
        sub = roots / "a" / "b"
        sub.mkdir(parents=True)
        (sub / "deep.gguf").write_bytes(b"x")
        assert S._search_local("deep")[0]["path"] == sub / "deep.gguf"

    def test_empty_query(self, roots):
        assert S._search_local("") == []


class TestHf:
    def test_search_parses(self, monkeypatch):
        monkeypatch.setattr(S, "_hf_json", lambda u: [{"modelId": "a/b", "downloads": 5, "likes": 2}])
        assert S._hf_search("qwen")[0]["modelId"] == "a/b"

    def test_files_filters_gguf(self, monkeypatch):
        monkeypatch.setattr(S, "_hf_json", lambda u: [
            {"type": "file", "path": "m/Q4.gguf", "size": 10},
            {"type": "file", "path": "README.md", "size": 1},
            {"type": "directory", "path": "split", "size": 0}])
        files = S._hf_files("a/b")
        assert len(files) == 1 and files[0]["path"] == "m/Q4.gguf"

    def test_url_build(self):
        assert S._hf_url("a/b", "x y.gguf").endswith("a/b/resolve/main/x%20y.gguf")


class TestDlWorker:
    def test_download_to_dest(self, roots, monkeypatch):
        monkeypatch.setattr(S, "_urlopen", lambda req, timeout=0: FakeResp(b"GGUF" * 50, 200))
        jid = S._new_job("m.gguf")
        S._dl_worker(jid, "https://ex/m.gguf", roots, "m.gguf")
        assert S.ST_JOBS[jid]["status"] == "done"
        assert (roots / "m.gguf").read_bytes() == b"GGUF" * 50

    def test_error_removes_part(self, roots, monkeypatch):
        class Broken(FakeResp):
            def read(self, n=-1):
                raise OSError("net down")
        monkeypatch.setattr(S, "_urlopen", lambda req, timeout=0: Broken(b"", None))
        jid = S._new_job("b.gguf")
        S._dl_worker(jid, "https://ex/b.gguf", roots, "b.gguf")
        assert S.ST_JOBS[jid]["status"] == "error"
        assert not (roots / "b.gguf.part").exists()

    def test_too_big(self, roots, monkeypatch):
        monkeypatch.setattr(S, "GGUF_MAX", 10)
        monkeypatch.setattr(S, "_urlopen", lambda req, timeout=0: FakeResp(b"x" * 50, 50))
        jid = S._new_job("big.gguf")
        S._dl_worker(jid, "https://ex/big.gguf", roots, "big.gguf")
        assert S.ST_JOBS[jid]["status"] == "error"
        assert not (roots / "big.gguf").exists()


class TestRoutes:
    def test_page_renders(self, logged, roots):
        t = logged.get("/storage").text
        assert "Кореневі теки" in t
        assert "/storage/download" in t
        assert "pollStorageJobs" in t
        assert "llama3.2:1b" in t or "Моделі Ollama" in t

    def test_download_route_to_dest(self, logged, roots, monkeypatch):
        monkeypatch.setattr(S, "_urlopen", lambda req, timeout=0: FakeResp(b"ab", 2))
        r = logged.post("/storage/download",
                        data={"url": "https://ex/m.gguf", "fname": "m.gguf", "dest": str(roots)},
                        follow_redirects=False)
        assert r.status_code == 303
        jid = next(iter(S.ST_JOBS))
        for _ in range(200):
            if S.ST_JOBS[jid]["status"] in ("done", "error"):
                break
            time.sleep(0.03)
        assert S.ST_JOBS[jid]["status"] == "done"
        assert (roots / "m.gguf").is_file()

    def test_download_bad_url(self, logged, roots):
        r = logged.post("/storage/download", data={"url": "ftp://x", "dest": str(roots)},
                        follow_redirects=False)
        assert "err=url" in r.headers["location"]

    def test_download_dedup(self, logged, roots):
        (roots / "old.gguf").write_bytes(b"x")
        r = logged.post("/storage/download",
                        data={"url": "https://ex/old.gguf", "dest": str(roots)},
                        follow_redirects=False)
        assert "err=exists" in r.headers["location"]

    def test_rename(self, logged, roots):
        (roots / "a.gguf").write_bytes(b"x")
        r = logged.post("/storage/rename",
                        data={"path": str(roots / "a.gguf"), "new": "b", "dir": str(roots)},
                        follow_redirects=False)
        assert r.status_code == 303
        assert (roots / "b.gguf").is_file() and not (roots / "a.gguf").exists()

    def test_rename_collision(self, logged, roots):
        (roots / "a.gguf").write_bytes(b"x")
        (roots / "b.gguf").write_bytes(b"y")
        r = logged.post("/storage/rename",
                        data={"path": str(roots / "a.gguf"), "new": "b.gguf", "dir": str(roots)},
                        follow_redirects=False)
        assert "err=exists" in r.headers["location"]

    def test_delete(self, logged, roots):
        (roots / "d.gguf").write_bytes(b"x")
        r = logged.post("/storage/delete",
                        data={"path": str(roots / "d.gguf"), "dir": str(roots)},
                        follow_redirects=False)
        assert r.status_code == 303
        assert not (roots / "d.gguf").exists()

    def test_newdir(self, logged, roots):
        r = logged.post("/storage/newdir", data={"name": "split files", "dir": str(roots)},
                        follow_redirects=False)
        assert r.status_code == 303 and "split_files" in r.headers["location"]
        assert (roots / "split_files").is_dir()

    def test_import_starts_job(self, logged, roots, monkeypatch):
        (roots / "m.gguf").write_bytes(b"x")
        monkeypatch.setattr(S, "_gguf_ollama_create", lambda *a, **k: True)
        r = logged.post("/storage/import",
                        data={"path": str(roots / "m.gguf"), "name": "test-model",
                              "dir": str(roots)},
                        follow_redirects=False)
        assert r.status_code == 303
        assert any(v["name"] == "test-model" for v in S.ST_JOBS.values())

    def test_import_bad_name(self, logged, roots):
        (roots / "m.gguf").write_bytes(b"x")
        r = logged.post("/storage/import",
                        data={"path": str(roots / "m.gguf"), "name": "", "dir": str(roots)},
                        follow_redirects=False)
        assert "err=name" in r.headers["location"]

    def test_jobs_json(self, logged):
        S.ST_JOBS["j1"] = {"name": "x.gguf", "status": "done", "done": 1,
                           "total": 1, "err": "", "t0": time.time()}
        d = logged.get("/storage/jobs").json()["jobs"]
        assert d["j1"]["name"] == "x.gguf" and "t0" not in d["j1"]

    def test_jobs_401(self, roots, monkeypatch):
        monkeypatch.setattr(S, "session_ok", lambda req: False)
        c = TestClient(_mk_app())
        assert c.get("/storage/jobs").status_code == 401


class TestExplorer:
    """Провідник: список всіх файлів, сортування, API дерева/коренів, автопошук."""

    def test_page_shows_explorer_and_found(self, logged, roots):
        t = logged.get("/storage").text
        assert "extree" in t and "Провідник" in t
        assert "Знайдено на диску" in t

    def test_page_lists_non_gguf(self, logged, roots):
        (roots / "notes.txt").write_bytes(b"x")
        (roots / "a.gguf").write_bytes(b"xx")
        t = logged.get(f"/storage?dir={roots}").text
        assert "notes.txt" in t and "txt" in t

    def test_page_sort_toggle(self, logged, roots):
        (roots / "a.gguf").write_bytes(b"xx")
        t = logged.get(f"/storage?dir={roots}&sort=size&desc=1").text
        assert "sort=size" in t and "&darr;" in t   # активна колонка зі стрілкою вниз

    def test_api_roots(self, logged, roots):
        d = logged.get("/storage/api/roots").json()
        assert isinstance(d["roots"], list)
        assert d["roots"][0]["kind"] == "weights"

    def test_api_tree(self, logged, roots):
        (roots / "sub").mkdir()
        d = logged.get(f"/storage/api/tree?path={roots}").json()
        assert any(x["name"] == "sub" for x in d["dirs"])

    def test_api_tree_401(self, roots, monkeypatch):
        monkeypatch.setattr(S, "session_ok", lambda req: False)
        c = TestClient(_mk_app())
        assert c.get("/storage/api/tree").status_code == 401

    def test_root_add_kind_auto(self, logged, tmp_path):
        p = tmp_path / "auto-models"
        r = logged.post("/storage/root-add",
                        data={"path": str(p), "name": "am", "kind": "auto"},
                        follow_redirects=False)
        assert r.status_code == 303
        rr = S._roots_raw()
        assert any(x["path"] == str(p) and x["kind"] == "auto" for x in rr)

    def test_autoscan_registers_model_dir(self, logged, roots, tmp_path, monkeypatch):
        md = tmp_path / "models"
        md.mkdir()
        (md / "m1.gguf").write_bytes(b"x" * 2048)
        (md / "m2.gguf").write_bytes(b"x" * 2048)
        monkeypatch.setattr(S.SC, "_MIN_TOTAL", 100)   # 2 файли >= 100 Б — qualifies
        r = logged.post("/storage/autoscan", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/storage"
        rr = S._roots_raw()
        assert any(x["kind"] == "auto" and Path(x["path"]) == md for x in rr)
