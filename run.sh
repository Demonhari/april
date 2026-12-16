#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [ "$(uname -s)" != Darwin ]; then echo "APRIL is a macOS desktop app."; exit 1; fi
source ./python.sh
april_prepare_venv
.venv-chat/bin/python -m pip install -r requirements.txt
.venv-chat/bin/python voice_engine/prepare.py
exec .venv-chat/bin/python app.py
