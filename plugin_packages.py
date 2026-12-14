"""Versioned, local instruction packages. Manifests never execute or grant tools.

An installed package owns one ordinary, explicitly selected InstructionSkill.
Connection declarations are setup hints, not connections or permissions. A
locally edited managed skill must be reconciled by the owner before an update.
"""
import hashlib
import json
import re
import time
import uuid

from chat import ChatError
from extension_skills import InstructionSkills, MAX_SKILLS, _text
from mcp_client import endpoint_url

MAX_BYTES = 128 * 1024
MAX_PACKAGES = 50
MAX_HISTORY = 20


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ChatError("Package contains a duplicate field: " + key[:80])
        result[key] = value
    return result


def decode_manifest(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
        raise ChatError("Choose a JSON plugin package no larger than 128 KB.")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (ValueError, UnicodeError, RecursionError):
        raise ChatError("The package must contain valid UTF-8 JSON.") from None
    return validate_manifest(value)


def integrations(value):
    allowed = ("require_connections", "count_links", "browser_panel")
    if (not isinstance(value, list) or len(value) > len(allowed)
            or any(x not in allowed for x in value) or len(set(value)) != len(value)):
        raise ChatError("Choose distinct built-in plugin integrations only.")
    return value[:]


def validate_manifest(value):
    allowed = {"schema_version", "id", "version", "name", "description", "instructions", "extensions", "providers", "integrations", "panel", "assistant"}
    required = {"schema_version", "id", "version", "name", "instructions"}
    if not isinstance(value, dict) or set(value) - allowed or not required <= set(value):
        raise ChatError("Use the documented data-only plugin schema. Scripts, hooks, credentials and extra fields are not supported.")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ChatError("This plugin package schema is not supported.")
    ident = value["id"]
    if not isinstance(ident, str) or len(ident) > 80 or not re.fullmatch(r"[a-z][a-z0-9]*(?:[.-][a-z0-9]+)*", ident):
        raise ChatError("Use a short lowercase package ID, such as personal.research.")
    version = value["version"]
    if not isinstance(version, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})", version):
        raise ChatError("Package version must use three numbers, such as 1.0.0.")
    result = {"schema_version": 1, "id": ident, "version": version,
        "name": _text(value["name"], 80, "Package name", True),
        "description": _text(value.get("description", ""), 500, "Package description"),
        "instructions": _text(value["instructions"], 24000, "Package instructions", True)}
    entries = value.get("extensions", [])
    if not isinstance(entries, list) or len(entries) > 6:
        raise ChatError("A package can recommend up to six MCP connections.")
    result["extensions"] = []
    seen = set()
    for row in entries:
        if not isinstance(row, dict) or set(row) != {"id", "name", "endpoint", "authentication", "tools"}:
            raise ChatError("Each connection needs an ID, name, endpoint, authentication and tool list.")
        key = row["id"]
        if not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", key) or key in seen:
            raise ChatError("Package connection IDs must be unique lowercase names.")
        seen.add(key)
        auth = row["authentication"]
        if auth not in ("none", "bearer", "oauth"):
            raise ChatError("Choose none, bearer or oauth connection authentication.")
        names = row["tools"]
        if (not isinstance(names, list) or len(names) > 80
                or any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", name) for name in names)
                or len(set(names)) != len(names)):
            raise ChatError("Recommended tools must be unique ordinary MCP tool names.")
        result["extensions"].append({"id": key, "name": _text(row["name"], 80, "Connection name", True),
            "endpoint": endpoint_url(row["endpoint"]), "authentication": auth, "tools": names[:]})
    from connections import PROVIDERS
    providers = value.get("providers", [])
    if (not isinstance(providers, list) or len(providers) > 12
            or any(not isinstance(item, str) or item not in PROVIDERS for item in providers)
            or len(set(providers)) != len(providers)):
        raise ChatError("Recommend only supported APRIL provider IDs, without credentials.")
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
    if len(_canonical(result).encode("utf-8")) > MAX_BYTES:
        raise ChatError("The package exceeds the 128 KB limit.")
    return result


