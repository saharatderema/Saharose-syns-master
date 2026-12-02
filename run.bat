@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Project virtual environment not found.
    echo Create it with: python -m venv .venv
    echo Then install dependencies with: .venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -c "import ttkbootstrap"
if errorlevel 1 (
    echo Unable to import ttkbootstrap in the project virtual environment.
    echo Install dependencies with: .venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)

".venv\Scripts\python.exe" main.py
if errorlevel 1 (
    echo Application failed to start. See the error above and startup_error.log if available.
    pause
    exit /b 1
)
exit /b 0
