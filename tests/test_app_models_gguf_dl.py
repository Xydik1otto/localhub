#!/usr/bin/env python3
"""Тести app_models: завантаження .gguf за URL — фонова задача (_dl_worker),
роут /models/download-gguf, злиття джобів у /models/jobs і форма на сторінці."""
import io
import sys
import time
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import app_models as M  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


class FakeResp:
    """Міні-HTTP-відповідь: BytesIO + заголовки + контекст-менеджер."""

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
def gguf_dir(tmp_path, monkeypatch):
    d = tmp_path / "gguf"
    d.mkdir()
    monkeypatch.setattr(M, "GGUF_DIR", d)
    return d


@pytest.fixture()
def client(monkeypatch, gguf_dir):
    monkeypatch.setattr(M, "session_ok", lambda req: True)
    monkeypatch.setattr(M, "set_ip", lambda req: None)
    monkeypatch.setattr(M, "ollama_api", lambda *a, **k: {"models": []})
    M.DL_JOBS.clear()
    M.pull_jobs.clear()
    app = FastAPI()
    app.include_router(M.router)
    return TestClient(app)


def _mk_job(name):
    return {"name": name, "status": "x", "done": 0,
            "total": 0, "err": "", "t0": time.time()}


class TestDlWorker:
    def test_download_writes_file(self, gguf_dir, monkeypatch):
        monkeypatch.setattr(M, "_urlopen",
                            lambda req, timeout=0: FakeResp(b"GGUF" * 100, 400))
        M.DL_JOBS["j1"] = _mk_job("m.gguf")
        M._dl_worker("j1", "https://ex/m.gguf", "m.gguf")
        job = M.DL_JOBS["j1"]
        assert job["status"] == "done"
        assert job["done"] == 400 and job["total"] == 400
        assert (gguf_dir / "m.gguf").read_bytes() == b"GGUF" * 100
        assert not (gguf_dir / "m.gguf.part").exists()

    def test_download_error_removes_part(self, gguf_dir, monkeypatch):
        class Broken(FakeResp):
            def read(self, n=-1):
                raise OSError("net down")

        monkeypatch.setattr(M, "_urlopen", lambda req, timeout=0: Broken(b"", None))
        M.DL_JOBS["j2"] = _mk_job("b.gguf")
        M._dl_worker("j2", "https://ex/b.gguf", "b.gguf")
        assert M.DL_JOBS["j2"]["status"] == "error"
        assert "net down" in M.DL_JOBS["j2"]["err"]
        assert not (gguf_dir / "b.gguf").exists()
        assert not (gguf_dir / "b.gguf.part").exists()

    def test_too_big_rejected_before_write(self, gguf_dir, monkeypatch):
        monkeypatch.setattr(M, "GGUF_MAX", 10)
        monkeypatch.setattr(M, "_urlopen",
                            lambda req, timeout=0: FakeResp(b"x" * 50, 50))
        M.DL_JOBS["j3"] = _mk_job("big.gguf")
        M._dl_worker("j3", "https://ex/big.gguf", "big.gguf")
        job = M.DL_JOBS["j3"]
        assert job["status"] == "error" and job["err"]
        assert not (gguf_dir / "big.gguf").exists()

    def test_no_content_length_ok(self, gguf_dir, monkeypatch):
        monkeypatch.setattr(M, "_urlopen",
                            lambda req, timeout=0: FakeResp(b"abc", None))
        M.DL_JOBS["j4"] = _mk_job("n.gguf")
        M._dl_worker("j4", "https://ex/n.gguf", "n.gguf")
        job = M.DL_JOBS["j4"]
        assert job["status"] == "done" and job["done"] == 3 and job["total"] == 0

    def test_missing_job_noop(self, gguf_dir):
        M._dl_worker("nope", "https://ex/x.gguf", "x.gguf")   # не падає


class TestDownloadRoute:
    def test_start_job_completes(self, client, gguf_dir, monkeypatch):
        monkeypatch.setattr(M, "_urlopen",
                            lambda req, timeout=0: FakeResp(b"ab", 2))
        r = client.post("/models/download-gguf",
                        data={"url": "https://ex/m.gguf", "filename": "m.gguf"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/models"
        jid = next(iter(M.DL_JOBS))
        for _ in range(200):
            if M.DL_JOBS[jid]["status"] in ("done", "error"):
                break
            time.sleep(0.03)
        assert M.DL_JOBS[jid]["status"] == "done"
        assert (gguf_dir / "m.gguf").is_file()

    def test_name_derived_from_url(self, client, monkeypatch):
        monkeypatch.setattr(M, "_urlopen",
                            lambda req, timeout=0: FakeResp(b"", 0))
        client.post("/models/download-gguf",
                    data={"url": "https://hf.co/x/Q4_K_M.gguf?dl=1",
                          "filename": ""},
                    follow_redirects=False)
        assert any(v["name"] == "Q4_K_M.gguf" for v in M.DL_JOBS.values())

    def test_bad_url_rejected(self, client):
        r = client.post("/models/download-gguf", data={"url": "ftp://x/m.gguf"},
                        follow_redirects=False)
        assert "err=dl_url" in r.headers["location"]
        assert not M.DL_JOBS

    def test_existing_file_rejected(self, client, gguf_dir):
        (gguf_dir / "old.gguf").write_bytes(b"x")
        r = client.post("/models/download-gguf",
                        data={"url": "https://ex/old.gguf", "filename": ""},
                        follow_redirects=False)
        assert "err=dl_exists" in r.headers["location"]
        assert not M.DL_JOBS

    def test_part_file_blocks_duplicate(self, client, gguf_dir):
        (gguf_dir / "wip.gguf.part").write_bytes(b"x")
        r = client.post("/models/download-gguf",
                        data={"url": "https://ex/wip.gguf", "filename": ""},
                        follow_redirects=False)
        assert "err=dl_exists" in r.headers["location"]

    def test_jobs_endpoint_merged(self, client):
        M.DL_JOBS["dl1"] = _mk_job("z.gguf")
        M.DL_JOBS["dl1"]["status"] = "done"
        M.pull_jobs["p1"] = _mk_job("q")
        d = client.get("/models/jobs").json()["jobs"]
        assert "dl1" in d and "p1" in d
        assert d["dl1"]["name"] == "z.gguf"

    def test_page_has_download_form(self, client):
        t = client.get("/models").text
        assert "/models/download-gguf" in t
        assert "name='url'" in t
        assert "Завантажити ваги за URL" in t