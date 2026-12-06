#!/usr/bin/env python3
"""Тести app_qwen: стан панелі, інструменти, ReAct-петля (_run_agent),
фрагменти майстра підключення, i18n-повнота і рендер/форми сторінки."""
import json
import sys
import threading
import time
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import i18n  # noqa: E402
import app_qwen as Q  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

LANGS = i18n.SUPPORTED


@pytest.fixture()
def state_files(tmp_path, monkeypatch):
    monkeypatch.setattr(Q, "STATE_FILE", tmp_path / "qwen_agent.json")
    monkeypatch.setattr(Q, "RUNS_FILE", tmp_path / "qwen_runs.jsonl")
    return tmp_path


@pytest.fixture()
def client(monkeypatch, state_files):
    monkeypatch.setattr(Q, "session_ok", lambda req: True)
    monkeypatch.setattr(Q, "set_ip", lambda req: None)
    monkeypatch.setattr(Q, "ollama_models_cached",
                        lambda ttl=10: {"models": [{"name": "qwen4:35b"}]})
    monkeypatch.setattr(Q, "ollama_api",
                        lambda path, method="GET", body=None, timeout=8:
                        {"version": "0.40.21"})
    monkeypatch.setattr(Q, "gw_running", lambda: False)
    monkeypatch.setattr(Q, "load_keys", lambda: {"keys": []})
    monkeypatch.setattr(Q, "tcp_up_cached", lambda *a, **k: True)
    app = FastAPI()
    app.include_router(Q.router)
    return TestClient(app)


class TestState:
    def test_defaults(self, state_files):
        st = Q._state()
        assert st["model"] == "" and st["prompt"] == "" and st["keys"] == {}

    def test_keys_roundtrip(self, state_files):
        st = Q._state()
        st["keys"]["gnews"] = "tok123"
        Q._save_state(st)
        assert Q._state()["keys"]["gnews"] == "tok123"

    def test_runs_append(self, state_files):
        Q._append_run({"t": "x", "q": "a", "a": "b", "steps": 0})
        Q._append_run({"t": "y", "q": "c", "a": "d", "steps": 1})
        runs = Q._runs()
        assert len(runs) == 2 and runs[0]["q"] == "c"   # newest first


class TestTools:
    def test_now(self):
        out = Q._exec_tool("now", {})
        assert out and "-" in out

    def test_shell(self):
        assert "hi" in Q._exec_tool("shell", {"cmd": "echo hi"})

    def test_shell_no_cmd(self):
        assert Q._exec_tool("shell", {}) == "no cmd"

    def test_unknown(self):
        assert "unknown" in Q._exec_tool("nope", {})

    def test_tool_schema_shape(self):
        for t in Q.TOOLS:
            assert t["schema"]["type"] == "object"
            assert t["id"] in Q._EXEC


class TestAgentLoop:
    def test_final_answer(self, monkeypatch):
        monkeypatch.setattr(Q, "ollama_api",
                            lambda *a, **k: {"message": {"content": "42"}})
        answer, trace, err = Q._run_agent("m", "p", "s", [])
        assert (answer, err) == ("42", "") and trace == []

    def test_tool_then_answer(self, monkeypatch):
        calls = {"n": 0}

        def fake(path, method="GET", body=None, timeout=8):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"message": {"content": "",
                                    "tool_calls": [{"function": {
                                        "name": "now", "arguments": {}}}]}}
            return {"message": {"content": "done"}}

        monkeypatch.setattr(Q, "ollama_api", fake)
        answer, trace, err = Q._run_agent("m", "p", "s", ["now"])
        assert err == "" and answer == "done" and len(trace) == 1
        assert trace[0]["tool"] == "now"

    def test_string_arguments(self, monkeypatch):
        calls = {"n": 0}

        def fake(path, method="GET", body=None, timeout=8):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"message": {"content": "",
                                    "tool_calls": [{"function": {
                                        "name": "now", "arguments": "{}"}}]}}
            return {"message": {"content": "ok"}}

        monkeypatch.setattr(Q, "ollama_api", fake)
        answer, trace, err = Q._run_agent("m", "p", "s", ["now"])
        assert err == "" and answer == "ok" and len(trace) == 1

    def test_ollama_down(self, monkeypatch):
        monkeypatch.setattr(Q, "ollama_api", lambda *a, **k: None)
        answer, trace, err = Q._run_agent("m", "p", "s", [])
        assert err == "ollama" and answer == ""

    def test_steps_exhausted(self, monkeypatch):
        monkeypatch.setattr(Q, "ollama_api",
                            lambda *a, **k: {"message": {
                                "content": "",
                                "tool_calls": [{"function": {
                                    "name": "now", "arguments": {}}}]}})
        answer, trace, err = Q._run_agent("m", "p", "s", ["now"])
        assert err == "steps" and len(trace) == Q.MAX_STEPS


