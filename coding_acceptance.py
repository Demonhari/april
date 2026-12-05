"""Owner-defined verification checks bound to exact local source snapshots.

A command check matches an actual completed runtime receipt, not model prose.
Manual checks record an explicit owner observation and are labelled as such.
Changing source or the check definition invalidates earlier observations.
"""
import hashlib
import json
from pathlib import PurePosixPath
import re
import time
import uuid

from chat import ChatError


def validate_checks(rows):
    if not isinstance(rows, list) or len(rows) > 20:
        raise ChatError("Use at most twenty acceptance checks.")
    checks, seen = [], set()
    for row in rows:
        if not isinstance(row, dict) or set(row) - {"id", "label", "kind", "command", "directory"}:
            raise ChatError("Invalid acceptance check.")
        ident = row.get("id") or uuid.uuid4().hex
        label, kind = row.get("label"), row.get("kind")
        if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", ident) or ident in seen:
            raise ChatError("Acceptance check identifiers must be unique.")
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 300 or "\x00" in label:
            raise ChatError("Give each acceptance check a short description.")
        if kind not in {"command", "manual"}:
            raise ChatError("Choose a recorded command or an owner observation.")
        command, directory = row.get("command", ""), row.get("directory", ".")
        if not isinstance(command, str) or len(command) > 1000 or any(c in command for c in "\x00\r\n"):
            raise ChatError("Enter one exact command line of at most 1,000 characters.")
        if not isinstance(directory, str) or len(directory) > 400 or "\\" in directory or any(c in directory for c in "\x00\r\n"):
            raise ChatError("Use a relative working directory within the selected project.")
        relative = PurePosixPath(directory)
        if relative.is_absolute() or ".." in relative.parts:
            raise ChatError("Acceptance command directories must stay within the project.")
        if kind == "command" and not command.strip():
            raise ChatError("Enter the exact command whose successful receipt is required.")
        if kind == "manual" and command.strip():
            raise ChatError("An owner observation cannot also request a command.")
        checks.append({"id": ident, "label": label.strip(), "kind": kind,
                       "command": command.strip(), "directory": str(relative) if kind == "command" else "."})
        seen.add(ident)
    return checks


