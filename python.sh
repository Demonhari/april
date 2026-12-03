#!/bin/bash
# Sourced from the repository root by run.sh, install.sh and verify.sh.

april_supported_python() {
    [ -n "$1" ] && command -v "$1" >/dev/null 2>&1 &&
        "$1" -c 'import sys; sys.exit(not ((3, 11) <= sys.version_info[:2] <= (3, 13)))' >/dev/null 2>&1
}

april_select_python() {
    if [ -n "${APRIL_PYTHON:-}" ]; then
        if april_supported_python "$APRIL_PYTHON"; then
            PYTHON="$APRIL_PYTHON"
            return 0
        fi
        echo "APRIL_PYTHON is not a working Python 3.11–3.13: $APRIL_PYTHON" >&2
        return 1
    fi
    local candidate version prefix
    if april_supported_python .venv-chat/bin/python; then
        PYTHON=.venv-chat/bin/python
        return 0
    fi
    if april_supported_python python3; then
        PYTHON="$(command -v python3)"
        return 0
    fi
    for version in 3.12 3.11 3.13; do
        for prefix in /usr/local /opt/homebrew; do
            candidate="$prefix/opt/python@$version/bin/python$version"
            if april_supported_python "$candidate"; then
                PYTHON="$candidate"
                return 0
            fi
        done
        for candidate in "python$version" "/Library/Frameworks/Python.framework/Versions/$version/bin/python$version"; do
            if april_supported_python "$candidate"; then
                PYTHON="$(command -v "$candidate")"
                return 0
            fi
        done
    done
    echo "APRIL requires Python 3.11–3.13. Install Python 3.12 or set APRIL_PYTHON to an installed compatible interpreter." >&2
    return 1
}

april_prepare_venv() {
    april_select_python || return 1
    if [ -e .venv-chat ] || [ -L .venv-chat ]; then
        if ! april_supported_python .venv-chat/bin/python; then
            echo "Existing .venv-chat is incompatible or broken. Rename it to a backup, then rerun APRIL." >&2
            return 1
        fi
    else
        "$PYTHON" -m venv .venv-chat || return 1
    fi
}