class TestSnippets:
    def test_contents(self):
        snips = dict(Q._snippets("qwen4:35b", "lh-abc"))
        assert f"qwen4:35b" in snips["curl"] and "Bearer lh-abc" in snips["curl"]
        assert "lh-abc" in snips["python"] and "/v1" in snips["python"]
        assert "localhub" in snips["codex"] and "LOCALHUB_API_KEY" in snips["codex"]
        assert "ANTHROPIC_AUTH_TOKEN=lh-abc" in snips["claude"]
        assert "claude --model" in snips["claude"]

    def test_placeholder_without_key(self):
        snips = dict(Q._snippets("", ""))
        assert "lh-..." in snips["curl"] and "(model)" in snips["curl"]


class TestI18n:
    def test_keys_complete(self):
        keys = [k for k in i18n.T if k.startswith("qwen.")]
        assert len(keys) >= 40, f"мало ключів qwen.*: {len(keys)}"
        for k in keys:
            assert set(i18n.T[k]) == set(LANGS), f"{k}: не всі 10 мов"
            for l in LANGS:
                assert (i18n.T[k][l] or "").strip(), f"{k}[{l}]: порожньо"

    def test_nav_key(self):
        assert "nav.qwen" in i18n.T
        assert set(i18n.T["nav.qwen"]) == set(LANGS)


