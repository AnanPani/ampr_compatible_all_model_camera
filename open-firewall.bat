@echo off
REM ==========================================================
REM  ANPR - open inbound TCP ports in Windows Firewall
REM
REM  Usage:
REM    open-firewall.bat                allow TCP 8000 and 8008 (LAN only)
REM    open-firewall.bat 8010           allow a specific port
REM    open-firewall.bat remove         remove the rules
REM ==========================================================

chcp 65001 >nul
cd /d "%~dp0"
title ANPR Firewall

set "ACTION=%~1"
set "PORT1=%~1"
set "PORT2=%~2"

REM --- self elevate ---
net session >nul 2>&1
if errorlevel 1 (
    echo.
    echo  [INFO] Administrator rights are required - asking for elevation...
    if /i "%PORT1%"=="remove" (
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList 'remove' -Verb RunAs"
    ) else if "%PORT1%"=="" (
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    ) else (
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%PORT1%','%PORT2%' -Verb RunAs"
    )
    exit /b
)

if /i "%ACTION%"=="remove" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0open_firewall.ps1" -Remove
    goto :done
)

if "%PORT1%"=="" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0open_firewall.ps1"
) else if "%PORT2%"=="" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0open_firewall.ps1" -Ports %PORT1%
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0open_firewall.ps1" -Ports %PORT1%,%PORT2%
)

:done
echo.
pause
exit /b 0