#!/bin/bash
# Safe fast-forward upgrade for the owner-installed APRIL personal preview.
set -euo pipefail
umask 077
ROOT="$(cd -- "$(dirname -- "$0")" && pwd -P)"
cd "$ROOT"
if [[ "$#" -gt 1 ]]; then
  echo "Usage: ./update.sh [--no-pull]" >&2
  exit 1
fi
if [[ "$#" -eq 1 && "$1" != "--no-pull" ]]; then
  echo "Unknown argument. Use --no-pull for a detached preview checkout." >&2
  exit 1
fi
if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "APRIL updates must run on macOS." >&2
  exit 1
fi
if [[ -n "$(git status --porcelain)" ]]; then
  echo "APRIL: local edits detected; no stash or reset will be performed." >&2
  echo "A conflicting pull will fail safely; the installer packages committed HEAD only." >&2
fi
if [[ "$#" -eq 0 ]]; then
  git symbolic-ref --quiet HEAD >/dev/null || {
    echo "Detached checkout. Use ./update.sh --no-pull." >&2
    exit 1
  }
  git rev-parse --verify '@{upstream}' >/dev/null 2>&1 || {
    echo "No tracking branch. Set upstream or use ./update.sh --no-pull." >&2
    exit 1
  }
  git pull --ff-only
fi
exec "$ROOT/install.sh" --install