class TestRoutes:
    def test_page_renders(self, client):
        r = client.get("/qwen")
        assert r.status_code == 200
        assert "qwen4:35b" in r.text        # модель у селекті
        assert "Qwen" in r.text             # nav-мітка

    def test_model_post(self, client):
        r = client.post("/qwen/model", data={"model": "qwen4:35b"},
                        follow_redirects=False)
        assert r.status_code == 303
        assert Q._state()["model"] == "qwen4:35b"

    def test_prompt_post(self, client):
        r = client.post("/qwen/prompt", data={"prompt": "тест"},
                        follow_redirects=False)
        assert r.status_code == 303
        assert Q._state()["prompt"] == "тест"

    def test_key_add_sanitizes_name(self, client):
        r = client.post("/qwen/key/add", data={"kname": "My Key!", "kvalue": "v12345"},
                        follow_redirects=False)
        assert r.status_code == 303
        assert Q._state()["keys"] == {"my-key": "v12345"}

    def test_key_add_bad_name(self, client):
        client.post("/qwen/key/add", data={"kname": "!!!", "kvalue": "v"})
        assert Q._state()["keys"] == {}

    def test_key_del(self, client):
        client.post("/qwen/key/add", data={"kname": "gnews", "kvalue": "v"})
        client.post("/qwen/key/del", data={"kname": "gnews"})
        assert Q._state()["keys"] == {}

    def test_run_no_prompt(self, client):
        r = client.post("/qwen/run", data={"prompt": "", "model": "m"},
                        follow_redirects=False)
        assert r.status_code == 303 and "no_prompt" in r.headers["location"]

    def test_run_no_model(self, client):
        r = client.post("/qwen/run", data={"prompt": "x"}, follow_redirects=False)
        assert r.status_code == 303 and "no_model" in r.headers["location"]

    def test_run_renders_result(self, client, monkeypatch):
        monkeypatch.setattr(Q, "ollama_api",
                            lambda *a, **k: {"message": {"content": "ok"}})
        r = client.post("/qwen/run",
                        data={"prompt": "x", "model": "m", "tools": ["now"]},
                        follow_redirects=False)
        assert r.status_code == 200
        assert "ok" in r.text
        runs = Q._runs()
        assert len(runs) == 1 and runs[0]["a"] == "ok"

    def test_run_ollama_down(self, client, monkeypatch):
        monkeypatch.setattr(Q, "ollama_api", lambda *a, **k: None)
        r = client.post("/qwen/run", data={"prompt": "x", "model": "m"},
                        follow_redirects=False)
        assert r.status_code == 303 and "err=ollama" in r.headers["location"]
        assert Q._runs() == []

    def test_key_add_duplicate_overwrites(self, client):
        client.post("/qwen/key/add", data={"kname": "gnews", "kvalue": "v1"})
        r = client.post("/qwen/key/add", data={"kname": "gnews", "kvalue": "v2"},
                        follow_redirects=False)
        assert r.status_code == 303 and "ok=key_saved" in r.headers["location"]
        assert Q._state()["keys"] == {"gnews": "v2"}      # перезапис, не дубль

    def test_key_add_long_name_truncated(self, client):
        client.post("/qwen/key/add", data={"kname": "k" * 60, "kvalue": "v"})
        assert list(Q._state()["keys"]) == ["k" * 40]      # [:40]

    def test_key_add_long_value_truncated(self, client):
        client.post("/qwen/key/add", data={"kname": "svc", "kvalue": "v" * 300})
        assert len(Q._state()["keys"]["svc"]) == 200       # [:200]

    def test_run_filters_unknown_tools(self, client, monkeypatch):
        seen = {}
        real = Q._run_agent

        def spy(model, prompt, sys_prompt, enabled):
            seen["enabled"] = enabled
            return real(model, prompt, sys_prompt, enabled)

        monkeypatch.setattr(Q, "_run_agent", spy)
        monkeypatch.setattr(Q, "ollama_api",
                            lambda *a, **k: {"message": {"content": "ok"}})
        r = client.post("/qwen/run",
                        data={"prompt": "x", "model": "m",
                              "tools": ["now", "nope", "shell"]},
                        follow_redirects=False)
        assert r.status_code == 200
        assert seen["enabled"] == ["now", "shell"]         # "nope" відфільтровано _EXEC


# ================= мережеві інструменти (без мережі) =================
class _FakeUrlopen:
    """Фейк urllib.request.urlopen: повертає задані байти або кидає задане виключення."""

    def __init__(self, data=b"", exc=None):
        self.data = data
        self.exc = exc
        self.urls = []

    def __call__(self, req, timeout=None):
        self.urls.append(getattr(req, "full_url", str(req)))
        if self.exc is not None:
            raise self.exc
        outer = self

        class _R:
            def read(self, n=-1):
                return outer.data

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return _R()


