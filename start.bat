@echo off
rem LocalHub starter — запуск панелі з каталогу проєкту (Windows)
rem Створює venv, якщо його нема; якщо залежностей у venv немає (порожній
rem venv після чистого клону) — догодить їх саме в цей venv.
cd /d %~dp0
if not exist data mkdir data
if exist venv\Scripts\python.exe goto deps
echo Віртуального оточення немає. Створюю venv і ставлю залежності...
py -3 -m venv venv
if errorlevel 1 goto err
venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto err
goto run
:deps
rem Залежності ставимо саме в цей venv: venv\Scripts\python.exe -m pip
venv\Scripts\python.exe -c "import importlib.util as u; import sys; sys.exit(0 if u.find_spec('fastapi') and u.find_spec('uvicorn') and u.find_spec('yaml') and u.find_spec('cryptography') and (u.find_spec('multipart') or u.find_spec('python_multipart')) else 1)" >nul 2>&1
if not errorlevel 1 goto run
echo Залежностей у venv немає. Ставлю: venv\Scripts\python.exe -m pip install -r requirements.txt
venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto err
:run
venv\Scripts\python.exe supervisor.py
exit /b 0
:err
echo Помилка встановлення залежностей. Дивись README.md, розділ Встановлення.
pause
exit /b 1
