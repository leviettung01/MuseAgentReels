@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ========================================================================
echo   MUSE AGENT STUDIO — 0-TOKEN STUDIO GUARDIAN (TELEGRAM MONITOR)
echo   Che do 0-Token Antigravity: Bao cao 60p (08h-20h VN) + Quet kenh 2h
echo   Giu AI Agent ngu 0 token khi he thong dang render hoac ranh roi
echo ========================================================================
if not exist ".venv\Scripts\python.exe" (
    echo [LOI] Chua co .venv — hay chay install.bat truoc!
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -u scripts\studio_guardian.py
pause
