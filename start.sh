#!/bin/bash
# LocalHub starter — Linux/macOS: вручну або через cron @reboot.
# Створює venv, якщо його нема, ставить залежності й запускає панель.
cd "$(dirname "$0")" || exit 1
mkdir -p data
if [ ! -x venv/bin/python ]; then
    python3 -m venv venv || exit 1
    ./venv/bin/pip install -r requirements.txt
fi
exec ./venv/bin/python main.py >> data/localhub.log 2>&1
