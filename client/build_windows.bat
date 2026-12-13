@echo off
REM Build a portable Windows x64 EXE on Windows with Python 3.12 x64.
REM Run this file from any directory. Requires the Python launcher (py -3.12-64).
chcp 65001 >nul
setlocal EnableExtensions
pushd "%~dp0" || exit /b 1

set "APP_NAME=视频助手"
if not defined LICENSE_SERVER_URL set "LICENSE_SERVER_URL=https://120.27.187.66"

if not exist .venv-win\Scripts\python.exe (
  py -3.12-64 -m venv .venv-win || goto :fail
)
REM Use the current mapped path; activate.bat may contain a stale drive letter.
set "PATH=%CD%\.venv-win\Scripts;%PATH%"
python -m pip install --upgrade pip || goto :fail
python -m pip install -r requirements.txt pyinstaller pywinauto || goto :fail
python -X utf8 tools\prepare_ort_windows.py || goto :fail
python -X utf8 tools\prepare_media_core.py || goto :fail
powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools\prepare_ffmpeg.ps1 || goto :fail
python -X utf8 tools\prepare_chromium.py || goto :fail

for /f "usebackq delims=" %%V in (`python tools\bump_version.py --current`) do set "APP_VERSION=%%V"
if not defined APP_VERSION goto :fail
set "FREEZER_MODE=--onefile"
if /I "%WINDOWS_PACKAGE_MODE%"=="onedir" (
  set "FREEZER_MODE=--onedir"
  set "APP_NAME=videoAssistant-%APP_VERSION%-portable"
)
echo Packaging %APP_NAME% %APP_VERSION%

echo %LICENSE_SERVER_URL%>server_url.txt
python -m PyInstaller --noconfirm --clean %FREEZER_MODE% --windowed --name "%APP_NAME%" ^
  --paths . ^
  --add-binary "vendor\media-core\videoassistant-media-core.exe;media-core" ^
  --add-data "vendor\media-core\LICENSE-MIT;media-core" ^
  --add-data "vendor\media-core\LICENSE-APACHE;media-core" ^
  --add-data "vendor\media-core\licenses;media-core/licenses" ^
  --add-binary "vendor\ffmpeg\bin\ffmpeg.exe;ffmpeg" ^
  --add-binary "vendor\ffmpeg\bin\ffprobe.exe;ffmpeg" ^
  --add-data "THIRD_PARTY_NOTICES.txt;licenses" ^
  --add-data "vendor\ffmpeg\bin\ffmpeg-build-info.txt;licenses" ^
  --add-data "vendor\ffmpeg\bin\LICENSE.txt;licenses" ^
  --add-data "vendor\fablecut\editor;fablecut" ^
  --add-data "vendor\fablecut\VERSION.json;fablecut" ^
  --add-data "vendor\fablecut\node\LICENSE;fablecut-node" ^
  --add-binary "vendor\fablecut\node\node.exe;fablecut-node" ^
  --collect-data cv2 ^
  --collect-all rapidocr ^
  --collect-all onnxruntime ^
  --collect-all faster_whisper ^
  --collect-submodules app ^
  --collect-data app.jianying ^
  --add-data "app\assets\models;app/assets/models" ^
  --add-data "app\assets\fonts;app/assets/fonts" ^
  --add-data "app\assets\demo_workbench.html;app/assets" ^
  --add-data "vendor\chromium\win64;chromium" ^
  --add-data "server_url.txt:." ^
  launcher.py
set "BUILD_EXIT=%ERRORLEVEL%"
del server_url.txt
if not "%BUILD_EXIT%"=="0" goto :fail
copy /Y THIRD_PARTY_NOTICES.txt dist\THIRD_PARTY_NOTICES.txt >nul
copy /Y vendor\ffmpeg\bin\ffmpeg-build-info.txt dist\ffmpeg-build-info.txt >nul
copy /Y vendor\ffmpeg\bin\LICENSE.txt dist\FFmpeg-GPLv3-LICENSE.txt >nul
if /I "%WINDOWS_PACKAGE_MODE%"=="onedir" (
  python -X utf8 tools\package_windows_portable.py "dist\%APP_NAME%" "%APP_VERSION%" || goto :fail
  exit /b 0
)
python -X utf8 tools\verify_windows_bundle.py "dist\%APP_NAME%.exe" || goto :fail
copy /Y "dist\%APP_NAME%.exe" "dist\%APP_NAME%-%APP_VERSION%.exe" >nul || goto :fail

echo.
echo Build OK: %~dp0dist\%APP_NAME%-%APP_VERSION%.exe
exit /b 0

:fail
if exist server_url.txt del server_url.txt
echo.
echo Build FAILED, see messages above.
exit /b 1
