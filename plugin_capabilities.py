"""Native-reviewed import/export and local readiness for instruction packages."""
import asyncio
import json
import os
import stat
import time
import uuid

from chat import ChatError
from plugin_packages import PluginPackages, MAX_BYTES, decode_manifest, connection_readiness


class PluginCapabilitiesMixin:
    def _plugin_drafts(self):
        from plugin_drafts import PluginDrafts
        if not hasattr(self, "_plugin_draft_store"):
            self._plugin_draft_store = PluginDrafts(self.store)
        return self._plugin_draft_store

    def plugin_drafts_list(self):
        return self._action(lambda: self._plugin_drafts().list(self._require()), allow_during_work=True)

    def plugin_draft_get(self, ident):
        return self._action(lambda: self._plugin_drafts().get(self._require(), ident), allow_during_work=True)

    def save_plugin_draft(self, manifest, ident=None, expected_revision=0):
        def action():
            owner = self._require()
            self._plugin_review = None
            return self._plugin_drafts().save(owner, manifest, ident, expected_revision)
        return self._action(action, allow_during_work=True)

    def remove_plugin_draft(self, ident, expected_revision):
        def action():
            owner = self._require()
            row = self._plugin_drafts().get(owner, ident)
            if row["revision"] != expected_revision:
                raise ChatError("The draft changed. Reopen it before removing.")
            if not self._confirm_native("Remove this saved plugin draft?", row["name"] or row["package_id"] or "Untitled plugin draft"):
                return None
            if self._require() != owner:
                raise ChatError("The account changed during draft review.")
            return self._plugin_drafts().remove(owner, ident, expected_revision)
        return self._action(action, allow_during_work=True)

    def _packages(self):
        if not hasattr(self, "_plugin_store"):
            self._plugin_store = PluginPackages(self.store)
        return self._plugin_store

    def _turn_integrations(self, owner, options):
        selected = options.get("skills", [])
        hooks = set()
        if selected:
            for row in self._packages().list(owner):
                if row["skill_status"] != "managed" or row["skill_id"] not in selected:
                    continue
                manifest = row["manifest"]
                declared = manifest.get("integrations", [])
                if "require_connections" in declared:
                    extensions = [x for x in self.extensions.list(owner) if x["id"] in options.get("extensions", [])]
                    catalogs = {x["id"]: self.extensions.catalog(owner, x["id"]) for x in extensions}
                    ready = connection_readiness(manifest, extensions, catalogs, options.get("providers", ()))
                    if (any(x["state"] != "configured" for x in ready["extensions"]) or
                            any(not p["connected"] for p in ready["providers"])):
                        raise ChatError("Select the required connections for "+manifest["name"]+" or deselect this skill.")
                hooks.update(declared)
        return hooks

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
            external = getattr(self, "_plugin_catalog_snapshot", None)
            if external and external["owner"] != owner:
                external = None
            return discover(query, category, self._packages().list(owner), extensions, catalogs, connected, external)
        return self._action(action, allow_during_work=True)

    def _set_catalog_snapshot(self, owner, catalog, source, pin=None):
        from plugin_catalog_sources import catalog_digest
        if self._require() != owner:
            raise ChatError("The account changed. Choose the catalog again.")
        self._plugin_catalog_snapshot = {"pin":pin,"owner": owner, "catalog": catalog, "source": source,
                                         "digest": catalog_digest(catalog)}
        self._plugin_review = None
        return {"title": catalog["title"], "source": source, "digest": self._plugin_catalog_snapshot["digest"],
                "packages": len(catalog["packages"]), "installed": False,
                "notice": ("Matched signing key "+pin+". Review the instructions before installing.") if pin else "Catalog loaded for this account session. Contents and publisher identity are unverified. Review a package to install it; no connections or permissions were added."}

    def plugin_catalog_import(self,pin=None):
        def action():
            from plugin_catalog_sources import MAX_CATALOG_BYTES, decode_catalog
            owner = self._require()
            selected = self._pick("OPEN", allow_multiple=False, file_types=("APRIL plugin catalogs (*.json)",))
            if selected is None:
                return None
            descriptor = os.open(selected, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            with os.fdopen(descriptor, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_CATALOG_BYTES:
                    raise ChatError("Choose a regular JSON catalog no larger than 512 KB.")
                catalog = decode_catalog(stream.read(MAX_CATALOG_BYTES + 1),pin)
            return self._set_catalog_snapshot(owner, catalog, os.path.basename(selected),pin)
        return self._action(action)

    def plugin_catalog_fetch(self, url,pin=None):
        def action():
            from plugin_catalog_sources import catalog_url, fetch_catalog
            owner = self._require()
            if url=="workspace":
                url_value=os.environ.get("APRIL_WORKSPACE_CATALOG","")
                fingerprint=os.environ.get("APRIL_WORKSPACE_PUBLISHER")
                if not fingerprint:raise ChatError("Configure the workspace catalog URL and publisher fingerprint first.")
            else:
                url_value,fingerprint=url,pin
            checked = catalog_url(url_value)
            if not self._confirm_native("Load this public plugin catalog?", checked +
                    "\n\nMake one public request to this exact GitHub/Gist raw file (up to 512 KB). "
                    "No account credentials are sent. Catalog instructions and publisher identity are unverified. "
                    "Loading only shows packages for review; it does not install them or grant tools."):
                return None
            def current():
                if self._require() != owner:
                    raise ChatError("The account changed. This catalog request was discarded.")
            current()
            catalog = asyncio.run(fetch_catalog(checked, request_guard=current, **({"pin":fingerprint} if fingerprint else {})))
            return self._set_catalog_snapshot(owner, catalog, checked,fingerprint)
        return self._action(action)

    def plugin_directory(self, operation="inspect", origin=None, pin=None):
        """Manage one reviewed directory per account. Never fetch on application start."""
        from plugin_catalog_sources import directory_config, set_directory, directory_origin, load_directory

        def action():
            owner = self._require()
            existing = directory_config(self.store, owner)
            if operation == "inspect":
                return existing
            if operation == "refresh":
                if not existing:
                    raise ChatError("Save a marketplace origin first.")
                def current():
                    if self._require() != owner or existing != directory_config(self.store, owner):
                        raise ChatError("The account or directory changed. Refresh again.")
                url = existing["origin"] + "/catalog.json"
                if not self._confirm_native("Check for workflow updates?",
                        url+"\\n\\nOne public download without credentials. Publisher fingerprint: "
                        +(existing["pin"] or "unverified")+". Each install needs separate approval."):
                    return None
                current()
                data = asyncio.run(load_directory(existing, current))
                current()
                return self._set_catalog_snapshot(owner, data, url, existing["pin"])
            if operation == "save":
                new = directory_origin(origin, pin)
                title = "Save this workflow directory?"
                details = (new["origin"] + "\\nPublisher fingerprint: " + (new["pin"] or "unverified") +
                           "\\nConfirm the origin and publisher independently. Saving replaces the previous directory. "
                           "Only explicit refreshes download a catalog.")
            elif operation == "forget":
                new = None
                title = "Forget the workflow directory?"
                details = "This clears the loaded catalog and pending review. Installed packages are kept."
            else:
                raise ChatError("Choose a directory action.")
            if not self._confirm_native(title, details) or self._require() != owner:
                return None
            if existing != directory_config(self.store, owner):
                raise ChatError("The directory changed. Review your selection again.")
            set_directory(self.store, owner, new)
            self._plugin_catalog_snapshot = self._plugin_review = None
            return {"notice": "Directory saved. Refresh to check available workflows." if new else "Directory removed."}
        return self._action(action)

    def plugin_marketplace(self, pin=None):
        def action():
            from plugin_catalog_sources import read_marketplace, marketplace_url
            owner = self._require()
            url = marketplace_url()
            if not self._confirm_native("Browse the configured marketplace?",
                    url+"\n\nDownload a catalog of up to 512 KB without credentials. "
                    "Review publishers and instructions before installing any packages."):
                return None
            def current():
                if self._require() != owner or marketplace_url() != url:
                    raise ChatError("The account or marketplace changed.")
            result = asyncio.run(read_marketplace(url, current, pin))
            current()
            return self._set_catalog_snapshot(owner, result, url, pin)
        return self._action(action)

    def plugin_catalog_clear(self):
        def action():
            owner = self._require()
            current = getattr(self, "_plugin_catalog_snapshot", None)
            if current and current["owner"] == owner:
                self._plugin_catalog_snapshot = None
                self._plugin_review = None
            return {"cleared": True}
        return self._action(action, allow_during_work=True)

    def review_catalog_package(self, ident, expected_digest):
        def action():
            owner = self._require()
            self._plugin_review = None
            current = getattr(self, "_plugin_catalog_snapshot", None)
            if not current or current["owner"] != owner or current["digest"] != expected_digest:
                raise ChatError("This catalog changed or is no longer loaded. Discover packages again.")
            entry = next((row for row in current["catalog"]["packages"] if row["manifest"]["id"] == ident), None)
            if entry is None:
                raise ChatError("This package is not in the loaded catalog.")
            prepared = self._packages().prepare(owner, entry["manifest"])
            prepared["catalog_source"] = {"title": current["catalog"]["title"], "source": current["source"], "digest": current["digest"]}
            if current.get("pin"):
                prepared["catalog_source"]["publisher"]=current["pin"]
            return self._stage_plugin_review(owner, prepared)
        return self._action(action)

    def plugin_catalog_export(self):
        def action():
            from plugin_catalog_sources import catalog_bytes, validate_catalog
            owner = self._require()
            current = getattr(self, "_plugin_catalog_snapshot", None)
            if current and current["owner"] == owner:
                catalog = current["catalog"]
            else:
                packages = self._packages().list(owner)
                if not packages:
                    raise ChatError("Install packages or load a catalog before exporting a catalog.")
                catalog = {"schema_version": 1, "title": "APRIL installed packages", "packages": [
                    {"category": "installed", "manifest": row["manifest"]} for row in packages]}
            raw = catalog_bytes(validate_catalog(catalog))
            path = self._pick("SAVE", save_filename="april-plugin-catalog.json")
            if path is None:
                return None
            if self._require() != owner:
                raise ChatError("The account changed during file selection.")
            latest = getattr(self, "_plugin_catalog_snapshot", None)
            if current and current["owner"] == owner:
                if not latest or latest["owner"] != owner or latest["digest"] != current["digest"] or latest["source"] != current["source"]:
                    raise ChatError("The loaded catalog changed during file selection. Export its current snapshot again.")
            else:
                if latest and latest["owner"] == owner:
                    raise ChatError("A different catalog was loaded during file selection. Export again.")
                refreshed = {"schema_version": 1, "title": "APRIL installed packages", "packages": [
                    {"category": "installed", "manifest": row["manifest"]} for row in self._packages().list(owner)]}
                if catalog_bytes(refreshed) != raw:
                    raise ChatError("Installed packages changed during file selection. Export again.")
            return self._save_bytes(path, raw)
        return self._action(action)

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
            prepared["_import_filename"] = os.path.basename(path)
            return self._stage_plugin_review(owner, prepared)
        return self._action(action)

    def review_plugin_draft(self, manifest):
        """Visual editor uses the same validation and one-use native review."""
        def action():
            owner = self._require()
            self._plugin_review = None
            prepared = self._packages().prepare(owner, manifest)
            prepared["_visual_editor"] = True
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
            if manifest.get("integrations"):
                prompt += "\nBuilt-in integrations: "+", ".join(manifest["integrations"])
            if manifest.get("panel"):
                prompt += "\nLocal interactive panel. File mode: " + manifest["panel"]["file"]
            if manifest.get("assistant"):
                prompt += "\nAssistant template. Creating a local profile takes separate approval."
            if prepared.get("catalog_source"):
                origin = prepared["catalog_source"]
                prompt += "\n\nCatalog: " + origin["title"] + "\nSource: " + origin["source"] + "\nCatalog SHA-256: " + origin["digest"] + ("\nMatched signing key "+origin["publisher"] if origin.get("publisher") else "\nCatalog contents and publisher identity are unverified.")
            if not self._confirm_native("Install reviewed plugin package?", prompt):
                return None
            if self.owner != owner:
                raise ChatError("The account changed during package review.")
            if prepared.get("catalog_source"):
                origin = prepared["catalog_source"]
                current = getattr(self, "_plugin_catalog_snapshot", None)
                if (not current or current["owner"] != owner or current["digest"] != origin["digest"]
                        or current["source"] != origin["source"] or current.get("pin")!=origin.get("publisher")):
                    raise ChatError("The catalog changed during package review. Review the current package again.")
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

    def _interactive_package(self, owner, ident, revision, digest):
        from plugin_packages import manifest_digest, validate_manifest
        if self._require() != owner or not isinstance(ident, str) or type(revision) is not int:
            raise ChatError("Reopen the package in the current account.")
        row = self._packages().get(owner, ident)
        manifest = validate_manifest(row["manifest"])
        if (row["skill_status"] != "managed" or row["revision"] != revision
                or digest != row["digest"] or manifest_digest(manifest) != digest):
            raise ChatError("This package changed. Reopen the current managed version.")
        return manifest

    def plugin_panel(self, operation, ident, revision, digest, values=None, text=None):
        """Only local, owner-initiated controls. No plugin or model code runs."""
        from plugin_interactions import panel_output, read_text_copy, document_text, SUFFIXES
        from artifacts import write_selected

        def action():
            owner = self._require()
            def current():
                return self._interactive_package(owner, ident, revision, digest)
            manifest = current()
            panel = manifest.get("panel")
            if not panel:
                raise ChatError("This package does not have a panel.")
            if operation == "preview":
                return {"draft": panel_output(panel, values, text)}
            if operation == "open" and panel["file"] in ("view", "edit"):
                path = self._pick("OPEN", allow_multiple=False,
                                  file_types=("Text files (*.txt;*.md;*.json)",))
                if path is None:
                    return None
                current()
                copy = read_text_copy(path)
                current()
                return copy
            if operation == "save" and panel["file"] == "edit":
                data = document_text(text).encode()
                if not data:
                    raise ChatError("Enter text before saving a copy.")
                path = self._pick("SAVE", save_filename="edited.txt")
                if path is None:
                    return None
                if path.suffix.lower() not in SUFFIXES:
                    raise ChatError("Save a new TXT, MD or JSON file.")
                current()
                if not self._confirm_native("Save the reviewed panel text?",
                        f"{manifest['name']}\n{path.name} · {len(data)} bytes of UTF-8 text. "
                        "This creates a separate file, leaving existing files untouched."):
                    return None
                current()
                write_selected(path, data, overwrite=False)
                return True
            raise ChatError("This panel does not allow that operation.")
        return self._action(action)

    def assistant_package(self, operation, ident, revision, options=None, digest=None):
        """Convert owner-selected profiles and installed packages without sending data."""
        from assistant_profiles import AssistantProfiles
        from plugin_interactions import assistant_data, portable_assistant
        from plugin_packages import manifest_digest
        from artifacts import write_selected

        def action():
            owner = self._require()
            profiles = AssistantProfiles(self.store)
            if operation == "create":
                def current():
                    return self._interactive_package(owner, ident, revision, digest)
                data = assistant_data(current())
                if not self._confirm_native("Create an independent local assistant?",
                        f"{data['title']}\n{ident} · revision {revision}\nSHA-256 {digest}\n"
                        "Copies the reviewed instructions, notes and tool recommendations. "
                        "It does not set a default, start a task or grant access."):
                    return None
                current()
                row = profiles.save(owner, data)
                return {"id": row["id"], "title": row["title"]}
            if operation not in ("preview", "export"):
                raise ChatError("Choose a supported assistant package operation.")

            def package():
                if self._require() != owner:
                    raise ChatError("The account changed. Review the assistant again.")
                profile = profiles.get(owner, ident)
                if type(revision) is not int or profile["revision"] != revision:
                    raise ChatError("This assistant changed. Review its current revision.")
                return portable_assistant(profile, options)

            manifest = package()
            actual = manifest_digest(manifest)
            if operation == "preview":
                return {"manifest": manifest, "digest": actual}
            if digest != actual:
                raise ChatError("The package changed. Preview its contents again.")
            notice = "Includes knowledge notes." if manifest["assistant"]["knowledge"] else "Knowledge notes excluded."
            if not self._confirm_native("Export this assistant for possible public distribution?",
                    manifest["name"] + "\n" + notice + "\nSHA-256 " + actual +
                    "\nCheck the full preview for sensitive information. The JSON file is unencrypted. "
                    "Submitting it to a marketplace is a separate action."):
                return None
            if package() != manifest:
                raise ChatError("Review the changed assistant.")
            path = self._pick("SAVE", save_filename=manifest["id"] + ".assistant.json")
            if path is None:
                return None
            if path.suffix.lower() != ".json" or package() != manifest:
                raise ChatError("Choose a new .json file for the current assistant.")
            write_selected(path, (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode(), overwrite=False)
            return True
        return self._action(action)
