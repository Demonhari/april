"""Reviewed, account-bound raster previews; generated HTML never enters the UI."""
import base64
from contextlib import nullcontext
import hashlib
from io import BytesIO
import re
import secrets

from PIL import Image

from chat import ChatError, MARKDOWN
from container_preview import InteractivePreview, preview_support
from interactive_preview import validate_html


PREVIEW_WIDTH=1100
PREVIEW_HEIGHT=760
MAX_FRAME_URL=8*1024*1024
PREVIEW_KEYS=frozenset({"Enter","Tab","Backspace","Delete","Escape","ArrowUp","ArrowDown",
    "ArrowLeft","ArrowRight","Home","End","PageUp","PageDown","Space"})


def preview_action(value):
    """Accept only fixed, explicit controls; no selectors, scripts or shortcuts."""
    if not isinstance(value,dict):
        raise ChatError("Choose a supported preview control.")
    kind=value.get("kind")
    if kind in ("select","style","undo"):
        from preview_design import validate
        valid=validate(value)
    elif kind=="click" and set(value)=={"kind","x","y"}:
        valid=type(value["x"]) is int and type(value["y"]) is int and 0<=value["x"]<PREVIEW_WIDTH and 0<=value["y"]<PREVIEW_HEIGHT
    elif kind=="wheel" and set(value)=={"kind","dx","dy"}:
        valid=all(type(value[key]) is int and -2000<=value[key]<=2000 for key in ("dx","dy"))
    elif kind=="press" and set(value)=={"kind","key"}:
        valid=isinstance(value["key"],str) and value["key"] in PREVIEW_KEYS
    elif kind=="text" and set(value)=={"kind","value"}:
        text=value["value"]
        valid=isinstance(text,str) and 0<len(text)<=2000 and not any(
            ord(char)<32 and char not in "\n\t" or 127<=ord(char)<160 or 0xd800<=ord(char)<=0xdfff for char in text)
    else:
        valid=False
    if not valid:
        raise ChatError("This preview control is outside the supported bounds.")
    return dict(value)


def preview_raster(frame):
    """A compromised worker must still return a bounded, genuine raster image."""
    if not isinstance(frame,dict) or set(frame)!={"data_url","width","height","sequence"}:
        raise ChatError("The isolated preview returned an invalid image.")
    if (type(frame["width"]) is not int or type(frame["height"]) is not int or
            (frame["width"],frame["height"])!=(PREVIEW_WIDTH,PREVIEW_HEIGHT) or
            type(frame["sequence"]) is not int or not 0<=frame["sequence"]<2**53):
        raise ChatError("The isolated preview returned an invalid image size or sequence.")
    data=frame["data_url"]
    if not isinstance(data,str) or len(data)>MAX_FRAME_URL:
        raise ChatError("The isolated preview image exceeds its size limit.")
    match=re.fullmatch(r"data:image/(png|jpeg);base64,([A-Za-z0-9+/]+={0,2})",data)
    if not match:
        raise ChatError("The isolated preview returned an unsupported image.")
    try:
        payload=base64.b64decode(match[2],validate=True)
        with Image.open(BytesIO(payload)) as image:
            if image.format!={"png":"PNG","jpeg":"JPEG"}[match[1]] or image.size!=(PREVIEW_WIDTH,PREVIEW_HEIGHT):
                raise ValueError("Unexpected raster image")
            image.verify()
    except Exception:
        raise ChatError("The isolated preview returned an invalid raster image.") from None
    return {name:frame[name] for name in ("data_url","width","height","sequence")}


def html_blocks(body):
    # Markdown's renderer uses the first info word as its language class. Keep
    # the exact same block ordering when a fence also carries a title or label.
    return [token.content for token in MARKDOWN.parse(body) if token.type=="fence" and
            token.info.split() and token.info.split()[0].lower() in {"html","htm"}]


