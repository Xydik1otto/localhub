#!/usr/bin/env python3
"""Тести комплектації репозиторію: README, LICENSE, стартові скрипти."""
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]


def test_readme_exists():
    assert (_ROOT / "README.md").is_file()


@pytest.mark.parametrize("fragment",
                         ["Встановлення", "Contributing", "Issues", "Xydik1otto/localhub"])
def test_readme_fragments(fragment):
    text = (_ROOT / "README.md").read_text(encoding="utf-8")
    assert fragment in text, f"у README.md немає: {fragment}"


def test_license_exists():
    text = (_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in text


def test_start_scripts_exist():
    assert (_ROOT / "start.sh").is_file()
    assert (_ROOT / "start.bat").is_file()
