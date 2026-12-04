#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [ "$(uname -s)" != Darwin ]; then echo "Build APRIL on macOS."; exit 1; fi
source ./python.sh
april_prepare_venv
.venv-chat/bin/python -m pip install -r requirements.txt 'pyinstaller>=6.11,<7'
.venv-chat/bin/python -m PyInstaller --noconfirm --clean --windowed --onedir \
  --name APRIL --osx-bundle-identifier local.april.chat \
  --distpath .april-build/dist --workpath .april-build/work --specpath .april-build \
  --add-data "$PWD/april.html:." --hidden-import webview.platforms.cocoa \
  --hidden-import keyring.backends.macOS --hidden-import Speech \
  --hidden-import AVFoundation --hidden-import Foundation \
  --hidden-import NaturalLanguage --hidden-import Vision --hidden-import Quartz \
  --collect-all playwright --collect-all jsonschema "$PWD/app.py"
.venv-chat/bin/python - <<'PY'
import plistlib
from pathlib import Path
path = Path('.april-build/dist/APRIL.app/Contents/Info.plist')
with path.open('rb') as stream:
    info = plistlib.load(stream)
info['NSMicrophoneUsageDescription'] = 'APRIL uses the microphone only during voice sessions you start. Audio is transcribed on this Mac.'
info['NSSpeechRecognitionUsageDescription'] = 'APRIL uses Apple on-device speech recognition for voice conversations. It does not send your microphone audio to a server.'
with path.open('wb') as stream:
    plistlib.dump(info, stream)
PY
# The privacy descriptions change the bundle after PyInstaller signs it.
# Re-sign the finished local build; this is ad-hoc signing, not notarization.
/usr/bin/codesign --force --deep --sign - "$PWD/.april-build/dist/APRIL.app"
echo "Built: $PWD/.april-build/dist/APRIL.app"
