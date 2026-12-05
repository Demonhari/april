"""Content extraction shared by provider reads and revision-checked edits."""
import hashlib
import json
from pathlib import PurePosixPath
import re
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


async def microsoft_file_content(file_id, token, transport=None, *, selected_range=None):
    """Read only the selected OneDrive file; never forward its bearer to storage.

    The short-lived URL comes from fixed Microsoft Graph metadata. It is neither
    model-supplied nor returned as evidence. All further redirects are rejected.
    """
    from extra_connectors import ExtraConnectionError, _request, _id, _fields
    from browser_tools import BrowserError, network_url
    from connector_documents import (MAX_BYTES, content_format, extract_content,
                                     range_selection, safe_document_result, ConnectorDocumentError)
    if selected_range is not None:
        try:
            selected_range = range_selection(selected_range)
        except ConnectorDocumentError as exc:
            raise ExtraConnectionError(str(exc)) from None
    path = "me/drive/items/" + _id(file_id)
    fields = "id,name,size,file,eTag,lastModifiedDateTime,webUrl"
    meta = await _request("microsoft", path, token, params={"$select": fields + ",@microsoft.graph.downloadUrl"}, transport=transport)
    name = meta.get("name", "")
    if not isinstance(meta.get("file"), dict):
        raise ExtraConnectionError("Select an ordinary file, not a folder or shortcut.")
    try:
        content_format(name, meta["file"].get("mimeType", ""))
    except ConnectorDocumentError as exc:
        raise ExtraConnectionError(str(exc)) from None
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
    try:
        result = extract_content(bytes(raw), name, meta["file"].get("mimeType", ""),
                                 selected_range=selected_range, secrets=(token, url))
    except ConnectorDocumentError as exc:
        raise ExtraConnectionError(str(exc)) from None
    return safe_document_result({**result, "file": _fields(meta, ("id", "name", "size", "eTag", "lastModifiedDateTime", "webUrl")),
                                 "revision_checked": True}, secrets=(token, url))


