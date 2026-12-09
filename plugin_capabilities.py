"""Native-reviewed import/export and local readiness for instruction packages."""
import json
import os
import stat
import time
import uuid

from chat import ChatError
from plugin_packages import PluginPackages, MAX_BYTES, decode_manifest, connection_readiness


class PluginCapabilitiesMixin:
    def _packages(self):
        if not hasattr(self, "_plugin_store"):
            self._plugin_store = PluginPackages(self.store)
        return self._plugin_store

    def plugin_packages_list(self):
        def action():
            owner = self._require()
            extensions = self.extensions.list(owner)
            catalogs = {row["id"]: self.extensions.catalog(owner, row["id"]) for row in extensions}
            connected = [key for key, value in self.connection_state.items() if value]
            rows = self._packages().list(owner)
            for row in rows:
                row["readiness"] = connection_readiness(row["manifest"], extensions, catalogs, connected)
            return rows
        return self._action(action, allow_during_work=True)

    def plugin_packages_discover(self, query="", category="all"):
        def action():
            from plugin_catalog import discover
            owner = self._require()
            extensions = self.extensions.list(owner)
            catalogs = {row["id"]: self.extensions.catalog(owner, row["id"]) for row in extensions}
            connected = [key for key, value in self.connection_state.items() if value]
            return discover(query, category, self._packages().list(owner), extensions, catalogs, connected)
        return self._action(action, allow_during_work=True)

    def _stage_plugin_review(self, owner, prepared):
        ident = str(uuid.uuid4())
        self._plugin_review = {"id": ident, "owner": owner, "expires": time.monotonic() + 300, "prepared": prepared}
        return {"review_id": ident, **{key: value for key, value in prepared.items() if not key.startswith("_")}}

    def review_plugin_package(self):
        def action():
            owner = self._require()
            self._plugin_review = None
            path = self._pick("OPEN", allow_multiple=False, file_types=("APRIL plugin packages (*.json)",))
            if path is None:
                return None
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            with os.fdopen(descriptor, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_BYTES:
                    raise ChatError("Choose a regular JSON package no larger than 128 KB.")
                raw = stream.read(MAX_BYTES + 1)
            if self.owner != owner:
                raise ChatError("The account changed. Choose the package again.")
            prepared = self._packages().prepare(owner, decode_manifest(raw))
            return self._stage_plugin_review(owner, prepared)
        return self._action(action)

    def review_plugin_draft(self, manifest):
        """Visual editor uses the same validation and one-use native review."""
        def action():
            owner = self._require()
            self._plugin_review = None
            prepared = self._packages().prepare(owner, manifest)
            return self._stage_plugin_review(owner, prepared)
        return self._action(action)

    def install_plugin_package(self, review_id):
        def action():
            owner = self._require()
            pending = getattr(self, "_plugin_review", None)
            # Reviews are one-use, including a declined or stale review.
            self._plugin_review = None
            if (not pending or pending["id"] != review_id or pending["owner"] != owner
                    or pending["expires"] < time.monotonic()):
                raise ChatError("This package review expired. Import or restore it again.")
            prepared = pending["prepared"]
            manifest = prepared["manifest"]
            prompt = (manifest["name"] + " " + manifest["version"] + "\nID: " + manifest["id"]
                + "\nSHA-256: " + prepared["digest"] + "\nChanged fields: " + ", ".join(prepared["changed_fields"])
                + "\n\nInstall the exact instructions shown in the package review as a local skill. "
                "It runs only when selected for a turn. This does not connect services or grant tools.")
            if not self._confirm_native("Install reviewed plugin package?", prompt):
                return None
            if self.owner != owner:
                raise ChatError("The account changed during package review.")
            return self._packages().apply(owner, prepared)
        return self._action(action)

    def plugin_package_history(self, ident):
        return self._action(lambda: self._packages().history(self._require(), ident), allow_during_work=True)

    def review_plugin_restore(self, ident, revision):
        def action():
            owner = self._require()
            return self._stage_plugin_review(owner, self._packages().prepare_restore(owner, ident, revision))
        return self._action(action)

    def remove_plugin_package(self, ident, revision):
        def action():
            owner = self._require()
            row = self._packages().get(owner, ident)
            if row["revision"] != revision:
                raise ChatError("This package changed. Reload it before removing.")
            if not self._confirm_native("Remove plugin package?", row["manifest"]["name"]
                    + "\nRemove its version history and unmodified managed skill. Locally edited skills and separately connected services are kept."):
                return None
            if self.owner != owner:
                raise ChatError("The account changed during package review.")
            return self._packages().remove(owner, ident, revision)
        return self._action(action)

    def export_plugin_package(self, ident=None):
        def action():
            owner = self._require()
            manifest = self._packages().get(owner, ident)["manifest"] if ident else {
                "schema_version": 1, "id": "personal.research", "version": "1.0.0",
                "name": "Source-backed research", "description": "A reusable research workflow with explicit sources.",
                "instructions": "Clarify the decision, inspect the selected sources, distinguish evidence from inference, cite each material finding and state unresolved questions. Use only tools selected for this turn.",
                "extensions": [], "providers": []}
            path = self._pick("SAVE", save_filename=manifest["id"] + ".april-plugin.json")
            if path is None:
                return None
            if self.owner != owner:
                raise ChatError("The account changed during file selection.")
            return self._save_bytes(path, (json.dumps(manifest, indent=2, ensure_ascii=True) + "\n").encode())
        return self._action(action)
