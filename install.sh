#!/bin/bash
# Build a genuine APRIL personal-Mac DMG. No sudo or model downloads.
set -euo pipefail
umask 077
ROOT="$(cd -- "$(dirname -- "$0")" && pwd -P)"
cd "$ROOT"
PYTHON="$(printenv APRIL_PYTHON 2>/dev/null || true)"
if [[ -z "$PYTHON" ]]; then
  for candidate in python3.12 python3.11 python3.13 python3; do
    FOUND="$(command -v "$candidate" 2>/dev/null || true)"
    if [[ -n "$FOUND" ]] && "$FOUND" -c 'import sys; assert (3,11) <= sys.version_info[:2] < (3,14)' >/dev/null 2>&1; then
      PYTHON="$FOUND"
      break
    fi
  done
fi
if [[ -z "$PYTHON" ]] || ! "$PYTHON" -c 'import sys; assert (3,11) <= sys.version_info[:2] < (3,14)' >/dev/null 2>&1; then
  echo "Activate april-dev-312 or install Python 3.11-3.13." >&2
  exit 1
fi
exec "$PYTHON" -m scripts.macos_preview "$@"
