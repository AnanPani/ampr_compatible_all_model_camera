@echo off
REM ==========================================================
REM  ANPR Kiosk - opens Chrome with silent (kiosk) printing
REM  Usage:  start-anpr-kiosk.bat [URL]
REM          no URL = use the default below
REM ==========================================================

chcp 65001 >nul
set "ANPR_URL=%~1"
if "%ANPR_URL%"=="" set "ANPR_URL=http://192.168.1.123:8000"

REM separate profile so kiosk settings do not mix with normal Chrome
set "PROFILE_DIR=%USERPROFILE%\AppData\Local\ANPR-Kiosk"

REM find Chrome, fall back to Edge
set "CHROME=C:\Program Files\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
if not exist "%CHROME%" set "CHROME=C:\Program Files\Microsoft\Edge\Application\msedge.exe"

if not exist "%CHROME%" (
    echo [ERROR] Chrome / Edge not found - please install Chrome first.
    pause
    exit /b 1
)

REM --kiosk-printing  = print immediately, no dialog
REM --no-first-run    = no first-run prompts
REM --disable-features=PrintCompositorLPAC = workaround for some builds
start "" "%CHROME%" ^
  --user-data-dir="%PROFILE_DIR%" ^
  --kiosk-printing ^
  --no-first-run ^
  --no-default-browser-check ^
  --disable-features=PrintCompositorLPAC ^
  "%ANPR_URL%"