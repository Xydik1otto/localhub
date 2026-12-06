#!/usr/bin/env python3
"""Тести app_forge («Коваль»): збірка Modelfile (_assemble/_q), clamp-и,
few-shot приклади з датасетів, рендер сторінки, попередній перегляд, фоновий
ollama create (_forge_worker + задачі), видалення моделі, передзаповнення
форми редагування та i18n-повнота ключів forge.*."""
import json
import sys
import time
import types
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import i18n  # noqa: E402
import app_forge as F  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

LANGS = set(i18n.SUPPORTED)


class FakeProc:
    def __init__(self, rc=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


@pytest.fixture()
def forge_state(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "STATE_FILE", tmp_path / "forge_models.json")
    return tmp_path


@pytest.fixture()
def datasets_dir(tmp_path, monkeypatch):
    d = tmp_path / "ds"
    d.mkdir()
    lines = [json.dumps({"instruction": "u1", "output": "a1"}),
             json.dumps({"instruction": "u2", "output": "a2"}),
             json.dumps({"instruction": "u3", "output": "a3"})]
    (d / "demo.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setattr(F, "DATASETS_DIR", d)
    return d


@pytest.fixture()
def ollama_calls():
    return []


@pytest.fixture()
def client(monkeypatch, forge_state, datasets_dir, ollama_calls):
    monkeypatch.setattr(F, "session_ok", lambda req: True)
    monkeypatch.setattr(F, "set_ip", lambda req: None)

    def fake_api(path, method="GET", body=None, timeout=8):
        ollama_calls.append((path, method, body))
        return {"models": [{"name": "qwen4:35b", "size": 36 * 2**30,
                            "details": {"family": "qwen4",
                                        "parameter_size": "35B"}}]}

    monkeypatch.setattr(F, "ollama_api", fake_api)

    def fake_run(cmd, **kw):
        ollama_calls.append(("RUN", cmd))
        return FakeProc(0)

    monkeypatch.setattr(F, "subprocess",
                        types.SimpleNamespace(run=fake_run, timeout=3600))
    app = FastAPI()
    app.include_router(F.router)
    return TestClient(app)


def _wait_jobs(job_ids, timeout=5.0):
    """Чекати, поки всі вказані задачі стануть done/error; повернути {jid: job}."""
    deadline = time.time() + timeout
    out = {}
    while time.time() < deadline:
        with F.FORGE_LOCK:
            snap = {jid: dict(F.FORGE_JOBS[jid]) for jid in job_ids
                    if jid in F.FORGE_JOBS}
        out = snap
        if snap and all(j["status"] in ("done", "error") for j in snap.values()):
            return out
        time.sleep(0.02)
    return out


def _job_ids_before():
    with F.FORGE_LOCK:
        return set(F.FORGE_JOBS)


def _new_ids(before):
    with F.FORGE_LOCK:
        return [j for j in F.FORGE_JOBS if j not in before]


class TestAssemble:
    def test_basic_from_only(self):
        assert F._assemble("llama3:8b", "", [], None, "") == "FROM llama3:8b"

    def test_full_modelfile(self):
        mf = F._assemble("base1", "Система.", [("u1", "a1"), ("u2", "a2")],
                         0.35, "chatml")
        lines = mf.splitlines()
        assert lines[0] == "FROM base1"
        assert lines[1] == 'TEMPLATE """chatml"""'
        assert lines[2] == 'SYSTEM """Система."""'
        assert lines[3:7] == ['MESSAGE user """u1"""', 'MESSAGE assistant """a1"""',
                              'MESSAGE user """u2"""', 'MESSAGE assistant """a2"""']
        assert lines[7] == "PARAMETERS temperature 0.35"

    def test_triple_quotes_replaced(self):
        mf = F._assemble("b", 'a"""b', [], None, "")
        assert "a'''b" in mf

    def test_bad_temperature_skipped(self):
        assert "PARAMETERS" not in F._assemble("b", "s", [("u", "a")], "abc", "")

    def test_temperature_rounded(self):
        assert "temperature 0.7" in F._assemble("b", "", [], 0.704, "")

    def test_q_wraps(self):
        assert F._q("x") == '"""x"""'


class TestClamp:
    def test_count(self):
        assert F._clamp_count("99") == F.FORGE_EX_MAX
        assert F._clamp_count("0") == 1
        assert F._clamp_count("abc") == 12
        assert F._clamp_count(None) == 12
        assert F._clamp_count("8") == 8

    def test_temperature(self):
        assert F._clamp_temp("5") == 2.0
        assert F._clamp_temp("-1") == 0.0
        assert F._clamp_temp("x") == 0.7
        assert F._clamp_temp(0.337) == 0.34


class TestForgeExamples:
    def test_from_dataset(self, datasets_dir):
        ex = F._forge_examples("demo.jsonl", 4)
        assert ex == [("u1", "a1"), ("u2", "a2"), ("u3", "a3")]

    def test_count_limit(self, datasets_dir):
        assert len(F._forge_examples("demo.jsonl", 2)) == 2

    def test_name_without_ext(self, datasets_dir):
        assert len(F._forge_examples("demo", 4)) == 3

    def test_missing_and_empty(self, datasets_dir):
        assert F._forge_examples("", 4) == []
        assert F._forge_examples("nope.jsonl", 4) == []


class TestRoutes:
    def test_page_renders(self, client):
        r = client.get("/forge")
        assert r.status_code == 200
        body = r.text
        assert "action='/forge/create'" in body
        assert "qwen4:35b" in body            # базова модель у select
        assert "pollForgeJobs" in body        # поллер задач
        assert "fetch('/forge/jobs')" in body

    def test_preview(self, client):
        r = client.post("/forge/preview", data={
            "name": "m1", "base": "qwen4:35b", "system": "Система X.",
            "dataset": "demo.jsonl", "count": "8",
            "temperature": "0.4", "template": ""})
        assert r.status_code == 200
        assert "FROM qwen4:35b" in r.text
        assert "MESSAGE user" in r.text and "MESSAGE assistant" in r.text
        assert "SYSTEM" in r.text and "Система X." in r.text
        assert "PARAMETERS temperature 0.4" in r.text

    def test_create_success(self, client, forge_state, ollama_calls):
        before = _job_ids_before()
        r = client.post("/forge/create", data={
            "name": "robot-ua", "base": "qwen4:35b", "system": "S",
            "dataset": "demo.jsonl", "count": "12",
            "temperature": "0.7", "template": ""}, follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/forge?ok=created"
        jobs = _wait_jobs(_new_ids(before))
        assert jobs and all(j["status"] == "done" for j in jobs.values())
        # стан записано
        st = F._state()
        assert "robot-ua" in st and st["robot-ua"]["base"] == "qwen4:35b"
        # модуль-файл прибрано
        assert not list(forge_state.glob("modelfile_forge_*.tmp"))
        # ollama create викликано
        assert any(c[0] == "RUN" and "create" in c[1][1] for c in ollama_calls)

    def test_create_bad_name(self, client, forge_state):
        r = client.post("/forge/create", data={
            "name": "bad name!", "base": "qwen4:35b"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/forge?err=name"
        assert F._state() == {}

    def test_create_no_base(self, client):
        r = client.post("/forge/create", data={
            "name": "m", "base": ""}, follow_redirects=False)
        assert r.headers["location"] == "/forge?err=base"

    def test_create_failure_job(self, client, forge_state, monkeypatch):
        def bad_run(cmd, **kw):
            return FakeProc(1, "", "boom: disk full")
        monkeypatch.setattr(F, "subprocess",
                            types.SimpleNamespace(run=bad_run, timeout=3600))
        before = _job_ids_before()
        client.post("/forge/create", data={
            "name": "bad-model", "base": "b", "system": ""})
        jobs = _wait_jobs(_new_ids(before))
        assert jobs and all(j["status"] == "error" for j in jobs.values())
        assert any("boom" in j["err"] for j in jobs.values())
        # запис у стані лишається — конфіг можна виправити
        assert "bad-model" in F._state()

    def test_delete(self, client, forge_state, ollama_calls):
        st = {"rm-me": {"base": "b"}, "keep": {"base": "b2"}}
        F._save_state(st)
        r = client.post("/forge/delete", data={"name": "rm-me"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/forge"
        assert ("DELETE", {"model": "rm-me"}) in [
            (c[1], c[2]) for c in ollama_calls if c[0] == "/api/delete"]
        assert F._state() == {"keep": {"base": "b2"}}

    def test_jobs_json(self, client):
        r = client.get("/forge/jobs")
        assert r.status_code == 200
        assert "jobs" in r.json()

    def test_jobs_unauth(self, monkeypatch, client):
        monkeypatch.setattr(F, "session_ok", lambda req: False)
        r = client.get("/forge/jobs")
        assert r.status_code == 401 and r.json() == {"jobs": {}}

    def test_edit_prefill(self, client, forge_state):
        F._save_state({"robot-ua": {"base": "qwen4:35b", "system": "Такий-ось системний.",
                                    "dataset": "demo.jsonl", "count": 8,
                                    "temperature": 0.55, "template": "chatml",
                                    "t0": "now"}})
        r = client.get("/forge", params={"edit": "robot-ua"})
        assert r.status_code == 200
        assert "Такий-ось системний." in r.text
        assert "value='robot-ua'" in r.text
        assert "'TEMPLATE \"\"\"chatml\"\"\"'" not in r.text  # preview не тут
        # selected для збереженої базової
        assert "value='qwen4:35b' selected" in r.text


class TestHelpers:
    def test_note_created(self):
        note = F._note("created", "")
        assert "ok" not in note.split("<div")[0] or "created" not in note
        assert F._i18n.tr("forge.ok_created")[:10] in note

    def test_note_unknown_ok_empty(self):
        assert F._note("nope", "") == ""

    def test_note_err(self):
        note = F._note("", "name")
        assert F._i18n.tr("forge.err_name") in note

    def test_datetime_now_iso(self):
        s = F.datetime_now()
        assert "T" in s and ("+" in s or "Z" in s)


class TestI18n:
    def test_all_forge_keys_full(self):
        known = ["subtitle", "h2_new", "edit_hint", "lbl_name", "lbl_base",
                 "lbl_system", "lbl_dataset", "lbl_count", "lbl_temperature",
                 "lbl_template", "ph_name", "ph_system", "ph_template",
                 "btn_preview", "btn_create", "preview_h", "h2_list",
                 "th_name", "th_size", "th_family", "th_actions", "btn_edit",
                 "badge_forged", "empty_forge", "note_slow", "err_name",
                 "err_base", "ok_created", "confirm_delete", "job_starting",
                 "opt_no_models", "opt_no_datasets", "opt_ex",
                 "lbl_examples_temp"]
        for k in known:
            entry = F._i18n.T.get("forge." + k)
            assert entry is not None, f"forge.{k} не зареєстрований"
            assert set(entry) == LANGS, f"forge.{k}: бракує мов {LANGS - set(entry)}"