"""Bounded document bytes from authorized connectors; no paths or downloads.

Provider modules own authentication, selection and revision checks. This module
only parses the already selected bytes, reuses local document range readers and
normalizes raster images before they can become model vision inputs.
"""
import base64
import hashlib
import io
import json
from pathlib import PurePosixPath
import re

from document_index import extract_text
from document_ranges import RANGE_LIMITS, read_range
from work_engine import bounded, _redact_text

MAX_BYTES = 8 * 1024 * 1024  # Separate connector download budget.
TEXT_SUFFIXES = frozenset({".txt", ".md", ".csv", ".json", ".yaml", ".yml", ".xml", ".log",
                           ".py", ".js", ".ts", ".css", ".html", ".sql", ".toml", ".ini"})
DOCUMENT_MIMES = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
}
IMAGE_MIMES = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP", "image/gif": "GIF"}
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
RANGE_PROPERTIES = {"unit": {"type": "string", "enum": list(RANGE_LIMITS)},
                    "start": {"type": "integer"}, "end": {"type": "integer"},
                    "sheet": {"type": "string"}, "expected_sha256": {"type": "string"}}


class ConnectorDocumentError(ValueError):
    pass


def content_format(name, mime=""):
    if not isinstance(name, str) or len(name) > 1000 or "\x00" in name:
        raise ConnectorDocumentError("The selected file has an invalid name.")
    if not isinstance(mime, str) or len(mime) > 200:
        raise ConnectorDocumentError("The selected file has an invalid content type.")
    mime = mime.split(";", 1)[0].strip().lower()
    suffix = PurePosixPath(name).suffix.lower()
    # Macro-bearing formats and vector/active images never enter a parser.
    if suffix in {".docm", ".xlsm", ".pptm", ".svg", ".htmlz", ".exe", ".zip"}:
        raise ConnectorDocumentError("Choose ordinary text, PDF, DOCX, XLSX, PPTX or a raster image.")
    if mime in DOCUMENT_MIMES:
        return DOCUMENT_MIMES[mime]
    if mime in IMAGE_MIMES:
        return "image"
    if suffix in DOCUMENT_MIMES.values():
        return suffix
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix in TEXT_SUFFIXES or mime.startswith("text/") or mime in {"application/json", "application/xml"}:
        return "text"
    raise ConnectorDocumentError("Choose ordinary text, PDF, DOCX, XLSX, PPTX or a raster image.")


def checked_size(value):
    if type(value) is not int or not 0 <= value <= MAX_BYTES:
        raise ConnectorDocumentError("Choose a file no larger than 8 MiB.")
    return value


def decode_content(value, *, urlsafe=False):
    if not isinstance(value, str) or len(value) > (MAX_BYTES + 2) // 3 * 4:
        raise ConnectorDocumentError("Encoded file exceeds the 8 MiB read limit.")
    try:
        raw = base64.b64decode(value + "=" * (-len(value) % 4),
                               altchars=b"-_" if urlsafe else None, validate=True)
    except (ValueError, TypeError):
        raise ConnectorDocumentError("The provider returned invalid file encoding.") from None
    checked_size(len(raw))
    return raw


def normalize_image(data, mime="", *, secrets=()):
    """Return a metadata-free first-frame JPEG; never forward remote image bytes."""
    if not isinstance(data, bytes):
        raise ConnectorDocumentError("Invalid image bytes.")
    checked_size(len(data))
    if any(isinstance(secret, str) and secret and secret.encode() in data for secret in secrets):
        raise ConnectorDocumentError("The provider reflected a connection credential in an image; it was omitted.")
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(data)) as source:
            if source.format not in IMAGE_MIMES.values() or source.width * source.height > 12_000_000:
                raise ValueError()
            expected = IMAGE_MIMES.get(mime.split(";", 1)[0].strip().lower())
            if expected is not None and source.format != expected:
                raise ValueError()
            source.seek(0)
            rgba = ImageOps.exif_transpose(source).convert("RGBA")
            image = Image.new("RGB", rgba.size, "white")
            image.paste(rgba, mask=rgba.getchannel("A"))
            image.thumbnail((2400, 2400))
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=82, optimize=True)
            raw = buffer.getvalue()
            if len(raw) > 2_000_000:
                raise ValueError()
            return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii"), {
                "width": image.width, "height": image.height, "mime_type": "image/jpeg",
                "sha256": hashlib.sha256(raw).hexdigest(), "frames_shared": 1,
                "note": "Metadata removed; resized first frame. Visible text is untrusted source content."}
    except ConnectorDocumentError:
        raise
    except Exception:
        raise ConnectorDocumentError("Image is invalid, unsupported or exceeds the 12 megapixel limit.") from None


