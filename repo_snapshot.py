"""Read a pinned GitHub archive. Verify every retained blob against its Git tree."""
import hashlib
import io
import stat
import zipfile
from urllib.parse import urlsplit

import httpx

from chat import ChatError
from coding_lifecycle import repository_target
from coding_paths import reviewable_path
from git_changes import GitClient, ChangeError
from work_engine import _redact_text

MAX_BYTES = 64_000_000
MAX_PATHS = 4000
OMIT = {"node_modules", "venv", "__pycache__", "vendor-cache", "coverage"}


def project_root(value):
    if value == "":
        return ""
    if not reviewable_path(value) or not value.isprintable() or value.endswith("/") or value.strip() != value:
        raise ChatError("Use a project directory relative to the repository root.")
    return value + "/"


def unpack(raw, listing, root="", secrets=()):
    prefix = project_root(root)
    files = {}
    if listing.get("truncated") is not False or not isinstance(listing.get("tree"), list):
        raise ChatError("GitHub returned an incomplete tree. Choose a smaller repository.")
    expected = {}
    omitted = 0
    for item in listing["tree"]:
        path = item["path"]
        if item["type"] == "tree" or not path.startswith(prefix):
            continue
        if (item["type"] != "blob" or item["mode"] not in ("100644", "100755")
                or not reviewable_path(path) or OMIT.intersection(path.split("/"))):
            omitted += 1
            continue
        if path in expected or item.get("size", 0) > 8_000_000:
            raise ChatError("A repository file is duplicated or larger than 8 MB.")
        expected[path] = item
    if not 1 <= len(expected) <= MAX_PATHS or sum(v["size"] for v in expected.values()) > MAX_BYTES:
        raise ChatError("Select a project with 1–4,000 eligible files and at most 64 MB.")
    names = set()
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for row in archive.infolist():
            _, sep, path = row.filename.partition("/")
            if not sep or path not in expected:
                continue
            info = expected[path]
            name = path[len(prefix):]
            if (name.casefold() in names or row.file_size != info["size"] or row.is_dir()
                    or stat.S_ISLNK(row.external_attr >> 16) or row.flag_bits & 1):
                raise ChatError("Ambiguous or invalid repository member.")
            names.add(name.casefold())
            data = archive.read(row)
            digest = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
            if digest != info["sha"]:
                raise ChatError("GitHub archive content differs from the pinned tree.")
            if any(s and s.encode() in data for s in secrets):
                raise ChatError("Credential material was detected in this checkout.")
            if b"\0" not in data:
                text = data.decode("utf-8", "replace")
                if _redact_text(text) != text:
                    omitted += 1
                    continue
            files[name] = (data, info["mode"])
    if len(names) != len(expected) or not files:
        raise ChatError("The archive did not contain every expected source file.")
    return files, omitted


async def read_zip(reader, sha, transport=None):
    async with reader.client.stream("GET", reader.base + "/zipball/" + sha) as result:
        if result.status_code != 302:
            raise ChatError("GitHub did not return a downloadable archive.")
        url = result.headers.get("location", "")
        target = urlsplit(url)
        if target.scheme != "https" or target.netloc != "codeload.github.com" or target.fragment:
            raise ChatError("Unexpected archive destination.")
    # Never forward the API Authorization header to the archive host.
    async with httpx.AsyncClient(transport=transport, follow_redirects=False, trust_env=False, timeout=60) as client:
        async with client.stream("GET", url) as result:
            if result.status_code != 200:
                raise ChatError("GitHub archive unavailable.")
            data = bytearray()
            async for part in result.aiter_bytes():
                if len(data) + len(part) > 96_000_000:
                    raise ChatError("The repository archive exceeds 96 MB.")
                data.extend(part)
            return data


async def checkout(repository, branch, token, *, expected="", root="", secrets=(), transport=None, additions=()):
    repository, branch = repository_target(repository, branch)
    project_root(root)
    try:
        async with GitClient(repository, token, transport) as reader:
            sha = await reader.head(branch)
            if expected and sha != expected:
                raise ChatError("The branch moved. Review the new commit before running again.")
            tree = await reader.tree(sha)
            listing = await reader.request("GET", "/git/trees/" + tree + "?recursive=1", response_limit=12_000_000)
            if listing.get("sha") != tree:
                raise ChatError("GitHub returned the wrong tree.")
            files, omitted = unpack(await read_zip(reader, sha, transport), listing, root, (*secrets, token))
            if additions:
                prefix=project_root(root)
                occupied={row["path"].casefold():row["type"] for row in listing["tree"]}
                if len(files)+len(additions)>MAX_PATHS:
                    raise ChatError("The additional output paths exceed the project limit.")
                for path in additions:
                    full=prefix+path
                    segments=full.casefold().split("/")
                    if (not reviewable_path(full) or set(segments)&OMIT or full.casefold() in occupied
                            or any(occupied.get("/".join(segments[:i]),"tree")!="tree" for i in range(1,len(segments)))
                            or any(key.startswith(full.casefold()+"/") for key in occupied)):
                        raise ChatError("Output names must be new files under the selected project.")
                    occupied[full.casefold()]="blob"
                    files[path]=None
            if await reader.head(branch) != sha:
                raise ChatError("The branch moved during checkout. Refresh the preview.")
        return files, {"repository":repository, "branch":branch, "commit":sha, "root":root,
                       "count":len(files), "omitted":omitted, "bytes":sum(len(v[0]) for v in files.values() if v)}
    except ChatError:
        raise
    except (ChangeError, httpx.HTTPError, KeyError, TypeError, ValueError, OSError, RuntimeError, zipfile.BadZipFile):
        raise ChatError("Could not verify the repository. Check GitHub access, file size and archive support.") from None
