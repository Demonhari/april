"""Separately opted-in Images API. Never reuse or fall back from ChatGPT OAuth."""
import asyncio
import base64
import hashlib
import io
import json
import re
import time
import uuid

import httpx
from local_tools import _function

SERVICE = "local.april.chat.images"
IMAGE_MODEL = "gpt-image-2.5-sunburst"
MAX_IMAGE = 16 * 1024 * 1024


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
            if img.format not in {"PNG", "JPEG", "WEBP"} or img.width * img.height > 32_000_000:
                raise ValueError()
            fmt = img.format
            img.verify()
    except Exception:
        raise MediaError("The image service returned an unsupported or invalid image.") from None
    return {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}[fmt]


class Images:
    def __init__(self, store, backend):
        self.store, self.backend = store, backend
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS generated_images(
                id TEXT PRIMARY KEY,owner TEXT NOT NULL,chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                prompt TEXT NOT NULL,model TEXT NOT NULL,mime TEXT NOT NULL,data BLOB NOT NULL,created REAL NOT NULL)""")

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

    def image(self, owner, ident):
        with self.store.lock:
            row = self.store.db.execute("SELECT * FROM generated_images WHERE owner=? AND id=?", (owner, ident)).fetchone()
            if row is None:
                raise MediaError("Image not found.")
            return dict(row)

    async def generate(self, owner, chat_id, prompt, model, references, approve, transport=None):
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
            files.append(("image[]", ("reference-"+str(index)+(".png" if mime == "image/png" else ".jpg" if mime == "image/jpeg" else ".webp"), data, mime)))
            names.append(json.dumps(str(attachment.get("name", "Image"))[:160], ensure_ascii=True))
        detail = ("Model: "+model+"\nOne 1024×1024 image, medium quality.\n"+
                  ("References: "+", ".join(names)+"\n" if names else "")+prompt+
                  "\n\nUses your separately connected OpenAI API project and its billing, not ChatGPT plan usage. No automatic retry.")
        if not await asyncio.to_thread(approve, "Generate image with separate API billing?", detail):
            return {"cancelled": True}
        with self.store.lock:
            self.store._require(owner, chat_id)
        if self.backend.get_password(SERVICE, self._key(owner)) != token:
            raise MediaError("Images authorization changed during review. Review the request again.")
        params = {"model": model, "prompt": prompt, "n": 1, "size": "1024x1024", "quality": "medium", "output_format": "png"}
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
        return {"image_id": ident, "model": model, "created": True, "status": "succeeded", "verified": True,
                **({"request_id": request_id} if request_id else {}),
                "note": "The image is saved with this conversation and can be previewed or exported from Images."}


IMAGE_TOOLS = [{"type": "namespace", "name": "images", "description": "Separately connected Images API, with explicit native billing confirmation on every request. Never claim this uses ChatGPT plan entitlement.", "tools": [
    _function("generate", "Create or edit one image after owner reviews prompt, references and separate API billing. Reference indices address only image attachments on this turn.", {
        "prompt": {"type": "string"}, "model": {"type": "string"},
        "reference_indexes": {"type": "array", "items": {"type": "integer"}}})]}]