def definition_digest(check):
    return hashlib.sha256(json.dumps(check, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class AcceptanceChecks:
    def __init__(self, store):
        self.store = store
        with store.lock, store.db:
            store.db.executescript("""
                CREATE TABLE IF NOT EXISTS coding_acceptance(
                    owner TEXT NOT NULL, folder TEXT NOT NULL,
                    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                    updated REAL NOT NULL, checks TEXT NOT NULL,
                    PRIMARY KEY(owner,folder));
                CREATE TABLE IF NOT EXISTS coding_observations(
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, folder TEXT NOT NULL,
                    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                    check_id TEXT NOT NULL, definition_digest TEXT NOT NULL,
                    source_digest TEXT NOT NULL, passed INTEGER NOT NULL,
                    note TEXT NOT NULL, created REAL NOT NULL);
            """)

    def save(self, owner, workspace, chat_id, rows):
        folder = str(workspace._require(owner))
        checks = validate_checks(rows)
        with self.store.lock, self.store.db:
            self.store._require(owner, chat_id)
            self.store.db.execute("""INSERT INTO coding_acceptance VALUES(?,?,?,?,?)
                ON CONFLICT(owner,folder) DO UPDATE SET chat_id=excluded.chat_id,
                updated=excluded.updated,checks=excluded.checks""",
                (owner, folder, chat_id, time.time(), json.dumps(checks, ensure_ascii=False)))
        return {"checks": checks, "note": "Checks saved. Commands are matched against runtime receipts; saving a check does not run it."}

    def definitions(self, owner, workspace):
        folder = str(workspace._require(owner))
        with self.store.lock:
            row = self.store.db.execute("SELECT chat_id,checks FROM coding_acceptance WHERE owner=? AND folder=?", (owner, folder)).fetchone()
            if row is None:
                return []
            self.store._require(owner, row["chat_id"])
            return json.loads(row["checks"])

    def observe(self, owner, workspace, source, check_id, passed, note, confirm):
        if type(passed) is not bool or not isinstance(note, str) or not 1 <= len(note.strip()) <= 2000 or "\x00" in note:
            raise ChatError("Record a result and a short observation of what you checked.")
        definitions = self.definitions(owner, workspace)
        check = next((row for row in definitions if row["id"] == check_id), None)
        if check is None or check["kind"] != "manual":
            raise ChatError("Choose an owner-observation acceptance check.")
        if not isinstance(source.get("digest"), str) or not re.fullmatch(r"[a-f0-9]{64}", source["digest"]):
            raise ChatError("A current source snapshot is required for this observation.")
        if confirm(check, source, passed, note.strip()) is not True:
            return False
        folder = str(workspace._require(owner))
        # The native adapter rechecks source after the confirmation. Definition
        # revalidation also prevents an observation of an earlier edited check.
        if next((row for row in self.definitions(owner, workspace) if row["id"] == check_id), None) != check:
            raise ChatError("The acceptance check changed. Review the current definition again.")
        with self.store.lock, self.store.db:
            row = self.store.db.execute("SELECT chat_id FROM coding_acceptance WHERE owner=? AND folder=?", (owner, folder)).fetchone()
            self.store._require(owner, row["chat_id"])
            self.store.db.execute("INSERT INTO coding_observations VALUES(?,?,?,?,?,?,?,?,?,?)",
                (uuid.uuid4().hex, owner, folder, row["chat_id"], check_id, definition_digest(check),
                 source["digest"], int(passed), note.strip(), time.time()))
            self.store.db.execute("""DELETE FROM coding_observations WHERE owner=? AND id NOT IN
                (SELECT id FROM coding_observations WHERE owner=? ORDER BY created DESC LIMIT 200)""", (owner, owner))
        return True

    def status(self, owner, workspace, source, proof):
        folder = str(workspace._require(owner))
        checks = self.definitions(owner, workspace)
        output = []
        commands = proof.get("commands", [])
        for check in checks:
            result = {**check, "status": "pending", "basis": "No matching evidence for this source snapshot."}
            if check["kind"] == "command":
                expected_cwd = str(workspace.folder / check["directory"])
                matches = [row for row in commands if row.get("command") == check["command"] and
                           row.get("cwd") == expected_cwd and row.get("matches_final_source") is True and
                           row.get("source_before") == source["digest"] and row.get("source_after") == source["digest"] and
                           row.get("status") == "completed" and type(row.get("exit_code")) is int]
                if matches:
                    latest = max(enumerate(matches), key=lambda pair: (pair[1].get("recorded_at", 0), pair[0]))[1]
                    if proof.get("coverage_limited") and latest.get("recorded_at", 0) <= (proof.get("coverage_limited_since") or float("inf")):
                        result["basis"] = "Command evidence was limited or a source snapshot was unavailable. Run the required check again with complete capture."
                        output.append(result)
                        continue
                    result.update(status="passed" if latest["exit_code"] == 0 else "failed",
                        basis="Recorded command exit " + str(latest["exit_code"]),
                        evidence={key: latest.get(key) for key in ("verification_id", "item_id", "recorded_at", "exit_code", "output")})
            else:
                with self.store.lock:
                    row = self.store.db.execute("""SELECT passed,note,created FROM coding_observations
                        WHERE owner=? AND folder=? AND check_id=? AND definition_digest=? AND source_digest=?
                        ORDER BY created DESC LIMIT 1""",
                        (owner, folder, check["id"], definition_digest(check), source["digest"])).fetchone()
                if row:
                    result.update(status="passed" if row["passed"] else "failed", basis="Owner observation",
                                  evidence={"note": row["note"], "recorded_at": row["created"]})
            output.append(result)
        counts = {key: sum(row["status"] == key for row in output) for key in ("passed", "failed", "pending")}
        status = "not_defined" if not output else "failed" if counts["failed"] else "pending" if counts["pending"] else "passed"
        return {"checks": output, **counts, "status": status, "source_digest": source["digest"],
                "note": "Checks cover only the captured source and listed requirements. Owner observations are distinct from runtime command receipts; changed source requires fresh evidence."}
