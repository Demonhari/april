#!/bin/bash
# Explicit opt-in: downloads Python/dependencies and builds an isolated local image.
set -euo pipefail
APRIL_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ -x "$APRIL_ROOT/.venv-chat/bin/python" ]]; then
  APRIL_PYTHON="$APRIL_ROOT/.venv-chat/bin/python"
else
  APRIL_PYTHON="${APRIL_PYTHON:-python3}"
fi
exec "$APRIL_PYTHON" "$APRIL_ROOT/container_analytics.py" --setup
