@echo off
REM Launch the built exe against a test license server without rebuilding.
REM Edit the URL below to wherever your server is reachable from this PC.
set APP_LICENSE_SERVER_URL=https://120.27.187.66
start "" "%~dp0dist\视频助手.exe"
