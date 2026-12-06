#!/usr/bin/env python3
"""Тести app_uncensor: парсинг GGUF (u64/u32 dims), abliteration ваг
(байт-в-байт against очікуваним квантам), відновлення напрямків з пари,
завантаження паків (npz), i18n-повнота і рендер сторінки."""
import io
import json
import shutil
import struct
import sys
from pathlib import Path

import numpy as np
import pytest
from gguf import GGML_QUANT_SIZES as SIZES
from gguf import GGMLQuantizationType as QT
from gguf.quants import dequantize, quantize

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import i18n  # noqa: E402
import app_uncensor as R  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

LANGS = i18n.SUPPORTED

# синтетична модель: writer-шари 8/9 (з пака) + контрольні тензори поза паком
TENSORS = [
    ("blk.8.attn_output.weight", [4096, 2048], 8),        # Q8_0, шар 8
    ("blk.8.ffn_down_shexp.weight", [512, 2048], 8),      # Q8_0, шар 8
    ("blk.9.ssm_out.weight", [4096, 2048], 2),            # Q4_0, шар 9
    ("blk.0.attn_output.weight", [4096, 2048], 8),        # writer, але шар 0 — поза паком
    ("token_embd.weight", [320, 2048], 8),                # не writer
]


def _kv_str(key, val):
    b = val.encode("utf-8")
    return (struct.pack("<Q", len(key)) + key.encode()
            + struct.pack("<I", 8) + struct.pack("<Q", len(b)) + b)


def _kv_u32(key, val):
    return struct.pack("<Q", len(key)) + key.encode() + struct.pack("<I", 4) + struct.pack("<I", val)


