@echo off
REM ==========================================================
REM  Switch camera role (entry / exit) for single-camera testing
REM  Hikvision ANPR (ISAPI): camera push URL = /hikvision/event/<camera_key>
REM
REM  Usage:
REM    switch-camera-role.bat entry    (switch to ENTRY)
REM    switch-camera-role.bat exit     (switch to EXIT)
REM    switch-camera-role.bat status   (show current mode)
REM    switch-camera-role.bat          (same as status)
REM ==========================================================

setlocal EnableDelayedExpansion
set CAM_IP=192.168.1.194
set CAM_USER=admin
set CAM_PASS=abcd@2512
set SERVER_IP=192.168.1.123
set SERVER_PORT=8000

if "%~1"=="" goto :status
if /i "%~1"=="status" goto :status
if /i "%~1"=="entry" (set "ROLE=car_entry" & set "ROLE_LABEL=ENTRY" & goto :apply)
if /i "%~1"=="exit"  (set "ROLE=car_exit"  & set "ROLE_LABEL=EXIT"  & goto :apply)
goto :usage

REM ---------- change role ----------
:apply
title CAMERA ROLE: %ROLE_LABEL%
cls
echo.
echo  ====================================================
echo                Switching to: %ROLE_LABEL%
echo  ====================================================
echo.
echo   Camera     : %CAM_IP%
echo   Push URL   : http://%SERVER_IP%:%SERVER_PORT%/hikvision/event/%ROLE%
echo.
echo  ---- sending PUT to camera... ----
echo.

echo  [1/2] PUT camera push URL...
curl --digest -u %CAM_USER%:%CAM_PASS% -s -o nul -w "       HTTP %%{http_code}\n" ^
  -X PUT "http://%CAM_IP%/ISAPI/Event/notification/httpHosts/1" ^
  -H "Content-Type: application/xml" ^
  --data "<HttpHostNotification version=\"2.0\" xmlns=\"http://www.hikvision.com/ver20/XMLSchema\"><id>1</id><url>/hikvision/event/%ROLE%</url><protocolType>HTTP</protocolType><parameterFormatType>XML</parameterFormatType><addressingFormatType>ipaddress</addressingFormatType><ipAddress>%SERVER_IP%</ipAddress><portNo>%SERVER_PORT%</portNo><httpAuthenticationMethod>none</httpAuthenticationMethod><uploadImagesDataType>URL</uploadImagesDataType></HttpHostNotification>"

REM ---- enable the selected side + disable the other in the backend ----
if /i "%~1"=="entry" set SHORT=entry
if /i "%~1"=="exit"  set SHORT=exit
echo.
echo  [2/2] POST server swap-role (%SHORT%)...
curl -s -o nul -w "       HTTP %%{http_code}\n" ^
  -X POST "http://%SERVER_IP%:%SERVER_PORT%/api/cameras/dev/swap-role/%SHORT%"

echo.
goto :banner

REM ---------- show current role ----------
:status
title CAMERA ROLE: checking...
cls
echo.
echo  ---- checking camera %CAM_IP% ... ----
echo.

for /f "delims=" %%a in ('curl --digest -u %CAM_USER%:%CAM_PASS% -s "http://%CAM_IP%/ISAPI/Event/notification/httpHosts" ^| findstr /i "url"') do (
    set "LINE=%%a"
    goto :got_status
)
:got_status
echo Raw: !LINE!
echo.

echo !LINE! | findstr /i "car_entry" >nul
if %errorlevel%==0 (
    set ROLE_LABEL=ENTRY
    set ROLE=car_entry
    goto :banner
)
echo !LINE! | findstr /i "car_exit" >nul
if %errorlevel%==0 (
    set ROLE_LABEL=EXIT
    set ROLE=car_exit
    goto :banner
)
set ROLE_LABEL=UNKNOWN
set ROLE=?
goto :banner

REM ---------- banner ----------
:banner
title CAMERA ROLE: %ROLE_LABEL%
echo.
if /i "%ROLE_LABEL%"=="ENTRY" (
    echo   #################################################
    echo   ##                                             ##
    echo   ##         ^>^>^>   E N T R Y   ^<^<^<              ##
    echo   ##         ( car_entry / entry lane )          ##
    echo   ##                                             ##
    echo   #################################################
)
if /i "%ROLE_LABEL%"=="EXIT" (
    echo   #################################################
    echo   ##                                             ##
    echo   ##          ^>^>^>   E X I T   ^<^<^<                ##
    echo   ##          ( car_exit / exit lane )            ##
    echo   ##                                             ##
    echo   #################################################
)
if /i "%ROLE_LABEL%"=="UNKNOWN" (
    echo   #################################################
    echo   ##         ROLE UNKNOWN - check camera         ##
    echo   #################################################
)
echo.
echo  ----------------------------------------------------
echo   Camera IP   : %CAM_IP%
echo   Server      : http://%SERVER_IP%:%SERVER_PORT%
echo   Push URL    : /hikvision/event/%ROLE%
echo  ----------------------------------------------------
echo.
echo   Next steps:
echo     - switch-camera-role.bat entry    (test entry flow)
echo     - switch-camera-role.bat exit     (test exit flow)
echo     - switch-camera-role.bat status   (recheck)
echo.
pause
exit /b 0

:usage
cls
echo.
echo  Usage:
echo    switch-camera-role.bat entry     (switch to ENTRY)
echo    switch-camera-role.bat exit      (switch to EXIT)
echo    switch-camera-role.bat status    (show current mode)
echo.
pause
exit /b 1