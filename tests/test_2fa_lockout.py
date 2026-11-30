#!/usr/bin/env python3
"""Регресійні тести P1: брутфорс 6-значного TOTP у межах вікна pre_auth.

Діагноз: POST /login/2fa не мав лічильника невдач — у 5-хвилинному вікні
pre_auth можна було перебирати коди без обмежень. Фікс: лічильник невдалих
перевірок НА pre_auth-токен (_TFA_FAILS + lock, патерн app_apigw._rl);
після 5 невдач відмова ДО перевірки кода до кінця вікна; успіх або сплив
вікна скидають лічильник. Глобальний локдаут акаунта не зачіпається.

Правила сюїту: load_auth/save_auth/totp_check патчаться атрибутами модуля
app_admin, аудит — на tmp_path; pre_auth-cookie підписується реальним
common.sign, без реальних TOTP-секретів.
"""
import base64
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

_FAKE_HOME = Path(tempfile.gettempdir()) / "lh_test_home"
_FAKE_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(_FAKE_HOME)
os.environ["USERPROFILE"] = str(_FAKE_HOME)

import common                                # noqa: E402
import app_admin as A                        # noqa: E402
from fastapi import FastAPI                  # noqa: E402
from fastapi.testclient import TestClient    # noqa: E402

SECRET = "unit-test-secret"


def _pre_token(offset=300.0):
    """Реальний підписаний pre_auth-токен (як їх створює set_pre_auth)."""
    payload = base64.urlsafe_b64encode(
        json.dumps({"pre": "user", "exp": time.time() + offset}).encode()).decode()
    return f"{payload}.{common.sign(payload, SECRET)}"


def _token_exp(tok):
    payload = tok.rsplit(".", 1)[0]
    return float(json.loads(base64.urlsafe_b64decode(payload))["exp"])


class _FakeClock:
    def __init__(self, t):
        self.t = t

    def time(self):
        return self.t


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(A, "_TFA_FAILS", {})
    monkeypatch.setattr(A, "load_auth", lambda: {
        "secret": SECRET, "totp_enabled": True,
        "totp_secret": "***", "totp_recovery": []})
    monkeypatch.setattr(A, "save_auth", lambda a: None)
    app = FastAPI()
    app.include_router(A.router)
    return TestClient(app, follow_redirects=False)


def _posting_fail_verifier(monkeypatch, calls):
    monkeypatch.setattr(A, "totp_check",
                        lambda secret, code, window=1: calls.append(code) or False)


# ============================ основний сценарій ============================
class TestLockout:
    def test_four_failures_fifth_checked_sixth_refused(self, client, monkeypatch):
        calls = []
        _posting_fail_verifier(monkeypatch, calls)
        client.cookies.set(A.PRE_AUTH, _pre_token())
        locs = []
        for i in range(4):
            r = client.post("/login/2fa", data={"code": f"10000{i}"})
            locs.append(r.headers.get("location", ""))
        assert len(calls) == 4, "4 невдалих спроби мають дійти до перевірки"
        assert all(l.endswith("err=1") for l in locs), "невдача має давати err=1"
        r5 = client.post("/login/2fa", data={"code": "100004"})
        assert len(calls) == 5, "5-й спосіб ще перевіряється"
        assert r5.headers["location"].endswith("err=1")
        r6 = client.post("/login/2fa", data={"code": "100005"})
        assert len(calls) == 5, "6-й код відмовлено ДО перевірки"
        assert r6.headers["location"].endswith("err=lock")

    def test_locked_refusal_never_touches_verifier(self, client, monkeypatch):
        def _boom(secret, code, window=1):
            raise AssertionError("верифікатор не має викликатись після блокування")
        monkeypatch.setattr(A, "totp_check", _boom)
        tok = _pre_token()
        exp = _token_exp(tok)
        A._TFA_FAILS[tok] = [A._TFA_FAIL_LIMIT, exp]
        client.cookies.set(A.PRE_AUTH, tok)
        r = client.post("/login/2fa", data={"code": "123456"})
        assert r.status_code == 303
        assert r.headers["location"].endswith("err=lock")

    def test_success_resets_counter(self, client, monkeypatch):
        calls = []
        _posting_fail_verifier(monkeypatch, calls)
        tok = _pre_token()
        client.cookies.set(A.PRE_AUTH, tok)
        for i in range(3):
            client.post("/login/2fa", data={"code": f"20000{i}"})
        assert A._tfa_fails_get(tok, _token_exp(tok)) == 3
        monkeypatch.setattr(A, "totp_check", lambda secret, code, window=1: True)
        r = client.post("/login/2fa", data={"code": "999999"})
        assert r.status_code == 303 and r.headers["location"] == "/"
        assert A._tfa_fails_get(tok, _token_exp(tok)) == 0, \
            "успіх має скидати лічильник вікна"
        assert tok not in A._TFA_FAILS

    def test_limit_is_five(self):
        assert A._TFA_FAIL_LIMIT == 5


# ============================ окремий токен і вікно ============================
class TestWindowScope:
    def test_counter_isolated_per_token(self):
        t1, t2 = "tok1.a", "tok2.b"
        exp = time.time() + 300
        assert A._tfa_fails_hit(t1, exp) == 1
        assert A._tfa_fails_hit(t1, exp) == 2
        assert A._tfa_fails_get(t2, exp) == 0, "інший токен має власний лічильник"
        assert A._tfa_fails_get(t1, exp) == 2

    def test_window_expiry_resets_counter(self, monkeypatch):
        tok = "tok.x"
        real_now = time.time()
        monkeypatch.setattr(A, "time", _FakeClock(real_now))
        exp = real_now + 300
        A._tfa_fails_hit(tok, exp)
        A._tfa_fails_hit(tok, exp)
        assert A._tfa_fails_get(tok, exp) == 2
        monkeypatch.setattr(A, "time", _FakeClock(real_now + 400))
        assert A._tfa_fails_get(tok, exp) == 0, "сплив вікна має скидати лічильник"
        assert A._tfa_fails_hit(tok, exp) == 1, "нова невдача починає з нуля"

    def test_old_window_not_counted_for_new_exp(self):
        tok = "tok.y"
        old_exp = time.time() + 60
        new_exp = time.time() + 300
        A._tfa_fails_hit(tok, old_exp)
        A._tfa_fails_hit(tok, old_exp)
        assert A._tfa_fails_get(tok, new_exp) == 0, \
            "нове вікно (новий токен) не успадковує лічильник"


# ============================ банер локдауту ============================
class TestBanner:
    def test_lock_banner_renders_uk(self, client):
        client.cookies.set(A.PRE_AUTH, _pre_token())
        r = client.get("/login/2fa", params={"err": "lock"})
        assert r.status_code == 200
        assert "Забагато невдалих спроб" in r.text, "банер локдауту не відрендерений"

    def test_wrong_code_banner_unchanged(self, client):
        client.cookies.set(A.PRE_AUTH, _pre_token())
        r = client.get("/login/2fa", params={"err": "1"})
        assert r.status_code == 200
        assert "Невірний код. Спробуйте ще раз." in r.text, \
            "старе повідомлення про невірний код змінено"

    def test_no_err_no_banner(self, client):
        client.cookies.set(A.PRE_AUTH, _pre_token())
        r = client.get("/login/2fa")
        assert r.status_code == 200
        assert "class='err'" not in r.text
