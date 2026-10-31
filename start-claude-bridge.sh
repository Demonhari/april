#!/bin/bash
# Run the official Claude CLI within the owner's interactive Terminal ancestry.
set -euo pipefail
umask 077
ROOT="$(cd -- "$(dirname -- "$0")" && pwd -P)"
cd "$ROOT"
PYTHON="${APRIL_PYTHON:-$(command -v python || true)}"
if [[ -z "$PYTHON" ]] || ! "$PYTHON" -c 'import sys; assert (3, 11) <= sys.version_info[:2] < (3, 14)' >/dev/null 2>&1; then
  echo "Activate the april-dev-312 Conda environment first." >&2
  exit 1
fi
exec "$PYTHON" -m services.developer.terminal_bridge
