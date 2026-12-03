#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
source ./python.sh
april_select_python
"$PYTHON" -m unittest discover -s tests -v
