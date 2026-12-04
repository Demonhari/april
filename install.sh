#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [ "$(uname -s)" != Darwin ]; then echo "Build APRIL on macOS."; exit 1; fi
source ./python.sh
april_prepare_venv
.venv-chat/bin/python -m pip install -r requirements.txt 'pyinstaller>=6.11,<7'
set --
if [ -n "${APRIL_SIGN_IDENTITY:-}" ]; then
  set -- --codesign-identity "$APRIL_SIGN_IDENTITY" --osx-entitlements-file "$PWD/scripts/entitlements.plist"
fi
.venv-chat/bin/python -m PyInstaller --noconfirm --clean --windowed --onedir \
  --name APRIL --osx-bundle-identifier local.april.chat \
  --distpath .april-build/dist --workpath .april-build/work --specpath .april-build \
  --add-data "$PWD/april.html:." --add-data "$PWD/extension_ui.js:." \
  --add-data "$PWD/memory_work_ui.js:." --add-data "$PWD/desktop_ui.js:." \
  --add-data "$PWD/production_ui.js:." --hidden-import webview.platforms.cocoa \
  --hidden-import keyring.backends.macOS --hidden-import Speech \
  --hidden-import AVFoundation --hidden-import Foundation \
  --hidden-import NaturalLanguage --hidden-import Vision --hidden-import Quartz \
  --hidden-import ApplicationServices --hidden-import AppKit --hidden-import CoreMedia \
  --collect-all playwright --collect-all jsonschema "$@" "$PWD/app.py"
.venv-chat/bin/python - <<'PY'
import plistlib
from pathlib import Path
path = Path('.april-build/dist/APRIL.app/Contents/Info.plist')
with path.open('rb') as stream:
    info = plistlib.load(stream)
info['NSMicrophoneUsageDescription'] = 'APRIL uses the microphone only during voice sessions you start. Audio is transcribed on this Mac.'
info['NSSpeechRecognitionUsageDescription'] = 'APRIL uses Apple on-device speech recognition for voice conversations. It does not send your microphone audio to a server.'
info['CFBundleShortVersionString'] = '2.0.0'
info['CFBundleVersion'] = '20000'
with path.open('wb') as stream:
    plistlib.dump(info, stream)
PY
# The privacy descriptions change the bundle after PyInstaller signs it.
# Re-sign the finished local build; this is ad-hoc signing, not notarization.
if [ -n "${APRIL_SIGN_IDENTITY:-}" ]; then
  /usr/bin/codesign --force --options runtime --timestamp \
    --entitlements "$PWD/scripts/entitlements.plist" --sign "$APRIL_SIGN_IDENTITY" "$PWD/.april-build/dist/APRIL.app"
else
  /usr/bin/codesign --force --deep --sign - "$PWD/.april-build/dist/APRIL.app"
fi
/usr/bin/codesign --verify --deep --strict "$PWD/.april-build/dist/APRIL.app"
echo "Built: $PWD/.april-build/dist/APRIL.app"