def _canonical(manifest):
    return json.dumps(manifest, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def manifest_digest(manifest):
    return hashlib.sha256(_canonical(manifest).encode()).hexdigest()


class PluginPackages:
    def __init__(self, store):
        self.store = store
        InstructionSkills(store)
        with store.lock, store.db:
            store.db.executescript("""
                CREATE TABLE IF NOT EXISTS plugin_packages(
                    owner TEXT NOT NULL, id TEXT NOT NULL, manifest TEXT NOT NULL,
                    digest TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL,
                    skill_id TEXT NOT NULL, skill_revision INTEGER NOT NULL,
                    PRIMARY KEY(owner,id));
                CREATE TABLE IF NOT EXISTS plugin_package_history(
                    owner TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
                    manifest TEXT NOT NULL, digest TEXT NOT NULL, updated REAL NOT NULL,
                    PRIMARY KEY(owner,id,revision));
                CREATE TABLE IF NOT EXISTS plugin_package_origins(
                    owner TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
                    origin TEXT NOT NULL, PRIMARY KEY(owner,id,revision));
            """)

    def _row(self, owner, ident):
        return self.store.db.execute("SELECT * FROM plugin_packages WHERE owner=? AND id=?", (owner, ident)).fetchone()

    def _public(self, row):
        value = dict(row)
        value.pop("owner")
        value["manifest"] = json.loads(value["manifest"])
        skill = self.store.db.execute("SELECT revision FROM instruction_skills WHERE owner=? AND id=?", (row["owner"], row["skill_id"])).fetchone()
        value["skill_status"] = "missing" if not skill else "managed" if skill["revision"] == row["skill_revision"] else "locally_edited"
        origin = self.store.db.execute("SELECT origin FROM plugin_package_origins WHERE owner=? AND id=? AND revision=?", (row["owner"], row["id"], row["revision"])).fetchone()
        value["origin"] = json.loads(origin["origin"]) if origin else {"kind": "local_package", "publisher_verified": False}
        return value

    def list(self, owner):
        with self.store.lock:
            return [self._public(row) for row in self.store.db.execute(
                "SELECT * FROM plugin_packages WHERE owner=? ORDER BY id", (owner,))]

    def get(self, owner, ident):
        with self.store.lock:
            row = self._row(owner, ident)
            if not row:
                raise ChatError("Plugin package not found for this account.")
            return self._public(row)

    def prepare(self, owner, manifest, *, restoring=False):
        if not isinstance(owner, str) or not owner:
            raise ChatError("Sign in to manage plugin packages.")
        manifest = validate_manifest(manifest)
        with self.store.lock:
            row = self._row(owner, manifest["id"])
            previous = self._public(row) if row else None
        old = previous["manifest"] if previous else {}
        changed = [key for key in dict.fromkeys([*manifest, *old]) if old.get(key) != manifest.get(key)]
        if previous and changed and not restoring and tuple(map(int, manifest["version"].split("."))) < tuple(map(int, old["version"].split("."))):
            raise ChatError("Use a newer version for an update. Use Version history to explicitly review a restore.")
        return {"_owner": owner, "manifest": manifest, "digest": manifest_digest(manifest),
            "expected_revision": previous["revision"] if previous else 0,
            "expected_digest": previous["digest"] if previous else None,
            "previous_version": old.get("version"), "changed_fields": changed,
            "field_changes": [{"field": key, "before": old.get(key), "after": manifest.get(key)} for key in changed],
            "skill_status": previous["skill_status"] if previous else "new",
            "notice": "Installs a local instruction skill. Connections, tools and providers require separate setup and selection for each turn."}

    def apply(self, owner, review):
        if not owner or review.get("_owner") != owner:
            raise ChatError("The account changed. Review this package again.")
        manifest = validate_manifest(review["manifest"])
        digest = manifest_digest(manifest)
        if digest != review.get("digest"):
            raise ChatError("The package changed after review. Import it again.")
        ident = manifest["id"]
        with self.store.lock, self.store.db:
            row = self._row(owner, ident)
            revision = row["revision"] if row else 0
            if (revision != review.get("expected_revision")
                    or (row["digest"] if row else None) != review.get("expected_digest")):
                raise ChatError("This package changed after review. Import it again.")
            if row and row["digest"] == digest:
                return self._public(row)
            if row:
                skill = self.store.db.execute("SELECT revision FROM instruction_skills WHERE owner=? AND id=?", (owner, row["skill_id"])).fetchone()
                if not skill or skill["revision"] != row["skill_revision"]:
                    raise ChatError("The installed skill was edited or removed. Remove this package first; edited skills will be kept.")
                if manifest["version"] == json.loads(row["manifest"])["version"]:
                    raise ChatError("Changed package contents need a different version number.")
                if tuple(map(int, manifest["version"].split("."))) < tuple(map(int, json.loads(row["manifest"])["version"].split("."))):
                    restored = self.store.db.execute("SELECT digest FROM plugin_package_history WHERE owner=? AND id=? AND revision=?", (owner, ident, review.get("_restore_revision"))).fetchone()
                    if not restored or restored["digest"] != digest:
                        raise ChatError("Older package contents require an exact Version history restore review.")
                skill_id, skill_revision = row["skill_id"], row["skill_revision"] + 1
                self.store.db.execute("UPDATE instruction_skills SET title=?,description=?,instructions=?,revision=?,updated=? WHERE owner=? AND id=?",
                    (manifest["name"], manifest["description"], manifest["instructions"], skill_revision, time.time(), owner, skill_id))
            else:
                if self.store.db.execute("SELECT count(*) FROM plugin_packages WHERE owner=?", (owner,)).fetchone()[0] >= MAX_PACKAGES:
                    raise ChatError("Keep at most 50 installed plugin packages.")
                if self.store.db.execute("SELECT count(*) FROM instruction_skills WHERE owner=?", (owner,)).fetchone()[0] >= MAX_SKILLS:
                    raise ChatError("Keep at most 100 reusable skills.")
                skill_id, skill_revision = str(uuid.uuid4()), 1
                self.store.db.execute("INSERT INTO instruction_skills VALUES(?,?,?,?,?,?,?)", (skill_id, owner,
                    manifest["name"], manifest["description"], manifest["instructions"], 1, time.time()))
            now, raw = time.time(), _canonical(manifest)
            self.store.db.execute("INSERT INTO plugin_packages VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(owner,id) DO UPDATE SET manifest=excluded.manifest,digest=excluded.digest,revision=excluded.revision,updated=excluded.updated,skill_id=excluded.skill_id,skill_revision=excluded.skill_revision",
                (owner, ident, raw, digest, revision + 1, now, skill_id, skill_revision))
            self.store.db.execute("INSERT OR REPLACE INTO plugin_package_history VALUES(?,?,?,?,?,?)", (owner, ident, revision + 1, raw, digest, now))
            origin = {"kind": "local_package", "publisher_verified": False}
            if review.get("catalog_source"):
                source = review["catalog_source"]
                origin.update(kind="catalog", title=_text(source["title"], 120, "Catalog title", True),
                              source=_text(source["source"], 2000, "Catalog source", True), catalog_digest=source["digest"])
                if source.get("publisher") and re.fullmatch("[a-f0-9]{64}",source["publisher"]):
                    origin.update(publisher_verified=True,signing_fingerprint=source["publisher"])
                if not isinstance(source["digest"], str) or not re.fullmatch(r"[a-f0-9]{64}", source["digest"]):
                    raise ChatError("The catalog provenance is invalid. Review the source again.")
            elif review.get("_import_filename"):
                origin.update(kind="file_import", source=_text(review["_import_filename"], 255, "Package filename", True))
            elif review.get("_visual_editor"):
                origin["kind"] = "visual_editor"
            elif review.get("_restore_revision"):
                origin.update(kind="history_restore", restored_revision=review["_restore_revision"])
            self.store.db.execute("INSERT INTO plugin_package_origins VALUES(?,?,?,?)", (owner, ident, revision + 1, json.dumps(origin, ensure_ascii=True)))
            self.store.db.execute("DELETE FROM plugin_package_history WHERE owner=? AND id=? AND revision<=?", (owner, ident, revision + 1 - MAX_HISTORY))
            self.store.db.execute("DELETE FROM plugin_package_origins WHERE owner=? AND id=? AND revision<=?", (owner, ident, revision + 1 - MAX_HISTORY))
            return self._public(self._row(owner, ident))

    def history(self, owner, ident):
        self.get(owner, ident)
        with self.store.lock:
            return [{"revision": row["revision"], "version": json.loads(row["manifest"])["version"], "digest": row["digest"], "updated": row["updated"]}
                for row in self.store.db.execute("SELECT * FROM plugin_package_history WHERE owner=? AND id=? ORDER BY revision DESC LIMIT ?", (owner, ident, MAX_HISTORY))]

    def prepare_restore(self, owner, ident, revision):
        if type(revision) is not int or revision < 1:
            raise ChatError("Choose an available package revision.")
        self.get(owner, ident)
        with self.store.lock:
            row = self.store.db.execute("SELECT manifest FROM plugin_package_history WHERE owner=? AND id=? AND revision=?", (owner, ident, revision)).fetchone()
        if not row:
            raise ChatError("That package revision is no longer available.")
        prepared = self.prepare(owner, json.loads(row["manifest"]), restoring=True)
        prepared["_restore_revision"] = revision
        return prepared

    def remove(self, owner, ident, expected_revision):
        with self.store.lock, self.store.db:
            row = self._row(owner, ident)
            if not row or type(expected_revision) is not int or row["revision"] != expected_revision:
                raise ChatError("This package changed. Reload it before removing.")
            skill = self.store.db.execute("SELECT revision FROM instruction_skills WHERE owner=? AND id=?", (owner, row["skill_id"])).fetchone()
            edited = bool(skill and skill["revision"] != row["skill_revision"])
            self.store.db.execute("DELETE FROM instruction_skills WHERE owner=? AND id=? AND revision=?", (owner, row["skill_id"], row["skill_revision"]))
            self.store.db.execute("DELETE FROM plugin_packages WHERE owner=? AND id=?", (owner, ident))
            self.store.db.execute("DELETE FROM plugin_package_history WHERE owner=? AND id=?", (owner, ident))
            self.store.db.execute("DELETE FROM plugin_package_origins WHERE owner=? AND id=?", (owner, ident))
        return {"removed": True, "edited_skill_kept": edited}


def connection_readiness(manifest, extensions, catalogs, connected_providers):
    """Describe local evidence only; never probe, connect or enable anything."""
    result = []
    for item in manifest["extensions"]:
        matches = [row for row in extensions if row["url"] == item["endpoint"]
            and (row.get("auth_method") == "oauth") == (item["authentication"] == "oauth")]
        catalog = catalogs.get(matches[0]["id"], {}) if matches else {}
        tools = {row["name"]: row for row in catalog.get("tools", [])}
        missing = [name for name in item["tools"] if name not in tools]
        disabled = [name for name in item["tools"] if name in tools and not tools[name].get("enabled")]
        result.append({**item, "connection_id": matches[0]["id"] if matches else None,
            "state": "not_connected" if not matches else "tools_missing" if missing else "tools_disabled" if disabled else "configured",
            "missing_tools": missing, "disabled_tools": disabled, "credentials_verified": False})
    return {"extensions": result, "providers": [{"id": key, "connected": key in connected_providers} for key in manifest["providers"]],
        "live_verified": False, "notice": "Local configuration only. Select connected tools for each turn; use Setup for explicit live provider checks."}
