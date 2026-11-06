@echo off
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
echo Building Windows EXE. Live output is also saved to windows-build.log
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "& { & cmd.exe /d /c build_windows.bat 2>&1 | Tee-Object -FilePath windows-build.log; exit $LASTEXITCODE }"
set "BUILD_RESULT=%ERRORLEVEL%"
echo.
echo Build exit code: %BUILD_RESULT%
pause
exit /b %BUILD_RESULT%