class PreviewCapabilitiesMixin:
    def _interactive_preview_state(self):
        current=getattr(self,"_interactive_preview",None)
        support=(self._cached_capability("interactive_preview_runtime",preview_support,10)
                 if hasattr(self,"_cached_capability") else preview_support())
        session=({**current.status(),"session_id":self._interactive_preview_id}
                 if current is not None and current.owner==self.owner else None)
        return {**support,"session":session}

    def _close_interactive_preview(self):
        current=getattr(self,"_interactive_preview",None)
        self._demo=None
        self._interactive_preview=None
        self._interactive_preview_id=None
        if current is not None:
            current.close()

    def _owned_interactive_preview(self,owner,session_id):
        current=getattr(self,"_interactive_preview",None)
        if (current is None or current.owner!=owner or not isinstance(session_id,str) or
                not session_id or session_id!=getattr(self,"_interactive_preview_id",None)):
            raise ChatError("This preview is no longer active in the current account.")
        return current

    def _preview_control(self,function):
        # Unlike a model action, closing and interacting with this already
        # reviewed local preview remains available during text generation.
        with getattr(self,"guard",nullcontext()):
            try:
                owner=self._require()
                return {"value":function(owner)}
            except ChatError as error:
                return {"error":str(error)}
            except Exception:
                return {"error":"The isolated preview is unavailable. Close it and try again."}

    def open_interactive_preview(self,chat_id,message_id,block_index):
        def action():
            owner=self._require()
            if type(message_id) is not int or type(block_index) is not int or not 0<=block_index<40:
                raise ChatError("Choose a completed HTML code block.")
            store=self._chat_store(owner,chat_id)
            message=next((row for row in store.messages(owner,chat_id) if row["id"]==message_id and row["role"]=="assistant" and row["status"]=="complete"),None)
            blocks=html_blocks(message["body"]) if message else []
            if block_index>=len(blocks):
                raise ChatError("This completed HTML block is no longer available.")
            source=validate_html(blocks[block_index])
            support=preview_support()
            if not support["available"]:
                raise ChatError(support["reason"])
            if not self._window.create_confirmation_dialog("Open interactive preview?",
                "Run this "+str(len(source))+"-character HTML block in a local isolated container?\n"
                "Source fingerprint: "+hashlib.sha256(source.encode()).hexdigest()[:16]+"\n"
                "APRIL displays images of the preview and forwards only your clicks, scrolling and explicit text controls. "
                "The preview has no host files, credentials, network, uploads or downloads. External libraries will not load. "
                "Closing the preview stops its container; it also expires after 15 minutes."):
                return False
            if self.owner!=owner:
                raise ChatError("Account changed. Open the preview again in the intended account.")
            self._close_interactive_preview()
            current=InteractivePreview(owner,source)
            if self.owner!=owner:
                current.close()
                raise ChatError("Account changed. Open the preview again in the intended account.")
            self._interactive_preview=current
            self._interactive_preview_id=secrets.token_hex(24)
            return {**current.status(),"session_id":self._interactive_preview_id}
        return self._action(action)

    def preview_frame(self,session_id):
        def action(owner):
            current=self._owned_interactive_preview(owner,session_id)
            frame=current.frame()
            if self.owner!=owner or current is not self._owned_interactive_preview(owner,session_id):
                raise ChatError("Account or preview changed. This image was discarded.")
            try:
                return preview_raster(frame)
            except ChatError:
                self._close_interactive_preview()
                raise
        return self._preview_control(action)

    def preview_input(self,session_id,control):
        def action(owner):
            current=self._owned_interactive_preview(owner,session_id)
            result=current.input(preview_action(control))
            if self.owner!=owner or current is not self._owned_interactive_preview(owner,session_id):
                raise ChatError("Account or preview changed. Open it again before interacting.")
            return result
        return self._preview_control(action)

    def close_interactive_preview(self,session_id=None):
        def action(owner):
            current=getattr(self,"_interactive_preview",None)
            if current is None:
                return True
            self._owned_interactive_preview(owner,session_id if session_id is not None else self._interactive_preview_id)
            self._close_interactive_preview()
            return True
        return self._preview_control(action)