class TestNetTools:
    def test_http_get_adds_scheme(self, monkeypatch):
        fake = _FakeUrlopen(b"hello page")
        monkeypatch.setattr(Q.urllib.request, "urlopen", fake)
        out = Q._exec_tool("http_get", {"url": "example.com/x"})
        assert out == "hello page"
        assert fake.urls == ["https://example.com/x"]      # автоматичний https-префікс

    def test_http_get_truncates_to_limit(self, monkeypatch):
        monkeypatch.setattr(Q.urllib.request, "urlopen",
                            _FakeUrlopen(("x" * 10000).encode()))
        assert len(Q._exec_tool("http_get", {"url": "https://e.com"})) == 4000

    def test_http_get_url_error(self, monkeypatch):
        import urllib.error
        monkeypatch.setattr(Q.urllib.request, "urlopen",
                            _FakeUrlopen(exc=urllib.error.URLError("down")))
        out = Q._exec_tool("http_get", {"url": "https://e.com"})
        assert out.startswith("error:") and "down" in out   # зрозуміле повідомлення, не виняток нагору

    def test_http_get_timeout(self, monkeypatch):
        monkeypatch.setattr(Q.urllib.request, "urlopen",
                            _FakeUrlopen(exc=TimeoutError("t/o")))
        assert "error:" in Q._exec_tool("http_get", {"url": "https://e.com"})

    def test_web_search_parses_ddg(self, monkeypatch):
        payload = json.dumps({
            "AbstractText": "ABSTRACT",
            "RelatedTopics": [{"Text": "T1"},
                              [{"Text": "T2"}, {"Text": "T3"}],
                              {"no_text": 1}],
        }).encode()
        fake = _FakeUrlopen(payload)
        monkeypatch.setattr(Q.urllib.request, "urlopen", fake)
        out = Q._exec_tool("web_search", {"q": "a b"})
        assert "ABSTRACT" in out and "T1" in out
        assert "T2" in out and "T3" in out                  # вкладений список
        assert "q=a%20b" in fake.urls[0]

    def test_web_search_no_results(self, monkeypatch):
        monkeypatch.setattr(Q.urllib.request, "urlopen", _FakeUrlopen(b"{}"))
        assert Q._exec_tool("web_search", {"q": "x"}) == "no results"

    def test_web_search_bad_json(self, monkeypatch):
        monkeypatch.setattr(Q.urllib.request, "urlopen", _FakeUrlopen(b"<html>"))
        assert "error:" in Q._exec_tool("web_search", {"q": "x"})

    def test_weather_parses(self, monkeypatch):
        payload = json.dumps({"current_condition": [{
            "localObsDateTime": "2026-01-01 12:00", "temp_C": "5",
            "FeelsLikeC": "2", "windspeedKmph": "10",
            "weatherDesc": [{"value": "Sunny"}]}]}).encode()
        fake = _FakeUrlopen(payload)
        monkeypatch.setattr(Q.urllib.request, "urlopen", fake)
        out = Q._exec_tool("weather", {"city": "Kyiv"})
        assert "5C" in out and "feels 2C" in out and "Sunny" in out
        assert "wttr.in/Kyiv" in fake.urls[0]

    def test_weather_empty_condition(self, monkeypatch):
        monkeypatch.setattr(Q.urllib.request, "urlopen",
                            _FakeUrlopen(b'{"current_condition": []}'))
        out = Q._exec_tool("weather", {"city": "Kyiv"})
        assert "?C" in out                                  # плейсхолдери, не падіння


# ============================== нотатки ?ok=/?err= ==============================
class TestNotes:
    def test_known_ok_note(self):
        note = Q._note_from_query({"ok": ["key_saved"]})
        assert "Ключ збережено." in note

    def test_unknown_ok_is_silent(self):
        assert Q._note_from_query({"ok": ["nosuch"]}) == ""

    def test_unknown_err_falls_back_to_code(self):
        note = Q._note_from_query({"err": ["weird_code"]})
        assert "weird_code" in note and "#f0d4d2" in note

    def test_ok_wins_over_err(self):
        note = Q._note_from_query({"ok": ["model"], "err": ["no_prompt"]})
        assert "Модель агента збережено." in note and "#f0d4d2" not in note

    def test_empty_query(self):
        assert Q._note_from_query({}) == ""

    def test_queryparams_full_code(self):
        # ФІКС M2: QueryParams.get() повертає str — береться ЦІЛИЙ код
        from starlette.datastructures import QueryParams
        note = Q._note_from_query(QueryParams("err=no_prompt"))
        assert note != "<p class='mut' style='color:#f0d4d2'>n</p>"   # не перший символ
        assert "#f0d4d2" in note
        assert "збережено" in Q._note_from_query(QueryParams("ok=model"))


