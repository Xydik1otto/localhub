@echo off
rem LocalHub starter — запуск панелі з каталогу проєкту (Windows)
cd /d %~dp0
if not exist venv\Scripts\python.exe (
  echo Віртуальне оточення не знайдено. Створи його: py -3 -m venv venv ^&^& venv\Scripts\pip install -r requirements.txt
  pause
  exit /b 1
)
venv\Scripts\python main.py
