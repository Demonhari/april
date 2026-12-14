"""Explicit native bridge for the account-scoped local Space workspace."""
from pathlib import Path
from html import escape
import json

from markdown_it import MarkdownIt

from artifacts import ArtifactError, file_bytes, suggested_name, validate
from chat import ChatError, MARKDOWN
from space_assets import image_indices, without_assets
from citations import source_url
from space_workspace import SpaceWorkspace, validate_content, import_artifact


# Pages are ordinary Markdown. Rich response proposal fences stay readable code
# in this editor rather than producing action buttons without a turn receipt.
PAGE_MARKDOWN = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable(["table", "strikethrough"])
PAGE_MARKDOWN.disable(["image"])


def _page_link(tokens, index, options, env):
    url = source_url(tokens[index].attrGet("href"))
    if not url:
        return '<button type="button" class="external-link" disabled>'
    return '<button type="button" class="external-link" data-external-url="' + escape(url, quote=True) + '">'


PAGE_MARKDOWN.renderer.rules["link_open"] = _page_link
PAGE_MARKDOWN.renderer.rules["link_close"] = lambda *args: "</button>"


class SpaceCapabilitiesMixin:
    def _init_space(self):
        self.space_workspace = SpaceWorkspace(self.store)

    def _space_state(self):
        return {"space": {"available": bool(self.owner), "local_only": True,
                          "kinds": ["page", "workbook", "presentation"],
                          "note": "Versioned local items and explicit source links. Provider reads use the selected chat tools."}}

    def space_list(self, chat_id, query=""):
        return self._action(lambda: self.space_workspace.list(self._require(), chat_id, query), allow_during_work=True)

    def space_get(self, ident):
        return self._action(lambda: self.space_workspace.get(self._require(), ident), allow_during_work=True)

    def space_save(self, chat_id, kind, title, content, ident=None, expected_revision=None, references=None):
        return self._action(lambda: self.space_workspace.save(self._require(), chat_id, kind, title, content,
                                                              ident, expected_revision, references), allow_during_work=True)

    def space_history(self, ident):
        return self._action(lambda: self.space_workspace.history(self._require(), ident), allow_during_work=True)

    def space_reviews(self, ident, revision, update=None):
        from space_reviews import threads
        return self._action(lambda: threads(self.space_workspace, self._require(), ident, revision, update),
                            allow_during_work=True)

    def share_text_copy(self, chat_id, ident=None, revision=None):
        """Explicit plaintext export. Never send automatically to the optional host."""
        def action():
            owner = self._require()
            def current():
                if self._chat_store(owner,chat_id) is not self.store:
                    raise ChatError("Use a saved ordinary chat for sharing.")
                if ident is None:
                    chat = self.store._require(owner,chat_id)
                    if chat["archived"] or self._chat_busy(chat_id):
                        raise ChatError("Use an idle, unarchived conversation.")
                    return "\n\n".join("## "+("You" if row["role"]=="user" else "APRIL")+"\n\n"+row["body"]
                        for row in self.store.messages(owner,chat_id) if row["role"] in {"user","assistant"}
                        and row["status"]=="complete" and row["body"].strip())
                row = self.space_workspace.get(owner,ident)
                self.space_workspace._context(owner,row,chat_id)
                if type(revision) is not int or row["revision"]!=revision or row["content"].get("assets"):
                    raise ChatError("Select the latest saved revision without embedded image copies.")
                content = row["content"]
                if set(content)=={"body"}:
                    return content["body"]
                return json.dumps(content,ensure_ascii=False,indent=2)
            value = current()
            if not 1<=len(value)<=120000 or len(value.encode())>480000:
                raise ChatError("Choose a nonempty copy of at most 120,000 characters.")
            kind = "this Space revision" if ident is not None else "all completed messages from this chat"
            if not self._confirm_native("Export a plaintext sharing copy?",
                    "Save "+kind+" ("+str(len(value))+" characters). Content may contain private information. "
                    "Review the file before sharing. This step creates no link and uploads nothing."):
                return False
            path = self._pick("SAVE",save_filename="april-copy.txt")
            if not path:
                return False
            if self._require()!=owner or value!=current():
                raise ChatError("The source changed. Review it again.")
            return self._save_bytes(path if path.suffix.lower()==".txt" else Path(str(path)+".txt"),value.encode())
        return self._action(action)

    def space_exchange(self, chat_id, ident, revision, direction):
        if isinstance(direction, dict):
            from space_live import live_action, poll
            if direction.get("action") == "poll":
                return poll(self, chat_id, ident, revision, direction)
            return self._action(lambda: live_action(self, chat_id, ident, revision, direction),
                                allow_during_work=direction.get("action") == "leave")
        from space_collaboration import sync_item
        return self._action(lambda:sync_item(self,chat_id,ident,revision,direction))

    def space_shared_draft(self, chat_id, ident, revision):
        """Return validated, untrusted text to the editor. Never save automatically."""
        def action():
            import os
            import stat
            from plugin_packages import _unique_object
            owner = self._require()
            row = self.space_workspace.get(owner,ident)
            self.space_workspace._context(owner,row,chat_id)
            if type(revision) is not int or revision!=row["revision"] or row["content"].get("assets"):
                raise ChatError("Open a current, saved, text-only revision.")
            path = self._pick("OPEN",file_types=("Shared text (*.md;*.txt;*.json)",))
            if not path:
                return False
            try:
                with os.fdopen(os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW),"rb") as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        raise ValueError()
                    raw = stream.read(480001)
                text = raw.decode("utf-8")
                if len(raw)>480000 or not 1<=len(text)<=120000 or "\0" in text:
                    raise ValueError()
                if set(row["content"])=={"body"}:
                    draft = {"body":text}
                else:
                    draft = json.loads(text,object_pairs_hook=_unique_object)
                    if not isinstance(draft,dict) or draft.get("assets"):
                        raise ValueError()
            except (ValueError, OSError, RecursionError):
                raise ChatError("Select a UTF-8 sharing copy matching this page or structured document.") from None
            content = validate_content(row["kind"],row["title"],draft)
            if (self._require()!=owner or self.space_workspace.get(owner,ident)["revision"]!=revision):
                raise ChatError("The account or item changed. Try again.")
            return {"content":content}
        return self._action(action)

    def space_feedback(self, ident, revision, direction):
        from space_reviews import portable_notes, merge_notes
        import os
        import stat
        def action():
            owner = self._require()
            space = self.space_workspace
            if direction == "export":
                package = portable_notes(space, owner, ident, revision)
                data = json.dumps(package, ensure_ascii=False, indent=2).encode()
                if len(data)>384000:
                    raise ChatError("Choose fewer feedback messages.")
                if not self._confirm_native("Export feedback outside APRIL?",
                        f"Export {len(package['notes'])} open notes as plaintext. The file includes a content fingerprint. Anyone with the file can read the feedback."):
                    return False
                path = self._pick("SAVE", save_filename="april-feedback.json")
                if not path:
                    return False
                if self._require()!=owner or portable_notes(space,owner,ident,revision)!=package:
                    raise ChatError("The account or discussion changed. Choose the export again.")
                return self._save_bytes(path if path.suffix.lower()==".json" else Path(str(path)+".json"),data)
            if direction!="import":
                raise ChatError("Choose import or export.")
            path = self._pick("OPEN", file_types=("APRIL feedback (*.json)",))
            if path is None:
                return False
            try:
                from plugin_packages import _unique_object
                with os.fdopen(os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
                    info = os.fstat(f.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_size>384000:
                        raise ValueError()
                    data = f.read(384001)
                    if len(data)>384000:
                        raise ValueError()
                    package = json.loads(data.decode(),object_pairs_hook=_unique_object)
            except (OSError,ValueError,RecursionError):
                raise ChatError("Choose an APRIL feedback file up to 384 KB.") from None
            notes = portable_notes(space,owner,ident,revision,package)
            if not notes:
                return {"added":0}
            if not self._confirm_native("Import feedback into this revision?",
                    f"{len(notes)} plain text notes from an unverified file. No author identity is verified. "
                    "Review the text in Discussions after importing. The saved content will not change."):
                return False
            if self._require()!=owner:
                raise ChatError("The account changed. Review again.")
            return {"added":merge_notes(space,owner,ident,revision,package,notes)}
        return self._action(action)

    def space_compare(self, ident, revision, previous):
        from space_reviews import compare
        return self._action(lambda: compare(self.space_workspace, self._require(), ident, revision, previous),
                            allow_during_work=True)

    def space_restore(self, ident, revision, expected_revision):
        return self._action(lambda: self.space_workspace.restore(self._require(), ident, revision, expected_revision), allow_during_work=True)

    def space_sources(self, chat_id):
        return self._action(lambda: self.space_workspace.source_options(self._require(), chat_id), allow_during_work=True)

    def space_updates(self, chat_id, ident, revision, action=None):
        from space_updates import manage
        return self._action(lambda: manage(self, chat_id, ident, revision, action),
                            allow_during_work=action is None)

    def space_check_sources(self, ident):
        return self._action(lambda: self.space_workspace.check_sources(self._require(), ident), allow_during_work=True)

    def space_refresh_sources(self, ident, expected_revision, chat_id=None):
        return self._action(lambda: self.space_workspace.refresh_sources(self._require(), ident, expected_revision, chat_id), allow_during_work=True)

    def space_preview(self, kind, title, content):
        def action():
            from artifact_preview import preview
            self._require()
            content_checked = validate_content(kind, title, content)
            if kind == "page" and "blocks" not in content_checked:
                return {"html": PAGE_MARKDOWN.render(content_checked["body"])}
            return {"html": preview(without_assets(content_checked), calculate=kind == "workbook",
                                    assets=content_checked.get("assets"))}
        return self._action(action, allow_during_work=True)

    def space_analyze(self, title, content, sheet_index, x, y, first_row):
        def action():
            from space_formula_preview import analyze_columns
            self._require()
            return analyze_columns(validate_content("workbook", title, content), sheet_index, x, y, first_row)
        return self._action(action, allow_during_work=True)

    def space_transform(self, kind, title, content, operation):
        """Prepare an editable local draft; saving is a separate user action."""
        def action():
            from space_editing import transform
            self._require()
            if isinstance(operation, dict) and operation.get("type") == "merge_live":
                from space_live import merge_draft
                return merge_draft(kind, title, content, operation)
            return transform(kind, title, content, operation)
        return self._action(action, allow_during_work=True)

    def space_import_artifact(self, spec, chat_id=None, message_id=None):
        def action():
            owner = self._require()
            if not isinstance(spec, dict) or not isinstance(spec.get("format"), str):
                raise ChatError("Choose a supported response artifact.")
            checked = validate(spec)
            if not image_indices(checked):
                return import_artifact(checked)
            if not isinstance(chat_id, str) or type(message_id) is not int:
                raise ChatError("Choose an image-backed artifact from a completed saved response.")
            # Resolve the exact stored artifact and the actual preceding user
            # turn. Never resolve an attachment index against pending files.
            with self.store.lock:
                self.store._require(owner, chat_id)
                rows = self.store.messages(owner, chat_id)
                pos = next((i for i,row in enumerate(rows) if row["id"] == message_id and
                            row["role"] == "assistant" and row["status"] == "complete"), None)
                if pos is None:
                    raise ChatError("The completed source response is unavailable.")
                match = False
                for token in MARKDOWN.parse(rows[pos]["body"]):
                    if token.type != "fence" or token.info.strip().lower() != "april-artifact" or len(token.content) > 220000:
                        continue
                    try:
                        if validate(json.loads(token.content)) == checked:
                            match = True
                            break
                    except (ArtifactError, ValueError, TypeError, KeyError, RecursionError):
                        continue
                if not match:
                    raise ChatError("The selected artifact does not match the saved response.")
                user = next((row for row in reversed(rows[:pos]) if row["role"] == "user" and row["status"] == "complete"), None)
                if user is None:
                    raise ChatError("The original selected images are unavailable.")
                attachments = self.store._files(user["id"])
            result = import_artifact(checked, attachments)
            if self._require() != owner:
                raise ChatError("The account changed. Open the artifact again.")
            return result
        return self._action(action, allow_during_work=True)

    def space_export(self, ident, expected_revision, fmt=None):
        def action():
            owner = self._require()
            spec = self.space_workspace.artifact(owner, ident, expected_revision, fmt)
            assets = self.space_workspace.artifact_assets(owner, ident, expected_revision)
            selected = self._pick("SAVE", save_filename=suggested_name(spec))
            if selected is None:
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Choose the export again.")
            # A native dialog may allow the app to process other UI activity.
            # Recheck the exact item revision before rendering or writing bytes.
            current_spec = self.space_workspace.artifact(owner, ident, expected_revision, fmt)
            if current_spec != spec or self.space_workspace.artifact_assets(owner, ident, expected_revision) != assets:
                raise ChatError("The Space item changed. Export its latest saved version.")
            path = Path(selected)
            suffix = "." + spec["format"]
            if path.suffix.lower() != suffix:
                path = path.with_name(path.name + suffix)
            data = file_bytes(spec, assets=assets) if assets else file_bytes(spec)
            if self._require() != owner:
                raise ChatError("The account changed. Choose the export again.")
            if self.space_workspace.artifact(owner, ident, expected_revision, fmt) != spec or self.space_workspace.artifact_assets(owner, ident, expected_revision) != assets:
                raise ChatError("The Space item changed. Export its latest saved version.")
            return self._save_bytes(path, data)
        return self._action(action)

    def space_revision_prompt(self, ident, expected_revision, instructions, chat_id=None):
        return self._action(lambda: self.space_workspace.revision_prompt(self._require(), ident, expected_revision, instructions, chat_id), allow_during_work=True)

    def sweep_scenario(self, spec, values, input_id, start, stop, steps=21):
        def action():
            from scenario_components import sweep_scenario
            self._require()
            return sweep_scenario(spec, values, input_id, start, stop, steps)
        return self._action(action, allow_during_work=True)
