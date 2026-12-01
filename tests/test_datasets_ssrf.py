#!/usr/bin/env python3
"""SSRF-тести /datasets/url-start: ролі (гість/адмін), схеми, приватні адреси,
redirect-хопи. Мережі немає ні в одному тесті:
- socket.getaddrinfo підмінюється таблицею хост -> IP (резолвінг мок);
- app_datasets._urlopen і app_datasets._build_guarded_opener підмінюються;
- redirect-хопи проходять через РЕАЛЬНИЙ _SSRFRedirectHandler, але без сокетів;
- сесії — справжні підписані куки (lh_session/lh_guest) проти реального session_ok.

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_datasets_ssrf.py -q
"""
import base64
import json
import os
import socket
import sys
import tempfile
import time
import urllib.request as _ureq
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

import common                        # noqa: E402
import app_models                    # noqa: E402
import app_datasets                  # noqa: E402
from fastapi import FastAPI          # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

app = FastAPI()
app.include_router(app_datasets.router)

ERR_SSRF_UK = "Цю адресу завантажувати не можна"


# ============================ інфраструктура ============================
class FakeResp:
    """Підміна http-відповіді: читається chunk-ами, має headers."""

    def __init__(self, data=b"", headers=None):
        self._data, self._pos, self.headers = data, 0, (headers or {})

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


class FakeOpener:
    """Підміна _build_guarded_opener: відкриває URL без редиректів."""

    def __init__(self, result):
        self.result, self.opened = result, []

    def open(self, req, timeout=None):
        self.opened.append(getattr(req, "full_url", str(req)))
        if isinstance(self.result, Exception):
            raise self.result
        return FakeResp(self.result)


class RedirectOpener:
    """Opener, що імітує 302: КОЖЕН хоп йде через реальний _SSRFRedirectHandler.

    На дозволений newurl handler повертає Request (як urllib) і open() віддає
    фінальну відповідь; на заблокований — ValueError підіймається з handler-а,
    саме як це дійшло б до воркера у проді.
    """

    def __init__(self, newurl, final=b""):
        self.newurl, self.final, self.requested = newurl, final, []
        self.handler = app_datasets._SSRFRedirectHandler(False)

    def open(self, req, timeout=None):
        self.requested.append(getattr(req, "full_url", str(req)))
        self.handler.redirect_request(req, None, 302, "Moved", {}, self.newurl)
        return FakeResp(self.final)


