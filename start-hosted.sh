#!/usr/bin/env bash
# APRIL hosted-only local preview: no model downloads, runtimes or inference daemons.
set -euo pipefail
cd "$(dirname "$0")"

TOKEN_DIR="${HOME}/.config/april"
TOKEN_FILE="${TOKEN_DIR}/hosted-owner.token"
mkdir -p "${TOKEN_DIR}"
chmod 700 "${TOKEN_DIR}"
if [[ -z "${APRIL_HOSTED_OWNER_TOKEN:-}" ]]; then
  if [[ ! -e "${TOKEN_FILE}" ]]; then
    (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(48))' > "${TOKEN_FILE}")
  fi
  chmod 600 "${TOKEN_FILE}"
  APRIL_HOSTED_OWNER_TOKEN="$(cat "${TOKEN_FILE}")"
  export APRIL_HOSTED_OWNER_TOKEN
fi
export APRIL_HOSTED_BIND="127.0.0.1"
export APRIL_HOSTED_PORT="${APRIL_HOSTED_PORT:-8792}"
export APRIL_HOME="${APRIL_HOME:-${HOME}/.config/april}"
echo "APRIL hosted-only API: http://127.0.0.1:${APRIL_HOSTED_PORT}/health"
echo "No local models will be started. Provider connections remain opt-in."
echo "Owner token is stored at ${TOKEN_FILE}; do not share it."
exec python3 -m services.tri_triag.hosted_server
