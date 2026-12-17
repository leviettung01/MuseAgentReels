@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo ==============================================================
echo   MUSE AGENT REELS — Cai Dat Tu Dong Cho Windows (1-Click)
echo ==============================================================
echo.

REM 1. Find Python 3.10+
set "PY_CMD="
where uv >nul 2>&1 && (
    echo [OK] Phat hien uv — se dung uv de tao moi truong nhanh.
    set "USE_UV=1"
)
where python >nul 2>&1 && (
    for /f "tokens=2 delims= " %%v in ('python --version 2^>^&1') do set "PY_VER=%%v"
    set "PY_CMD=python"
)
if not defined PY_CMD (
    where py >nul 2>&1 && set "PY_CMD=py -3"
)

if not defined USE_UV if not defined PY_CMD (
    echo [LOI] May chua cai Python 3.10+ hoac uv!
    echo Hay cai Python 3.12 tai: https://www.python.org/downloads/
    echo (Nho tich chon "Add python.exe to PATH" khi cai)
    echo Hoac chay PowerShell: winget install Python.Python.3.12
    pause
    exit /b 1
)

REM 2. Create .venv & install dependencies
if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Dang tao moi truong ao .venv...
    if defined USE_UV (
        uv venv .venv --python 3.12 || uv venv .venv
    ) else (
        %PY_CMD% -m venv .venv
    )
    if errorlevel 1 (
        echo [LOI] Khong tao duoc .venv!
        pause
        exit /b 1
    )
) else (
    echo [1/4] Da co san .venv.
)

echo [2/4] Dang cai dat thu vien Python (requirements.txt)...
if defined USE_UV (
    uv pip install --python ".venv\Scripts\python.exe" -r requirements.txt
) else (
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
if errorlevel 1 (
    echo [LOI] Cai dat thu vien that bai! Kiem tra mang va thu lai.
    pause
    exit /b 1
)

REM 3. Check FFmpeg & Chrome
echo [3/4] Kiem tra FFmpeg va Google Chrome...
where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [CANH BAO] Chua tim thay FFmpeg trong PATH!
    echo   -> Cai nhanh bang PowerShell: winget install Gyan.FFmpeg
    echo   -> Sau khi cai xong hay mo lai cua so lenh moi.
) else (
    echo [OK] FFmpeg san sang.
)

set "HAS_CHROME=0"
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" set "HAS_CHROME=1"
if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" set "HAS_CHROME=1"
if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set "HAS_CHROME=1"
if "!HAS_CHROME!"=="1" (
    echo [OK] Google Chrome san sang.
) else (
    echo [CANH BAO] Chua thay Google Chrome tai vi tri mac dinh.
    echo   -> Neu cai Chrome noi khac, dat bien moi truong MUSE_CHROME_PATH.
)

REM 4. Syntax verification
echo [4/4] Kiem tra ma nguon...
".venv\Scripts\python.exe" -m compileall -q server.py core scripts
if errorlevel 1 (
    echo [LOI] Kiem tra cu phap that bai!
    pause
    exit /b 1
)

echo.
echo ==============================================================
echo   CAI DAT HOAN TAT!
echo   Chay file: run_muse_agent_studio.bat de khoi dong Studio
echo   Giao dien Web: http://127.0.0.1:18630
echo ==============================================================
pause
