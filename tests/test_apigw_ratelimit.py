#!/usr/bin/env python3
"""Регресійні тести rate-limiter API-шлюзу (app_apigw._rate_ok).

Діагноз P1: присвоєння _rl = {...} (прибирання старих вікон) робило ім'я _rl
локальним у функції без global, тож _rl.get(key_id) на кожному запиті з
rpm_limit > 0 падало UnboundLocalError, і шлюз відповідав 500 замість
проксі або чесного 429.

Покриває 4 регресії:
- 2 запити дозволені, третій блокований при rpm=2 (плюс повний шлях шлюзу
  через TestClient: 200, 200, 429 — жодного 500);
- ролловер хвилини: нове вікно знову дозволяє запити, лічильник не переноситься;
- прибирання: понад 500 ключів — старі вікна вилучаються in-place, лічильники
  живих ключів не скидаються; свіжі вікна не вилучаються;
- свіжий стан: перший виклик з rpm > 0 не падає (UnboundLocalError-регресія).

Правила сюїту: стан патчиться атрибутами модуля (_rl, time, KEYS_FILE,
LOG_FILE, _proxy) на tmp; POST /lang не використовується.
"""
import json
import os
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

import app_apigw as A                      # noqa: E402
from fastapi.responses import Response     # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


class _FakeTime:
    """Керований годинник для детермінованих хвилинних вікон."""

    def __init__(self, start=1_800_000_000.0):
        self.t = start

    def time(self):
        return self.t


@pytest.fixture(autouse=True)
def _fresh_rl(monkeypatch):
    """Чистий rate-стан між тестами (спільний модульний словник)."""
    monkeypatch.setattr(A, "_rl", {})


def _win(fake):
    return int(fake.t // 60)


# ============================ прямі виклики _rate_ok ============================
class TestRateOkDirect:
    def test_rpm_zero_is_unlimited(self):
        assert A._rate_ok("k", 0) is True
        assert A._rate_ok("k", -1) is True

    def test_fresh_state_no_unboundlocal(self):
        # Регресія P1: до фіксу перший же виклик з rpm > 0 падав
        # UnboundLocalError (присвоєння _rl без global робило його локальним).
        assert A._rate_ok("fresh", 3) is True
        assert A._rl["fresh"]["n"] == 1

    def test_two_allowed_third_blocked_at_rpm2(self):
        assert A._rate_ok("k1", 2) is True
        assert A._rate_ok("k1", 2) is True
        assert A._rate_ok("k1", 2) is False
        # інший ключ має власний незалежний лічильник
        assert A._rate_ok("k2", 2) is True

    def test_minute_rollover_allows_again(self, monkeypatch):
        fake = _FakeTime()
        monkeypatch.setattr(A, "time", fake)
        assert A._rate_ok("k1", 2) is True
        assert A._rate_ok("k1", 2) is True
        assert A._rate_ok("k1", 2) is False
        fake.t += 61  # нова хвилина: вікно мусить скинутись
        assert A._rate_ok("k1", 2) is True
        assert A._rl["k1"]["win"] == _win(fake)
        assert A._rl["k1"]["n"] == 1

    def test_cleanup_drops_stale_keys_over_500(self, monkeypatch):
        fake = _FakeTime()
        monkeypatch.setattr(A, "time", fake)
        win = _win(fake)
        stale = {f"old{i}": {"win": win - 10, "n": 1} for i in range(600)}
        fresh = {f"live{i}": {"win": win, "n": 1} for i in range(3)}
        monkeypatch.setattr(A, "_rl", {**stale, **fresh})
        # новий ключ запускає прибирання (604 > 500)
        assert A._rate_ok("newkey", 5) is True
        rl = A._rl
        assert not [k for k in rl if k.startswith("old")]
        assert set(rl) == {"newkey", "live0", "live1", "live2"}
        # лічильники живих ключів переживають прибирання
        assert rl["live0"]["n"] == 1
        assert A._rate_ok("live0", 2) is True
        assert A._rate_ok("live0", 2) is False

    def test_cleanup_with_all_fresh_keeps_everything(self, monkeypatch):
        fake = _FakeTime()
        monkeypatch.setattr(A, "time", fake)
        win = _win(fake)
        monkeypatch.setattr(A, "_rl",
                            {f"live{i}": {"win": win, "n": 0} for i in range(600)})
        assert A._rate_ok("newkey", 1) is True
        assert len(A._rl) == 601  # свіжі вікна не вилучаються, помилок немає


# ========================= шлях шлюзу через TestClient =========================
def _gw_client(tmp_path, monkeypatch):
    """Міні-апп шлюзу з ключем rpm=2; проксі і файли — на tmp (без мережі)."""
    keys = {"enabled": True, "keys": [{
        "id": "testid1", "name": "t", "key": "lh-testkey1234567890",
        "key_prefix": "lh-test", "created": "", "allowed_models": [],
        "rpm_limit": 2, "enabled": True, "last_used": "", "usage_count": 0}]}
    kf = tmp_path / "api_keys.json"
    kf.write_text(json.dumps(keys), encoding="utf-8")
    monkeypatch.setattr(A, "KEYS_FILE", kf)
    monkeypatch.setattr(A, "LOG_FILE", tmp_path / "apigw_log.jsonl")

    def _fake_proxy(req, path, body, stream):
        return Response(content='{"ok": true}', status_code=200,
                        media_type="application/json")

    monkeypatch.setattr(A, "_proxy", _fake_proxy)
    return TestClient(A.gw)


class TestGatewayEndToEnd:
    def test_two_ok_then_429_not_500(self, tmp_path, monkeypatch):
        # Регресія P1: до фіксу кожен запит з rpm > 0 давав 500 з UnboundLocalError.
        client = _gw_client(tmp_path, monkeypatch)
        headers = {"Authorization": "Bearer lh-testkey1234567890"}
        payload = {"model": "m1", "messages": [{"role": "user", "content": "hi"}]}
        r1 = client.post("/v1/chat/completions", json=payload, headers=headers)
        r2 = client.post("/v1/chat/completions", json=payload, headers=headers)
        r3 = client.post("/v1/chat/completions", json=payload, headers=headers)
        assert r1.status_code == 200, f"перший запит: {r1.status_code}"
        assert r2.status_code == 200, f"другий запит: {r2.status_code}"
        assert r3.status_code == 429, f"третій запит: {r3.status_code}"
        assert "Rate limit exceeded" in r3.json()["error"]

    def test_limit_counts_per_key_not_global(self, tmp_path, monkeypatch):
        client = _gw_client(tmp_path, monkeypatch)
        headers = {"X-API-Key": "lh-testkey1234567890"}
        payload = {"model": "m1", "messages": []}
        for _ in range(2):
            r = client.post("/v1/chat/completions", json=payload, headers=headers)
            assert r.status_code == 200
        # інший ключ з тим самим rpm=2 не успадковує лічильник першого
        keys = json.loads((tmp_path / "api_keys.json").read_text(encoding="utf-8"))
        keys["keys"].append({"id": "testid2", "name": "t2",
                             "key": "lh-secondkey0987654321", "key_prefix": "lh-seco",
                             "created": "", "allowed_models": [], "rpm_limit": 2,
                             "enabled": True, "last_used": "", "usage_count": 0})
        (tmp_path / "api_keys.json").write_text(json.dumps(keys), encoding="utf-8")
        r = client.post("/v1/chat/completions", json=payload,
                        headers={"X-API-Key": "lh-secondkey0987654321"})
        assert r.status_code == 200
