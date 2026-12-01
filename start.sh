#!/bin/bash
# LocalHub starter — Linux/macOS: вручну або через cron @reboot.
# Створює venv, якщо його нема; якщо залежностей у venv немає (порожній
# venv після чистого клону) — догодить їх саме в цей venv і запускає панель.
cd "$(dirname "$0")" || exit 1
mkdir -p data
if [ ! -x venv/bin/python ]; then
    python3 -m venv venv || exit 1
fi
# Залежності ставимо завжди через venv/bin/python -m pip (усередині venv),
# тому існуючий, але порожній venv доліковується так само, як новий.
if ! ./venv/bin/python -c 'import importlib.util as u
assert u.find_spec("fastapi") and u.find_spec("uvicorn") and u.find_spec("yaml")
assert u.find_spec("cryptography")
assert u.find_spec("multipart") or u.find_spec("python_multipart")' >/dev/null 2>&1; then
    echo "LocalHub: ставлю залежності у venv: venv/bin/python -m pip install -r requirements.txt"
    ./venv/bin/python -m pip install -r requirements.txt || exit 1
fi
exec ./venv/bin/python supervisor.py >> data/localhub.log 2>&1
