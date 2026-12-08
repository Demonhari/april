"""Native-reviewed, account/chat-bound Python sessions and artifact exports."""
import base64
import hashlib
from io import BytesIO
import json
import re
import threading

from PIL import Image

from chat import ChatError, MARKDOWN
from container_analytics import AnalyticsError, AnalyticsSession, analytics_support, prepare_datasets, validate_code


class AnalyticsCapabilitiesMixin:
    def _init_analytics(self):
        self._analytics = None
        self._analytics_review_lock = threading.Lock()

    def _analytics_state(self):
        current = getattr(self, "_analytics", None)
        support = (self._cached_capability("analytics_runtime", analytics_support, 10)
                   if hasattr(self, "_cached_capability") else analytics_support())
        session = current.status() if current is not None and current.owner == self.owner else None
        return {**support, "session": session}

    def _close_analytics(self):
        current = getattr(self, "_analytics", None)
        self._analytics = None
        if current is not None:
            current.close()

    def _owned_analytics(self, owner, chat_id, session_id, active=True):
        current = getattr(self, "_analytics", None)
        if (not isinstance(session_id, str) or not re.fullmatch(r"[0-9a-f]{48}", session_id)
                or current is None or current.id != session_id or current.owner != owner
                or self.owner != owner or current.chat_id != chat_id):
            raise ChatError("This Python session belongs to another account or conversation, or has ended.")
        self._chat_store(owner, chat_id)
        if active:
            current._require_live()
        return current

    def _analytics_for_turn(self, owner, chat_id, session_id):
        if session_id in (None, ""):
            return None
        return self._owned_analytics(owner, chat_id, session_id).id

    def start_analytics(self, chat_id, dataset_ids):
        def action():
            owner = self._require()
            self._chat_store(owner, chat_id)
            snapshots = self._datasets.snapshots(owner, dataset_ids)
            manifest, _ = prepare_datasets(snapshots)
            support = analytics_support()
            if not support["available"]:
                raise ChatError(support["reason"])
            details = "\n".join(item["name"] + " · " + str(item["rows"]) + " rows · SHA-256 " + item["source_sha256"] for item in manifest)
            if not self._confirm_native("Start isolated Python analysis?",
                "Create a local Python session for this conversation and import exactly these selected snapshots:\n" +
                (details or "No datasets selected.") + "\n\nPython has 1 GiB memory, two CPUs, 45 seconds per cell and a 15-minute session lifetime. "
                "Each cell needs separate native review. The container has no network, host files or account credentials. "
                "Variables and output files stay in this session; export files before closing or expiry. Starting replaces the previous Python session."):
                return False
            if self.owner != owner:
                raise ChatError("Account changed. Start Python analysis again in the intended account.")
            self._chat_store(owner, chat_id)
            self._close_analytics()
            current = AnalyticsSession(owner, chat_id, snapshots)
            try:
                if self.owner != owner:
                    raise ChatError("Account changed. The new Python session was discarded.")
                self._chat_store(owner, chat_id)
            except BaseException:
                current.close()
                raise
            self._analytics = current
            return current.status()
        return self._action(action)

    def _review_analytics_cell(self, owner, chat_id, session_id, code, require_current=None):
        code = validate_code(code)
        with self._analytics_review_lock:
            def check():
                if require_current is not None:
                    require_current()
                self._owned_analytics(owner, chat_id, session_id)
            check()
            fingerprint = hashlib.sha256(code.encode("utf-8")).hexdigest()
            if not self._confirm_native("Run this Python cell?",
                "Run this exact source once in the selected isolated Python session?\nSHA-256: " + fingerprint +
                "\nNo host files, credentials or network. Existing variables and files in this conversation's Python session are available. "
                "Only bounded output is returned; a timeout stops the session.\n\n" + code):
                check()
                return {"error": "The owner did not approve this Python cell. No code was run."}
            check()
            current = self._owned_analytics(owner, chat_id, session_id)
            try:
                result = current.run(code, check_current=check)
                check()
                return result
            except BaseException:
                # Interrupted work never remains as an apparently fresh kernel
                # that a model can silently retry against uncertain state.
                current.close()
                raise

    def run_analytics(self, chat_id, session_id, code):
        return self._action(lambda: self._review_analytics_cell(self._require(), chat_id, session_id, code))

    def analytics_code(self, chat_id, message_id, block_index):
        def action():
            owner = self._require()
            if type(message_id) is not int or type(block_index) is not int or not 0 <= block_index < 40:
                raise ChatError("Choose a completed Python code block.")
            store = self._chat_store(owner, chat_id)
            message = next((item for item in store.messages(owner, chat_id) if item["id"] == message_id and
                            item["role"] == "assistant" and item["status"] == "complete"), None)
            blocks = [token.content for token in MARKDOWN.parse(message["body"]) if token.type == "fence" and
                      token.info.split() and token.info.split()[0].lower() in {"py", "python", "python3"}] if message else []
            if block_index >= len(blocks):
                raise ChatError("This completed Python block is no longer available.")
            return {"code": validate_code(blocks[block_index])}
        return self._action(action)

    def _dispatch_analytics_tool(self, owner, chat_id, session_id, call, require_current=None):
        try:
            if require_current is not None:
                require_current()
            current = self._owned_analytics(owner, chat_id, session_id)
            name = str(call.get("name", "")).removeprefix("analytics.")
            raw = call.get("arguments", "")
            if not isinstance(raw, str) or len(raw.encode("utf-8")) > 100000:
                raise ChatError("Invalid Python tool arguments.")
            args = json.loads(raw)
            if name == "status" and args == {}:
                result = current.status()
                # The model needs metadata, not a previous potentially private
                # transcript from a separate turn that it did not request.
                result.pop("last_receipt", None)
                return result
            if name == "run" and isinstance(args, dict) and set(args) == {"code"}:
                return self._review_analytics_cell(owner, chat_id, session_id, args["code"], require_current)
            raise ChatError("Unsupported Python tool operation.")
        except (ChatError, ValueError, TypeError, UnicodeError, RecursionError) as exc:
            return {"error": str(exc) if isinstance(exc, ChatError) else "Invalid Python tool arguments."}

    def close_analytics(self, chat_id, session_id):
        # Intentionally independent of _action/guard: Stop must work during a
        # running cell, including a cell started by an ongoing model turn.
        try:
            self._owned_analytics(self._require(), chat_id, session_id, active=False)
            self._close_analytics()
            return {"value": True}
        except ChatError as exc:
            return {"error": str(exc)}

    def export_analytics_artifact(self, chat_id, session_id, artifact_id):
        def action():
            owner = self._require()
            current = self._owned_analytics(owner, chat_id, session_id)
            metadata, data = current.artifact(artifact_id)
            self._owned_analytics(owner, chat_id, session_id)
            path = self._pick("SAVE", save_filename=metadata["name"])
            if path is None:
                return False
            self._owned_analytics(owner, chat_id, session_id)
            if not self._save_bytes(path, data):
                return False
            return {"saved": True, "name": path.name, "bytes": len(data), "sha256": metadata["sha256"]}
        return self._action(action)

    def analytics_artifact_preview(self, chat_id, session_id, artifact_id):
        def action():
            owner = self._require()
            current = self._owned_analytics(owner, chat_id, session_id)
            metadata, data = current.artifact(artifact_id)
            if metadata["name"].rsplit(".", 1)[-1].lower() not in {"png", "jpg", "jpeg", "webp"}:
                raise ChatError("Only raster image artifacts can be previewed.")
            try:
                with Image.open(BytesIO(data)) as source:
                    if source.format not in {"PNG", "JPEG", "WEBP"} or not 0 < source.width <= 4000 or not 0 < source.height <= 4000:
                        raise ValueError()
                    source.load()
                    raster = source.convert("RGB")
                    raster.thumbnail((1600, 1200))
                    output = BytesIO(); raster.save(output, format="PNG")
                    encoded = output.getvalue()
                    if len(encoded) > 4 * 1024 * 1024:
                        raise ValueError()
            except Exception:
                raise ChatError("This Python artifact is not a supported bounded raster image.") from None
            self._owned_analytics(owner, chat_id, session_id)
            return {"name": metadata["name"], "data_url": "data:image/png;base64," + base64.b64encode(encoded).decode("ascii")}
        return self._action(action)

    def export_analytics_receipts(self, chat_id, session_id):
        def action():
            owner = self._require()
            current = self._owned_analytics(owner, chat_id, session_id, active=False)
            payload = {"format": "april-python-analysis", "version": 1, "datasets": current.datasets,
                       "runtime": current.versions, "cells": list(current.cells)}
            data = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
            path = self._pick("SAVE", save_filename="april-python-analysis.json")
            if path is None:
                return False
            self._owned_analytics(owner, chat_id, session_id, active=False)
            if not self._save_bytes(path, data):
                return False
            return {"saved": True, "name": path.name, "cells": len(payload["cells"])}
        return self._action(action)