class SyncThread:
    """Fake threading.Thread: виконує target синхронно у start()."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._target, self._args, self._kwargs = target, args, (kwargs or {})

    def start(self):
        self._target(*self._args, **self._kwargs)


# таблиця резолвінгу: хост -> список IP; невідомі хости не резолвляться
DNS = {
    "example.com": ["93.184.216.34"],
    "cdn.example.com": ["151.101.1.1"],
    "nas.lan": ["192.168.1.10"],
    "rebind.attacker.example": ["169.254.169.254"],
}


@pytest.fixture
def tmp_env(tmp_path, monkeypatch):
    ds = tmp_path / "datasets"
    ds.mkdir()
    monkeypatch.setattr(common, "DATA", tmp_path)
    monkeypatch.setattr(common, "DATASETS_DIR", ds)
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(common, "AUTH_FILE", tmp_path / "auth.json")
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
def dns_mock(monkeypatch):
    def fake_getaddrinfo(host, *a, **k):
        ips = DNS.get(host)
        if ips is None:
            raise OSError(f"name or service not known (mock): {host}")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0)) for ip in ips]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


@pytest.fixture
def client(tmp_env):
    """TestClient з реальним session_ok — сесії задаються куками в тестах."""
    return TestClient(app)


def signed_token(payload):
    """Підписаний токен під секрет patched-AUTH_FILE (створюється load_auth)."""
    a = common.load_auth()
    raw = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    return f"{raw}.{common.sign(raw, a['secret'])}"


def admin_cookie():
    return signed_token({"who": "user", "exp": time.time() + 3600})


def guest_cookie(allowed=("/datasets",)):
    (common.DATA / 'users.json').write_text(json.dumps({'users': [
        {'name': 'тест-гість', 'enabled': True, 'allowed': list(allowed)}]}), encoding='utf-8')
    return signed_token({"who": "тест-гість", "role": "guest",
                         "allowed": list(allowed), "exp": time.time() + 3600})


def patch_urlopen(monkeypatch, routes, captured=None):
    """Патчить app_datasets._urlopen. routes: {підстрока URL: bytes|Exception}."""
    def _open(req, timeout=None):
        url = getattr(req, "full_url", str(req))
        if captured is not None:
            captured.append(url)
        for key, val in routes.items():
            if key in url:
                if isinstance(val, Exception):
                    raise val
                return FakeResp(val)
        raise AssertionError(f"unmocked URL: {url}")

    monkeypatch.setattr(app_datasets, "_urlopen", _open)
    return _open


def patch_opener(monkeypatch, opener):
    monkeypatch.setattr(app_datasets, "_build_guarded_opener",
                        lambda priv_ok=False: opener)
    return opener


def sync_threads(monkeypatch):
    monkeypatch.setattr(app_datasets.threading, "Thread", SyncThread)


def url_jobs():
    return [j for j in app_datasets.ds_jobs.values() if j["kind"] == "url"]


def url_job():
    jobs = url_jobs()
    assert len(jobs) == 1, f"очікувався один url-job, є {len(jobs)}"
    return jobs[0]


# ============================ _ssrf_check_url ============================
class TestCheckUrl:
    @pytest.mark.parametrize("url,priv,want", [
        ("https://example.com/f.jsonl", False, None),
        ("http://93.184.216.34/f", False, None),
        ("http://10.1.2.3/f", False, "ssrf"),
        ("http://192.168.0.5/f", False, "ssrf"),
        ("http://172.16.1.9/f", False, "ssrf"),
        ("http://127.0.0.1/f", False, "ssrf"),
        ("http://127.0.0.2/f", False, "ssrf"),
        ("http://0.0.0.0/f", False, "ssrf"),
        ("http://100.64.0.1/f", False, "ssrf"),
        ("http://169.254.169.254/latest/meta-data/", False, "ssrf"),
        ("http://169.254.169.254/x", True, None),
        ("http://10.0.0.1/x", True, None),
        ("http://192.168.1.50/x", True, None),
        ("http://[::1]/f", False, "ssrf"),
        ("http://[fd00::1]/f", False, "ssrf"),
        ("http://[fe80::1]/f", False, "ssrf"),
        ("http://[::ffff:10.0.0.1]/f", False, "ssrf"),
        ("http://[::1]/f", True, None),
        ("http://[fd00::1]/f", True, None),
        # userinfo не обманює перевірку: host після @
        ("http://user@10.0.0.1/x", False, "ssrf"),
        ("http://user@example.com/x", False, None),
    ])
    def test_ip_matrix(self, url, priv, want):
        assert app_datasets._ssrf_check_url(url, priv) == want

    @pytest.mark.parametrize("url", [
        "file:///etc/passwd", "ftp://example.com/f", "gopher://1.2.3.4/x",
        "data:text/plain,hello", "javascript:alert(1)", "//evil.com/x",
        "example.com/f", "", "http://", "https://",
    ])
    def test_schemes_rejected_for_every_role(self, url):
        assert app_datasets._ssrf_check_url(url, False) == "name"
        assert app_datasets._ssrf_check_url(url, True) == "name"

    def test_dns_public_host_allowed(self, dns_mock):
        assert app_datasets._ssrf_check_url("https://example.com/f", False) is None

    def test_dns_host_resolving_to_private_blocked(self, dns_mock):
        assert app_datasets._ssrf_check_url("http://nas.lan/f", False) == "ssrf"

    def test_dns_rebind_to_metadata_blocked(self, dns_mock):
        assert app_datasets._ssrf_check_url(
            "http://rebind.attacker.example/f", False) == "ssrf"

    def test_dns_unresolvable_fail_closed(self, dns_mock):
        assert app_datasets._ssrf_check_url("http://ghost.host/f", False) == "ssrf"


# ============================ redirect-handler ============================
class TestRedirectHandler:
    def test_private_hop_blocked(self):
        h = app_datasets._SSRFRedirectHandler(False)
        req = _ureq.Request("https://example.com/f")
        with pytest.raises(ValueError, match="не можна"):
            h.redirect_request(req, None, 302, "Moved", {}, "http://169.254.169.254/x")

    def test_lan_hop_blocked_for_guest(self):
        h = app_datasets._SSRFRedirectHandler(False)
        req = _ureq.Request("https://example.com/f")
        with pytest.raises(ValueError):
            h.redirect_request(req, None, 302, "Moved", {}, "http://192.168.1.1/x")

    def test_public_hop_passes_and_returns_request(self, dns_mock):
        h = app_datasets._SSRFRedirectHandler(False)
        req = _ureq.Request("https://example.com/f")
        new = h.redirect_request(req, None, 302, "Moved", {}, "https://cdn.example.com/x")
        assert isinstance(new, _ureq.Request) and new.full_url == "https://cdn.example.com/x"

    def test_guarded_opener_replaces_default_redirect_handler(self):
        op = app_datasets._build_guarded_opener(False)
        rh = [h for h in op.handlers if isinstance(h, _ureq.HTTPRedirectHandler)]
        assert len(rh) == 1 and isinstance(rh[0], app_datasets._SSRFRedirectHandler)


# ============================ POST /datasets/url-start ============================
class TestUrlStartRoles:
    def test_admin_lan_ip_passes(self, ds_dir, client, monkeypatch):
        sync_threads(monkeypatch)
        captured = []
        patch_urlopen(monkeypatch, {"http://10.1.2.3/": b'{"a":"b"}\n'}, captured)
        client.cookies.set("lh_session", admin_cookie())
        r = client.post("/datasets/url-start",
                        data={"url": "http://10.1.2.3/data.jsonl"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        assert captured == ["http://10.1.2.3/data.jsonl"]
        assert url_job()["status"] == "done"

    def test_admin_lan_192_and_hostname_pass_without_dns(self, ds_dir, client, monkeypatch):
        # без dns_mock: адмінська перевірка адрес не резолвить хости взагалі
        sync_threads(monkeypatch)
        patch_urlopen(monkeypatch, {"http://192.168.0.10/": b"x", "nas.lan": b"y"})
        client.cookies.set("lh_session", admin_cookie())
        r = client.post("/datasets/url-start",
                        data={"url": "http://192.168.0.10/vec.jsonl"},
                        follow_redirects=False)
        assert r.status_code == 303
        r2 = client.post("/datasets/url-start",
                         data={"url": "http://nas.lan/share/dump.jsonl"},
                         follow_redirects=False)
        assert r2.status_code == 303
        jobs = url_jobs()
        assert len(jobs) == 2 and all(j["status"] == "done" for j in jobs)

    def test_guest_lan_ip_same_url_rejected(self, client, monkeypatch):
        sync_threads(monkeypatch)
        captured = []
        patch_urlopen(monkeypatch, {}, captured)
        client.cookies.set("lh_guest", guest_cookie())
        r = client.post("/datasets/url-start",
                        data={"url": "http://192.168.0.5/data.jsonl"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets?err=ssrf"
        assert not app_datasets.ds_jobs
        assert captured == [], "мережевий виклик для заблокованої адреси"

    def test_guest_metadata_ip_blocked(self, client, monkeypatch):
        sync_threads(monkeypatch)
        captured = []
        patch_urlopen(monkeypatch, {}, captured)
        client.cookies.set("lh_guest", guest_cookie())
        r = client.post("/datasets/url-start",
                        data={"url": "http://169.254.169.254/latest/meta-data/"},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=ssrf"
        assert not app_datasets.ds_jobs and captured == []

    def test_guest_hostname_resolving_to_private_blocked(self, client, dns_mock, monkeypatch):
        sync_threads(monkeypatch)
        captured = []
        patch_urlopen(monkeypatch, {}, captured)
        client.cookies.set("lh_guest", guest_cookie())
        r = client.post("/datasets/url-start",
                        data={"url": "http://nas.lan/secret.jsonl"},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=ssrf"
        assert not app_datasets.ds_jobs and captured == []

    def test_guest_unresolvable_fail_closed(self, client, dns_mock, monkeypatch):
        sync_threads(monkeypatch)
        patch_urlopen(monkeypatch, {})
        client.cookies.set("lh_guest", guest_cookie())
        r = client.post("/datasets/url-start",
                        data={"url": "http://ghost.host/f.jsonl"},
                        follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=ssrf"
        assert not app_datasets.ds_jobs

    def test_guest_external_url_allowed(self, ds_dir, client, dns_mock, monkeypatch):
        sync_threads(monkeypatch)
        op = patch_opener(monkeypatch, FakeOpener(b'{"instruction":"i","output":"o"}\n'))
        client.cookies.set("lh_guest", guest_cookie())
        r = client.post("/datasets/url-start",
                        data={"url": "https://example.com/rows.jsonl"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/datasets"
        job = url_job()
        assert job["status"] == "done"
        assert op.opened == ["https://example.com/rows.jsonl"]
        assert any(p.suffix == ".jsonl" for p in ds_dir.iterdir())

    def test_file_scheme_rejected_guest_and_admin(self, client, monkeypatch):
        sync_threads(monkeypatch)
        patch_urlopen(monkeypatch, {})
        client.cookies.set("lh_guest", guest_cookie())
        r = client.post("/datasets/url-start",
                        data={"url": "file:///etc/passwd"}, follow_redirects=False)
        assert r.headers["location"] == "/datasets?err=name"
        assert not app_datasets.ds_jobs
        client.cookies.set("lh_session", admin_cookie())
        r2 = client.post("/datasets/url-start",
                         data={"url": "file:///etc/passwd"}, follow_redirects=False)
        assert r2.headers["location"] == "/datasets?err=name"
        assert not app_datasets.ds_jobs

    def test_data_and_ftp_schemes_rejected(self, client, monkeypatch):
        sync_threads(monkeypatch)
        patch_urlopen(monkeypatch, {})
        client.cookies.set("lh_session", admin_cookie())
        for url in ("data:text/plain,x", "ftp://example.com/f", "gopher://h/x"):
            r = client.post("/datasets/url-start", data={"url": url},
                            follow_redirects=False)
            assert r.headers["location"] == "/datasets?err=name", url
        assert not app_datasets.ds_jobs

    def test_no_cookie_session_ok_patched_keeps_legacy_admin_semantics(
            self, client, monkeypatch):
        """Сумісність: тести/виклики з патченим session_ok без кук ведуться як
        адмін (у проді кука відсутня бути не може: session_ok вимагає токен)."""
        monkeypatch.setattr(app_datasets, "session_ok", lambda req: True)
        sync_threads(monkeypatch)
        patch_urlopen(monkeypatch, {"http://10.9.9.9/": b"x"})
        r = client.post("/datasets/url-start",
                        data={"url": "http://10.9.9.9/f.jsonl"},
                        follow_redirects=False)
        assert r.status_code == 303 and url_job()["status"] == "done"

    def test_no_session_redirects_to_login(self, client, monkeypatch):
        r = client.post("/datasets/url-start", data={"url": "https://example.com/f"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"

    def test_guest_without_datasets_section_denied(self, client, monkeypatch):
        client.cookies.set("lh_guest", guest_cookie(allowed=("/chat",)))
        r = client.post("/datasets/url-start", data={"url": "https://example.com/f"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/users/guest-denied"
        assert not app_datasets.ds_jobs

    def test_rejection_audited(self, client, tmp_env, monkeypatch):
        sync_threads(monkeypatch)
        patch_urlopen(monkeypatch, {})
        client.cookies.set("lh_guest", guest_cookie())
        client.post("/datasets/url-start",
                    data={"url": "http://10.0.0.9/f"}, follow_redirects=False)
        log = (tmp_env / "audit.jsonl").read_text(encoding="utf-8")
        assert "dataset_url_reject" in log and "10.0.0.9" in log


class TestUrlStartRedirectHops:
    def test_guest_redirect_to_private_blocked(self, client, dns_mock, monkeypatch):
        sync_threads(monkeypatch)
        op = patch_opener(monkeypatch, RedirectOpener("http://169.254.169.254/x"))
        client.cookies.set("lh_guest", guest_cookie())
        r = client.post("/datasets/url-start",
                        data={"url": "https://example.com/rows.jsonl"},
                        follow_redirects=False)
        assert r.status_code == 303  # старт дозволено, блок на хопі редиректу
        job = url_job()
        assert job["status"] == "error"
        assert ERR_SSRF_UK in job["msg"]
        assert op.requested == ["https://example.com/rows.jsonl"], \
            "другий хоп не мав навіть початися"

    def test_guest_redirect_to_public_allowed(self, ds_dir, client, dns_mock, monkeypatch):
        sync_threads(monkeypatch)
        op = patch_opener(monkeypatch, RedirectOpener("https://cdn.example.com/x",
                                                      final=b'{"i":"o"}\n'))
        client.cookies.set("lh_guest", guest_cookie())
        r = client.post("/datasets/url-start",
                        data={"url": "https://example.com/rows.jsonl"},
                        follow_redirects=False)
        assert r.status_code == 303 and url_job()["status"] == "done"
        assert op.requested == ["https://example.com/rows.jsonl"]

    def test_worker_revalidates_private_url_itself(self, tmp_env, monkeypatch, dns_mock):
        sync_threads(monkeypatch)
        captured = []
        patch_urlopen(monkeypatch, {}, captured)
        jid = app_datasets._job_new("url", "test")
        app_datasets._url_worker(jid, "http://192.168.1.5/f.jsonl", "f.jsonl", 0,
                                 priv_ok=False)
        assert app_datasets.ds_jobs[jid]["status"] == "error"
        assert ERR_SSRF_UK in app_datasets.ds_jobs[jid]["msg"]
        assert captured == []

    def test_worker_admin_lan_downloads(self, tmp_env, monkeypatch):
        sync_threads(monkeypatch)
        patch_urlopen(monkeypatch, {"http://10.0.0.2/": b'{"a":1}\n'})
        jid = app_datasets._job_new("url", "test")
        app_datasets._url_worker(jid, "http://10.0.0.2/f.jsonl", "f.jsonl", 0,
                                 priv_ok=True)
        assert app_datasets.ds_jobs[jid]["status"] == "done"


# ============================ сторінка /datasets ============================
class TestErrNote:
    def test_ssrf_message_rendered_uk(self, tmp_env, client, monkeypatch):
        monkeypatch.setattr(app_datasets, "session_ok", lambda req: True)
        c = TestClient(app)
        r = c.get("/datasets", params={"err": "ssrf"})
        assert r.status_code == 200 and ERR_SSRF_UK in r.text
