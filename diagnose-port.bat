@echo off
REM ==========================================================
REM  ANPR - diagnose why a TCP port cannot be bound
REM  Produces port-diagnose-<timestamp>.txt (send it back for help)
REM
REM  Usage:  diagnose-port.bat                 (checks 8000 and 8008)
REM          diagnose-port.bat 8010            (one port)
REM          diagnose-port.bat 8010 8020       (two ports)
REM ==========================================================

chcp 65001 >nul
cd /d "%~dp0"
title ANPR Port Diagnostics

set "LP=8000,8008"
if not "%~1"=="" set "LP=%~1"
if not "%~2"=="" set "LP=%~1,%~2"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0diagnose_port.ps1" -Ports "%LP%"

echo.
pause
exit /b 0