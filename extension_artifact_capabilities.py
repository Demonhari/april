"""Bridge controls for instruction skills, extension permissions and previews."""
import asyncio
import base64
import json
import threading
import hashlib

from chat import ChatError
from extension_skills import InstructionSkills
from artifact_preview import templates, template, preview
from document_index import ocr_pdf, IndexError as DocumentIndexError


class ExtensionArtifactCapabilitiesMixin:
    def _init_extension_artifacts(self):
        self.skills = InstructionSkills(self.store)
        self._oauth_cancel = threading.Event()
        self._oauth_pending = False

    def _extension_artifact_state(self):
        return {"skills": self.skills.list(self.owner) if self.owner else [], "artifact_templates": templates(), "extension_signin": self._oauth_pending,
                "account_scope": hashlib.sha256(self.owner.encode()).hexdigest() if self.owner else None}

    def list_skills(self):
        return self._action(lambda: self.skills.list(self._require()))

    def get_skill(self, ident):
        return self._action(lambda: self.skills.get(self._require(), ident))

    def save_skill(self, title, instructions, description="", ident=None, expected_revision=None):
        return self._action(lambda: self.skills.save(self._require(), title, instructions, description, ident, expected_revision))

    def delete_skill(self, ident, expected_revision):
        return self._action(lambda: self.skills.remove(self._require(), ident, expected_revision))

    def extension_tools(self, ident):
        return self._action(lambda: self.extensions.catalog(self._require(), ident))

    def set_extension_tools(self, ident, names):
        return self._action(lambda: self.extensions.set_tools(self._require(), ident, names))

    def refresh_extension(self, ident):
        def action():
            owner = self._require()
            catalog = self.extensions.catalog(owner, ident)
            if not self._window.create_confirmation_dialog("Refresh extension tools?", "Discover the current tools at " + catalog["url"] + ". New and changed tool definitions stay disabled until you select them."):
                return None
            return asyncio.run(self.extensions.refresh(owner, ident))
        return self._action(action)

    def connect_oauth_extension(self, name, endpoint, callback_port=0):
        from mcp_client import ExtensionError
        with self.guard:
            if self.busy:
                return {"error":"Wait for the current action to finish."}
            try:
                owner = self._require()
            except ChatError as error:
                return {"error":str(error)}
            self.busy = self._oauth_pending = True
            self._oauth_cancel.clear()
            self.error = ""
        def action():
            from mcp_oauth import authorize, public_url
            from native_secrets import secret_prompt
            endpoint_checked = public_url(endpoint)
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
                raise ChatError("Name this extension before connecting it.")
            if not self._window.create_confirmation_dialog("Connect an OAuth extension?", "Discover OAuth metadata for "+endpoint_checked+". This uses a service-specific public client registration, separate from your ChatGPT sign-in."):
                return None
            grant = authorize(endpoint_checked,
                lambda metadata: secret_prompt("OAuth public client ID", "Enter the public/native client ID registered for "+metadata["issuer"]+". It must permit http://127.0.0.1:<port>/oauth/callback and S256 PKCE. APRIL does not request a client secret."),
                self._window.create_confirmation_dialog, port=callback_port, cancelled=self._oauth_cancel.is_set)
            with self.guard:
                if self.owner != owner or self._oauth_cancel.is_set():
                    raise ChatError("The signed-in account changed or extension sign-in was cancelled.")
            ident = asyncio.run(self.extensions.add_oauth(owner, name, endpoint_checked, grant))
            with self.guard:
                if self.owner != owner or self._oauth_cancel.is_set():
                    self.extensions.remove(owner, ident)
                    raise ChatError("Extension sign-in was cancelled before the connection was saved.")
            return ident
        try:
            return {"value":action()}
        except Exception as error:
            message = str(error) if isinstance(error,(ChatError,ExtensionError)) else "Extension sign-in could not complete. Check the service registration and try again."
            with self.guard:
                self.error = message
            return {"error":message}
        finally:
            with self.guard:
                self.busy = self._oauth_pending = False

    def cancel_oauth_signin(self):
        self._oauth_cancel.set()
        return {"value":True}

    def artifact_templates(self):
        return self._action(lambda: templates())

    def get_artifact_template(self, ident):
        return self._action(lambda: template(ident))

    def preview_artifact(self, spec):
        return self._action(lambda: {"html": preview(spec)})

    def evaluate_scenario(self, spec, values):
        def action():
            from scenario_components import evaluate_scenario
            self._require()
            return evaluate_scenario(spec, values)
        return self._action(action)

    def propose_artifact_layout(self, spec):
        def action():
            from artifact_repair import propose_repairs
            self._require()
            result = propose_repairs(spec)
            return {**result, "preview_html": preview(result["spec"])}
        return self._action(action)

    def ocr_library_pdf(self, file_id, pages=None):
        def action():
            owner = self._require()
            with self.store.lock:
                record = self.store.db.execute("SELECT data FROM library_files WHERE owner=? AND id=?", (owner, file_id)).fetchone()
            if record is None:
                raise ChatError("Library file not found for this account.")
            saved = record["data"]
            row = json.loads(saved)
            if not row.get("name", "").lower().endswith(".pdf"):
                raise ChatError("Select a PDF from your local library for OCR.")
            raw = row.get("part", {}).get("file_data", "")
            if not isinstance(raw, str) or ";base64," not in raw or len(raw) > 32*1024*1024*4//3+500:
                raise ChatError("The selected PDF bytes are unavailable.")
            try:
                data = base64.b64decode(raw.split(";base64,", 1)[1], validate=True)
                index = ocr_pdf(data, pages)
            except (ValueError, DocumentIndexError) as error:
                raise ChatError(str(error)) from None
            previous = row.get("index", {})
            # Preserve embedded text from mixed PDFs when adding OCR excerpts.
            prior = previous.get("text", "") if not previous.get("ocr") else ""
            if prior:
                combined = prior + "\n\n[Explicitly selected PDF OCR pages; transcription may contain errors.]\n" + index["text"]
                index = {**index, "text": combined[:180000], "truncated": index["truncated"] or len(combined)>180000}
            row["index"] = index
            encoded = json.dumps(row, ensure_ascii=True, separators=(",", ":"))
            size = len(encoded.encode("utf-8"))
            with self.store.lock, self.store.db:
                current = self.store.db.execute("SELECT data FROM library_files WHERE owner=? AND id=?", (owner, file_id)).fetchone()
                if current is None or current["data"] != saved:
                    raise ChatError("The library file changed during OCR. Select it again.")
                other = self.store.db.execute("SELECT coalesce(sum(stored_bytes),0) FROM library_files WHERE owner=? AND id<>?", (owner,file_id)).fetchone()[0]
                if other+size > 64*1024*1024:
                    raise ChatError("OCR text exceeds the local library limit.")
                self.store.db.execute("UPDATE library_files SET data=?,stored_bytes=? WHERE owner=? AND id=?", (encoded,size,owner,file_id))
            return index
        return self._action(action)
