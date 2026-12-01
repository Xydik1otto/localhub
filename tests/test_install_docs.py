#!/usr/bin/env python3
"""Тести інструкції встановлення (N6): залежності мають ставитися у venv.

Діагноз: README пропонував голий `pip install -r requirements.txt` після
`python3 -m venv venv` без активації, тож пакети йшли у системний Python
повз venv; start.sh ставив залежності лише коли venv/bin/python відсутній,
тож існуючий, але порожній venv не доліковувався.

Контракт: README веде через ./start.sh або venv/bin/python -m pip;
start.sh і start.bat перевіряють імпорти в наявному venv і за потреби
ставлять залежності саме в нього; голий `pip install` відсутній.
Самоновлення переносить requirements.txt, але не встановлює залежності:
оновлення пакетів після апдейту робиться вручну у venv.
"""
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_README = (_ROOT / "README.md").read_text(encoding="utf-8")
_SH = (_ROOT / "start.sh").read_text(encoding="utf-8")
_BAT = (_ROOT / "start.bat").read_text(encoding="utf-8")


class TestReadme:
    def test_single_path_start_sh(self):
        assert "./start.sh" in _README, "у README немає шляху ./start.sh"

    def test_venv_pip_instruction(self):
        assert "venv/bin/python -m pip install -r requirements.txt" in _README, \
            "у README немає інструкції venv/bin/python -m pip"

    def test_windows_venv_pip_instruction(self):
        assert "venv\\Scripts\\python.exe -m pip install -r requirements.txt" in _README, \
            "у README немає інструкції venv\\Scripts\\python.exe -m pip"

    def test_no_bare_pip_install(self):
        assert not re.search(r"(?m)^\s*pip\s+install", _README), \
            "у README є голий pip install поза venv"

    def test_all_pip_lines_in_venv_context(self):
        for i, line in enumerate(_README.splitlines(), 1):
            if "pip install -r requirements.txt" in line:
                ok = "venv/bin/python" in line or "venv\\Scripts\\python.exe" in line
                assert ok, f"README, рядок {i}: pip поза venv-контекстом: {line.strip()}"

    def test_upgrade_deps_after_selfupdate(self):
        hits = [l for l in _README.splitlines() if "після оновлення" in l]
        assert hits, "у README немає згадки про дії після оновлення панелі"
        assert any("pip install -r requirements.txt" in l for l in hits), \
            "README не каже оновити залежності вручну після самоновлення"


class TestStartSh:
    def test_installs_into_venv(self):
        assert "venv/bin/python -m pip install -r requirements.txt" in _SH, \
            "start.sh не ставить залежності через venv/bin/python -m pip"

    def test_no_bare_pip(self):
        for line in _SH.splitlines():
            if "pip install" in line:
                assert "venv/bin/python" in line, f"голий pip у start.sh: {line}"

    def test_checks_imports_in_existing_venv(self):
        assert 'find_spec("fastapi")' in _SH, \
            "start.sh не перевіряє наявність fastapi у наявному venv"

    def test_runs_via_venv_python(self):
        assert "exec ./venv/bin/python supervisor.py" in _SH


class TestStartBat:
    def test_installs_into_venv(self):
        assert "venv\\Scripts\\python.exe -m pip install -r requirements.txt" in _BAT, \
            "start.bat не ставить залежності через venv\\Scripts\\python.exe -m pip"

    def test_no_bare_pip(self):
        for line in _BAT.splitlines():
            if "pip install" in line:
                assert "venv\\Scripts\\python.exe" in line, f"голий pip у start.bat: {line}"

    def test_checks_imports_in_existing_venv(self):
        assert "find_spec('fastapi')" in _BAT, \
            "start.bat не перевіряє наявність fastapi у наявному venv"

    def test_clean_crlf(self):
        raw = (_ROOT / "start.bat").read_bytes()
        assert raw.count(b"\r\r") == 0, "у start.bat задвоєні CR"
        assert raw.count(b"\r\n") >= 20, "start.bat має бути з CRLF-закінченнями"
