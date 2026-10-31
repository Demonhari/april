"""Prototype task state; integration must authenticate approvals through APRIL Core.

This is not a substitute for ToolExecutionContext or the existing permission engine.
The SQLite owner is trusted. File hashes do not authenticate an owner or resist an
attacker with write access to the database. Recovery requires an external worker lock.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from services.developer.common import DeveloperError, digest, private_dir

TERMINAL = {"review", "failed", "cancelled", "interrupted"}


class Store:
    def __init__(self, home: Path) -> None:
        self.home = private_dir(home)
        self.path = self.home / "developer.sqlite3"
        if self.path.is_symlink():
            raise DeveloperError("Refusing a symlinked task database.")
        descriptor = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                raise DeveloperError("Task database must be a private, ordinary file.")
            os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, state TEXT NOT NULL, payload TEXT NOT NULL,
                    digest TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
                    result TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
                    at REAL NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS review_decisions (
                    task_id TEXT PRIMARY KEY, decision TEXT NOT NULL,
                    notes TEXT NOT NULL, updated REAL NOT NULL
                );
            """)
        os.chmod(self.path, 0o600)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        task_id = uuid.uuid4().hex
        now = time.time()
        bound = digest(payload)
        with self.connection() as db:
            db.execute(
                "INSERT INTO tasks(id,state,payload,digest,created,updated) VALUES(?,?,?,?,?,?)",
                (task_id, "pending_approval", json.dumps(payload), bound, now, now),
            )
            self._event(db, task_id, "created", "No provider has been called.")
        return self.get(task_id)

    def get(self, task_id: str) -> dict[str, Any]:
        with self.connection() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise DeveloperError("Task not found.")
            item = dict(row)
            item["payload"] = json.loads(item["payload"])
            item["result"] = json.loads(item["result"])
            events = db.execute(
                "SELECT at,event,detail FROM events WHERE task_id=? ORDER BY sequence", (task_id,)
            )
            item["events"] = [dict(event) for event in events]
            return item

    def list(self) -> list[dict[str, Any]]:
        with self.connection() as db:
            ids = [r[0] for r in db.execute("SELECT id FROM tasks ORDER BY created DESC LIMIT 50")]
        return [self.get(task_id) for task_id in ids]

    def approve(self, task_id: str, expected_digest: str) -> dict[str, Any]:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None or row["state"] != "pending_approval":
                raise DeveloperError("Approval is unavailable or has already been consumed.")
            if time.time() - row["created"] > 900:
                raise DeveloperError("Approval expired. Create a new request.")
            if (
                expected_digest != row["digest"]
                or digest(json.loads(row["payload"])) != row["digest"]
            ):
                raise DeveloperError("Approval does not match the exact saved request.")
            if db.execute("SELECT 1 FROM tasks WHERE state='running'").fetchone():
                raise DeveloperError("Only one development task may run at a time.")
            db.execute(
                "UPDATE tasks SET state='running',updated=? WHERE id=?", (time.time(), task_id)
            )
            self._event(db, task_id, "approved", "Exact request approved by the caller.")
        return self.get(task_id)

    def event(self, task_id: str, name: str, detail: str) -> None:
        with self.connection() as db:
            self._event(db, task_id, name, detail)

    @staticmethod
    def _event(db: sqlite3.Connection, task_id: str, name: str, detail: str) -> None:
        db.execute(
            "INSERT INTO events(task_id,at,event,detail) VALUES(?,?,?,?)",
            (task_id, time.time(), name, detail[:4000]),
        )

    def finish(
        self, task_id: str, state: str, result: dict[str, Any] | None = None, error: str = ""
    ) -> None:
        if state not in TERMINAL:
            raise DeveloperError("Invalid terminal task state.")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise DeveloperError("Task not found.")
            if row["state"] == "pending_approval" and state != "cancelled":
                raise DeveloperError("An unapproved task can only be cancelled, not completed.")
            changed = db.execute(
                "UPDATE tasks SET state=?,result=?,error=?,updated=? "
                "WHERE id=? AND state IN ('running','pending_approval')",
                (state, json.dumps(result or {}), error[:2000], time.time(), task_id),
            )
            if changed.rowcount:
                self._event(db, task_id, state, error or "Task stopped; inspect its report.")

    def get_review_decision(self, task_id: str) -> dict[str, Any]:
        """Owner's local annotation; never an execution/deployment approval."""
        with self.connection() as db:
            row = db.execute(
                "SELECT decision,notes,updated FROM review_decisions WHERE task_id=?",
                (task_id,),
            ).fetchone()
            if row is None:
                return {"decision": "unreviewed", "notes": "", "updated": None}
            return {
                "decision": str(row["decision"]),
                "notes": str(row["notes"]),
                "updated": float(row["updated"]),
            }

    def record_review_decision(self, task_id: str, decision: str, notes: str) -> dict[str, Any]:
        """Record an explicit human review note without changing task execution state."""
        if decision not in {"reviewed", "needs_changes", "rejected"}:
            raise DeveloperError("Invalid reviewer decision.")
        if not isinstance(notes, str) or len(notes) > 3000 or len(notes.encode()) > 6000:
            raise DeveloperError("Review notes must not exceed 3,000 characters.")
        now = time.time()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None or row["state"] != "review":
                raise DeveloperError("Only completed proposals can receive review notes.")
            db.execute(
                "INSERT INTO review_decisions(task_id,decision,notes,updated) VALUES(?,?,?,?) "
                "ON CONFLICT(task_id) DO UPDATE SET "
                "decision=excluded.decision,notes=excluded.notes,updated=excluded.updated",
                (task_id, decision, notes, now),
            )
            self._event(
                db,
                task_id,
                "human_review",
                "Reviewer recorded: " + decision + ". No code or task was executed.",
            )
        return {"decision": decision, "notes": notes, "updated": now}

    def recover(self) -> int:
        """Mark interrupted work only after the caller establishes exclusive worker ownership."""
        with self.connection() as db:
            rows = list(db.execute("SELECT id FROM tasks WHERE state='running'"))
            for row in rows:
                db.execute(
                    "UPDATE tasks SET state='interrupted',updated=?,error=? WHERE id=?",
                    (time.time(), "APRIL stopped during execution; no automatic retry.", row[0]),
                )
                self._event(
                    db, row[0], "interrupted", "Inspect artifacts before making a new request."
                )
            return len(rows)
