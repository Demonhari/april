#!/bin/bash
# Explicit opt-in: downloads the pinned browser image and builds a local runtime.
set -euo pipefail
APRIL_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ -x "$APRIL_ROOT/.venv-chat/bin/python" ]]; then
  APRIL_PYTHON="$APRIL_ROOT/.venv-chat/bin/python"
else
  APRIL_PYTHON="${APRIL_PYTHON:-python3}"
fi
exec "$APRIL_PYTHON" "$APRIL_ROOT/container_preview.py" --setup
