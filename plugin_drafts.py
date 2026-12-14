"""Durable, account-scoped visual plugin drafts; never installed instructions."""
import json
import time
import uuid

from chat import ChatError
from extension_skills import _text
from mcp_client import ExtensionError
from plugin_packages import MAX_BYTES, MAX_PACKAGES, validate_manifest, integrations


def draft_manifest(value):
    """Keep incomplete forms, but reject executable/unknown fields and oversized data."""
    fields = {"schema_version", "id", "version", "name", "description", "instructions", "extensions", "providers"}
    if not isinstance(value, dict) or set(value) - {"integrations", "panel", "assistant"} != fields or type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ChatError("Save only the documented data-only plugin form.")
    result = {"schema_version": 1}
    for key, limit in (("id", 80), ("version", 40), ("name", 80), ("description", 500), ("instructions", 24000)):
        result[key] = _text(value[key], limit, "Draft " + key)
    from connections import PROVIDERS
    providers = value["providers"]
    if (not isinstance(providers, list) or len(providers) > 12 or
        any(not isinstance(item, str) or item not in PROVIDERS for item in providers) or len(set(providers)) != len(providers)):
        raise ChatError("Use distinct supported provider IDs in a saved draft.")
    result["providers"] = providers[:]
    if "integrations" in value:
        result["integrations"] = integrations(value["integrations"])
    if "panel" in value:
        from plugin_interactions import validate_panel
        result["panel"] = validate_panel(value["panel"])
    if "assistant" in value:
        from plugin_interactions import assistant_data
        profile = assistant_data({**result, "assistant": value["assistant"]})
        result["assistant"] = {k: profile[k] for k in ("knowledge", "recommended_tools")}
    extensions = value["extensions"]
    if not isinstance(extensions, list) or len(extensions) > 6:
        raise ChatError("Keep at most six connection recommendations in a draft.")
    result["extensions"] = []
    for entry in extensions:
        if not isinstance(entry, dict) or set(entry) != {"id", "name", "endpoint", "authentication", "tools"}:
            raise ChatError("Use only the connection recommendation fields in a draft.")
        row = {key: _text(entry[key], limit, "Draft connection " + key)
               for key, limit in (("id", 40), ("name", 80), ("endpoint", 1000))}
        if entry["authentication"] not in ("none", "bearer", "oauth"):
            raise ChatError("Choose a supported connection authentication method.")
        row["authentication"] = entry["authentication"]
        names = entry["tools"]
        if not isinstance(names, list) or len(names) > 80:
            raise ChatError("Keep at most eighty suggested tool names per connection.")
        row["tools"] = [_text(name, 128, "Draft tool name") for name in names]
        result["extensions"].append(row)
    if len(json.dumps(result, ensure_ascii=True).encode()) > MAX_BYTES:
        raise ChatError("Keep the draft within the 128 KB package limit.")
    return result


class PluginDrafts:
    def __init__(self, store):
        self.store = store
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS plugin_package_drafts(
                owner TEXT NOT NULL, id TEXT NOT NULL, manifest TEXT NOT NULL,
                revision INTEGER NOT NULL, updated REAL NOT NULL, PRIMARY KEY(owner,id))""")

    @staticmethod
    def _owner(owner):
        if not isinstance(owner, str) or not owner:
            raise ChatError("Sign in to manage plugin drafts.")

    def _public(self, row, *, full=False):
        manifest = json.loads(row["manifest"])
        value = {"id": row["id"], "revision": row["revision"], "updated": row["updated"],
                 "name": manifest["name"], "package_id": manifest["id"], "version": manifest["version"]}
        try:
            validate_manifest(manifest)
            value.update(valid=True, validation_error="")
        except (ChatError, ExtensionError, ValueError) as error:
            value.update(valid=False, validation_error=str(error))
        if full:
            value["manifest"] = manifest
        return value

    def list(self, owner):
        self._owner(owner)
        with self.store.lock:
            return [self._public(row) for row in self.store.db.execute(
                "SELECT * FROM plugin_package_drafts WHERE owner=? ORDER BY updated DESC,id", (owner,))]

    def get(self, owner, ident):
        self._owner(owner)
        if not isinstance(ident, str):
            raise ChatError("Choose a saved plugin draft.")
        with self.store.lock:
            row = self.store.db.execute("SELECT * FROM plugin_package_drafts WHERE owner=? AND id=?", (owner, ident)).fetchone()
            if not row:
                raise ChatError("Plugin draft not found for this account.")
            return self._public(row, full=True)

    def save(self, owner, manifest, ident=None, expected_revision=0):
        self._owner(owner)
        manifest = draft_manifest(manifest)
        if type(expected_revision) is not int or expected_revision < 0:
            raise ChatError("Use the observed plugin draft revision.")
        if ident is not None and (not isinstance(ident, str) or len(ident) > 100):
            raise ChatError("Choose a saved plugin draft.")
        with self.store.lock, self.store.db:
            row = self.store.db.execute("SELECT * FROM plugin_package_drafts WHERE owner=? AND id=?", (owner, ident)).fetchone() if ident else None
            if ident and not row or (row["revision"] if row else 0) != expected_revision:
                raise ChatError("This plugin draft changed. Reopen its saved version before saving again.")
            if row is None:
                if self.store.db.execute("SELECT count(*) FROM plugin_package_drafts WHERE owner=?", (owner,)).fetchone()[0] >= MAX_PACKAGES:
                    raise ChatError("Keep at most 50 saved plugin drafts.")
                ident = str(uuid.uuid4())
            self.store.db.execute("INSERT INTO plugin_package_drafts VALUES(?,?,?,?,?) ON CONFLICT(owner,id) DO UPDATE SET manifest=excluded.manifest,revision=excluded.revision,updated=excluded.updated",
                (owner, ident, json.dumps(manifest, ensure_ascii=True, sort_keys=True), expected_revision + 1, time.time()))
            return self.get(owner, ident)

    def remove(self, owner, ident, expected_revision):
        self._owner(owner)
        if not isinstance(ident, str) or type(expected_revision) is not int or expected_revision < 1:
            raise ChatError("Choose a saved draft and its observed revision.")
        with self.store.lock, self.store.db:
            cursor = self.store.db.execute("DELETE FROM plugin_package_drafts WHERE owner=? AND id=? AND revision=?", (owner, ident, expected_revision))
            if cursor.rowcount != 1:
                raise ChatError("This plugin draft changed. Reopen it before removing.")
            return {"removed": True}
