@echo off
REM ==========================================================
REM  ANPR - install Python packages
REM  (safe to run again; requirements.txt is ASCII-only so it works
REM   on Thai/any Windows code page)
REM ==========================================================

chcp 65001 >nul
cd /d "%~dp0"
title ANPR Install

set "PY=py -3"
where py >nul 2>&1 || set "PY=python"

echo ==========================================================
echo  Installing packages for ANPR Command Center
echo ==========================================================
%PY% --version
if errorlevel 1 (
    echo [ERROR] Python not found. Install Python 3.11 or newer first.
    pause
    exit /b 1
)

%PY% -m pip install --upgrade pip
%PY% -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo [ERROR] pip install failed - see the messages above.
    pause
    exit /b 1
)

echo.
echo ==========================================================
echo  Done. Next: double-click start-server.bat
echo ==========================================================
pause
exit /b 0