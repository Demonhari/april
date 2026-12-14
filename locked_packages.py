"""Optional dependency staging for disposable builds. No lifecycle scripts or registry credentials."""
import asyncio
import base64
import hashlib
import io
import json
import platform
import re
import tarfile
from pathlib import PurePosixPath

import httpx

from chat import ChatError

NAME = r"(?:@[a-zA-Z0-9_.~-]+/)?[a-zA-Z0-9_~-][a-zA-Z0-9_.~-]*"
MODULE = re.compile(r"(?:node_modules/" + NAME + r"/)*node_modules/(" + NAME + r")")
LIMIT = 300_000_000


def lock_plan(files):
    try:
        source = files["package-lock.json"][0]
        data = json.loads(source)
        if data["lockfileVersion"] not in (2, 3):
            raise ValueError()
        plan = []
        for path, entry in data["packages"].items():
            if not path:
                continue
            matched = MODULE.fullmatch(path)
            if not matched or len(path) > 300 or any(p in (".", "..") for p in path.split("/")):
                raise ValueError()
            cpu = {"x86_64":"x64", "aarch64":"arm64"}.get(platform.machine(), platform.machine())
            if any(entry.get(k) and v not in entry[k] for k, v in
                   (("os", platform.system().lower()), ("cpu", cpu))):
                if entry.get("optional") is True:
                    continue
                raise ValueError()
            name = matched.group(1)
            url = entry["resolved"]
            if (not re.fullmatch("https://registry[.]npmjs[.]org/" + re.escape(name) +
                                 r"/-/[a-zA-Z0-9_+~-][a-zA-Z0-9_.+~-]*[.]tgz", url)
                    or not re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", entry["integrity"])):
                raise ValueError()
            plan.append((path, name, url, entry["integrity"]))
        if len(plan) > 650:
            raise ValueError()
        return plan
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ChatError("Use a v2/v3 package-lock.json with at most 650 public npm packages pinned by SHA-512.") from None


def unpack_package(root, item, raw, budget):
    path, name, _, expected = item
    actual = "sha512-" + base64.b64encode(hashlib.sha512(raw).digest()).decode()
    if actual != expected:
        raise ChatError("An npm package failed integrity validation.")
    folder = root / path
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r|gz") as archive:
        for entry in archive:
            budget[1] -= 1
            if budget[1] < 0:
                raise ChatError("Too many dependency entries.")
            if entry.isdir():
                continue
            parts = entry.name.split("/")
            if (len(parts) < 2 or parts[0] != "package" or not entry.isreg() or entry.issparse()
                    or entry.size < 0 or entry.size > 36_000_000 or len(entry.name) > 350
                    or any(p in ("", ".", "..", "node_modules", ".git", ".codex") or "\\" in p
                           or not p.isprintable() for p in parts)):
                raise ChatError("Unsupported package entry. No scripts were run.")
            budget[0] -= entry.size
            if budget[0] < 0:
                raise ChatError("Dependencies exceed the expanded size limit.")
            dest = folder.joinpath(*parts[1:])
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as out:
                out.write(archive.extractfile(entry).read())
            dest.chmod(0o700 if entry.mode & 0o111 else 0o600)
    manifest = json.loads((folder / "package.json").read_bytes())
    if manifest.get("name") != name:
        raise ChatError("Unexpected npm package name.")
    bins = manifest.get("bin", {})
    if isinstance(bins, str):
        bins = {name.split("/")[-1]:bins}
    for label, rel in bins.items():
        if (not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", label) or not rel
                or PurePosixPath(rel).is_absolute() or ".." in PurePosixPath(rel).parts or "\\" in rel):
            raise ChatError("Invalid executable in package manifest.")
        src = folder / rel
        if not src.is_file():
            raise ChatError("A declared package executable is missing.")
        src.chmod(0o700)
        directory = (folder.parent.parent if name.startswith("@") else folder.parent) / ".bin"
        directory.mkdir(exist_ok=True)
        # Both endpoints live inside this new tree. Never follow a link from an archive.
        import os
        target = directory / label
        if not target.exists():
            target.symlink_to(os.path.relpath(src, directory))


async def stage(root, files, transport=None, *, cache=None):
    plan = lock_plan(files)
    if (root / "node_modules").exists():
        raise ChatError("Cannot mix dependencies with an existing node_modules tree.")
    budget = [LIMIT, 50000, 125_000_000]
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=30, transport=transport) as client:
        async def fetch(item):
            cached=cache.get(item[3]) if cache else None
            if cached is not None:
                budget[2]-=len(cached)
                if budget[2]<0:
                    raise ChatError("The locked dependencies exceed the staging limit.")
                unpack_package(root,item,cached,budget)
                return
            raw = bytearray()
            async with client.stream("GET", item[2]) as response:
                if response.status_code != 200:
                    raise ChatError("A locked dependency could not be fetched.")
                async for part in response.aiter_bytes():
                    budget[2] -= len(part)
                    if len(raw) + len(part) > 30_000_000 or budget[2] < 0:
                        raise ChatError("The locked dependency download exceeds the limit.")
                    raw.extend(part)
            unpack_package(root, item, raw, budget)
            if cache:
                cache.put(item[3],raw)
        for index in range(0, len(plan), 6):
            outcomes = await asyncio.gather(*(fetch(item) for item in plan[index:index+6]), return_exceptions=True)
            if any(isinstance(result, BaseException) for result in outcomes):
                raise ChatError("Locked packages could not be staged safely. Check the lockfile, size and npm access.")
    return len(plan)
