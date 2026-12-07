"""Non-secret source provenance for local and packaged APRIL builds."""
import functools
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SHA = re.compile(r"[0-9a-f]{40}")


def normalize(value):
    if not isinstance(value, dict):
        value = {}
    commit = value.get("commit")
    dirty = value.get("dirty")
    return {"commit": commit if isinstance(commit, str) and SHA.fullmatch(commit) else None,
            "dirty": dirty if type(dirty) is bool else None,
            "packaged": bool(getattr(sys, "frozen", False))}


def source_identity(root=ROOT):
    def git(*args):
        return subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *args],
                              cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              text=True, timeout=4, check=True).stdout
    try:
        commit = git("rev-parse", "--verify", "HEAD").strip()
        if not SHA.fullmatch(commit):
            return normalize({})
    except (OSError, ValueError, subprocess.SubprocessError):
        return normalize({})
    try:
        dirty = bool(git("status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=all").strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        dirty = None
    return normalize({"commit": commit, "dirty": dirty})


@functools.lru_cache(maxsize=1)
def identity():
    if getattr(sys, "frozen", False):
        path = ROOT / "build_identity.json"
        try:
            if path.stat().st_size > 4096:
                return normalize({})
            return normalize(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, UnicodeError):
            return normalize({})
    return source_identity()


def compare_source(local, remote):
    if not isinstance(remote, str) or not SHA.fullmatch(remote):
        return {"source_differs": None, "note": "No valid main commit was returned."}
    commit = normalize(local)["commit"]
    if commit is None:
        return {"source_differs": None, "note": "The installed source commit is unknown."}
    differs = commit != remote
    if normalize(local)["dirty"] is not False:
        note = "Local source cleanliness is not established; compare the build manually."
    elif differs:
        note = "The installed source commit differs from main. This does not establish ancestry or release availability."
    else:
        note = "The recorded clean source commit matches main."
    return {"source_differs": differs, "note": note}


if __name__ == "__main__":
    if sys.argv[1:] != ["--write-build"]:
        raise SystemExit("Use --write-build to record the local package source.")
    target = ROOT / ".april-build" / "build_identity.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(source_identity(), sort_keys=True), encoding="utf-8")
