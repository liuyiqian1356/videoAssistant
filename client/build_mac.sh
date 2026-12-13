#!/bin/bash
# Build a macOS .app and .dmg for local testing. Run from anywhere.
# Needs a Python with Tk 8.6+ (brew install python@3.12 python-tk@3.12);
# the system Python's Tk 8.5 is unreliable on recent macOS.
set -euo pipefail
cd "$(dirname "$0")"
APP_NAME="${APP_NAME:-视频助手}"
PY="${PYTHON:-/opt/homebrew/bin/python3.12}"
LICENSE_SERVER_URL="${LICENSE_SERVER_URL:-https://120.27.187.66}"

[ -d .venv-mac ] || "$PY" -m venv .venv-mac
source .venv-mac/bin/activate
pip install -q -r requirements.txt pyinstaller
python tools/prepare_node_mac.py
python tools/prepare_media_core.py

# Both platforms read the version assigned before starting the release.
APP_VERSION="$(python tools/bump_version.py --current)"
echo "Packaging $APP_NAME $APP_VERSION"

rm -rf build "dist/$APP_NAME.app" "dist/$APP_NAME.dmg" 2>/dev/null || { sleep 1; rm -rf build "dist/$APP_NAME.app" "dist/$APP_NAME.dmg"; }
mkdir -p dist
# Bake the current HTTPS activation endpoint into the double-clicked app.
# Override LICENSE_SERVER_URL when switching to a domain.
printf '%s' "$LICENSE_SERVER_URL" > server_url.txt
trap 'rm -f server_url.txt' EXIT
pyinstaller --noconfirm --windowed --name "$APP_NAME" \
  --paths . \
  --add-binary "vendor/media-core/videoassistant-media-core:media-core" \
  --add-data "vendor/media-core/LICENSE-MIT:media-core" \
  --add-data "vendor/media-core/LICENSE-APACHE:media-core" \
  --add-data "vendor/media-core/licenses:media-core/licenses" \
  --collect-data cv2 \
  --collect-all rapidocr \
  --collect-all onnxruntime \
  --collect-all faster_whisper \
  --collect-submodules app \
  --collect-data app.jianying \
  --add-data "app/assets/models:app/assets/models" \
  --add-data "app/assets/fonts:app/assets/fonts" \
  --add-data "app/assets/demo_workbench.html:app/assets" \
  --add-data "vendor/fablecut/editor:fablecut" \
  --add-data "vendor/fablecut/VERSION.json:fablecut" \
  --add-binary "vendor/fablecut/node/node:fablecut-node" \
  --add-data "vendor/fablecut/node/LICENSE-mac:fablecut-node" \
  --add-data "server_url.txt:." \
  launcher.py

plist="dist/$APP_NAME.app/Contents/Info.plist"
for key in CFBundleShortVersionString CFBundleVersion; do
  /usr/libexec/PlistBuddy -c "Set :$key $APP_VERSION" "$plist" 2>/dev/null ||
    /usr/libexec/PlistBuddy -c "Add :$key string $APP_VERSION" "$plist"
done

# Ad-hoc sign so Apple Silicon will run it locally.
codesign --force --deep --sign - "dist/$APP_NAME.app"

if [ "${SKIP_DMG:-0}" != "1" ]; then
  rm -f "dist/$APP_NAME.dmg"
  hdiutil create -volname "$APP_NAME $APP_VERSION" -srcfolder "dist/$APP_NAME.app" -ov -format UDZO "dist/$APP_NAME-$APP_VERSION.dmg"
  cp "dist/$APP_NAME-$APP_VERSION.dmg" "dist/$APP_NAME.dmg"
  echo "Built: $PWD/dist/$APP_NAME-$APP_VERSION.dmg"
else
  echo "Built app: $PWD/dist/$APP_NAME.app"
fi