def build_gguf(path, tensors, dims_width=8, align=32, seed=7):
    """Міні-GGUF з реальними квантованими даними (dims_width — як у llama.cpp)."""
    rng = np.random.default_rng(seed)
    kv = (_kv_str("general.architecture", "qwen4exp")
          + _kv_u32("general.alignment", align)
          + _kv_str("general.name", "synthetic-test"))
    nt = len(tensors)
    infos_size = sum(8 + len(n.encode()) + 4 + 8 * len(d) + 4 + 8 for n, d, _t in tensors)
    data_start = -(-(24 + len(kv) + infos_size) // align) * align
    fmt_d = "Q" if dims_width == 8 else "I"
    infos, blobs, off = [], [], 0
    for name, dims, qt in tensors:
        vals = rng.standard_normal(int(np.prod(dims))).astype(np.float32)
        raw = quantize(vals, QT(qt)).tobytes()
        infos.append((name, dims, qt, off))
        blobs.append(raw)
        off = -(-(off + len(raw)) // align) * align
    with open(path, "wb") as f:
        f.write(b"GGUF" + struct.pack("<I", 3) + struct.pack("<Q", nt) + struct.pack("<Q", 3))
        f.write(kv)
        p = f.tell()
        f.write(b"\x00" * infos_size)
        for name, dims, qt, start in infos:
            f.seek(p)
            rec = (struct.pack("<Q", len(name.encode())) + name.encode()
                   + struct.pack("<I", len(dims)) + struct.pack("<" + fmt_d * len(dims), *dims)
                   + struct.pack("<I", qt) + struct.pack("<Q", start))
            f.write(rec)
            p += len(rec)
        for (_n, _d, _t, start), raw in zip(infos, blobs):
            f.seek(data_start + start)
            f.write(raw)
    return Path(path)


def _raw_slice(path, hdr, name):
    for (nm, dims, t, off) in hdr["tensors"]:
        if nm == name:
            block, tsz = SIZES[QT(t)]
            n = 1
            for d in dims:
                n *= d
            with open(path, "rb") as f:
                f.seek(hdr["data_start"] + off)
                return f.read(n // block * tsz)
    raise KeyError(name)


# ============================ парсинг ============================
class TestParse:
    def test_u64_dims(self, tmp_path):
        R._HDR_CACHE.clear()
        p = build_gguf(tmp_path / "s64.gguf", TENSORS, dims_width=8)
        hdr = R.parse_gguf(str(p))
        assert hdr["nt"] == 5 and hdr["dims_width"] == 8
        assert hdr["align"] == 32 and hdr["arch"] == "qwen4exp"
        assert hdr["tensors"][0][0] == "blk.8.attn_output.weight"
        assert list(hdr["tensors"][0][1]) == [4096, 2048]

    def test_u32_dims(self, tmp_path):
        R._HDR_CACHE.clear()
        p = build_gguf(tmp_path / "s32.gguf", TENSORS, dims_width=4)
        hdr = R.parse_gguf(str(p))
        assert hdr["dims_width"] == 4
        assert [t[0] for t in hdr["tensors"]] == [n for n, _d, _t in TENSORS]
        assert list(hdr["tensors"][2][1]) == [4096, 2048]


# ============================ abliteration ============================
@pytest.fixture()
def pack():
    p = R._load_pack("qwen4-35b-a3b")
    assert p is not None and len(p["layers"]) == 26
    assert p["direction_dim"] == 2048
    return p


class TestEdit:
    def test_edit_bytes_exact(self, tmp_path, pack):
        src = build_gguf(tmp_path / "s.gguf", TENSORS)
        dst = tmp_path / "out" / "s-ed.gguf"
        R._HDR_CACHE.clear()
        stats = R.edit_gguf(src, dst, pack, 1.0)
        assert stats["edited"] == 3 and stats["total"] == 5
        assert {(n) for (n, _a, _b) in stats["tensors"]} == {
            "blk.8.attn_output.weight", "blk.8.ffn_down_shexp.weight", "blk.9.ssm_out.weight"}
        h1 = R.parse_gguf(str(src))
        h2 = R.parse_gguf(str(dst))
        assert h2["nt"] == 5
        # roundtrip через gguf-py
        import gguf as _g
        rd = _g.GGUFReader(str(dst))
        assert {t.name for t in rd.tensors} == {n for n, _d, _t in TENSORS}
        dim = pack["direction_dim"]
        pack_layers = {int(k) for k in pack["layers"]}
        for name, dims, qt in TENSORS:
            L = R._writer_layer(name)
            edited = (L in pack_layers and name.endswith(R.WRITER_SUFFIXES)
                      and dims[1] == dim)
            got = _raw_slice(dst, h2, name)
            if edited:
                W = dequantize(np.frombuffer(_raw_slice(src, h1, name), np.uint8), QT(qt)) \
                      .reshape(list(reversed(dims))).astype(np.float32)
                B = np.array(pack["layers"][str(L)]["B"], np.float32)
                C = np.array(pack["layers"][str(L)]["C"], np.float32)
                W2 = W - (B @ (C @ (B.T @ W)))
                assert got == quantize(W2.ravel(), QT(qt)).tobytes()
                assert got != _raw_slice(src, h1, name)
            else:
                assert got == _raw_slice(src, h1, name), name

    def test_scale_changes_result(self, tmp_path, pack):
        src = build_gguf(tmp_path / "s2.gguf", TENSORS)
        d1 = tmp_path / "o1.gguf"
        d2 = tmp_path / "o2.gguf"
        R._HDR_CACHE.clear()
        R.edit_gguf(src, d1, pack, 0.5)
        R.edit_gguf(src, d2, pack, 1.5)
        h1, h2 = R.parse_gguf(str(d1)), R.parse_gguf(str(d2))
        assert _raw_slice(d1, h1, "blk.8.attn_output.weight") != \
               _raw_slice(d2, h2, "blk.8.attn_output.weight")


# ============================ відновлення з пари ============================
class TestRecover:
    def test_roundtrip(self, tmp_path, pack):
        src = build_gguf(tmp_path / "rb.gguf", TENSORS)
        abl = build_gguf(tmp_path / "ra_tmp.gguf", TENSORS)   # той самий seed = ті ж ваги
        R._HDR_CACHE.clear()
        # scale 3.0: шум Q4-квантування абсолютний, тож відносна похибка
        # власних значень мала — eig(C1) ≈ scale * eig(C0)
        R.edit_gguf(src, abl, pack, 3.0)                       # «abliterated»-копія
        R.GGUF_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, R.GGUF_DIR / "rb.gguf")
        shutil.copy(abl, R.GGUF_DIR / "ra.gguf")
        job = {"id": "rj", "kind": "dirs", "status": "running", "phase": "",
               "done": 0, "total": 0, "detail": "", "result": {}, "err": "",
               "t0": 0.0}
        R.JOBS["rj"] = job
        R._recover_worker("rj", "gguf:rb.gguf", "gguf:ra.gguf", "rb-pack")
        assert job["status"] == "done", job["err"]
        rec = json.loads((R.DIRECTIONS_DIR / "rb-pack.json").read_text(encoding="utf-8"))
        assert set(rec["layers"]) == {"8", "9"}
        assert rec["direction_dim"] == 2048
        for L in ("8", "9"):
            B0 = np.array(pack["layers"][L]["B"], np.float32)
            B1 = np.array(rec["layers"][L]["B"], np.float32)
            sv = np.linalg.svd(B0.T @ B1, compute_uv=False)
            # шар 8 — Q8_0 (шум квантування малий), шар 9 — Q4_0 (шумний)
            floor = 0.98 if L == "8" else 0.80
            assert sv.min() > floor, f"layer {L}: підпростір не збігся {sv}"
            C1 = np.array(rec["layers"][L]["C"], np.float32)
            eig = np.sort(np.abs(np.linalg.eigvalsh((C1 + C1.T) / 2)))
            C0 = np.array(pack["layers"][L]["C"], np.float32)
            eig0 = np.sort(np.abs(np.linalg.eigvalsh((C0 + C0.T) / 2)))
            # C відновлюється як scale * C0 (3 * [1.5, 1.75] = [4.5, 5.25]);
            # Q4_0 дає абсолютний шум ~0.25, Q8_0 — практично нульовий
            tol = 0.2 if L == "8" else 0.4
            assert abs(eig[1] - 3.0 * eig0[1]) < tol and abs(eig[0] - 3.0 * eig0[0]) < tol, f"layer {L}: {eig}"
        (R.DIRECTIONS_DIR / "rb-pack.json").unlink()
        R.JOBS.pop("rj", None)


# ============================ сторінка / i18n / upload ============================
app = FastAPI()
app.include_router(R.router)


class TestI18n:
    def test_all_uncensor_keys_translated(self):
        keys = [k for k in i18n.T if k.startswith("uncensor.")]
        assert len(keys) >= 30, f"мало ключів uncensor.*: {len(keys)}"
        for k in keys:
            assert set(i18n.T[k]) == set(LANGS), f"{k}: не всі 10 мов"
            for l in LANGS:
                assert (i18n.T[k][l] or "").strip(), f"{k}[{l}]: порожньо"

    def test_nav_key(self):
        assert "nav.uncensor" in i18n.T
        assert set(i18n.T["nav.uncensor"]) == set(LANGS)


class TestPage:
    @pytest.fixture()
    def client(self, monkeypatch):
        R.JOBS.clear()
        monkeypatch.setattr(R, "session_ok", lambda req: True)
        monkeypatch.setattr(R, "set_ip", lambda req: None)
        return TestClient(app)

    def test_page_renders(self, client):
        r = client.get("/uncensor")
        assert r.status_code == 200
        assert "Анцензор" in r.text            # nav-мітка (uk)
        assert "Як це працює" in r.text        # h2 теорії
        assert "qwen4-35b-a3b" in r.text       # bundled-пак у списку
        r = client.get("/uncensor/jobs")
        assert r.status_code == 200 and r.json()["jobs"] == {}

    def test_upload_npz(self, client):
        pack = R._load_pack("qwen4-35b-a3b")
        buf = io.BytesIO()
        np.savez(buf,
                 **{f"B{L}": np.array(v["B"], np.float32) for L, v in pack["layers"].items()},
                 **{f"C{L}": np.array(v["C"], np.float32) for L, v in pack["layers"].items()})
        r = client.post("/uncensor/upload-pack",
                        files={"file": ("tp.npz", buf.getvalue(), "application/octet-stream")})
        assert r.status_code in (200, 303)
        p = R.DIRECTIONS_DIR / "tp.json"
        assert p.is_file()
        meta = json.loads(p.read_text(encoding="utf-8"))
        assert len(meta["layers"]) == 26 and meta["direction_dim"] == 2048
        p.unlink()

    def test_upload_json_bad(self, client):
        r = client.post("/uncensor/upload-pack",
                        files={"file": ("bad.json", b'{"layers": {}}', "application/json")})
        assert r.status_code in (200, 303)
        assert not (R.DIRECTIONS_DIR / "bad.json").is_file()


# ================= upload-pack: зайві шари / Б-БЕЗ-С / дивний dim =================
class TestUploadPackEdges:
    @pytest.fixture()
    def client(self, monkeypatch):
        R.JOBS.clear()
        monkeypatch.setattr(R, "session_ok", lambda req: True)
        monkeypatch.setattr(R, "set_ip", lambda req: None)
        return TestClient(app)

    def test_npz_layers_outside_pack_range(self, client):
        # шари 0 і 40 — поза типовим діапазоном пака 8..33: приймаються як є
        buf = io.BytesIO()
        np.savez(buf,
                 B0=np.zeros((512, 2), np.float32), C0=np.zeros((2, 2), np.float32),
                 B40=np.zeros((512, 2), np.float32), C40=np.zeros((2, 2), np.float32))
        r = client.post("/uncensor/upload-pack",
                        files={"file": ("extra.npz", buf.getvalue(), "application/octet-stream")},
                        follow_redirects=False)
        assert r.status_code == 303 and "ok=pack" in r.headers["location"]
        meta = json.loads((R.DIRECTIONS_DIR / "extra.json").read_text(encoding="utf-8"))
        assert set(meta["layers"]) == {"0", "40"}
        assert meta["direction_dim"] == 512        # dim != 2048 — зберігається як є
        (R.DIRECTIONS_DIR / "extra.json").unlink()

    def test_npz_missing_c_rejected(self, client):
        buf = io.BytesIO()
        np.savez(buf, B8=np.zeros((2048, 2), np.float32))   # C8 немає -> KeyError
        r = client.post("/uncensor/upload-pack",
                        files={"file": ("noc.npz", buf.getvalue(), "application/octet-stream")},
                        follow_redirects=False)
        assert r.status_code == 303 and "err=no_pack" in r.headers["location"]
        assert not (R.DIRECTIONS_DIR / "noc.json").is_file()

    def test_json_name_sanitized(self, client):
        content = json.dumps({"name": "Bad Name!", "direction_dim": 8,
                              "layers": {"1": {"B": [[0, 0]], "C": [[0, 0]]}}}).encode()
        r = client.post("/uncensor/upload-pack",
                        files={"file": ("x.json", content, "application/json")},
                        follow_redirects=False)
        assert r.status_code == 303
        assert (R.DIRECTIONS_DIR / "Bad_Name_.json").is_file()   # пробіл/! -> _
        (R.DIRECTIONS_DIR / "Bad_Name_.json").unlink()


# ================= delete-pack: невідоме ім'я / traversal =================
class TestDeletePack:
    @pytest.fixture()
    def client(self, monkeypatch):
        R.JOBS.clear()
        monkeypatch.setattr(R, "session_ok", lambda req: True)
        monkeypatch.setattr(R, "set_ip", lambda req: None)
        return TestClient(app)

    def test_delete_unknown_name_is_303(self, client):
        r = client.post("/uncensor/delete-pack", data={"name": "ghost"},
                        follow_redirects=False)
        assert r.status_code == 303          # не 500, просто редирект
        assert r.headers["location"] == "/uncensor"

    def test_delete_traversal_name(self, client):
        # "../x" не проходить NAME_RE -> нічого не видаляємо, жодного 500
        outside = R.DIRECTIONS_DIR.parent / "probe.json"
        outside.write_text("{}", encoding="utf-8")
        r = client.post("/uncensor/delete-pack", data={"name": "../probe"},
                        follow_redirects=False)
        assert r.status_code == 303
        assert outside.is_file()             # файл ПОНАД directions не зачеплено
        outside.unlink()

    def test_delete_existing_user_pack(self, client):
        p = R.DIRECTIONS_DIR / "todel.json"
        p.write_text('{"layers": {"1": {"B": [[0]], "C": [[0]]}}}', encoding="utf-8")
        r = client.post("/uncensor/delete-pack", data={"name": "todel"},
                        follow_redirects=False)
        assert r.status_code == 303
        assert not p.is_file()

    def test_delete_bundled_not_in_directions(self, client):
        # bundled-пак лежить в іншій теці — delete його не чіпає
        r = client.post("/uncensor/delete-pack", data={"name": "qwen4-35b-a3b"},
                        follow_redirects=False)
        assert r.status_code == 303
        assert (R.BUNDLED_DIR / "qwen4-35b-a3b.json").is_file()


# ================= recover/edit: бракуючі поля, scale-клампи =================
class _RecordThread:
    """Фейк threading.Thread: запам'ятовує target/args замість запуску."""
    last = None

    def __init__(self, target=None, args=(), daemon=None):
        _RecordThread.last = (target, args)
        self.target, self.args = target, args

    def start(self):
        pass


class TestJobRoutes:
    @pytest.fixture()
    def client(self, monkeypatch):
        R.JOBS.clear()
        _RecordThread.last = None
        monkeypatch.setattr(R, "session_ok", lambda req: True)
        monkeypatch.setattr(R, "set_ip", lambda req: None)
        monkeypatch.setattr(R.threading, "Thread", _RecordThread)
        return TestClient(app)

    def test_recover_missing_fields_err(self, client):
        r = client.post("/uncensor/recover", data={"base": "", "abl": "", "name": ""},
                        follow_redirects=False)
        assert r.status_code == 303 and "err=no_pack" in r.headers["location"]
        assert _RecordThread.last is None      # job не створено

    def test_recover_creates_dirs_job(self, client):
        r = client.post("/uncensor/recover",
                        data={"base": "gguf:a.gguf", "abl": "gguf:b.gguf", "name": "pk"},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/uncensor"
        target, args = _RecordThread.last
        assert target is R._recover_worker
        assert args[1:] == ("gguf:a.gguf", "gguf:b.gguf", "pk")
        job = R.JOBS[args[0]]
        assert job["kind"] == "dirs" and job["status"] == "running"

    def test_edit_missing_fields_err(self, client):
        r = client.post("/uncensor/edit", data={"source": "", "pack": "", "out": ""},
                        follow_redirects=False)
        assert r.status_code == 303 and "err=no_base" in r.headers["location"]
        assert _RecordThread.last is None

    def test_edit_missing_out_err(self, client):
        r = client.post("/uncensor/edit",
                        data={"source": "gguf:a.gguf", "pack": "pk", "out": ""},
                        follow_redirects=False)
        assert r.status_code == 303 and "err=no_out" in r.headers["location"]
        assert _RecordThread.last is None

    @pytest.mark.parametrize("raw,expect", [
        ("99", 3.0),          # стеля
        ("0.001", 0.1),       # підлога
        ("abc", 1.0),         # не число -> 1.0
        ("1.5", 1.5),
    ])
    def test_edit_scale_clamped(self, client, raw, expect):
        r = client.post("/uncensor/edit",
                        data={"source": "gguf:a.gguf", "pack": "qwen4-35b-a3b",
                              "scale": raw, "out": "o1"},
                        follow_redirects=False)
        assert r.status_code == 303
        target, args = _RecordThread.last
        assert target is R._edit_worker
        assert args[3] == expect               # scale_f у аргументах воркера

    def test_edit_out_name_sanitized(self, client):
        client.post("/uncensor/edit",
                    data={"source": "gguf:a.gguf", "pack": "p", "scale": "1",
                          "out": "Bad Out!"},
                    follow_redirects=False)
        _target, args = _RecordThread.last
        assert args[4] == "Bad_Out_"


# ================= edit_gguf:dim-контракт =================
class TestEditDimContract:
    def test_wrong_dim_edits_nothing(self, tmp_path, pack):
        # пак із dim 512 проти тензорів 2048 — не помилка, а 0 правок
        src = build_gguf(tmp_path / "d.gguf", TENSORS)
        R._HDR_CACHE.clear()
        pack512 = {"layers": {"8": {"B": np.zeros((512, 2)).tolist(),
                                    "C": np.zeros((2, 2)).tolist()}},
                   "direction_dim": 512}
        stats = R.edit_gguf(src, tmp_path / "d-out.gguf", pack512, 1.0)
        assert stats["edited"] == 0 and stats["total"] == 5

    def test_dim_zero_raises_err_dims(self, tmp_path, pack):
        src = build_gguf(tmp_path / "z.gguf", TENSORS)
        R._HDR_CACHE.clear()
        bad = {"layers": {"8": {"B": [[0, 0]], "C": [[0, 0]]}}, "direction_dim": 0}
        with pytest.raises(ValueError, match="err_dims"):
            R.edit_gguf(src, tmp_path / "z-out.gguf", bad, 1.0)

    def test_b_wrong_rows_raise(self, tmp_path, pack):
        # B має (k,dim) -> B.shape[0] != dim => err_dims
        src = build_gguf(tmp_path / "b.gguf", TENSORS)
        R._HDR_CACHE.clear()
        bad = {"layers": {"8": {"B": [[0, 0, 0]], "C": [[0, 0]]}}, "direction_dim": 2048}
        with pytest.raises(ValueError, match="err_dims"):
            R.edit_gguf(src, tmp_path / "b-out.gguf", bad, 1.0)


# ================= нотатки ?ok=/?err= (uncensor) =================
class TestUncensorNotes:
    def test_ok_pack_note_contains_name(self):
        note = R._note_from_query({"ok": ["pack"], "name": ["tp-pack"]})
        assert "tp-pack" in note and "directions/" in note

    def test_unknown_ok_silent(self):
        assert R._note_from_query({"ok": ["nosuch"]}) == ""

    def test_unknown_err_falls_back_to_code(self):
        note = R._note_from_query({"err": ["weird_code"]})
        assert "weird_code" in note and "#f0d4d2" in note

    def test_known_err_translated(self):
        note = R._note_from_query({"err": ["no_base"]})
        assert "Не знайдено джерело ваг" in note

    def test_ok_pack_wins_over_err(self):
        note = R._note_from_query({"ok": ["pack"], "name": ["tp"], "err": ["no_base"]})
        assert "tp" in note and "#f0d4d2" not in note

    def test_empty_query(self):
        assert R._note_from_query({}) == ""

    def test_queryparams_full_code(self):
        # ФІКС M2: QueryParams.get() -> str — береться ЦІЛИЙ код
        # (колись тут був БАГ: [0] брав перший символ "p"/"n").
        from starlette.datastructures import QueryParams
        assert "tp" in R._note_from_query(QueryParams("ok=pack&name=tp"))
        note = R._note_from_query(QueryParams("err=no_base"))
        assert note != "<p class='mut' style='color:#f0d4d2'>n</p>"
        assert "Не знайдено джерело ваг" in note


# ================= POLL_JS: плейсхолдери заміщені =================
class TestPollJs:
    @pytest.fixture()
    def client(self, monkeypatch):
        R.JOBS.clear()
        monkeypatch.setattr(R, "session_ok", lambda req: True)
        monkeypatch.setattr(R, "set_ip", lambda req: None)
        return TestClient(app)

    def test_placeholders_substituted(self, client):
        r = client.get("/uncensor")
        assert r.status_code == 200
        for ph in ("__TH_ID__", "__TH_STATUS__", "__TH_PROGRESS__",
                   "__ST_DONE__", "__ST_FAIL__"):
            assert ph not in r.text, f"{ph} лишився сирим у рендері"
        assert "pollUncensor" in r.text            # сам JS на місці
        assert "готово" in r.text and "помилка" in r.text   # uk-значення підставлені
