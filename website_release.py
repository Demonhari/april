"""Source-bound static build handoff and exact existing-service deployment review.

This module never runs a build, creates a service or executes site code. A
native-selected output directory is read through pinned descriptors. The export
contains ordinary static files and an inspectable, opt-in hosting configuration.
"""
from collections import OrderedDict
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time
from urllib.parse import urlsplit
import zipfile

from chat import ChatError
from coding_paths import private_part
from coding_lifecycle import repository_target

MAX_FILES = 2000
MAX_ENTRIES = 4000
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_BYTES = 64 * 1024 * 1024
TTL = 15 * 60
CI_MAX_AGE_SECONDS = 60
EXTENSIONS = frozenset({".html", ".htm", ".css", ".js", ".mjs", ".json", ".map", ".txt", ".xml", ".webmanifest",
    ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".ico", ".woff", ".woff2", ".ttf", ".otf",
    ".wasm", ".mp3", ".mp4", ".webm", ".ogg", ".wav", ".pdf"})


def build_settings(repository, branch, command):
    repository, branch = repository_target(repository, branch)
    if (not isinstance(command, str) or len(command) > 1000
            or any(ord(char) < 32 or ord(char) == 127 for char in command)):
        raise ChatError("Enter a single-line build command up to 1,000 characters, or leave it empty for already static source.")
    return {"repository": repository, "branch": branch, "build_command": command.strip()}


def _signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode


def _directory_names(directory):
    names = []
    # Enumerate incrementally so a huge directory cannot allocate an unbounded
    # list before its entry budget is checked.
    with os.scandir(directory) as entries:
        for entry in entries:
            if len(names) >= MAX_ENTRIES:
                raise ChatError("Choose a smaller built site directory with at most 4,000 entries.")
            names.append(entry.name)
    return names


