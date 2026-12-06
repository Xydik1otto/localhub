"""Хвиля 0.7.1 «Агент»: сторінка /agent у репо, навігації та автопошуку.

Модуль app_agent.py існував лише на сервері (drift) — тепер у репо,
зареєстрований у main.py, доданий у группу «Чат і API» та у бази autoscan.
Шляхи пошуку GGUF робляться портативними (без /home/kovrik у коді).
"""
from __future__ import annotations

from pathlib import Path

import common
import i18n
import storage_core as SC

ROOT = Path(__file__).resolve().parent.parent


def _nav_items(group: str):
    for g, its in common.NAV_GROUPS:
        if g == group:
            return [href for href, _, _ in its]
    return []


# ---------- навігація та реєстрація ----------

def test_agent_in_ai_chat_nav():
    assert "/agent" in _nav_items("nav.group_ai_chat")


def test_agent_label_key_resolves_all_langs():
    for lang in i18n.NAMES:
        assert i18n.tr("agent.nav", lang), f"agent.nav без {lang}"


def test_main_registers_agent_router():
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert '"app_agent"' in src


def test_agent_paths_are_portable():
    import app_agent
    for d in app_agent.SEARCH_DIRS:
        s = str(d)
        assert "kovrik" not in s, f"захардкоджений хост у {s}"
        assert not s.startswith("/home/"), f"захардкоджений home у {s}"
    assert app_agent.LAB_DIR == Path.home() / "qwen4-lab"


def test_agent_discover_gguf_shape():
    import app_agent
    found = app_agent._discover_gguf()
    assert isinstance(found, list)
    for path, label in found:
        assert path.endswith(".gguf")
        assert not Path(path).name.startswith("mtp-"), "mtp-* пропущені"
        assert "(" in label and ")" in label


def test_agent_routes_exist():
    import app_agent
    paths = {getattr(r, "path", "") for r in app_agent.router.routes}
    assert {"/agent", "/agent/ctl", "/agent/save"} <= paths


# ---------- i18n ----------

def test_agent_i18n_all_keys_all_langs():
    t = i18n.T
    keys = [k for k in t if k.startswith("agent.")]
    assert len(keys) >= 26, f"очікуємо повний набір ключів, є {len(keys)}"
    for k in keys:
        for lang in i18n.NAMES:
            assert t[k].get(lang), f"{k} без {lang}"


def test_agent_placeholders_present():
    t = i18n.T
    for lang in i18n.NAMES:
        assert "{act}" in t["agent.act_note"][lang]
        assert "{n}" in t["agent.ctx_tokens"][lang]


# ---------- autoscan ----------

def test_autoscan_uses_agent_search_dirs():
    src = (ROOT / "storage_core.py").read_text(encoding="utf-8")
    assert "from app_agent import SEARCH_DIRS" in src


def test_autoscan_includes_agent_dirs_functionally(tmp_path, monkeypatch):
    """Бази autoscan мусять включати каталоги SEARCH_DIRS агента."""
    import app_agent
    lab = tmp_path / "lab"
    lab.mkdir()
    (lab / "one.gguf").write_bytes(b"x" * 600)
    (lab / "two.gguf").write_bytes(b"y" * 600)
    monkeypatch.setattr(app_agent, "SEARCH_DIRS", [lab])
    monkeypatch.setattr(SC, "HOME", tmp_path)
    monkeypatch.setattr(SC, "DATA", tmp_path / "data")
    monkeypatch.setattr(SC, "_MIN_TOTAL", 512)
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(SC, "_autoscan_state", lambda: {"t0": 0, "dirs": []})
    monkeypatch.setattr(SC, "root_paths", lambda: [])
    monkeypatch.setattr(SC, "roots_raw", lambda: [])
    monkeypatch.setattr(SC, "register", lambda p, name="", kind="auto": {"path": str(p), "kind": kind})
    monkeypatch.setattr(SC, "write_json", lambda *a, **k: None)
    monkeypatch.setattr(SC, "refresh_index", lambda: None)
    out = SC.autoscan(force=True)
    dirs = [str(d.get("dir")) for d in out.get("dirs") or []]
    assert str(lab) in dirs or any(str(lab) in d for d in dirs)
