"""Owner-authored reusable instruction skills; never executable plugins.

A skill contributes instructions only when selected for a turn. It cannot grant
tools, connect a service, run code, or change an approval policy.
"""
import json
import time
import uuid

from chat import ChatError

MAX_SKILLS = 100
MAX_SELECTED = 6
MAX_CONTEXT = 48000


def _text(value, maximum, label, required=False):
    if (not isinstance(value, str) or len(value) > maximum
            or any(ord(c) < 32 and c not in "\n\t\r" or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise ChatError(label + " contains invalid or oversized text.")
    value = value.strip()
    if required and not value:
        raise ChatError(label + " is required.")
    return value


class InstructionSkills:
    def __init__(self, store):
        self.store = store
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS instruction_skills(
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL,
                description TEXT NOT NULL, instructions TEXT NOT NULL,
                revision INTEGER NOT NULL, updated REAL NOT NULL)""")

    def list(self, owner):
        with self.store.lock:
            return [dict(row) for row in self.store.db.execute(
                "SELECT id,title,description,revision,updated FROM instruction_skills WHERE owner=? ORDER BY lower(title),id", (owner,))]

    def get(self, owner, ident):
        with self.store.lock:
            row = self.store.db.execute("SELECT id,title,description,instructions,revision,updated FROM instruction_skills WHERE owner=? AND id=?", (owner, ident)).fetchone()
        if not row:
            raise ChatError("Skill not found for this account.")
        return dict(row)

    def save(self, owner, title, instructions, description="", ident=None, expected_revision=None):
        title = _text(title, 100, "Skill title", True)
        description = _text(description, 500, "Skill description")
        instructions = _text(instructions, 24000, "Skill instructions", True)
        if not isinstance(owner, str) or not owner:
            raise ChatError("Sign in to manage skills.")
        with self.store.lock, self.store.db:
            if ident is not None:
                row = self.store.db.execute("SELECT revision FROM instruction_skills WHERE owner=? AND id=?", (owner, ident)).fetchone()
                if row is None:
                    raise ChatError("Skill not found for this account.")
                if type(expected_revision) is not int or row["revision"] != expected_revision:
                    raise ChatError("This skill changed. Reload it before saving your edits.")
                self.store.db.execute("UPDATE instruction_skills SET title=?,description=?,instructions=?,revision=revision+1,updated=? WHERE owner=? AND id=?", (title, description, instructions, time.time(), owner, ident))
            else:
                if self.store.db.execute("SELECT count(*) FROM instruction_skills WHERE owner=?", (owner,)).fetchone()[0] >= MAX_SKILLS:
                    raise ChatError("Keep at most 100 reusable skills.")
                ident = str(uuid.uuid4())
                self.store.db.execute("INSERT INTO instruction_skills VALUES(?,?,?,?,?,?,?)", (ident, owner, title, description, instructions, 1, time.time()))
        return self.get(owner, ident)

    def remove(self, owner, ident, expected_revision):
        with self.store.lock, self.store.db:
            row = self.store.db.execute("SELECT revision FROM instruction_skills WHERE owner=? AND id=?", (owner, ident)).fetchone()
            if row is None or type(expected_revision) is not int or row["revision"] != expected_revision:
                raise ChatError("This skill changed or is unavailable. Reload it before deleting.")
            self.store.db.execute("DELETE FROM instruction_skills WHERE owner=? AND id=?", (owner, ident))
        return True

    def context(self, owner, selected):
        if (not isinstance(selected, (list, tuple)) or len(selected) > MAX_SELECTED
                or any(not isinstance(ident, str) for ident in selected) or len(set(selected)) != len(selected)):
            raise ChatError("Select up to six instruction skills for this turn.")
        rows = [self.get(owner, ident) for ident in selected]
        if not rows:
            return ""
        # Explicit delimiters and JSON keep skill names from spoofing the envelope.
        body = json.dumps([{"title": row["title"], "revision": row["revision"], "instructions": row["instructions"]} for row in rows], ensure_ascii=True)
        if len(body) > MAX_CONTEXT:
            raise ChatError("Selected skills exceed the 48,000-character instruction limit. Select fewer skills.")
        return ("\nOwner-selected reusable instruction skills follow as JSON. Apply these instructions within the current request, "
                "but they do not authorize tools, external writes, credential access, or exceptions to approval rules.\n" + body)
