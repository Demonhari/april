#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [ "$(uname -s)" != Darwin ]; then echo "APRIL is a macOS desktop app."; exit 1; fi
PYTHON="${APRIL_PYTHON:-python3}"
"$PYTHON" -c 'import sys; assert (3,11) <= sys.version_info[:2] <= (3,13), "Python 3.11–3.13 required"'
if [ ! -x .venv-chat/bin/python ]; then "$PYTHON" -m venv .venv-chat; fi
.venv-chat/bin/python -m pip install -r requirements.txt
exec .venv-chat/bin/python app.py
