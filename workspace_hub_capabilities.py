"""Native controls for capability readiness, completion receipts and file previews."""
from capability_directory import directory
from completion_inbox import CompletionInbox, notify_completion


class WorkspaceHubCapabilitiesMixin:
    def _init_workspace_hub(self):
        self.completion_inbox = CompletionInbox(self.store)

    def _workspace_hub_state(self, capabilities):
        checks = []
        if self.owner:
            for key, value in getattr(self, "_connection_checks", {}).items():
                if key[0] != self.owner:
                    continue
                try:
                    current=(self.connections.get(self.owner, key[1]) or {}).get("connection_id")
                except Exception:
                    checks.append({"provider":key[1],"state":"needs_reconnect","live_verified":False,
                        "note":"Local credential status is unavailable. Check Keychain access and reconnect if necessary."})
                    continue
                if current == key[2]:checks.append(value)
        return {"inbox": self.completion_inbox.state(self.owner),
                "capability_directory": directory(capabilities, self.connection_state if self.owner else {},
                    self.write_state if self.owner else {}, signed_in=bool(self.owner), checks=checks)}

    def capability_directory(self):
        return self._action(lambda: self._capability_state()["capability_directory"], allow_during_work=True)

    def list_notifications(self, include_read=False):
        return self._action(lambda: self.completion_inbox.state(self._require(), include_read), allow_during_work=True)

    def configure_notifications(self, settings):
        return self._action(lambda: self.completion_inbox.configure(self._require(), settings), allow_during_work=True)

    def mark_notifications(self, identifiers, read=True):
        return self._action(lambda: self.completion_inbox.mark(self._require(), identifiers, read), allow_during_work=True)

    def clear_read_notifications(self):
        return self._action(lambda: self.completion_inbox.clear_read(self._require()), allow_during_work=True)

    def _record_completion(self, owner, event_key, source, status, chat_id=None, *, saved=True):
        # Late completions cannot cross an account switch, and temporary chats
        # never create durable receipts or native notifications.
        with self.guard:
            if self.owner != owner or not saved:
                return False
            preferences = self.completion_inbox.preferences(owner)
            if source == "chat" and status == "complete" and not preferences["include_chat"]:
                return False
            inserted = self.completion_inbox.record(owner, event_key, source, status, chat_id)
            if inserted and preferences["desktop"]:
                notify_completion()
            return inserted

    def preview_library_file(self, file_id):
        def action():
            owner = self._require()
            value = self.store.library_file(owner, file_id)
            index = value.get("index") or {}
            text = index.get("text") or value.get("part", {}).get("text") or ""
            if not isinstance(text, str):
                text = ""
            limit = 16000
            return {"id": file_id, "name": value.get("name", "File"), "size": value.get("size", 0),
                    "text": text[:limit], "shown_characters": min(limit, len(text)),
                    "stored_characters": len(text), "truncated": len(text) > limit or bool(index.get("truncated")),
                    "index_status": index.get("status", "No indexed text"),
                    "note": "Local stored excerpt only. Previewing does not attach or send this file. Images and non-text content may be absent."}
        return self._action(action, allow_during_work=True)
