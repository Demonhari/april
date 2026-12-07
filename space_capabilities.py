"""Explicit native bridge for the account-scoped local Space workspace."""
from pathlib import Path
from html import escape

from markdown_it import MarkdownIt

from artifacts import file_bytes, suggested_name
from chat import ChatError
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

    def space_restore(self, ident, revision, expected_revision):
        return self._action(lambda: self.space_workspace.restore(self._require(), ident, revision, expected_revision), allow_during_work=True)

    def space_sources(self, chat_id):
        return self._action(lambda: self.space_workspace.source_options(self._require(), chat_id), allow_during_work=True)

    def space_check_sources(self, ident):
        return self._action(lambda: self.space_workspace.check_sources(self._require(), ident), allow_during_work=True)

    def space_refresh_sources(self, ident, expected_revision, chat_id=None):
        return self._action(lambda: self.space_workspace.refresh_sources(self._require(), ident, expected_revision, chat_id), allow_during_work=True)

    def space_preview(self, kind, title, content):
        def action():
            from artifact_preview import preview
            self._require()
            content_checked = validate_content(kind, title, content)
            return {"html": PAGE_MARKDOWN.render(content_checked["body"]) if kind == "page" else preview(content_checked, calculate=kind == "workbook")}
        return self._action(action, allow_during_work=True)

    def space_import_artifact(self, spec):
        def action():
            self._require()
            return import_artifact(spec)
        return self._action(action, allow_during_work=True)

    def space_export(self, ident, expected_revision, fmt=None):
        def action():
            owner = self._require()
            spec = self.space_workspace.artifact(owner, ident, expected_revision, fmt)
            selected = self._pick("SAVE", save_filename=suggested_name(spec))
            if selected is None:
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Choose the export again.")
            # A native dialog may allow the app to process other UI activity.
            # Recheck the exact item revision before rendering or writing bytes.
            current_spec = self.space_workspace.artifact(owner, ident, expected_revision, fmt)
            if current_spec != spec:
                raise ChatError("The Space item changed. Export its latest saved version.")
            path = Path(selected)
            suffix = "." + spec["format"]
            if path.suffix.lower() != suffix:
                path = path.with_name(path.name + suffix)
            data = file_bytes(spec)
            if self._require() != owner:
                raise ChatError("The account changed. Choose the export again.")
            self.space_workspace.artifact(owner, ident, expected_revision, fmt)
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
