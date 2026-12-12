"""Credential-free export of a fixed, commit-pinned repository checkout program."""
import time
import uuid
from pathlib import Path

from chat import ChatError
from coding_lifecycle import repository_target
from git_changes import SHA


def clone_plan(repository, branch, head, parent):
    repository, branch = repository_target(repository, branch)
    if not isinstance(head, str) or not SHA.fullmatch(head):
        raise ChatError("GitHub did not return an exact repository commit.")
    parent = Path(parent).resolve(strict=True)
    if not parent.is_dir():
        raise ChatError("Choose a destination folder.")
    name = repository.split("/")[1]
    if name in {".", "..", ".git"} or name.startswith("."):
        raise ChatError("Use an ordinary repository destination name.")
    destination = parent / name
    if destination.exists() or destination.is_symlink():
        raise ChatError("The destination already exists. Choose a different parent folder; existing files are never replaced.")
    info = parent.stat()
    return {"id": uuid.uuid4().hex, "repository": repository, "branch": branch, "head": head,
        "parent": str(parent), "parent_identity": [info.st_dev, info.st_ino], "name": name,
        "expires_at": time.time() + 86400}


def program(plan, *, dependencies=False):
    body = PROGRAM
    if dependencies:
        from bootstrap_program import PROGRAM as setup
        support = setup.partition("def main():")[0]
        body = support + body.replace('    print("No tests or package installation were run.")', DEPENDENCIES)
        body = body.replace("package installation are disabled.", "automatic installation are disabled. A separate dependency review follows.")
        body = body.replace("prepare dependencies and run", "check readiness and run")
    return ("#!/usr/bin/env python3\n\"\"\"Review, then run with Python 3.11+. Exported by APRIL.\"\"\"\nPLAN = " + repr(plan) + "\n" + body).encode("utf-8")


DEPENDENCIES = r'''
    manifests = {}
    for name in ("package.json", "package-lock.json", "requirements.txt"):
        if (destination / name).exists():
            raw = read_manifest(destination, name)
            expected = run(["rev-parse", "--verify", PLAN["head"] + ":" + name], True).strip()
            actual = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest().encode()
            if actual != expected:
                raise RuntimeError("The dependency manifest differs from the pinned commit.")
            manifests[name] = hashlib.sha256(raw).hexdigest()
    recipes = []
    if {"package.json", "package-lock.json"} <= manifests.keys():
        recipes.append("npm")
    if "requirements.txt" in manifests:
        recipes.append("python")
    if not recipes:
        print("No supported dependency set found. No packages or tests ran.")
        return
    print("Dependency manifest hashes (SHA-256):", json.dumps(manifests))
    prepare_dependencies({"kind": "dependencies", "workspace": str(destination),
        "identity": [created.st_dev, created.st_ino], "allow_scripts": False,
        "manifests": manifests, "recipes": recipes, "expires_at": PLAN["expires_at"]})
'''


PROGRAM = r'''
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time


def checked_parent():
    root = Path(PLAN["parent"])
    if not root.is_absolute() or any(p.is_symlink() for p in (root, *root.parents)):
        raise RuntimeError("The destination path changed or contains a symbolic link.")
    info = root.stat()
    if not stat.S_ISDIR(info.st_mode) or [info.st_dev, info.st_ino] != PLAN["parent_identity"]:
        raise RuntimeError("The destination folder changed. Export a fresh checkout program.")
    return root


def environment():
    env = {key: os.environ[key] for key in ("PATH", "HOME", "USER", "LANG", "TMPDIR", "SYSTEMROOT", "WINDIR") if key in os.environ}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "1", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1"})
    return env


def main():
    if sys.version_info < (3, 11) or time.time() > PLAN["expires_at"]:
        raise RuntimeError("Use Python 3.11+ and a checkout program exported in the last 24 hours.")
    parent = checked_parent()
    destination = parent / PLAN["name"]
    if destination.exists() or destination.is_symlink():
        raise RuntimeError("The destination already exists; choose a different parent in APRIL.")
    executable = shutil.which("git")
    if not executable or Path(executable).resolve().is_relative_to(destination):
        raise RuntimeError("Install Git outside the selected destination first.")
    git = [executable, "--no-pager", "-c", "core.hooksPath=" + os.devnull,
        "-c", "core.fsmonitor=false", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
        "-c", "credential.helper=", "-c", "submodule.recurse=false"]
    url = "https://github.com/" + PLAN["repository"] + ".git"
    print("APRIL repository checkout review")
    print("Repository:", url)
    print("Destination:", destination)
    print("Commit:", PLAN["head"], "Branch:", PLAN["branch"])
    print("Downloads only the selected commit; hooks, submodules, credential helpers and package installation are disabled.")
    print("No APRIL credentials were exported. Git may ask you directly in Terminal to authorize a private repository.")
    if input("Type CHECK OUT to create this new folder, or anything else to cancel: ").strip() != "CHECK OUT":
        print("Cancelled. No folder or Git command was created.")
        return
    checked_parent()
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if [info.st_dev, info.st_ino] != PLAN["parent_identity"]:
            raise RuntimeError("The destination folder changed.")
        os.mkdir(PLAN["name"], 0o700, dir_fd=fd)
        created = os.stat(PLAN["name"], dir_fd=fd, follow_symlinks=False)
    finally:
        os.close(fd)
    def run(arguments, capture=False):
        checked_parent()
        info = destination.lstat()
        if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != (created.st_dev, created.st_ino):
            raise RuntimeError("The new checkout folder changed.")
        result = subprocess.run(git + arguments, cwd=destination, env=environment(), shell=False,
            stdout=subprocess.PIPE if capture else None, timeout=300, check=True)
        return result.stdout if capture else None
    with tempfile.TemporaryDirectory(prefix="april-git-template-") as template:
        run(["init", "--template=" + template])
        run(["remote", "add", "origin", url])
        run(["fetch", "--no-tags", "--no-recurse-submodules", "--depth=1", "origin", PLAN["head"]])
        actual = run(["rev-parse", "--verify", "FETCH_HEAD^{commit}"], True)
        if actual.strip() != PLAN["head"].encode("ascii"):
            raise RuntimeError("The downloaded commit did not match the review; no checkout was performed.")
        run(["checkout", "--no-track", "-b", PLAN["branch"], PLAN["head"]])
        if run(["rev-parse", "--verify", "HEAD"], True).strip() != PLAN["head"].encode("ascii"):
            raise RuntimeError("The checkout did not retain the selected commit.")
    print("Checked out the exact reviewed commit. Return to Coding workspace, choose this folder, prepare dependencies and run your saved goal.")
    print("No tests or package installation were run.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, EOFError, KeyboardInterrupt, subprocess.SubprocessError) as error:
        print("Checkout stopped:", str(error), file=sys.stderr)
        print("A partial new folder may remain. Inspect it before choosing another destination; this program never overwrites a checkout.", file=sys.stderr)
        sys.exit(1)
'''
