#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [ "$(uname -s)" != Darwin ]; then echo "Build APRIL on macOS."; exit 1; fi
source ./python.sh
april_prepare_venv
.venv-chat/bin/python -m pip install -r requirements.txt 'pyinstaller>=6.11,<7'
# Intel source builds may link a newer Homebrew libssl.3 than Python ships.
# Keep the installed cryptography version, rebuilding only dynamic OpenSSL
# bindings with static libraries so PyInstaller cannot flatten unlike copies.
.venv-chat/bin/python packaging_checks.py --prepare-cryptography
.venv-chat/bin/python packaging_checks.py --runtime-smoke
.venv-chat/bin/python voice_engine/prepare.py
.venv-chat/bin/python local_voice.py
.venv-chat/bin/python build_identity.py --write-build
set --
if [ -n "${APRIL_SIGN_IDENTITY:-}" ]; then
  set -- --codesign-identity "$APRIL_SIGN_IDENTITY" --osx-entitlements-file "$PWD/scripts/entitlements.plist"
fi
while IFS= read -r april_asset; do
  set -- "$@" --add-data "$PWD/$april_asset:."
done < <(.venv-chat/bin/python -c 'from ui_bundle import ASSETS; print("\n".join(ASSETS))')
.venv-chat/bin/python -m PyInstaller --noconfirm --clean --windowed --onedir \
  --name APRIL --osx-bundle-identifier local.april.chat \
  --distpath .april-build/dist --workpath .april-build/work --specpath .april-build \
  --add-data "$PWD/worktree_runtime.py:." --add-data "$PWD/site_runtime.py:." --add-data "$PWD/site_start.py:." --add-data "$PWD/site_releases.py:." --add-data "$PWD/site_gateway.py:." --add-data "$PWD/april.html:." --hidden-import webview.platforms.cocoa \
  --add-data "$PWD/.april-build/build_identity.json:." \
  --add-data "$PWD/.april-build/voice-models:voice-models" \
  --add-binary "$PWD/.april-build/libapril_whisper.dylib:." \
  --collect-binaries onnxruntime \
  --collect-binaries sherpa_onnx --hidden-import sherpa_onnx.lib._sherpa_onnx \
  --add-data "$PWD/evals/response_cases.json:evals" \
  --add-data "$PWD/scripts/infinity_worker.py:scripts" \
  --add-data "$PWD/scripts/preview_seccomp.json:scripts" \
  --add-data "$PWD/scripts/preview_seccomp.LICENSE:scripts" \
  --add-data "$PWD/scripts/preview_container_entry.py:scripts" \
  --add-data "$PWD/Dockerfile.analytics:." \
  --add-data "$PWD/scripts/analytics_container_entry.py:scripts" \
  --add-data "$PWD/scripts/analytics_seccomp.json:scripts" \
  --add-data "$PWD/scripts/analytics_seccomp.LICENSE:scripts" \
  --hidden-import keyring.backends.macOS --hidden-import Speech \
  --hidden-import ScreenCaptureKit --hidden-import dispatch \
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
info['NSCameraUsageDescription'] = 'APRIL shares camera frames only during time-limited visual sessions that you approve.'
info['NSAudioCaptureUsageDescription'] = 'APRIL uses system audio for on-device meeting transcripts you request.'
info['NSMicrophoneUsageDescription'] = 'APRIL uses the microphone only for voice sessions and meeting notes you start. On-device voice stays on this Mac. Optional real-time audio sends microphone audio to OpenAI after a separate session review.'
info['NSSpeechRecognitionUsageDescription'] = 'APRIL uses Apple on-device speech recognition for voice conversations. It does not send your microphone audio to a server.'
info['CFBundleShortVersionString'] = '2.8.0'
info['CFBundleVersion'] = '20800'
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
# Exercise the real signed executable after all normal application imports.
# A successful PyInstaller build alone does not establish a working dylib set.
"$PWD/.april-build/dist/APRIL.app/Contents/MacOS/APRIL" --april-packaging-smoke
echo "Built: $PWD/.april-build/dist/APRIL.app"