async def gmail_attachment_content(message_id, attachment_id, token, transport=None, *, selected_range=None):
    """Download one attachment only after proving membership in the selected mail."""
    from connections import ConnectionError, _request, _id, _attachments
    from connector_documents import (MAX_BYTES, checked_size, content_format, decode_content,
                                     extract_content, range_selection, safe_document_result, ConnectorDocumentError)
    mid = _id(message_id)
    if not isinstance(attachment_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,1000}", attachment_id):
        raise ConnectionError("Invalid attachment identifier.")
    try:
        if selected_range is not None:
            selected_range = range_selection(selected_range)
        base = "https://gmail.googleapis.com/gmail/v1/users/me/messages/" + mid
        message = await _request(base, token, {"format": "full"}, transport)
        if message.get("id") != message_id:
            raise ConnectionError("Gmail did not confirm the selected message.")
        attachment = next((row for row in _attachments(message.get("payload", {})) if row["id"] == attachment_id), None)
        if attachment is None:
            raise ConnectionError("Attachment does not belong to the selected message.")
        checked_size(attachment["size"])
        content_format(attachment["name"], attachment["mime_type"])
        response = await _request(base + "/attachments/" + attachment_id, token, transport=transport,
                                  max_bytes=(MAX_BYTES + 2) // 3 * 4 + 2000)
        raw = decode_content(response.get("data"), urlsafe=True)
        if len(raw) != attachment["size"] or response.get("size", len(raw)) != len(raw):
            raise ConnectionError("Gmail attachment size did not match its selected message metadata.")
        result = extract_content(raw, attachment["name"], attachment["mime_type"],
                                 selected_range=selected_range, secrets=(token,))
        return safe_document_result({**result, "attachment": attachment, "message_id": message_id,
                                     "membership_verified": True}, secrets=(token,))
    except ConnectorDocumentError as exc:
        raise ConnectionError(str(exc)) from None


async def google_file_content(file_id, token, transport=None, *, selected_range=None):
    """Read a version-checked Drive blob or bounded Office export of a native doc."""
    from connections import ConnectionError, _request, _id, _fields
    from connector_documents import (MAX_BYTES, checked_size, content_format, extract_content,
                                     range_selection, safe_document_result, ConnectorDocumentError)
    if selected_range is not None:
        try:
            selected_range = range_selection(selected_range)
        except ConnectorDocumentError as exc:
            raise ConnectionError(str(exc)) from None
    url = "https://www.googleapis.com/drive/v3/files/" + _id(file_id)
    fields = "id,name,mimeType,size,version,modifiedTime,md5Checksum,sha256Checksum,webViewLink,capabilities(canDownload)"
    params = {"fields": fields, "supportsAllDrives": "true"}
    meta = await _request(url, token, params, transport)
    if (meta.get("id") != file_id or not isinstance(meta.get("version"), str)
            or not meta["version"].isdigit() or meta.get("capabilities", {}).get("canDownload") is not True):
        raise ConnectionError("Drive did not confirm an authorized downloadable file revision.")
    exports = {
        "application/vnd.google-apps.document": (".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        "application/vnd.google-apps.spreadsheet": (".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        "application/vnd.google-apps.presentation": (".pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    }
    name, mime = meta.get("name", ""), meta.get("mimeType", "")
    native = mime in exports
    try:
        if native:
            suffix, output_mime = exports[mime]
            name = name + suffix if not name.lower().endswith(suffix) else name
            raw = await _request(url + "/export", token, {"mimeType": output_mime}, transport,
                                  max_bytes=MAX_BYTES, binary=True)
            mime = output_mime
        else:
            content_format(name, mime)
            size = meta.get("size")
            if not isinstance(size, str) or not size.isdigit() or len(size) > 16:
                raise ConnectionError("Drive did not return a bounded file size.")
            checked_size(int(size))
            raw = await _request(url, token, {"alt": "media", "supportsAllDrives": "true"}, transport,
                                  max_bytes=MAX_BYTES, binary=True)
            if len(raw) != int(size):
                raise ConnectionError("Downloaded Drive content did not match its file size.")
            for field, method in (("md5Checksum", hashlib.md5), ("sha256Checksum", hashlib.sha256)):
                if meta.get(field) and method(raw).hexdigest() != meta[field]:
                    raise ConnectionError("Downloaded Drive content did not match its revision checksum.")
        current = await _request(url, token, params, transport)
        if any(current.get(key) != meta.get(key) for key in ("id", "name", "mimeType", "version", "size", "modifiedTime", "md5Checksum", "sha256Checksum")):
            raise ConnectionError("The Drive file changed during the read. Inspect its new revision.")
        result = extract_content(raw, name, mime, selected_range=selected_range, secrets=(token,))
        return safe_document_result({**result, "file": _fields(meta, ("id", "name", "mimeType", "size", "version", "modifiedTime", "webViewLink")),
                                     "revision_checked": True, "native_export": native}, secrets=(token,))
    except ConnectorDocumentError as exc:
        raise ConnectionError(str(exc)) from None


async def dropbox_file_content(path, token, transport=None, *, selected_range=None):
    from extra_connectors import ExtraConnectionError, _request, _path, _fields
    from connector_documents import (checked_size, content_format, extract_content, range_selection,
                                     safe_document_result, ConnectorDocumentError)
    path = _path(path)
    if not path:
        raise ExtraConnectionError("Select one Dropbox file.")
    try:
        if selected_range is not None:
            selected_range = range_selection(selected_range)
        meta = await _request("dropbox", "files/get_metadata", token, method="POST",
                              body={"path": path, "include_deleted": False}, transport=transport)
        if (meta.get(".tag") != "file" or meta.get("is_downloadable") is False
                or not isinstance(meta.get("id"), str) or not meta["id"].startswith("id:")):
            raise ExtraConnectionError("Select a downloadable Dropbox file.")
        checked_size(meta.get("size"))
        content_format(meta.get("name", ""))
        rev = meta.get("rev")
        if not isinstance(rev, str) or not re.fullmatch(r"[A-Za-z0-9]{1,100}", rev):
            raise ExtraConnectionError("Dropbox did not confirm the file revision.")
        raw, headers = await _request("dropbox", "files/download", token, method="POST", binary=True,
                                       download_args={"path": path, "rev": rev}, transport=transport)
        try:
            downloaded = json.loads(headers.get("Dropbox-API-Result", ""))
        except (ValueError, TypeError):
            raise ExtraConnectionError("Dropbox did not confirm the downloaded revision.") from None
        if (not isinstance(downloaded, dict) or any(downloaded.get(key) != meta.get(key) for key in ("id", "rev", "size"))
                or len(raw) != meta["size"]):
            raise ExtraConnectionError("Dropbox returned content for a different revision.")
        if meta.get("content_hash"):
            block_hashes = b"".join(hashlib.sha256(raw[start:start + 4 * 1024 * 1024]).digest() for start in range(0, len(raw), 4 * 1024 * 1024))
            if hashlib.sha256(block_hashes).hexdigest() != meta["content_hash"]:
                raise ExtraConnectionError("Dropbox content did not match its revision checksum.")
        result = extract_content(raw, meta["name"], selected_range=selected_range, secrets=(token,))
        return safe_document_result({**result, "file": _fields(meta, ("id", "name", "path_display", "rev", "size", "server_modified")),
                                     "revision_checked": True}, secrets=(token,))
    except ConnectorDocumentError as exc:
        raise ExtraConnectionError(str(exc)) from None


async def microsoft_attachment_content(message_id, attachment_id, token, transport=None, *, selected_range=None):
    """Graph's nested attachment route establishes the selected parent message."""
    from extra_connectors import ExtraConnectionError, _request, _id, _fields
    from connector_documents import (checked_size, content_format, extract_content, range_selection,
                                     safe_document_result, ConnectorDocumentError)
    message_path = "me/messages/" + _id(message_id)
    attachment_path = message_path + "/attachments/" + _id(attachment_id)
    fields = "id,name,contentType,size,isInline,lastModifiedDateTime"
    try:
        if selected_range is not None:
            selected_range = range_selection(selected_range)
        message = await _request("microsoft", message_path, token, params={"$select": "id,changeKey"}, transport=transport)
        if message.get("id") != message_id or not isinstance(message.get("changeKey"), str) or not message["changeKey"]:
            raise ExtraConnectionError("Microsoft did not confirm the selected message revision.")
        meta = await _request("microsoft", attachment_path, token, params={"$select": fields}, transport=transport)
        if meta.get("id") != attachment_id or meta.get("@odata.type") != "#microsoft.graph.fileAttachment":
            raise ExtraConnectionError("Select a file attachment belonging to this message; reference and item attachments are not followed.")
        checked_size(meta.get("size"))
        content_format(meta.get("name", ""), meta.get("contentType", ""))
        raw, _ = await _request("microsoft", attachment_path + "/$value", token, binary=True, transport=transport)
        current = await _request("microsoft", attachment_path, token, params={"$select": fields}, transport=transport)
        current_message = await _request("microsoft", message_path, token, params={"$select": "id,changeKey"}, transport=transport)
        if (any(current.get(key) != meta.get(key) for key in ("id", "name", "contentType", "size", "lastModifiedDateTime", "@odata.type"))
                or current_message.get("id") != message_id or current_message.get("changeKey") != message["changeKey"]):
            raise ExtraConnectionError("The message or attachment changed during the read. Inspect it again.")
        result = extract_content(raw, meta["name"], meta.get("contentType", ""), selected_range=selected_range, secrets=(token,))
        return safe_document_result({**result, "attachment": _fields(meta, ("id", "name", "contentType", "size", "isInline", "lastModifiedDateTime")),
                                     "message_id": message_id, "membership_verified": True, "revision_checked": True}, secrets=(token,))
    except ConnectorDocumentError as exc:
        raise ExtraConnectionError(str(exc)) from None