# ============================== версія Ollama ==============================
class TestVersion:
    @pytest.mark.parametrize("ver,expect", [
        ("0.40.21", (0, 40, 21)),
        ("0.40", (0, 40)),
        ("0.39.9", (0, 39, 9)),
        ("1.2.3.4", (1, 2, 3)),      # беруться лише перші 3 частини
        ("0.40.21-rc1", (0, 40, 21)),  # rc-суфікс відрізається, версія реальна
        ("", ()),
        ("garbage", ()),
    ])
    def test_ver_tuple(self, ver, expect):
        assert Q._ver_tuple(ver) == expect

    def test_short_tuple_compares_old(self):
        assert Q._ver_tuple("0.40") < (0, 40, 21)
        assert Q._ver_tuple("0.40.21-rc1") == (0, 40, 21)   # rc НЕ «старіший» за реліз

    def test_old_ollama_warning_on_page(self, client, monkeypatch):
        monkeypatch.setattr(Q, "ollama_models_cached",
                            lambda ttl=10: {"models": [{"name": "qwen4:35b"}]})
        monkeypatch.setattr(Q, "ollama_api",
                            lambda path, method="GET", body=None, timeout=8:
                            {"version": "0.39.9"})
        r = client.get("/qwen")
        assert "оновіть Ollama" in r.text

    def test_new_ollama_no_warning(self, client):
        # фікстура client: version 0.40.21 + qwen-модель
        assert "оновіть Ollama" not in client.get("/qwen").text

    def test_no_version_no_warning(self, client, monkeypatch):
        monkeypatch.setattr(Q, "ollama_models_cached", lambda ttl=10: None)
        assert "оновіть Ollama" not in client.get("/qwen").text


