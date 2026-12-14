"""Bounded data-only catalog exchange; no execution, grants or background fetches.

Remote sources use GitHub/Gist HTTPS files or the explicitly configured
marketplace origin. No account credentials, query strings or redirects.
Catalogs are snapshots; each package needs a separate native installation review.
"""
import hashlib
import json
import re
from urllib.parse import urlsplit, urlunsplit

import httpx

from chat import ChatError
from plugin_packages import _unique_object, validate_manifest

MAX_CATALOG_BYTES = 512 * 1024
MAX_CATALOG_PACKAGES = 50


def catalog_url(value):
    if not isinstance(value, str) or len(value) > 2000 or any(ord(c) <= 32 or ord(c) >= 127 for c in value):
        raise ChatError("Use a public raw GitHub or Gist HTTPS catalog URL.")
    try:
        url = urlsplit(value)
        if (url.scheme != "https" or url.username or url.password or url.port is not None or url.query or url.fragment
                or url.hostname not in {"raw.githubusercontent.com", "gist.githubusercontent.com"}
                or url.netloc != url.hostname or not re.fullmatch(r"/[A-Za-z0-9_.~%/-]{5,1900}", url.path)
                or any(part in {".", "..", ""} for part in url.path[1:].split("/")) or "%" in url.path):
            raise ValueError()
        if len(url.path.strip("/").split("/")) < 4:
            raise ValueError()
    except ValueError:
        raise ChatError("Use a complete public raw.githubusercontent.com or gist.githubusercontent.com file URL without credentials, query parameters or redirects.") from None
    return urlunsplit(("https", url.hostname, url.path, "", ""))


def validate_catalog(value):
    if not isinstance(value, dict) or set(value) != {"schema_version", "title", "packages"} or type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ChatError("Use a version 1 catalog with schema_version, title and packages fields.")
    title, packages = value["title"], value["packages"]
    if (not isinstance(title, str) or not title.strip() or len(title) > 120
            or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in title)):
        raise ChatError("Give the catalog an ordinary title of up to 120 characters.")
    if not isinstance(packages, list) or not 1 <= len(packages) <= MAX_CATALOG_PACKAGES:
        raise ChatError("A catalog contains one to 50 instruction packages.")
    entries, seen = [], set()
    for row in packages:
        if not isinstance(row, dict) or set(row) != {"category", "manifest"}:
            raise ChatError("Catalog entries need category and manifest fields; remote package links and scripts are unsupported.")
        category = row["category"]
        if not isinstance(category, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,29}", category):
            raise ChatError("Use a lowercase catalog category of up to 30 characters.")
        manifest = validate_manifest(row["manifest"])
        if manifest["id"] in seen:
            raise ChatError("Each catalog must have distinct package IDs.")
        seen.add(manifest["id"])
        entries.append({"category": category, "manifest": manifest})
    result = {"schema_version": 1, "title": title.strip(), "packages": entries}
    if len(catalog_bytes(result)) > MAX_CATALOG_BYTES:
        raise ChatError("The normalized catalog exceeds 512 KB.")
    return result


def catalog_bytes(value):
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def catalog_digest(value):
    return hashlib.sha256(catalog_bytes(value)).hexdigest()


def decode_catalog(raw,pin=None):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_CATALOG_BYTES:
        raise ChatError("Choose a catalog JSON file no larger than 512 KB.")
    if pin:
        from catalog_signature import verify
        return verify(raw,pin)
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError, RecursionError):
        raise ChatError("The catalog must contain valid UTF-8 JSON.") from None
    return validate_catalog(value)


async def fetch_catalog(url, *, transport=None, request_guard=None, pin=None):
    return await _download(catalog_url(url), transport, request_guard, pin)


def marketplace_url():
    import os
    from remote_client import endpoint_url
    origin = os.environ.get("APRIL_MARKETPLACE_ORIGIN", "")
    if not origin:
        raise ChatError("Set APRIL_MARKETPLACE_ORIGIN to your trusted public HTTPS origin first.")
    return endpoint_url(origin)+"/catalog.json"


async def read_marketplace(url, request_guard, pin=None, transport=None):
    from remote_client import public_host
    if url != marketplace_url():
        raise ChatError("The marketplace origin changed.")
    request_guard()
    await public_host(urlsplit(url).hostname)
    return await _download(url, transport, request_guard, pin)


async def _download(url, transport, request_guard, pin):
    if request_guard:
        request_guard()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=8), follow_redirects=False, trust_env=False,
                transport=transport, headers={"Accept": "application/json, text/plain", "User-Agent": "APRIL plugin catalog"}) as client:
            async with client.stream("GET", url) as response:
                if response.status_code != 200:
                    raise ChatError("The public catalog could not be read. Redirects, private files and unavailable sources are not followed; no retry was made.")
                if response.headers.get("content-type", "").split(";", 1)[0].strip().lower() not in {"application/json", "text/plain", "application/octet-stream"}:
                    raise ChatError("The catalog source did not return a JSON or plain-text file.")
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    if request_guard:
                        request_guard()
                    raw.extend(chunk)
                    if len(raw) > MAX_CATALOG_BYTES:
                        raise ChatError("The catalog exceeds the 512 KB download limit.")
        if request_guard:
            request_guard()
        return decode_catalog(bytes(raw),pin)
    except httpx.HTTPError:
        raise ChatError("The catalog source could not be reached. No packages were installed.") from None


def directory_origin(origin, pin=None):
    from remote_client import endpoint_url, RemoteError
    try:
        source = endpoint_url(origin)
    except RemoteError:
        raise ChatError("Choose a public HTTPS directory origin without a path or credentials.") from None
    if pin is not None and (not isinstance(pin, str) or not re.fullmatch("[0-9a-f]{64}", pin)):
        raise ChatError("Enter the publisher's 64 character SHA-256 fingerprint or leave it blank.")
    return {"origin": source, "pin": pin}


def directory_config(store, owner):
    with store.lock, store.db:
        store.db.execute("""CREATE TABLE IF NOT EXISTS plugin_directory(
                         owner TEXT PRIMARY KEY, origin TEXT NOT NULL, pin TEXT)""")
        row = store.db.execute("SELECT origin,pin FROM plugin_directory WHERE owner=?", (owner,)).fetchone()
        return directory_origin(*row) if row else None


def set_directory(store, owner, config):
    with store.lock, store.db:
        if config is None:
            store.db.execute("DELETE FROM plugin_directory WHERE owner=?", (owner,))
        else:
            store.db.execute("INSERT OR REPLACE INTO plugin_directory VALUES(?,?,?)",
                             (owner, config["origin"], config["pin"]))


async def load_directory(config, request_guard, transport=None):
    from remote_client import public_host, RemoteError
    source = directory_origin(**config)
    request_guard()
    try:
        await public_host(urlsplit(source["origin"]).hostname)
    except RemoteError:
        raise ChatError("The workflow directory must resolve to a public host.") from None
    return await _download(source["origin"]+"/catalog.json", transport, request_guard, source["pin"])
