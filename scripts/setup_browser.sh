#!/bin/bash
# Explicit optional download; APRIL never installs browser binaries at runtime.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ "$(uname -s)" != Darwin ]; then
  echo "Set up APRIL's optional browser on your Mac." >&2
  exit 1
fi
source ./python.sh
april_prepare_venv
.venv-chat/bin/python -m pip install -r requirements.txt
.venv-chat/bin/python -m playwright install chromium
echo "Browser component ready. Open APRIL → Capabilities → Browser to enable it for this session."
