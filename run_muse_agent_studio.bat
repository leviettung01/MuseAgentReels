@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ======================================================
echo   MUSE AGENT STUDIO — Multi-Account Video AI + MCP
echo   Web UI: http://127.0.0.1:18630
echo   MCP:    http://127.0.0.1:18630/mcp
echo ======================================================
if not exist ".venv\Scripts\python.exe" (
    echo [THONG BAO] Chua co .venv — dang tu dong chay install.bat...
    call install.bat
    if not exist ".venv\Scripts\python.exe" exit /b 1
)
powershell -NoProfile -Command "$c = Get-NetTCPConnection -LocalPort 18630 -State Listen -ErrorAction SilentlyContinue; if ($c) { exit 0 } else { exit 1 }"
if not errorlevel 1 (
    echo [THONG BAO] Muse Agent Studio dang chay san tren cong 18630.
    echo [THONG BAO] Dang mo giao dien Web moi nhat tai http://127.0.0.1:18630 ...
    start "" http://127.0.0.1:18630/
    timeout /t 3 /nobreak >nul
    exit /b 0
)
start "" cmd /c "timeout /t 2 /nobreak >nul && start "" http://127.0.0.1:18630/"
".venv\Scripts\python.exe" server.py
pause
