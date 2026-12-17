@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ========================================================================
echo   MUSE AGENT STUDIO — MULTI-SUBAGENT TELEGRAM BOT (RESEARCH + RENDER)
echo   Research Pool: 4 luong | Render Pool: 4 luong | Reply Router: BAT
echo   Lenh: /scan @user, /kalo, /sp, /crawl, /dl, /video, /remux, /tasks
echo ========================================================================
if not exist ".venv\Scripts\python.exe" (
    echo [LOI] Chua co .venv — hay chay install.bat truoc!
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -u -m core.telegram_bridge run-bot
pause
