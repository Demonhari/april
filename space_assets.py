"""Bounded, immutable local raster copies for saved Space revisions.

No URL is fetched, and no image bytes are included in a text revision prompt.
Space retains reduced copies rather than claiming original-resolution fidelity.
"""
import base64
import copy
import io
import re

from PIL import Image
from chat import ChatError
from artifacts import ArtifactError
from artifact_render import selected_image

MAX_ASSETS = 5
MAX_IMAGE_BYTES = 48000
MAX_DIMENSION = 800
DATA_URL = re.compile(r"data:image/(png|jpeg);base64,([A-Za-z0-9+/=]+)")


def image_indices(spec):
    found = set()
    pending = [spec]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if "attachment" in value:
                index = value["attachment"]
                if type(index) is not int or not 0 <= index < 20:
                    raise ChatError("Invalid Space image reference.")
                found.add(index)
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return sorted(found)


def checked_assets(value):
    if not isinstance(value, list) or len(value) > MAX_ASSETS:
        raise ChatError("Space supports up to five saved raster copies per item.")
    result = []
    for url in value:
        if not isinstance(url, str) or len(url) > MAX_IMAGE_BYTES * 4 // 3 + 40:
            raise ChatError("Space raster copy exceeds its size limit.")
        match = DATA_URL.fullmatch(url)
        if not match:
            raise ChatError("Space images must be local PNG or JPEG data.")
        try:
            raw = base64.b64decode(match[2], validate=True)
            if not raw or len(raw) > MAX_IMAGE_BYTES:
                raise ValueError()
            with Image.open(io.BytesIO(raw)) as image:
                if image.format != match[1].upper() or not 1 <= image.width <= MAX_DIMENSION or not 1 <= image.height <= MAX_DIMENSION or getattr(image,"n_frames",1) != 1:
                    raise ValueError()
                image.verify()
            # Canonical base64 keeps the saved content/digest stable.
            if base64.b64encode(raw).decode("ascii") != match[2]:
                raise ValueError()
        except Exception:
            raise ChatError("Space contains an invalid or oversized raster copy.") from None
        result.append(url)
    return result


def _copy_image(attachments, index):
    try:
        raw, _ = selected_image(attachments, index)
        with Image.open(io.BytesIO(raw)) as source:
            image = source.convert("RGBA")
        image.thumbnail((MAX_DIMENSION, MAX_DIMENSION), Image.Resampling.LANCZOS)
        opaque = image.getchannel("A").getextrema() == (255, 255)
        for _ in range(12):
            buffer = io.BytesIO()
            image.save(buffer, format="PNG", optimize=True)
            data, mime = buffer.getvalue(), "png"
            if len(data) > MAX_IMAGE_BYTES and opaque:
                buffer = io.BytesIO()
                image.convert("RGB").save(buffer, format="JPEG", quality=82, optimize=True)
                data, mime = buffer.getvalue(), "jpeg"
            if len(data) <= MAX_IMAGE_BYTES:
                return "data:image/" + mime + ";base64," + base64.b64encode(data).decode("ascii")
            size = (max(1, int(image.width*.7)), max(1, int(image.height*.7)))
            image = image.resize(size, Image.Resampling.LANCZOS)
    except (ArtifactError, ValueError, OSError, TypeError) as exc:
        raise ChatError("The referenced original image is unavailable or invalid.") from exc
    raise ChatError("A bounded raster copy could not be prepared; export the original artifact instead.")


def _reindex(spec, mapping):
    result = copy.deepcopy(spec)
    pending = [result]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if "attachment" in value:
                value["attachment"] = mapping[value["attachment"]]
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return result


def copy_images(spec, attachments):
    indices = image_indices(spec)
    if not indices or len(indices) > MAX_ASSETS:
        raise ChatError("Choose an artifact with one to five selected source images.")
    assets = [_copy_image(attachments, index) for index in indices]
    return {**_reindex(spec, dict(zip(indices, range(len(indices))))), "assets": checked_assets(assets)}


def with_assets(spec, assets):
    checked = checked_assets(assets)
    indices = image_indices(spec)
    if any(i >= len(checked) for i in indices):
        raise ChatError("This Space item has an image reference without its saved raster copy.")
    if not indices:
        return spec
    return {**_reindex(spec, dict(zip(indices, range(len(indices))))),
            "assets": [checked[i] for i in indices]}


def export_attachments(assets):
    return [{"name": "space-image-%d" % (index+1),
             "size": len(url), "part": {"type": "input_image", "image_url": url}}
            for index, url in enumerate(checked_assets(assets))]


def without_assets(content):
    return {key: value for key, value in content.items() if key != "assets"}