class TestSelfImproveTools:
    def test_fetch_page_strips_html(self, monkeypatch):
        monkeypatch.setattr(
            Q, "_http_text",
            lambda url, timeout=20, limit=4000: "<p>Hello <b>world</b></p>")
        out = Q._tool_fetch({"url": "https://ex.com"})
        assert "Hello" in out and "world" in out and "<" not in out

    def test_fetch_page_guards(self, monkeypatch):
        monkeypatch.setattr(Q, "_http_text",
                            lambda url, timeout=20, limit=4000: "x" * 9000)
        assert len(Q._tool_fetch({"url": "https://ex.com"})) == 4000
        assert Q._tool_fetch({}) == "no url"
        assert Q._tool_fetch({"url": "http://ex.com"}) == "https only"

    def test_create_dataset(self, state_files, monkeypatch):
        monkeypatch.setattr(Q, "DATASETS_DIR", state_files)
        out = Q._tool_create_dataset({"name": "t 1", "content": "line1\nline2\n"})
        p = state_files / "t-1.jsonl"
        assert p.is_file() and "2 rows" in out
        rows = [json.loads(x) for x in
                p.read_text(encoding="utf-8").splitlines()]
        assert rows == [{"text": "line1"}, {"text": "line2"}]

    def test_create_dataset_json_passthrough(self, state_files, monkeypatch):
        monkeypatch.setattr(Q, "DATASETS_DIR", state_files)
        Q._tool_create_dataset({"name": "d", "content": '{"q": "a"}\nplain'})
        rows = [json.loads(x) for x in
                (state_files / "d.jsonl").read_text(encoding="utf-8").splitlines()]
        assert rows[0] == {"q": "a"} and rows[1] == {"text": "plain"}
        assert Q._tool_create_dataset({"name": "", "content": "x"}) == "no name"
        assert Q._tool_create_dataset({"name": "x", "content": "  "}) == "no content"

    def test_build_model_ok_fail(self, state_files, monkeypatch):
        monkeypatch.setattr(Q, "DATA", state_files)
        calls = []

        class P:
            def __init__(self, rc, err=""):
                self.returncode, self.stderr, self.stdout = rc, err, ""

        def fake_run(cmd, timeout=0, capture_output=True, text=True):
            calls.append(cmd)
            return P(0) if cmd[2] == "good" else P(1, err="boom")

        monkeypatch.setattr(Q.subprocess, "run", fake_run)
        assert Q._tool_build({"name": "good", "base": "b"}).startswith("ok:")
        assert Q._tool_build({"name": "bad", "base": "b"}) == "fail: boom"
        assert calls[0][:2] == ["ollama", "create"]
        assert Q._tool_build({"name": ""}) == "need name and base"

    def test_build_model_with_dataset(self, state_files, monkeypatch):
        monkeypatch.setattr(Q, "DATA", state_files)
        monkeypatch.setattr(Q, "DATASETS_DIR", state_files)
        (state_files / "ex.jsonl").write_text(
            json.dumps({"instruction": "u1", "output": "a1"}) + "\n",
            encoding="utf-8")
        seen = {}

        class P:
            returncode, stderr, stdout = 0, "", ""

        def fake_run(cmd, timeout=0, capture_output=True, text=True):
            seen["mf"] = Path(cmd[-1]).read_text(encoding="utf-8")
            return P()

        monkeypatch.setattr(Q.subprocess, "run", fake_run)
        out = Q._tool_build({"name": "n", "base": "b", "dataset": "ex"})
        assert out.startswith("ok:")
        assert "FROM b" in seen["mf"]
        assert "MESSAGE user" in seen["mf"] and "u1" in seen["mf"]

    def test_pull_model(self, monkeypatch):
        seen = []

        class P:
            returncode, stderr, stdout = 0, "", ""

        def fake_run(cmd, timeout=0, capture_output=True, text=True):
            seen.append(cmd)
            return P()

        monkeypatch.setattr(Q.subprocess, "run", fake_run)
        assert Q._tool_pull({"name": "m:7b"}).startswith("ok:")
        assert seen[0] == ["ollama", "pull", "m:7b"]
        assert Q._tool_pull({}) == "no name"


