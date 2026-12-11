@echo off
REM ==========================================================
REM  ANPR All-in-One Launcher
REM    - checks ports first (if 8000 is blocked / in use, picks the next free port)
REM    - prevents double start (if already running, just opens the browser)
REM    - opens Chrome kiosk-print mode (silent print, no dialog)
REM  Real logic lives in start_server.py  (edit there, not here)
REM ==========================================================

cd /d "%~dp0"
title ANPR Server
chcp 65001 >nul

REM ----- fixed JWT secret: keep browser tokens valid across restarts -----
if "%JWT_SECRET%"=="" set "JWT_SECRET=anpr-local-fixed-secret-change-me-in-production"

REM ----- pick interpreter: py launcher if available, else python -----
set "PY=py -3"
where py >nul 2>&1 || set "PY=python"

%PY% start_server.py %*

echo.
echo ==========================================================
echo  Close this window to stop the server.
echo ==========================================================
pause
exit /b 0