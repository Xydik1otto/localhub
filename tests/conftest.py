#!/usr/bin/env python3
"""Спільна інфраструктура тестів LocalHub.

- Ізольований HOME ДО імпорту common — імпорти не чіпають справжній ~/localhub/data.
- Автофіксатура мови: i18n.LANG_FILE підмінюється tmp-файлом з uk на час кожного
  тесту, щоб тести не залежали від залишків lang.json між прогонами (інакше
  сторінки рендеряться випадковою мовою і тести на uk-рядки падають).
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

_FAKE_HOME = Path(tempfile.gettempdir()) / "lh_test_home"
_FAKE_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(_FAKE_HOME)
os.environ["USERPROFILE"] = str(_FAKE_HOME)
os.environ["LOCALHUB_DATA_DIR"] = str(_FAKE_HOME / "localhub" / "data")
os.environ["LOCALHUB_ALLOWED_HOSTS"] = "testserver,localhost,127.0.0.1"

import i18n  # noqa: E402


@pytest.fixture(autouse=True)
def _stable_lang(monkeypatch):
    """Мова під час тесту — uk, LANG_FILE — фейковий HOME (поза tmp_path,
    бо tmp_path сам часто є вимірюваною директорією тестів (_dir_size),
    а реальний data/lang.json — рантайм-стан, який не має впливати на тести."""
    lang_file = _FAKE_HOME / "lh_test_lang.json"
    lang_file.write_text(json.dumps({"lang": "uk"}), encoding="utf-8")
    monkeypatch.setattr(i18n, "LANG_FILE", lang_file)
    yield
