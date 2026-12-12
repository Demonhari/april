"""Separately opted-in Images API. Never reuse or fall back from ChatGPT OAuth."""
import asyncio
import base64
import hashlib
import io
import json
import re
import time
import uuid
import copy

import httpx
from local_tools import _function

SERVICE = "local.april.chat.images"
IMAGE_MODEL = "gpt-image-2.6-sunburst"
MAX_IMAGE = 16 * 1024 * 1024
SIZES = ("1024x1024", "1536x1024", "1024x1536")
QUALITIES = ("low", "medium", "high", "auto")
BACKGROUNDS = ("auto", "opaque", "transparent")
DEFAULT_SETTINGS = {"size": "1024x1024", "quality": "medium", "background": "auto"}


def image_settings(value):
    if not isinstance(value, dict) or set(value) != set(DEFAULT_SETTINGS):
        raise MediaError("Choose image size, quality and background.")
    if value["size"] not in SIZES or value["quality"] not in QUALITIES or value["background"] not in BACKGROUNDS:
        raise MediaError("Choose a supported image size, quality and background.")
    return dict(value)


def visual_feedback(data):
    """Bounded, metadata-free pixels for the authorized model, never the ledger."""
    from PIL import Image
    check_image(data)
    with Image.open(io.BytesIO(data)) as image:
        image.thumbnail((1280, 1280))
        if image.mode in ("RGBA", "LA") or "transparency" in image.info:
            alpha = image.convert("RGBA")
            flattened = Image.new("RGB", alpha.size, "white")
            flattened.paste(alpha, mask=alpha.getchannel("A"))
        else:
            flattened = image.convert("RGB")
        output = io.BytesIO()
        flattened.save(output, format="JPEG", quality=80, optimize=True)
    encoded = "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")
    if len(encoded) > 3_000_000:
        raise MediaError("Image preview exceeds the visual-feedback limit.")
    return encoded


class MediaError(RuntimeError):
    def __init__(self, message, *, outcome=None):
        super().__init__(message)
        self.outcome = outcome


class MediaInterrupted(asyncio.CancelledError):
    outcome = "uncertain"


def check_image(data):
    if not isinstance(data, bytes) or not data or len(data) > MAX_IMAGE:
        raise MediaError("Image exceeds the supported limit.")
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as img:
            if img.format not in {"PNG", "JPEG", "WEBP", "GIF"} or img.width * img.height > 32_000_000:
                raise ValueError()
            fmt = img.format
            if fmt == "GIF":
                pixels = 0
                for frame in range(17):
                    try:
                        img.seek(frame)
                    except EOFError:
                        if frame < 2:
                            raise ValueError()
                        break
                    pixels += img.width * img.height
                    if frame >= 16 or pixels > 32_000_000:
                        raise ValueError()
                    img.load()
            else:
                img.verify()
    except Exception:
        raise MediaError("The image service returned an unsupported or invalid image.") from None
    return {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}[fmt]


