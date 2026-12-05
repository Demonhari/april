"""Data-only MCP results with validated raster images and inert resources.

No URI is fetched here. Remote HTML, scripts, audio and arbitrary binary content
never execute. Only locally decoded/re-encoded JPEGs become private model inputs.
"""
import base64
import json
import re
from urllib.parse import urlsplit

from connector_documents import (MAX_BYTES, IMAGE_MIMES, ConnectorDocumentError,
                                 decode_content, extract_content, normalize_image)
from work_engine import bounded

MAX_RESPONSE_BYTES = 12_000_000
MAX_IMAGES = 3


def _resource_uri(value, secrets):
    if (not isinstance(value, str) or not value or len(value) > 2000
            or any(ord(char) < 33 for char in value) or "\\" in value
            or any(secret and secret in value for secret in secrets)):
        return None
    try:
        parsed = urlsplit(value)
        if not parsed.scheme or parsed.username or parsed.password:
            return None
        if parsed.scheme.lower() in {"javascript", "data", "vbscript"}:
            return None
        _ = parsed.port
        if parsed.scheme.lower() in {"https", "http"} and not parsed.hostname:
            return None
        if re.search(r"(?i)(?:[?&])(?:access_token|token|api_key|signature|sig|key|secret|auth|client_secret|awsaccesskeyid|x-amz-[^=&]+|x-goog-(?:credential|signature))=", value):
            return None
        return value
    except ValueError:
        return None


def _without_binary(value, depth=0):
    if depth > 8:
        return "[nested content omitted]"
    if isinstance(value, dict):
        return {key: ("[binary content omitted]" if key in {"blob", "contentBytes", "file_data", "image_url"}
                      or key == "data" and isinstance(item, str) and len(item) > 256 and re.fullmatch(r"[A-Za-z0-9+/=_-]+", item)
                      else _without_binary(item, depth + 1))
                for key, item in list(value.items())[:100] if key not in {"_image_inputs", "_meta"}}
    if isinstance(value, list):
        return [_without_binary(item, depth + 1) for item in value[:100]]
    return value


def normalize_result(result, *, secrets=()):
    """Return model-readable metadata and trusted private visual inputs separately."""
    secrets = tuple(secret for secret in secrets if isinstance(secret, str) and secret)
    redact = (*secrets, *(base64.b64encode(secret.encode()).decode() for secret in secrets),
              *(base64.urlsafe_b64encode(secret.encode()).decode().rstrip("=") for secret in secrets))
    content, images, visuals, omissions = [], [], [], []
    decoded_total = 0
    image_count = 0

    def visual(encoded, mime, uri=None):
        nonlocal decoded_total, image_count
        image_count += 1
        if len(images) >= MAX_IMAGES:
            omissions.append("Additional image omitted: at most three validated images per tool result.")
            return
        try:
            if not isinstance(mime, str) or mime not in IMAGE_MIMES:
                raise ConnectorDocumentError("Unsupported raster image MIME type.")
            raw = decode_content(encoded)
            if decoded_total + len(raw) > MAX_BYTES:
                raise ConnectorDocumentError("Combined tool images exceed 8 MiB.")
            data_url, info = normalize_image(raw, mime, secrets=secrets)
            decoded_total += len(raw)
            images.append(data_url)
            item = {"type": "image", "image_index": len(images), **info}
            if uri:
                item["resource_uri"] = uri
            visuals.append(item)
            content.append(item)
        except ConnectorDocumentError as exc:
            omissions.append(str(exc))

    rows = result.get("content", [])
    for item in rows[:100]:
        if not isinstance(item, dict):
            omissions.append("Invalid content block omitted.")
            continue
        kind = item.get("type")
        if kind == "text" and isinstance(item.get("text"), str):
            value = item["text"]
            content.append({"type": "text", "text": value[:12000], "truncated": len(value) > 12000})
        elif kind == "image":
            visual(item.get("data"), item.get("mimeType"))
        elif kind == "resource_link":
            uri = _resource_uri(item.get("uri"), redact)
            if uri:
                content.append({"type": "resource_link", "uri": uri,
                                "name": str(item.get("name", "Resource"))[:500],
                                "description": str(item.get("description", ""))[:2000],
                                "mimeType": str(item.get("mimeType", ""))[:200],
                                "https_link": uri.startswith("https://"), "fetched": False})
            else:
                omissions.append("Unsafe or credential-bearing resource link omitted.")
        elif kind == "resource" and isinstance(item.get("resource"), dict):
            resource = item["resource"]
            uri = _resource_uri(resource.get("uri"), redact)
            mime = resource.get("mimeType", "")
            if isinstance(resource.get("text"), str):
                text = resource["text"]
                content.append({"type": "resource", "resource": {
                    "uri": uri or "[unavailable resource identifier]", "mimeType": str(mime)[:200],
                    "text": text[:12000], "truncated": len(text) > 12000}})
            elif isinstance(mime, str) and mime in IMAGE_MIMES:
                visual(resource.get("blob"), mime, uri)
            elif isinstance(resource.get("blob"), str):
                try:
                    raw = decode_content(resource["blob"])
                    if decoded_total + len(raw) > MAX_BYTES:
                        raise ConnectorDocumentError("Combined embedded resources exceed 8 MiB.")
                    decoded_total += len(raw)
                    parsed = extract_content(raw, urlsplit(uri or "resource").path.rsplit("/", 1)[-1] or "resource", str(mime), secrets=secrets)
                    text = parsed.get("text", "")
                    content.append({"type": "resource", "resource": {
                        "uri": uri or "[unavailable resource identifier]", "mimeType": str(mime)[:200],
                        "text": text[:12000], "sha256": parsed["sha256"],
                        "extraction": parsed.get("extraction"), "truncated": parsed.get("truncated", False) or len(text) > 12000}})
                except (ConnectorDocumentError, ValueError):
                    omissions.append("Unsupported or invalid embedded document omitted.")
            else:
                omissions.append("Empty embedded resource omitted.")
        else:
            omissions.append("Unsupported " + str(kind)[:80] + " content omitted; it was not executed or played.")
    if len(rows) > 100:
        omissions.append("Additional content blocks omitted after the first 100.")
    safe = {"content": content, **({"structuredContent": _without_binary(result["structuredContent"])} if "structuredContent" in result else {})}
    if "isError" in result:
        safe["isError"] = result["isError"]
    if omissions:
        safe["omissions"] = omissions[:30]
    metadata = json.loads(bounded(safe, 44000, secrets=redact))
    return {"result": metadata, "_image_inputs": images, "visuals": visuals,
            "visual_coverage": {"images_returned": image_count, "images_validated": len(images),
                                "images_omitted": image_count - len(images),
                                "note": "Only validated raster images are offered to the model; segment limits may omit more."}}