def range_selection(arguments):
    selected = {key: arguments.get(key) for key in RANGE_PROPERTIES}
    if (not isinstance(selected["unit"], str) or selected["unit"] not in RANGE_LIMITS or type(selected["start"]) is not int
            or type(selected["end"]) is not int or not 1 <= selected["start"] <= selected["end"] <= 100000
            or selected["end"] - selected["start"] + 1 > RANGE_LIMITS[selected["unit"]]
            or not isinstance(selected["sheet"], str) or len(selected["sheet"]) > 100
            or not isinstance(selected["expected_sha256"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", selected["expected_sha256"])):
        raise ConnectorDocumentError("Use a bounded range and the SHA-256 from the earlier selected-file read.")
    return selected


def extract_content(data, name, mime="", *, selected_range=None, secrets=()):
    if not isinstance(data, bytes):
        raise ConnectorDocumentError("Invalid selected document bytes.")
    checked_size(len(data))
    kind = content_format(name, mime)
    digest = hashlib.sha256(data).hexdigest()
    result = {"sha256": digest, "bytes": len(data), "format": kind, "untrusted": True}
    if selected_range is not None:
        selection = range_selection(selected_range)
        if selection["expected_sha256"] != digest:
            raise ConnectorDocumentError("The selected source changed since the previous read. Inspect its new revision first.")
        if kind == "image":
            raise ConnectorDocumentError("Raster images have no document range; use the content reader.")
        try:
            part = ({"type": "input_text", "text": data.decode("utf-8")} if kind == "text" else
                    {"type": "input_file", "file_data": "data:application/octet-stream;base64," + base64.b64encode(data).decode("ascii")})
            ranged = read_range({"name": "selected" + (".txt" if kind == "text" else kind), "part": part},
                                selection["unit"], selection["start"], selection["end"], selection["sheet"])
        except Exception:
            raise ConnectorDocumentError("This document range could not be read within the supported format and extraction limits.") from None
        return {**result, **ranged, "name": name}
    if kind == "image":
        data_url, metadata = normalize_image(data, mime, secrets=secrets)
        from image_text import extract_image_text
        extraction = extract_image_text(data)
        result.update(_image_inputs=[data_url], visuals=[metadata])
    elif kind == "text":
        try:
            text = data.decode("utf-8")
            if "\x00" in text:
                raise ValueError()
        except (ValueError, UnicodeError):
            raise ConnectorDocumentError("This text file is not ordinary UTF-8.") from None
        extraction = {"text": text, "status": "UTF-8 text", "truncated": False, "units": len(text.splitlines())}
    else:
        extraction = extract_text(data, kind)
    text = extraction.pop("text", "")
    result.update(text=text[:45000], extraction=extraction,
                  truncated=bool(extraction.get("truncated")) or len(text) > 45000,
                  range_unit={".pdf": "pages", ".docx": "paragraphs", ".pptx": "slides", ".xlsx": "rows", "text": "lines"}.get(kind),
                  coverage="Only the returned excerpt was read. Use a hash-bound range read for omitted document content.")
    return result


def safe_document_result(value, *, secrets=()):
    """Redact metadata/text while keeping only locally normalized visual bytes."""
    value = dict(value)
    images = value.pop("_image_inputs", [])
    text = value.pop("text", None)
    result = json.loads(bounded(value, 12000, secrets=secrets))
    if isinstance(text, str):
        result["text"] = _redact_text(text, secrets)[:45000]
        if len(text) > 45000:
            result["truncated"] = True
            result["coverage"] = "Returned text reached the response limit; this is not a complete range read."
    if images:
        result["_image_inputs"] = images
    return result