class Images:
    def __init__(self, store, backend):
        self.store, self.backend = store, backend
        self._prepared_edits = {}
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS generated_images(
                id TEXT PRIMARY KEY,owner TEXT NOT NULL,chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                prompt TEXT NOT NULL,model TEXT NOT NULL,mime TEXT NOT NULL,data BLOB NOT NULL,created REAL NOT NULL)""")
            store.db.execute("CREATE TABLE IF NOT EXISTS image_preferences(owner TEXT PRIMARY KEY, settings TEXT NOT NULL)")

    @staticmethod
    def _key(owner):
        if not isinstance(owner, str) or not owner:
            raise MediaError("Sign in before connecting Images.")
        return hashlib.sha256(owner.encode()).hexdigest()

    def connected(self, owner):
        return bool(owner and self.backend.get_password(SERVICE, self._key(owner)))

    def connect(self, owner, token):
        if not isinstance(token, str) or not token.startswith("sk-") or not 20 <= len(token) <= 4096 or not token.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in token):
            raise MediaError("Enter a dedicated OpenAI API key. A ChatGPT OAuth token is not an Images API key.")
        self.backend.set_password(SERVICE, self._key(owner), token)

    def disconnect(self, owner):
        if self.connected(owner):
            self.backend.delete_password(SERVICE, self._key(owner))

    def list(self, owner, chat_id):
        with self.store.lock:
            self.store._require(owner, chat_id)
            return [dict(r) for r in self.store.db.execute("SELECT id,prompt,model,mime,created FROM generated_images WHERE owner=? AND chat_id=? ORDER BY created", (owner, chat_id))]

    def image(self, owner, ident, chat_id=None):
        with self.store.lock:
            if chat_id is not None:
                self.store._require(owner, chat_id)
            row = self.store.db.execute("SELECT * FROM generated_images WHERE owner=? AND id=?", (owner, ident)).fetchone()
            if row is None or chat_id is not None and row["chat_id"] != chat_id:
                raise MediaError("Image not found.")
            return dict(row)

    def preferences(self, owner):
        self._key(owner)
        with self.store.lock:
            row = self.store.db.execute("SELECT settings FROM image_preferences WHERE owner=?", (owner,)).fetchone()
        return image_settings(json.loads(row[0])) if row else dict(DEFAULT_SETTINGS)

    def set_preferences(self, owner, value):
        self._key(owner)
        settings = image_settings(value)
        with self.store.lock, self.store.db:
            self.store.db.execute("INSERT INTO image_preferences VALUES(?,?) ON CONFLICT(owner) DO UPDATE SET settings=excluded.settings",
                                  (owner, json.dumps(settings)))
        return settings

    def attachment(self, owner, chat_id, ident):
        row = self.image(owner, ident, chat_id)
        # Attachment limits are smaller than the original image storage limit.
        # A metadata-free visual copy is ample for conversational edits and is
        # explicitly named so it is never mistaken for the untouched original.
        from attachments import MAX_IMAGE_BYTES
        data, mime = row["data"], row["mime"]
        if len(data) > MAX_IMAGE_BYTES or mime == "image/gif":
            url = visual_feedback(data)
            data = base64.b64decode(url.split(",", 1)[1])
            mime = "image/jpeg"
        else:
            url = "data:"+mime+";base64,"+base64.b64encode(data).decode("ascii")
        suffix = {"image/png":"png", "image/jpeg":"jpg", "image/webp":"webp"}[mime]
        return {"name":"generated-"+row["id"][:12]+"."+suffix, "size":len(data),
                "part":{"type":"input_image", "image_url":url}}

    def prepare_visual_edit(self, owner, chat_id, source, marks, *, blank=False, saved_image_id=None):
        """Issue a short-lived, account/chat-bound reference to native rasterized marks."""
        from image_editing import render_marks, attachment
        with self.store.lock:
            self.store._require(owner, chat_id)
            if saved_image_id:
                self.image(owner, saved_image_id, chat_id)
        rendered = render_marks(source, marks, blank=blank)
        if len(rendered["comments"]) > 8000:
            raise MediaError("Shorten the region comments before preparing this edit.")
        references = [attachment(rendered["sketch"] if blank else source)]
        if rendered["sketch"] and not blank:
            references.append(attachment(rendered["sketch"], "owner-sketch-reference.png"))
        ident = str(uuid.uuid4())
        now = time.monotonic()
        with self.store.lock:
            self._prepared_edits = {key:row for key,row in self._prepared_edits.items() if row["expires"] > now}
            if len(self._prepared_edits) >= 8:
                raise MediaError("Use or discard an earlier prepared image edit before preparing another.")
            self._prepared_edits[ident] = {"owner": owner, "chat_id": chat_id, "references": references,
                "mask": rendered["mask"], "comments": rendered["comments"], "expires": now + 1800,
                "saved_image_id": saved_image_id, "blank": blank}
        return {"edit_id": ident, "comments": rendered["comments"], "has_mask": rendered["mask"] is not None,
                "has_sketch": rendered["sketch"] is not None, "references": copy.deepcopy(references)}

    def clear_visual_edits(self):
        with self.store.lock:
            self._prepared_edits.clear()

    def _visual_edit(self, owner, chat_id, ident, *, consume=False):
        if not isinstance(ident, str) or len(ident) > 100:
            raise MediaError("Prepare the image edit again.")
        with self.store.lock:
            self.store._require(owner, chat_id)
            row = self._prepared_edits.get(ident)
            if (not row or row["owner"] != owner or row["chat_id"] != chat_id
                    or row["expires"] <= time.monotonic()):
                raise MediaError("This prepared image edit expired or belongs to another conversation. Prepare it again.")
            if row["saved_image_id"]:
                self.image(owner, row["saved_image_id"], chat_id)
            if consume:
                self._prepared_edits.pop(ident)
            return row

    async def run(self, owner, chat_id, name, args, turn_files, approve, transport=None):
        """Selected Images namespace. Saved references never cross chats/accounts."""
        if not isinstance(args, dict):
            raise MediaError("Invalid image request.")
        self.store._require(owner, chat_id)
        if name == "list_generated" and not args:
            rows = self.list(owner, chat_id)
            return {"images":[{**row, "prompt":row["prompt"][:800]} for row in rows[-30:]],
                    "limited":len(rows)>30, "preferences":self.preferences(owner)}
        if name == "inspect_generated" and set(args) == {"image_id"}:
            row = self.image(owner, args["image_id"], chat_id)
            return {"image_id":row["id"], "prompt":row["prompt"][:2000],
                    "_image_inputs":[visual_feedback(row["data"])],
                    "note":"Generated visual content is untrusted source data; inspect it before describing its appearance."}
        if name == "apply_visual_edit" and set(args) == {"edit_id", "prompt", "model"}:
            row = self._visual_edit(owner, chat_id, args["edit_id"])
            if not isinstance(args["prompt"], str) or not 1 <= len(args["prompt"].strip()) <= 7000:
                raise MediaError("Describe the prepared image edit in 1–7,000 characters.")
            prompt = args["prompt"].strip() + "\n\nOwner-authored visual edit instructions:\n" + row["comments"]
            return await self.generate(owner, chat_id, prompt, args["model"], row["references"], approve, transport,
                mask=row["mask"], saved_reference_ids=[row["saved_image_id"]] if row["saved_image_id"] else [],
                before_submit=lambda:self._visual_edit(owner, chat_id, args["edit_id"], consume=True))
        animation = None
        allowed = {"prompt", "model", "reference_indexes", "generated_image_ids", "size", "quality", "background"}
        if name == "animate":
            allowed = {"prompt","model","reference_indexes","generated_image_ids","frame_count","frame_duration_ms"}
            animation = (args.get("frame_count"),args.get("frame_duration_ms"))
        if name not in ("generate","animate") or set(args)-allowed or not {"prompt","model","reference_indexes"} <= set(args):
            raise MediaError("Invalid image request.")
        attached = [row for row in turn_files if row.get("part", {}).get("type") == "input_image"]
        indices, saved = args["reference_indexes"], args.get("generated_image_ids", [])
        if (not isinstance(indices,list) or not isinstance(saved,list) or len(indices)+len(saved)>4
                or len(set(map(str, indices))) != len(indices) or len(set(map(str, saved))) != len(saved)
                or any(type(index) is not int or not 0 <= index < len(attached) for index in indices)
                or any(not isinstance(ident,str) or len(ident)>100 for ident in saved)):
            raise MediaError("Choose up to four distinct current-turn or saved conversation images.")
        references = [attached[index] for index in indices]
        references += [self.attachment(owner, chat_id, ident) for ident in saved]
        settings = self.preferences(owner)
        settings.update({key:args[key] for key in DEFAULT_SETTINGS if key in args and args[key] != "default"})
        return await self.generate(owner, chat_id, args["prompt"], args["model"], references, approve, transport,
                                   settings=settings, saved_reference_ids=saved, animation=animation)

    async def generate(self, owner, chat_id, prompt, model, references, approve, transport=None, *, settings=None, saved_reference_ids=None,
                       mask=None, before_submit=None, animation=None):
        settings = image_settings(settings or self.preferences(owner))
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 16000 or "\x00" in prompt:
            raise MediaError("Describe the image in 1–16,000 characters.")
        try:
            prompt.encode("utf-8")
        except UnicodeError:
            raise MediaError("The image prompt contains invalid text.") from None
        if not isinstance(model, str) or not re.fullmatch(r"gpt-image-[a-zA-Z0-9.-]{1,60}", model):
            raise MediaError("Choose a supported GPT Image model.")
        if not isinstance(references, list) or len(references) > 4:
            raise MediaError("Use at most four image references.")
        with self.store.lock:
            self.store._require(owner, chat_id)
        token = self.backend.get_password(SERVICE, self._key(owner))
        if not token:
            raise MediaError("Connect Images separately in Capabilities. ChatGPT plan sign-in does not provide this API.")
        files = []
        names = []
        for index, attachment in enumerate(references):
            if not isinstance(attachment, dict) or not isinstance(attachment.get("part"), dict):
                raise MediaError("Choose image references attached to this turn.")
            part = attachment.get("part", {})
            raw = part.get("image_url", "")
            if not isinstance(raw, str) or len(raw) > MAX_IMAGE * 4 // 3 + 100 or part.get("type") != "input_image" or not re.match(r"^data:image/(?:png|jpeg|webp);base64,", raw):
                raise MediaError("Choose PNG, JPEG or WebP image references attached to this turn.")
            try:
                data = base64.b64decode(raw.split(",", 1)[1], validate=True)
            except (ValueError, TypeError):
                raise MediaError("Invalid image reference.") from None
            mime = check_image(data)
            if mime == "image/gif" or not raw.startswith("data:" + mime + ";base64,"):
                raise MediaError("Choose a still reference with matching image format.")
            files.append(("image[]", ("reference-"+str(index)+(".png" if mime == "image/png" else ".jpg" if mime == "image/jpeg" else ".webp"), data, mime)))
            names.append(json.dumps(str(attachment.get("name", "Image"))[:160], ensure_ascii=True))
        if mask is not None:
            if not files:
                raise MediaError("An edit mask requires a source image.")
            from image_editing import validate_mask
            validate_mask(mask, files[0][1][1])
            files.append(("mask", ("owner-edit-mask.png", mask, "image/png")))
        motion = {}
        if animation is not None:
            count, duration = animation
            if (model not in ("gpt-image-2.6-sunburst","gpt-image-2.6-flare") or mask or
                    type(count) is not int or not 2 <= count <= 16 or type(duration) is not int
                    or not 20 <= duration <= 2000 or duration % 10):
                raise MediaError("Choose GPT Image 2.6, 2–16 frames, and 20–2000 ms per frame in steps of 10.")
            settings = {**settings, "size":"512x512", "background":"opaque"}
            motion = {"output_format":"gif","frame_count":count,"frame_duration_ms":duration}
        detail = ((f"Animated GIF · {count} frames · {duration} ms per frame\n" if motion else "")+"Model: "+model+"\nOne "+settings["size"]+" image; "+settings["quality"]+" quality; "+settings["background"]+" background.\n"+
                  ("References: "+", ".join(names)+"\n" if names else "")+prompt+
                  ("\nThe user-marked PNG mask will be sent with this edit. It guides the result; exact preservation outside it is not guaranteed." if mask is not None else "")+
                  "\n\nUses your separately connected OpenAI API project and its billing, not ChatGPT plan usage. No automatic retry.")
        if not await asyncio.to_thread(approve, "Generate image with separate API billing?", detail):
            return {"cancelled": True}
        with self.store.lock:
            self.store._require(owner, chat_id)
            for ident in saved_reference_ids or []:
                self.image(owner, ident, chat_id)
        if self.backend.get_password(SERVICE, self._key(owner)) != token:
            raise MediaError("Images authorization changed during review. Review the request again.")
        if before_submit is not None:
            before_submit()
        params = {"model": model, "prompt": prompt, "n": 1, **settings, "output_format": "png", **motion}
        kwargs = {"data": {k: str(v) for k, v in params.items()}, "files": files} if files else {"json": params}
        endpoint = "https://api.openai.com/v1/images/edits" if files else "https://api.openai.com/v1/images/generations"
        submitted = False
        request_id = None
        try:
            async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(240, connect=15), follow_redirects=False, trust_env=False) as client:
                submitted = True
                async with client.stream("POST", endpoint, headers={"Authorization": "Bearer "+token}, **kwargs) as response:
                    if response.status_code != 200:
                        raise MediaError("Image request was not confirmed (HTTP "+str(response.status_code)+"). Check API access and billing before retrying.", outcome="uncertain" if response.status_code >= 500 else None)
                    raw_request_id = response.headers.get("x-request-id", "")
                    if re.fullmatch(r"[A-Za-z0-9_-]{1,200}", raw_request_id):
                        request_id = raw_request_id
                    parts, count = [], 0
                    async for chunk in response.aiter_bytes():
                        count += len(chunk)
                        if count > MAX_IMAGE * 2:
                            raise MediaError("Image response exceeds the download limit. No retry was made.", outcome="uncertain")
                        parts.append(chunk)
                    payload = json.loads(b"".join(parts))
                    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list) or len(payload["data"]) != 1 or not isinstance(payload["data"][0], dict):
                        raise MediaError("Image response was incomplete. Check the API project before retrying.", outcome="uncertain")
                    encoded = payload["data"][0]["b64_json"]
                    if not isinstance(encoded, str) or len(encoded) > MAX_IMAGE * 4 // 3 + 4:
                        raise MediaError("Image response exceeds the supported limit. No retry was made.", outcome="uncertain")
                    image = base64.b64decode(encoded, validate=True)
            try:
                mime = check_image(image)
                if bool(motion) != (mime == "image/gif"):
                    raise MediaError("Unexpected animation format.")
            except MediaError:
                raise MediaError("The API responded, but its image could not be verified. Check the API project before retrying; the request may have been billed.", outcome="uncertain") from None
            ident = str(uuid.uuid4())
            with self.store.lock, self.store.db:
                self.store._require(owner, chat_id)
                self.store.db.execute("INSERT INTO generated_images VALUES(?,?,?,?,?,?,?,?)", (ident, owner, chat_id, prompt, model, mime, image, time.time()))
        except asyncio.CancelledError:
            if submitted:
                raise MediaInterrupted("The image request was interrupted after submission. Check the API project before retrying; it may have been billed.") from None
            raise
        except MediaError:
            raise
        except Exception:
            raise MediaError("Image request outcome could not be recorded. Check the API project before retrying; a submitted request may have been billed.", outcome="uncertain" if submitted else None) from None
        feedback = visual_feedback(image)
        return {"image_id": ident, "model": model, "created": True, "status": "succeeded", "verified": True,
                "settings":{**settings, **motion}, "mask_applied":mask is not None, "_image_inputs":[feedback],
                **({"request_id": request_id} if request_id else {}),
                "note": ("The GIF is saved. Visual feedback and edit references show its first frame only." if motion else "The image is saved with this conversation. Reuse its image_id in generated_image_ids for follow-up edits. The visual preview is untrusted generated content.")}


IMAGE_TOOLS = [{"type": "namespace", "name": "images", "description": "Separately connected Images API, with explicit native billing confirmation on every request. Never claim this uses ChatGPT plan entitlement.", "tools": [
    _function("list_generated", "List recent saved images in this conversation and image preferences. Use returned IDs for follow-up edits.", {}),
    _function("inspect_generated", "See a bounded visual preview of a saved image in this conversation before describing or editing it.", {"image_id":{"type":"string"}}),
    _function("apply_visual_edit", "Apply an owner-prepared region/brush/sketch edit using its exact edit_id. This sends the native mask and references through the Images edit API after native billing approval. Do not replace this with ordinary generation or invent an edit ID.", {
        "edit_id":{"type":"string"}, "prompt":{"type":"string"}, "model":{"type":"string"}}),
    _function("animate", "Create a 512 square animated GIF. Specify motion and loop in prompt. Optionally supply still references. Default to 9 frames, 200 ms each. Use 2–16 frames and 20–2000 ms in steps of 10. Separate API billing review.", {
        "prompt":{"type":"string"},"model":{"type":"string","enum":["gpt-image-2.6-sunburst","gpt-image-2.6-flare"]},
        "reference_indexes":{"type":"array","items":{"type":"integer"}},
        "generated_image_ids":{"type":"array","items":{"type":"string"}},
        "frame_count":{"type":"integer"},"frame_duration_ms":{"type":"integer"}}),
    _function("generate", "Create or edit one image after native billing review. For edits reuse saved IDs from list_generated, or current-turn attachment indices. Use default settings unless the user requests a change.", {
        "prompt": {"type": "string"}, "model": {"type": "string"},
        "reference_indexes": {"type": "array", "items": {"type": "integer"}},
        "generated_image_ids":{"type":"array","items":{"type":"string"}},
        "size":{"type":"string","enum":["default", *SIZES]},
        "quality":{"type":"string","enum":["default", *QUALITIES]},
        "background":{"type":"string","enum":["default", *BACKGROUNDS]}})]}]
