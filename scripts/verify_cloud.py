"""Network-free verification of the cloud control plane; not hardware/provider acceptance."""

from __future__ import annotations

import compileall
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
paths = [
    "services/cloud",
    "services/april_runtime/cloudflare_backend.py",
    "apps/device_agent",
    "skills/devices.py",
]
for path in paths:
    compiled = (
        compileall.compile_dir(ROOT / path, quiet=1)
        if (ROOT / path).is_dir()
        else compileall.compile_file(ROOT / path, quiet=1)
    )
    if not compiled:
        raise SystemExit("Compilation failed: " + path)
result = subprocess.run(
    [sys.executable, "-m", "unittest", "discover", "-s", "cloud_tests", "-v"], cwd=ROOT, check=False
)
if result.returncode:
    raise SystemExit(result.returncode)
print(
    "Cloud unit/protocol tests PASS. Live OCI, Cloudflare, Android, ma"
    "cOS and Windows acceptance is NOT implied."
)