def capture_static(workspace, owner, selected, *, preview_api=False):
    """Capture a native-selected ordinary directory within the workspace."""
    folder = workspace._require(owner)
    raw = Path(selected)
    if not raw.is_absolute():
        raise ChatError("Choose a built site folder using the native picker.")
    try:
        relative = raw.relative_to(folder)
    except ValueError:
        raise ChatError("Choose the built site folder within the selected coding workspace.") from None
    parts = relative.parts
    if any(private_part(part) or "\\" in part for part in parts) or len(relative.as_posix()) > 300:
        raise ChatError("The selected build directory is protected or outside the workspace.")
    opened = []
    files, total, visited = OrderedDict(), 0, 0
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW); opened.append(fd)
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino) != workspace.identity:
            raise ChatError("The workspace changed. Choose it again.")
        for part in parts:
            fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd); opened.append(fd)
        output_identity = (os.fstat(fd).st_dev, os.fstat(fd).st_ino)
        def visit(directory, prefix, depth):
            nonlocal total, visited
            if depth > 20:
                raise ChatError("Static output directories must be at most 20 levels deep.")
            before_directory = os.fstat(directory)
            names = _directory_names(directory)
            visited += len(names)
            if visited > MAX_ENTRIES:
                raise ChatError("Choose a smaller built site directory with at most 4,000 entries.")
            for name in sorted(names):
                path = prefix + name
                if private_part(name) or "\\" in name or len(path) > 300:
                    raise ChatError("The build includes a protected or unsupported path: " + path[:160])
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                    try:
                        if (os.fstat(child).st_dev, os.fstat(child).st_ino) != (info.st_dev, info.st_ino):
                            raise ChatError("A build directory changed during inspection.")
                        visit(child, path + "/", depth+1)
                    finally:
                        os.close(child)
                elif stat.S_ISREG(info.st_mode) and (Path(name).suffix.lower() in EXTENSIONS or preview_api is True and path=="april_api.py"):
                    if len(files) >= MAX_FILES or info.st_size > MAX_FILE_BYTES:
                        raise ChatError("Static exports support at most 2,000 files, each no larger than 8 MiB.")
                    file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                    with os.fdopen(file_fd, "rb") as stream:
                        before = os.fstat(stream.fileno())
                        if not stat.S_ISREG(before.st_mode):
                            raise ChatError("Static output includes a special file.")
                        data = stream.read(MAX_FILE_BYTES+1)
                        after = os.fstat(stream.fileno())
                    current = os.stat(name, dir_fd=directory, follow_symlinks=False)
                    if len(data) > MAX_FILE_BYTES or _signature(info) != _signature(before) or _signature(before) != _signature(after) or _signature(after) != _signature(current):
                        raise ChatError("The built files changed during inspection. Finish the build and retry.")
                    total += len(data)
                    if total > MAX_BYTES:
                        raise ChatError("The built site exceeds the 64 MiB export limit.")
                    files[path] = data
                else:
                    raise ChatError("Choose static output only; symbolic links, server code and special files are unsupported: " + path[:160])
            if sorted(_directory_names(directory)) != sorted(names) or _signature(os.fstat(directory)) != _signature(before_directory):
                raise ChatError("The built directory changed during inspection. Retry after the build finishes.")
        visit(fd, "", 0)
        if "index.html" not in files or not files["index.html"].strip():
            raise ChatError("The selected static build needs a nonempty index.html at its root.")
        current = raw.stat(follow_symlinks=False)
        if (current.st_dev, current.st_ino) != output_identity:
            raise ChatError("The selected build directory changed. Choose it again.")
    except OSError:
        raise ChatError("A build path changed, contains a symbolic link or could not be read. Choose the finished output again.") from None
    finally:
        for fd in reversed(opened):
            os.close(fd)
    workspace._require(owner)
    manifest = [{"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()} for path, data in files.items()]
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"path": raw, "publish_path": relative.as_posix(), "identity": output_identity,
            "files": files, "manifest": manifest, "digest": digest, "bytes": total}


def blueprint(plan):
    # JSON string quoting is also valid YAML scalar quoting, including commands.
    quote = lambda value: json.dumps(value, ensure_ascii=False)
    return ("# Review in Render before creating any resource. This file does not deploy itself.\nservices:\n"
        "  - type: web\n    runtime: static\n    name: " + quote("april-site-" + plan["source_digest"][:10]) +
        "\n    repo: " + quote("https://github.com/" + plan["repository"]) + "\n    branch: " + quote(plan["branch"]) +
        "\n    buildCommand: " + quote(plan["build_command"]) + "\n    staticPublishPath: " + quote(plan["publish_path"]) +
        "\n    autoDeployTrigger: \"off\"\n")


class SiteReleases:
    def __init__(self):
        self.items = OrderedDict()
        self.lock = threading.RLock()

    def clear(self):
        with self.lock:
            self.items.clear()

    def add(self, owner, workspace, source, build, settings, evidence):
        with self.lock:
            self._prune()
            # One built snapshot per account; the cache never grows beyond the
            # aggregate 64 MiB output bound. Source data is not copied into it.
            for key in [key for key, item in self.items.items() if item["owner"] == owner]:
                self.items.pop(key)
            while self.items and sum(item["build"]["bytes"] for item in self.items.values()) + build["bytes"] > MAX_BYTES:
                self.items.popitem(last=False)
            while len(self.items) >= 4:
                self.items.popitem(last=False)
            ident = secrets.token_urlsafe(24)
            plan = {"id": ident, "owner": owner, "folder": str(workspace._require(owner)), "workspace_identity": workspace.identity,
                "created": time.monotonic(), "source_digest": source["digest"], "source_head": source["head"],
                "source_scope": source["scope_note"], "build": build, **settings,
                "publish_path": build["publish_path"], "verification": evidence}
            self.items[ident] = plan
            return self.summary(plan)

    def _prune(self):
        for key in [key for key, item in self.items.items() if time.monotonic()-item["created"] > TTL]:
            self.items.pop(key)

    def get(self, owner, workspace, ident):
        with self.lock:
            self._prune()
            item = self.items.get(ident) if isinstance(ident, str) else None
            if not item or item["owner"] != owner or item["folder"] != str(workspace._require(owner)) or item["workspace_identity"] != workspace.identity:
                raise ChatError("The website handoff expired or belongs to another account or folder. Prepare it again.")
            return item

    @staticmethod
    def summary(plan):
        return {key: plan[key] for key in ("id", "source_digest", "source_head", "source_scope", "repository", "branch", "build_command", "publish_path", "verification")} | {
            "files": plan["build"]["manifest"], "file_count": len(plan["build"]["files"]), "bytes": plan["build"]["bytes"],
            "build_digest": plan["build"]["digest"], "blueprint": blueprint(plan), "deployed": False,
            "note": "This is a captured static build, not a hosted site. Source and output are captured together; their causal build relationship is not independently proved. The ZIP preserves these exact output bytes. Render rebuilds the separately published source using its reviewed service configuration. New services require owner setup in Render; existing services require a separate deployment review."}

    @staticmethod
    def archive(plan, hosting=None):
        output = io.BytesIO()
        summary = SiteReleases.summary(plan)
        readme = ("# Website handoff\n\nThe site/ folder contains the captured static output. Review it before publishing with a host of your choice. "
            "APRIL has not created a public URL or provisioned hosting.\n\n"
            "render.yaml is an optional configuration for rebuilding the GitHub source on Render. Publish and review the source first; "
            "inspect the build command, output path and public visibility, then create a Static Site or Blueprint in your own Render workspace. "
            "Creating a service may start its first deployment even with automatic deploys disabled. Choose resources and pricing in Render. "
            "Do not apply a Blueprint to an unrelated existing service. For an existing service, use APRIL's separate exact-commit deployment review.\n\n"
            "The site ZIP hash is not evidence of what Render builds or serves. Check the resulting deployment's exact commit and provider status, "
            "then verify the website in a browser. The exported build configuration is inert until you submit it to Render.\n\n"
            "Source scope: " + plan["source_scope"] + "\n\n"
            "Configuration reference: https://render.com/docs/blueprint-spec\n")
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path, raw in plan["build"]["files"].items():
                archive.writestr("site/" + path, raw)
            archive.writestr("render.yaml", blueprint(plan))
            archive.writestr("manifest.json", json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False))
            archive.writestr("README.md", readme)
            if hosting is not None:
                from site_host import configuration
                for filename,body in configuration(*hosting).items():
                    archive.writestr(filename,body)
        return output.getvalue()


