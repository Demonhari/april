"""Content extraction shared by provider reads and revision-checked edits."""
import hashlib
from pathlib import PurePosixPath
from urllib.parse import urlsplit

import httpx


def google_document_text(document):
    """Collect text runs once, including all explicitly returned document tabs."""
    pieces = []
    stack = [document]
    visited = 0
    while stack:
        node = stack.pop()
        visited += 1
        if visited > 100000:
            raise ValueError("Document structure exceeds the read limit.")
        if isinstance(node, dict):
            run = node.get("textRun")
            if isinstance(run, dict) and isinstance(run.get("content"), str):
                pieces.append(run["content"])
            # includeTabsContent means legacy body is absent. If a provider
            # returns both, prefer tabs to avoid counting the first tab twice.
            excluded = {"textRun", "body"} if node.get("tabs") else {"textRun"}
            stack.extend(reversed([value for key, value in node.items() if key not in excluded]))
        elif isinstance(node, list):
            stack.extend(reversed(node))
    return "".join(pieces)


async def microsoft_file_content(file_id, token, transport=None):
    """Read only the selected OneDrive file; never forward its bearer to storage.

    The short-lived URL comes from fixed Microsoft Graph metadata. It is neither
    model-supplied nor returned as evidence. All further redirects are rejected.
    """
    from extra_connectors import ExtraConnectionError, _request, _id, _fields
    from browser_tools import BrowserError, network_url
    from document_index import MAX_BYTES, extract_text
    path = "me/drive/items/" + _id(file_id)
    fields = "id,name,size,file,eTag,lastModifiedDateTime,webUrl"
    meta = await _request("microsoft", path, token, params={"$select": fields + ",@microsoft.graph.downloadUrl"}, transport=transport)
    name = meta.get("name", "")
    suffix = PurePosixPath(name).suffix.lower() if isinstance(name, str) else ""
    ordinary = {".txt", ".md", ".csv", ".json", ".yaml", ".yml", ".xml", ".log", ".py", ".js", ".ts", ".css", ".html"}
    if not isinstance(meta.get("file"), dict) or suffix not in ordinary | {".pdf", ".docx", ".xlsx", ".pptx"}:
        raise ExtraConnectionError("Select an ordinary text file, PDF, DOCX, XLSX or PPTX.")
    if type(meta.get("size")) is not int or not 0 <= meta["size"] <= MAX_BYTES:
        raise ExtraConnectionError("Choose a file no larger than 8 MiB.")
    if meta.get("id") != file_id or not isinstance(meta.get("eTag"), str) or not meta["eTag"]:
        raise ExtraConnectionError("Microsoft did not confirm the selected file revision.")
    url = meta.get("@microsoft.graph.downloadUrl")
    try:
        if not isinstance(url, str) or len(url) > 16000:
            raise ValueError()
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if (parsed.scheme != "https" or parsed.port not in (None, 443) or parsed.username or parsed.password
                or parsed.fragment or "\\" in url or any(ord(c) < 33 for c in url)
                or not (host.endswith(".files.1drv.com") or host == "files.1drv.com" or host.endswith(".sharepoint.com"))):
            raise ValueError()
        await network_url(url)
    except (ValueError, BrowserError):
        raise ExtraConnectionError("Microsoft returned an unsupported download location. Open this file in its provider.") from None
    try:
        async with httpx.AsyncClient(transport=transport, timeout=30, trust_env=False, follow_redirects=False) as client:
            async with client.stream("GET", url, headers={"Accept": "application/octet-stream"}) as response:
                if response.status_code != 200:
                    raise ExtraConnectionError("The selected download was not available. No redirects or retries were followed.")
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > MAX_BYTES:
                        raise ExtraConnectionError("Downloaded content exceeds 8 MiB.")
    except httpx.HTTPError:
        raise ExtraConnectionError("The selected file could not be downloaded.") from None
    current = await _request("microsoft", path, token, params={"$select": fields}, transport=transport)
    if any(current.get(key) != meta.get(key) for key in ("id", "eTag", "size", "name")) or len(raw) != meta["size"]:
        raise ExtraConnectionError("The file changed during the read. Select its latest revision and try again.")
    if suffix in ordinary:
        try:
            text = raw.decode("utf-8")
            if "\x00" in text: raise ValueError()
        except (ValueError, UnicodeError):
            raise ExtraConnectionError("The file is not ordinary UTF-8 text.") from None
        extraction = {"text": text, "status": "UTF-8 text", "truncated": False, "units": 1}
    else:
        extraction = extract_text(bytes(raw), suffix)
    text = extraction.pop("text")
    return {"file": _fields(meta, ("id", "name", "size", "eTag", "lastModifiedDateTime", "webUrl")),
            "text": text[:45000], "extraction": extraction, "truncated": extraction["truncated"] or len(text) > 45000,
            "sha256": hashlib.sha256(raw).hexdigest(), "revision_checked": True}
