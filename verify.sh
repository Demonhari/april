#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
PYTHON="${APRIL_PYTHON:-python3}"
if [ -x .venv-chat/bin/python ]; then PYTHON=.venv-chat/bin/python; fi
"$PYTHON" -m unittest discover -s tests -v
