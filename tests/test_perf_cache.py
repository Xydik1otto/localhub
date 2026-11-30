#!/usr/bin/env python3
"""Тести легкого TTL-кешу проб (фікс повільного рендеру: /, /services, /swap).

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_perf_cache.py -q

Правила сюїту:
- мережа не чіпається: сирі проби (tcp_up, ollama_api, run_cmd, gpu_info)
  патчаться лічильниками, а справжні кеш-обгортки лишаються справжніми;
- кеш перевіряється і прямими викликами хелперів, і через TestClient:
  другий рендер сторінки в межах TTL не робить жодної сирої проби;
- TTL-логіка на фейковому годиннику: атрибут common.time підмінюється
  заглушкою з керованим time() (у цьому тесті інший код common не викликається);
- _probe_cache спільний на процес — перед кожним тестом чиститься фіксатурою;
- фонові монітори (app_uptime тощо) тримають ВЛАСНІ біндинги сирих проб,
  тому лічильники на common.* лишаються чистими навіть під час TestClient.
"""
import inspect
import os
import sys
import tempfile
import threading
import time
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
import app_admin                 # noqa: E402
import app_swap                  # noqa: E402
import main as main_mod          # noqa: E402
from fastapi import FastAPI      # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

SVC_PORT = 12345


# ============================ інфраструктура ============================
class _Recorder:
    """Замінник мережевої проби: рахує виклики, повертає фіксований результат."""

    def __init__(self, result: object = True):
        self.calls = []
        self.lock = threading.Lock()
        self.result = result

    def __call__(self, *args, **kwargs):
        with self.lock:
            self.calls.append((args, kwargs))
        return self.result


class _FakeClock:
    """Заглушка time для TTL-тестів: time() повертає кероване значення."""

    def __init__(self, t0=1000.0):
        self.t = t0

    def time(self):
        return self.t


@pytest.fixture(autouse=True)
def _fresh_cache():
    """Кеш проб спільний на процес — між тестами мусить бути порожнім."""
    common._probe_cache.clear()
    yield
    common._probe_cache.clear()


# ============================ хелпери кешу ============================
class TestTcpUpCached:
    def test_second_call_within_ttl_no_network(self, monkeypatch):
        rec = _Recorder(True)
        monkeypatch.setattr(common, "tcp_up", rec)
        assert common.tcp_up_cached(SVC_PORT) is True
        assert common.tcp_up_cached(SVC_PORT) is True
        assert len(rec.calls) == 1, "друга проба в межах TTL мала піти з кешу"

    def test_negative_result_is_cached(self, monkeypatch):
        # сервіс недоступний: негатив теж кешується, інакше кожен рендер
        # знову платить повний таймаут
        rec = _Recorder(False)
        monkeypatch.setattr(common, "tcp_up", rec)
        assert common.tcp_up_cached(SVC_PORT) is False
        assert common.tcp_up_cached(SVC_PORT) is False
        assert len(rec.calls) == 1

    def test_host_is_part_of_cache_key(self, monkeypatch):
        # той самий порт на іншому хості — окрема проба (проксі swap на 127.0.0.1)
        rec = _Recorder(True)
        monkeypatch.setattr(common, "tcp_up", rec)
        common.tcp_up_cached(SVC_PORT)
        common.tcp_up_cached(SVC_PORT, host="127.0.0.1")
        assert len(rec.calls) == 2

    def test_ttl_expiry_reprobes(self, monkeypatch):
        clock = _FakeClock(1000.0)
        monkeypatch.setattr(common, "time", clock)
        rec = _Recorder(True)
        monkeypatch.setattr(common, "tcp_up", rec)
        common.tcp_up_cached(SVC_PORT, ttl=8)
        clock.t = 1007.5                    # ще в межах TTL
        common.tcp_up_cached(SVC_PORT, ttl=8)
        assert len(rec.calls) == 1
        clock.t = 1008.0                    # TTL вичерпано (8 >= 8)
        common.tcp_up_cached(SVC_PORT, ttl=8)
        assert len(rec.calls) == 2


