@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ==================================================
echo   Video Auto-Captions Studio - Windows Launcher
echo ==================================================
echo.

REM 1. Locate Python 3.10+
set "PYTHON_CMD="
where py >nul 2>&1
if %errorlevel%==0 (
    py -3.13 -c "import sys; exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
    if !errorlevel!==0 set "PYTHON_CMD=py -3.13"
    if not defined PYTHON_CMD (
        py -3 -c "import sys; exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
        if !errorlevel!==0 set "PYTHON_CMD=py -3"
    )
)
if not defined PYTHON_CMD (
    where python >nul 2>&1
    if %errorlevel%==0 (
        python -c "import sys; exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
        if !errorlevel!==0 set "PYTHON_CMD=python"
    )
)

if not defined PYTHON_CMD (
    echo [ERROR] Python 3.10+ was not found. Please install Python 3.10 or newer from https://www.python.org/
    pause
    exit /b 1
)
echo [OK] Using Python: %PYTHON_CMD%

REM 2. Create virtual environment if missing
if not exist ".venv\Scripts\python.exe" (
    echo [SETUP] Creating virtual environment in .venv ...
    %PYTHON_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

set "VENV_PY=.venv\Scripts\python.exe"

REM 3. Install dependencies only when needed (first run or when requirements.txt changes)
set "INSTALL_DEPS=0"
if not exist ".venv\.deps_installed" set "INSTALL_DEPS=1"

if "%INSTALL_DEPS%"=="1" (
    echo [SETUP] Installing dependencies from requirements.txt ...
    "%VENV_PY%" -m pip install --upgrade pip
    "%VENV_PY%" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Dependency installation failed.
        pause
        exit /b 1
    )
    echo installed>"\.venv\.deps_installed" 2>nul
    echo installed>".venv\.deps_installed"
) else (
    echo [OK] Dependencies already installed ^(skipping reinstall^).
)

REM 4. Check FFmpeg availability (system PATH or bundled static-ffmpeg)
echo [CHECK] Verifying FFmpeg / FFprobe availability ...
"%VENV_PY%" -c "from app.config import settings; import sys; print('[OK] FFmpeg:', settings.ffmpeg_path); print('[OK] FFprobe:', settings.ffprobe_path); sys.exit(0 if settings.ffmpeg_path else 1)"
if errorlevel 1 (
    echo [WARN] FFmpeg was not automatically resolved. Attempting static-ffmpeg initialization ...
    "%VENV_PY%" -c "import static_ffmpeg; static_ffmpeg.add_paths()"
    "%VENV_PY%" -c "from app.config import settings; import sys; sys.exit(0 if settings.ffmpeg_path else 1)"
    if errorlevel 1 (
        echo [ERROR] FFmpeg is required. Install FFmpeg and add it to PATH, or check internet access for static-ffmpeg.
        pause
        exit /b 1
    )
)

REM 5. Initialize SQLite database
echo [INIT] Initializing SQLite database ...
"%VENV_PY%" -c "from app.database import db; db.init_schema(); print('[OK] Database ready.')"
if errorlevel 1 (
    echo [ERROR] Failed to initialize database.
    pause
    exit /b 1
)

REM 6. Launch browser and start server
echo [START] Launching Video Auto-Captions Studio at http://127.0.0.1:8000 ...
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8000"
"%VENV_PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8000

endlocal
