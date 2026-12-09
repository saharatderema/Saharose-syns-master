@echo off
chcp 65001 >nul
echo ==========================================
echo  SAHARose Sync Master v1.0.0 - Build Script
echo ==========================================
echo.

if not exist "main.py" (
    echo ERROR: main.py not found. Run from project root.
    pause
    exit /b 1
)
if not exist "app_icon.ico" (
    echo ERROR: app_icon.ico not found!
    pause
    exit /b 1
)

set PYTHON_EXE=.venv\Scripts\python.exe
if not exist "%PYTHON_EXE%" (
    echo Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo ERROR: Failed to create virtual environment
        pause
        exit /b 1
    )
    %PYTHON_EXE% -m pip install --upgrade pip
    %PYTHON_EXE% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo ERROR: Failed to install requirements
        pause
        exit /b 1
    )
    %PYTHON_EXE% -m pip install pyinstaller pillow
    if errorlevel 1 (
        echo ERROR: Failed to install build tools
        pause
        exit /b 1
    )
)

echo.
echo ==========================================
echo  Building with PyInstaller (--onefile --windowed)
echo ==========================================
echo.

if exist "build" rmdir /s /q build
if exist "dist" rmdir /s /q dist
if exist "SAHARose_Sync_Master.spec" del SAHARose_Sync_Master.spec

REM Ensure build tools are present (Pillow only for icon conversion)
%PYTHON_EXE% -m pip install pyinstaller pillow --quiet

REM NOTE: _mysql_connector (C extension) + libmysql.dll cause a native crash
REM (Access Violation in MSVCP140.dll) inside the frozen exe during real MySQL
REM connections. We use pure Python (use_pure=True), so exclude the C extension.
%PYTHON_EXE% -m PyInstaller ^
    --onefile ^
    --windowed ^
    --name "SAHARose_Sync_Master" ^
    --icon=app_icon.ico ^
    --add-data "app_icon.ico;." ^
    --add-data "config.example.json;." ^
    --add-data "setup_district_db.sql;." ^
    --add-data "setup_hostatom_db.sql;." ^
    --add-data "sql\setup_mapping_primary_keys.sql;sql" ^
    --collect-all mysql.connector ^
    --exclude-module _mysql_connector ^
    --exclude-module libmysql ^
    --hidden-import=mysql.connector.locales.eng.client_error ^
    --hidden-import=mysql.connector.locales.eng.server_error ^
    --hidden-import=schedule ^
    --collect-all ttkbootstrap ^
    --hidden-import=ui_theme ^
    --hidden-import=ddl_generator ^
    --hidden-import=notifier ^
    --hidden-import=sync_engine ^
    --hidden-import=incremental_window ^
    --hidden-import=district_sync_ui ^
    --hidden-import=app_paths ^
    --hidden-import=tkinter ^
    --hidden-import=tkinter.ttk ^
    --hidden-import=tkinter.filedialog ^
    --hidden-import=tkinter.messagebox ^
    --hidden-import=winreg ^
    --hidden-import=requests ^
    --hidden-import=concurrent.futures ^
    main.py

if errorlevel 1 (
    echo.
    echo ==========================================
    echo  BUILD FAILED
    echo ==========================================
    pause
    exit /b 1
)

echo.
echo ==========================================
echo  BUILD SUCCESSFUL!
echo ==========================================
if exist "dist\SAHARose_Sync_Master.exe" (
    echo Executable: dist\SAHARose_Sync_Master.exe
    dir dist\SAHARose_Sync_Master.exe
) else (
    echo ERROR: Executable not found!
    pause
    exit /b 1
)
echo.
echo Next: compile installer with ISCC.exe installer.iss
pause