class TestOllamaModelsCached:
    def test_uses_short_timeout_and_endpoint(self, monkeypatch):
        rec = _Recorder({"models": [{"name": "m1"}]})

        def fake_api(path, method="GET", body=None, timeout=8):
            assert path == "/api/tags", f"неочікуваний шлях {path}"
            assert timeout == 2, "для /api/tags мусить бути короткий таймаут 2 с"
            return rec(path, method=method, body=body, timeout=timeout)

        monkeypatch.setattr(common, "ollama_api", fake_api)
        tags = common.ollama_models_cached()
        assert tags == {"models": [{"name": "m1"}]}
        assert len(rec.calls) == 1

    def test_second_call_within_ttl_no_upstream(self, monkeypatch):
        rec = _Recorder({"models": []})
        monkeypatch.setattr(common, "ollama_api", rec)
        common.ollama_models_cached()
        common.ollama_models_cached()
        assert len(rec.calls) == 1

    def test_none_is_cached(self, monkeypatch):
        # Ollama відсутня: None кешується, інакше кожен рендер платив би таймаут
        rec = _Recorder(None)
        monkeypatch.setattr(common, "ollama_api", rec)
        assert common.ollama_models_cached() is None
        assert common.ollama_models_cached() is None
        assert len(rec.calls) == 1


class TestOtherCachedProbes:
    def test_docker_ps_cached(self, monkeypatch):
        rec = _Recorder("web|Up 1 h\n")
        monkeypatch.setattr(common, "run_cmd", rec)
        assert common.docker_ps_cached() == "web|Up 1 h\n"
        assert common.docker_ps_cached() == "web|Up 1 h\n"
        assert len(rec.calls) == 1
        argv, kwargs = rec.calls[0]
        assert argv[0][:2] == ["docker", "ps"]
        assert "{{.Names}}|{{.Status}}" in argv[0]
        assert (len(argv) > 1 and argv[1] == 8) or kwargs.get("timeout") == 8

    def test_gpu_info_cached(self, monkeypatch):
        rec = _Recorder((5, 10, 20))
        monkeypatch.setattr(common, "gpu_info", rec)
        assert common.gpu_info_cached() == (5, 10, 20)
        assert common.gpu_info_cached() == (5, 10, 20)
        assert len(rec.calls) == 1


class TestBackwardCompat:
    def test_old_probes_untouched(self):
        # сирі функції лишаються з тими самими сигнатурами (сумісність модулів)
        sig = inspect.signature(common.ollama_api)
        assert sig.parameters["timeout"].default == 8
        assert sig.parameters["method"].default == "GET"
        assert callable(common.tcp_up)
        assert callable(common.gpu_info)
        assert callable(common.run_cmd)

    def test_parallel_map_fans_out(self, monkeypatch):
        # мапа через пул дійсно ганяє проби в кількох потоках
        rec = _Recorder(True)
        monkeypatch.setattr(common, "tcp_up", rec)

        seen_threads = set()

        def probing(port, *a, **k):
            seen_threads.add(threading.get_ident())
            time.sleep(0.02)            # тримаємо потоки зайнятими — інакше пул
            return common.tcp_up_cached(port, ttl=8)  # встигає перевикористати один

        ports = list(range(9100, 9109))     # 9 портів, пул на 8 потоків
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as ex:
            ups = dict(zip(ports, ex.map(lambda p: probing(p, ttl=8), ports)))
        assert all(ups.values())
        assert len(rec.calls) == 9
        assert len(seen_threads) >= 2, "проби мали виконуватися паралельно"


# ============================ сторінки через TestClient ============================
SERVICES = [
    {"name": "Alpha", "url": "http://127.0.0.1:1111", "port": 1111, "group": "g1", "desc": "d1"},
    {"name": "Beta", "url": "http://127.0.0.1:2222", "port": 2222, "group": "g1", "desc": "d2"},
    {"name": "Gamma", "url": "http://127.0.0.1:3333", "port": 3333, "group": "g2", "desc": "d3"},
]


class _OllamaFake:
    """Лічильник ollama_api з диспетчеризацією за шляхом (tags / інше)."""

    def __init__(self):
        self.calls = []

    def __call__(self, path, method="GET", body=None, timeout=8):
        self.calls.append((path, method, timeout))
        if path == "/api/tags":
            return {"models": [{"name": "m1", "size": 1}]}
        return None


@pytest.fixture
def net_probes(monkeypatch):
    """Сирі проби замінені лічильниками; кеш-обгортки лишаються справжніми."""
    probes = {
        "tcp": _Recorder(True),
        "ollama": _OllamaFake(),
        "docker": _Recorder("web|Up 1 h\napi|Up 2 h\n"),
        "gpu": _Recorder((7, 2000, 8000)),
    }
    monkeypatch.setattr(common, "tcp_up", probes["tcp"])
    monkeypatch.setattr(common, "ollama_api", probes["ollama"])
    monkeypatch.setattr(common, "run_cmd", probes["docker"])
    monkeypatch.setattr(common, "gpu_info", probes["gpu"])
    return probes