async def read_static_service(service_id, token, transport=None):
    from connections import _request
    if not isinstance(service_id, str) or not re.fullmatch(r"srv-[A-Za-z0-9_-]{1,100}", service_id):
        raise ChatError("Enter the existing Render service ID (srv-…).")
    row = await _request("https://api.render.com/v1/services/" + service_id, token, transport=transport)
    if not isinstance(row, dict) or row.get("id") != service_id or row.get("type") != "static_site":
        raise ChatError("Choose an existing Render Static Site for this website release.")
    details = row.get("serviceDetails")
    if not isinstance(details, dict):
        raise ChatError("Render returned no static-site build configuration.")
    fields = {key: row.get(key, "") for key in ("id", "name", "repo", "branch", "rootDir", "suspended", "updatedAt")}
    fields.update({key: details.get(key, "") for key in ("buildCommand", "publishPath", "url")})
    if any(not isinstance(value, str) or len(value) > 2000 for value in fields.values()):
        raise ChatError("Render returned an unsupported static-site configuration.")
    # Return only selected, non-secret metadata. Never forward provider payloads
    # or environment variables into the UI or exported handoff.
    return fields


def check_target(plan, service, publication, ci):
    if not publication or publication.get("source_digest") != plan["source_digest"] or publication.get("repository", "").lower() != plan["repository"].lower():
        raise ChatError("Publish the current reviewed source to the selected GitHub repository first.")
    checked_at = ci.get("checked_at") if isinstance(ci, dict) else None
    if (not isinstance(ci, dict) or ci.get("publication_id") != publication.get("id")
            or not isinstance(ci.get("repository"), str) or ci["repository"].lower() != publication.get("repository", "").lower()
            or ci.get("commit") != publication.get("commit") or ci.get("ci_state") != "passed"
            or ci.get("partial") is not False or not isinstance(ci.get("errors"), dict) or ci["errors"]
            or not isinstance(ci.get("checks"), list) or not ci["checks"]
            or any(not isinstance(check, dict) or check.get("state") not in ("success", "neutral", "skipped") for check in ci["checks"])
            or type(checked_at) not in (int, float) or not math.isfinite(checked_at)
            or not -2 <= time.time()-checked_at <= CI_MAX_AGE_SECONDS):
        raise ChatError("Fresh, complete GitHub CI for this exact publication must pass before deployment. Resolve failed, pending, unavailable or missing checks, then prepare a fresh review.")
    try:
        repo = urlsplit(service["repo"])
        repo_name = repo.path.strip("/").removesuffix(".git")
    except ValueError:
        raise ChatError("Render returned an invalid repository URL.") from None
    if repo.scheme != "https" or repo.netloc.lower() != "github.com" or repo.query or repo.fragment or repo_name.lower() != plan["repository"].lower():
        raise ChatError("The Render service is connected to a different repository. Choose the matching existing site.")
    if service["suspended"] != "not_suspended" or service["rootDir"] not in ("", "."):
        raise ChatError("Use an active static site rooted at this repository's root, or configure the service in Render first.")
    normalize = lambda path: path[2:] if path.startswith("./") else path
    if normalize(service["publishPath"]).rstrip("/") != normalize(plan["publish_path"]).rstrip("/") or service["buildCommand"].strip() != plan["build_command"]:
        raise ChatError("The Render build command or publish path differs from this handoff. Review the configuration in Render and prepare again.")
    if service["branch"] not in (plan["branch"], publication.get("branch")):
        raise ChatError("The Render service uses a different branch. Review its source configuration first.")
    return {"provider": "render", "action": "deploy_commit", "arguments": {
        "service_id": service["id"], "commit_sha": publication["commit"], "clear_cache": False}}
