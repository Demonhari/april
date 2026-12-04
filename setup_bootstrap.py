"""Source-pinned, native-exported setup programs; never run inside APRIL."""
import json
import time
import uuid

from bootstrap_program import PROGRAM
from chat import ChatError


def runtime_plan():
    return {"id": uuid.uuid4().hex, "kind": "runtime", "expires_at": time.time() + 86400,
            "allow_scripts": True, "recipes": ["codex"]}


def dependency_plan(workspace, owner, allow_scripts=False):
    if type(allow_scripts) is not bool:
        raise ChatError("Choose whether package install scripts are allowed.")
    folder = workspace._require(owner)
    manifests, recipes = {}, []
    for name in ("package.json", "package-lock.json", "requirements.txt"):
        try:
            row = workspace.read(owner, name)
        except ChatError:
            continue
        manifests[name] = row["sha256"]
    if {"package.json", "package-lock.json"}.issubset(manifests):
        recipes.append("npm")
    if "requirements.txt" in manifests:
        recipes.append("python")
    if not recipes:
        raise ChatError("Choose a folder with requirements.txt or package.json plus package-lock.json. Custom package managers and source dependencies need their own reviewed setup.")
    return {"id": uuid.uuid4().hex, "kind": "dependencies", "expires_at": time.time() + 86400,
            "workspace": str(folder), "identity": list(workspace.identity), "manifests": manifests,
            "recipes": recipes, "allow_scripts": allow_scripts}


def program(plan):
    # repr is Python data serialization, never shell interpolation. The fixed
    # implementation cannot be replaced by a project file or model response.
    return ("#!/usr/bin/env python3\n\"\"\"Review, then run with Python 3.11+. Exported by APRIL.\"\"\"\n"
            + "PLAN = " + repr(plan) + "\n" + PROGRAM).encode("utf-8")


def summary(plan):
    if plan["kind"] == "runtime":
        return "Install the official @openai/codex npm package under ~/.local/share/april-tools. The standalone program requires npm and Python 3.11+, shows its exact command and asks before downloading. Package install scripts can run with your account permissions."
    return ("Prepare dependencies in " + plan["workspace"] + ".\n\n"
            "Selected setup: " + ", ".join(plan["recipes"]) + ".\n"
            "Manifest hashes: " + json.dumps(plan["manifests"], indent=2) + "\n\n"
            + ("Package install/build scripts are allowed and may execute code with your account permissions." if plan["allow_scripts"] else
               "npm lifecycle scripts and Python source builds are disabled. Existing Python environments and custom package sources need separate setup.")
            + "\n\nThe exported program checks these files again and asks before executing. Nothing is installed by exporting it.")