def _tags_calls(fake):
    return [c for c in fake.calls if c[0] == "/api/tags"]


class TestDashPage:
    @pytest.fixture
    def client(self, net_probes, monkeypatch):
        monkeypatch.setattr(main_mod, "session_ok", lambda req: True)
        monkeypatch.setattr(main_mod, "set_ip", lambda req: None)
        monkeypatch.setattr(main_mod, "get_services", lambda: SERVICES)
        monkeypatch.setattr(main_mod, "_ssh_ok_count", lambda: {"failed": 0})
        monkeypatch.setattr(main_mod, "mem_info", lambda: (16 * 2**30, 8 * 2**30))
        return TestClient(main_mod.app)

    def test_cold_then_warm_no_new_probes(self, client, net_probes):
        r1 = client.get("/")
        assert r1.status_code == 200
        # холодний рендер: кожен сервіс пробований рівно один раз
        assert len(net_probes["tcp"].calls) == len(SERVICES)
        assert len(_tags_calls(net_probes["ollama"])) == 1
        assert len(net_probes["docker"].calls) == 1
        assert len(net_probes["gpu"].calls) == 1
        # теплий рендер у межах TTL: жодної сирої проби знову
        r2 = client.get("/")
        assert r2.status_code == 200
        assert len(net_probes["tcp"].calls) == len(SERVICES)
        assert len(_tags_calls(net_probes["ollama"])) == 1
        assert len(net_probes["docker"].calls) == 1
        assert len(net_probes["gpu"].calls) == 1
        # контейнер з docker ps реально потрапив у таблицю
        assert "web" in r2.text

    def test_down_service_marked_down(self, client, net_probes, monkeypatch):
        # свіжий кеш (фіксатура), сирий tcp_up тепер каже "down" — плитка
        # на дашборді має бути з класом down
        monkeypatch.setattr(common, "tcp_up", _Recorder(False))
        r = client.get("/")
        assert r.status_code == 200
        assert "down" in r.text


class TestServicesPage:
    @pytest.fixture
    def client(self, net_probes, monkeypatch):
        monkeypatch.setattr(app_admin, "session_ok", lambda req: True)
        monkeypatch.setattr(app_admin, "set_ip", lambda req: None)
        monkeypatch.setattr(app_admin, "get_services", lambda: SERVICES)
        app = FastAPI()
        app.include_router(app_admin.router)
        return TestClient(app)

    def test_cold_then_warm_no_new_probes(self, client, net_probes):
        r1 = client.get("/services")
        assert r1.status_code == 200
        assert len(net_probes["tcp"].calls) == len(SERVICES)
        r2 = client.get("/services")
        assert r2.status_code == 200
        assert len(net_probes["tcp"].calls) == len(SERVICES), "теплий рендер без мережі"
        assert "Alpha" in r2.text


class TestSwapPage:
    @pytest.fixture
    def client(self, net_probes, monkeypatch):
        monkeypatch.setattr(app_swap, "session_ok", lambda req: True)
        monkeypatch.setattr(app_swap, "set_ip", lambda req: None)
        monkeypatch.setattr(app_swap, "load_settings",
                            lambda: {"enabled": True, "pinned": [], "max_loaded": 2,
                                     "reserve_mb": 1000, "proxy": False})
        monkeypatch.setattr(app_swap, "loaded_models", lambda: [])
        monkeypatch.setattr(app_swap, "read_log", lambda limit=50: [])
        app = FastAPI()
        app.include_router(app_swap.router)
        return TestClient(app)

    def test_cold_then_warm_single_probes(self, client, net_probes):
        r1 = client.get("/swap")
        assert r1.status_code == 200
        # два теги-запити на сторінці (список моделей і select симуляції)
        # зливаються в одну сирою пробу
        assert len(_tags_calls(net_probes["ollama"])) == 1
        # gpu_info на сторінці викликається двічі (free_vram_mb і прямий)
        # але сирою пробу робить лише одну
        assert len(net_probes["gpu"].calls) == 1
        # проксі-порт проба через кеш
        assert len(net_probes["tcp"].calls) == 1
        assert "m1" in r1.text
        # теплий рендер: проб не додалось
        r2 = client.get("/swap")
        assert r2.status_code == 200
        assert len(_tags_calls(net_probes["ollama"])) == 1
        assert len(net_probes["gpu"].calls) == 1
        assert len(net_probes["tcp"].calls) == 1
