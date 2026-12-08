#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
# Keep the Git mode as well as the working-tree mode correct. A shell syntax
# check alone cannot detect a non-executable installer on a clean checkout.
for script in run.sh install.sh update.sh verify.sh scripts/setup_browser.sh scripts/setup_preview.sh scripts/setup_analytics.sh scripts/release.sh; do
    if [[ ! -x "$script" ]]; then
        echo "APRIL executable script missing execute permission: $script" >&2
        exit 1
    fi
    if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        entry="$(git ls-files --stage -- "$script")"
        if [[ "$entry" != 100755\ * ]]; then
            echo "APRIL executable script must have Git mode 100755: $script" >&2
            exit 1
        fi
    fi
done
source ./python.sh
april_select_python
"$PYTHON" -m unittest discover -s tests -v
