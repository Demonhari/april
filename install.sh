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
  --hidden-import keyring.backends.macOS "$PWD/app.py"
echo "Built: $PWD/.april-build/dist/APRIL.app"