class TestAutopilot:
    def _make_job(self, **kw):
        job = {"id": kw.pop("id", "ap1"), "goal": "g", "model": "m",
               "improve": False, "sys_prompt": "", "status": "running",
               "steps": [], "answer": "", "err": "", "t0": "", "t_end": "",
               "stop": threading.Event()}
        job.update(kw)
        return job

    def test_ap_sys_prompt_improve_appends(self):
        base = Q._ap_sys_prompt("SYS", False)
        imp = Q._ap_sys_prompt("SYS", True)
        assert "SYS" in base
        assert imp != base and len(imp) > len(base)

    def test_ap_loop_done_empty_answer(self, client):
        Q.JOBS.clear()
        job = self._make_job()
        Q._ap_loop(job)                      # fixture: ollama -> {"version"}
        assert job["status"] == "done" and job["answer"] == ""

    def test_ap_loop_done_answer(self, state_files, monkeypatch):
        Q.JOBS.clear()
        job = self._make_job()
        monkeypatch.setattr(Q, "ollama_api",
                            lambda *a, **k: {"message": {"content": "final"}})
        Q._ap_loop(job)
        assert job["status"] == "done" and job["answer"] == "final"
        assert len(Q._runs()) == 1

    def test_ap_loop_tool_step(self, state_files, monkeypatch):
        Q.JOBS.clear()
        job = self._make_job()
        calls = {"n": 0}

        def fake(*a, **k):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"message": {"content": "", "tool_calls": [
                    {"function": {"name": "now", "arguments": {}}}]}}
            return {"message": {"content": "ok"}}

        monkeypatch.setattr(Q, "ollama_api", fake)
        Q._ap_loop(job)
        assert job["status"] == "done"
        assert len(job["steps"]) == 1 and job["steps"][0]["tool"] == "now"

    def test_ap_loop_stopped(self, state_files):
        Q.JOBS.clear()
        job = self._make_job()
        job["stop"].set()
        Q._ap_loop(job)
        assert job["status"] == "stopped" and job["steps"] == []

    def test_ap_loop_budget_error(self, state_files, monkeypatch):
        Q.JOBS.clear()
        job = self._make_job()
        monkeypatch.setattr(Q, "ollama_api", lambda *a, **k: {
            "message": {"content": "", "tool_calls": [
                {"function": {"name": "now", "arguments": {}}}]}})
        Q._ap_loop(job)
        assert job["status"] == "error"
        assert job["err"]                       # перекладений бюджет-текст
        assert len(job["steps"]) == Q.AUTOPILOT_MAX_STEPS

    def test_ap_loop_ollama_down(self, state_files, monkeypatch):
        Q.JOBS.clear()
        job = self._make_job()
        monkeypatch.setattr(Q, "ollama_api", lambda *a, **k: None)
        Q._ap_loop(job)
        assert (job["status"], job["err"]) == ("error", "ollama")

    def test_job_json_strips_event(self):
        d = Q._ap_job_json(self._make_job())
        assert "stop" not in d
        assert d["id"] == "ap1" and d["steps"] == [] and d["status"] == "running"

    def test_jobs_html_empty_and_rows(self):
        Q.JOBS.clear()
        assert Q._ap_jobs_html() == ""
        Q.JOBS["ap1"] = self._make_job()
        h = Q._ap_jobs_html()
        assert "ap1" in h and "/qwen/autopilot-stop" in h

    def _wait_job(self, jid, timeout=6.0):
        for _ in range(int(timeout / 0.05)):
            with Q._JOBS_LOCK:
                j = Q.JOBS.get(jid)
                if j and j["status"] != "running":
                    return j
            time.sleep(0.05)
        raise AssertionError("autopilot job did not finish")

    def test_route_start_and_stop(self, client, monkeypatch):
        Q.JOBS.clear()
        monkeypatch.setattr(Q, "ollama_api", lambda *a, **k: None)
        r = client.post("/qwen/autopilot", data={"goal": "g", "model": "m:1"},
                        follow_redirects=False)
        assert r.status_code == 303 and "ok=ap_started" in r.headers["location"]
        jid = next(iter(Q.JOBS))
        j = self._wait_job(jid)
        assert (j["status"], j["err"]) == ("error", "ollama")
        r2 = client.post("/qwen/autopilot-stop", data={"id": jid},
                         follow_redirects=False)
        assert r2.status_code == 303 and "ok=ap_stop" in r2.headers["location"]

    def test_route_no_goal(self, client):
        r = client.post("/qwen/autopilot", data={"goal": "", "model": "m:1"},
                        follow_redirects=False)
        assert "err=no_goal" in r.headers["location"]

    def test_route_improve_persisted(self, client, monkeypatch):
        Q.JOBS.clear()
        monkeypatch.setattr(Q, "ollama_api", lambda *a, **k: None)
        client.post("/qwen/autopilot",
                    data={"goal": "g", "model": "m:1", "improve": "1"},
                    follow_redirects=False)
        assert Q._state().get("improve") is True
        client.post("/qwen/autopilot", data={"goal": "g2", "model": "m:1"},
                    follow_redirects=False)
        assert Q._state().get("improve") is False

    def test_jobs_route(self, client):
        Q.JOBS.clear()
        Q.JOBS["ap1"] = self._make_job()
        r = client.get("/qwen/jobs")
        assert r.status_code == 200
        d = r.json()["jobs"]["ap1"]
        assert "stop" not in d and d["id"] == "ap1"

    def test_page_has_autopilot_card(self, client):
        Q.JOBS.clear()
        t = client.get("/qwen").text
        assert "id='qjobs'" in t
        assert "fetch('/qwen/jobs')" in t
        assert "name='improve'" in t