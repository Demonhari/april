"""Explicit preview actions for completed, account-scoped HTML code blocks."""
import hashlib

from chat import ChatError, MARKDOWN
from interactive_preview import InteractivePreview, preview_support, validate_html


def html_blocks(body):
    return [token.content for token in MARKDOWN.parse(body) if token.type=="fence" and token.info.strip().lower() in {"html","htm"}]


class PreviewCapabilitiesMixin:
    def _interactive_preview_state(self):
        current=getattr(self,"_interactive_preview",None)
        return {**preview_support(),"session":current.status() if current is not None and current.owner==self.owner else None}

    def _close_interactive_preview(self):
        current=getattr(self,"_interactive_preview",None)
        self._interactive_preview=None
        if current is not None:
            current.close()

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
                "Run this "+str(len(source))+"-character HTML block in a separate offline browser?\n"
                "Source fingerprint: "+hashlib.sha256(source.encode()).hexdigest()[:16]+"\n"
                "It cannot access APRIL's account, website storage, network, uploads or downloads. External libraries will not load. The window closes after 15 minutes."):
                return False
            if self.owner!=owner:
                raise ChatError("Account changed. Open the preview again in the intended account.")
            self._close_interactive_preview()
            self._interactive_preview=InteractivePreview(owner,source)
            return self._interactive_preview.status()
        return self._action(action)

    def close_interactive_preview(self):
        def action():
            self._require()
            self._close_interactive_preview()
            return True
        return self._action(action)
