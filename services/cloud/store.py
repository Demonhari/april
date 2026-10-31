from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from services.cloud.protocol import (
    CAPABILITIES,
    Action,
    CommandSigner,
    canonical,
    digest,
    validate_action,
)


class ControlStore:
    """Single-owner durable control plane. Every transition and its audit event are atomic."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.tx() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS invites(hash TEXT PRIMARY KEY,role TEXT,capabilities
TEXT,expires REAL);
                CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY,name TEXT,role
TEXT,token_hash TEXT UNIQUE,
                    capabilities TEXT,revoked INTEGER DEFAULT 0,last_seen REAL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,action TEXT,digest
TEXT,state TEXT,
                    created REAL,expires REAL,approved_at REAL,lease_until REAL,result
TEXT,controller TEXT);
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,at
REAL,kind TEXT,
                    subject TEXT,details TEXT);
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
                CREATE TABLE IF NOT EXISTS budgets(day TEXT,category TEXT,used REAL,
                    PRIMARY KEY(day,category));
                CREATE TABLE IF NOT EXISTS reservations(id TEXT PRIMARY KEY,day
TEXT,category TEXT,amount REAL,
                    settled INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS notifications(id TEXT PRIMARY KEY,at REAL,kind
TEXT,acknowledged INTEGER DEFAULT 0);
""")
        path.chmod(0o600)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA busy_timeout=15000")
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def audit(db: sqlite3.Connection, kind: str, subject: str, details: str = "") -> None:
        db.execute(
            "INSERT INTO events(at,kind,subject,details) VALUES(?,?,?,?)",
            (time.time(), kind, subject, details),
        )

    @staticmethod
    def token_hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def invite(self, role: str, capabilities: list[str], ttl: int = 600) -> str:
        if role not in {"controller", "worker"} or not set(capabilities) <= CAPABILITIES:
            raise ValueError("Invalid enrollment policy")
        if not 30 <= ttl <= 600:
            raise ValueError("Invitation TTL must be 30..600 seconds")
        token = secrets.token_urlsafe(32)
        with self.tx() as db:
            db.execute(
                "INSERT INTO invites VALUES(?,?,?,?)",
                (self.token_hash(token), role, json.dumps(capabilities), time.time() + ttl),
            )
            self.audit(db, "invitation_created", role)
        return token

    def enroll(self, invitation: str, name: str) -> dict[str, Any]:
        if not 1 <= len(name) <= 80 or not name.isprintable():
            raise ValueError("Invalid device name")
        with self.tx() as db:
            row = db.execute(
                "SELECT * FROM invites WHERE hash=?", (self.token_hash(invitation),)
            ).fetchone()
            if row is None or row["expires"] <= time.time():
                raise PermissionError("Invitation invalid, expired, or already used")
            token, identity = secrets.token_urlsafe(48), str(uuid.uuid4())
            db.execute(
                "INSERT INTO devices(id,name,role,token_hash,capabilities) VALUES(?,?,?,?,?)",
                (identity, name, row["role"], self.token_hash(token), row["capabilities"]),
            )
            db.execute("DELETE FROM invites WHERE hash=?", (self.token_hash(invitation),))
            self.audit(db, "device_enrolled", identity, row["role"])
            return {
                "device_id": identity,
                "token": token,
                "role": row["role"],
                "capabilities": json.loads(row["capabilities"]),
            }

    def authenticate(self, token: str, role: str | None = None) -> dict[str, Any]:
        with self.tx() as db:
            row = db.execute(
                "SELECT * FROM devices WHERE token_hash=? AND revoked=0", (self.token_hash(token),)
            ).fetchone()
            if row is None or (role is not None and row["role"] != role):
                raise PermissionError("Device credential invalid or revoked")
            db.execute("UPDATE devices SET last_seen=? WHERE id=?", (time.time(), row["id"]))
            return dict(row)

    def devices(self) -> list[dict[str, Any]]:
        with self.tx() as db:
            rows = db.execute(
                "SELECT id,name,role,capabilities,revoked,last_seen FROM devices ORDER BY name"
            ).fetchall()
            return [
                {
                    **dict(r),
                    "capabilities": json.loads(r["capabilities"]),
                    "online": time.time() - r["last_seen"] < 45 and not r["revoked"],
                }
                for r in rows
            ]

    def revoke(self, identity: str) -> None:
        with self.tx() as db:
            if not db.execute("SELECT id FROM devices WHERE id=?", (identity,)).fetchone():
                raise ValueError("Unknown device")
            db.execute("UPDATE devices SET revoked=1 WHERE id=?", (identity,))
            self.audit(db, "device_revoked", identity)

    def stop(self) -> None:
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES('stopped','1')")
            db.execute(
                "UPDATE tasks SET state='cancelled' WHERE state IN ('awaiting_approval','ready')"
            )
            db.execute(
                "UPDATE tasks SET state='cancel_requested' WHERE state IN ('dispatched','running')"
            )
            self.audit(db, "emergency_stop", "owner")

    def resume(self) -> None:
        # CLI only, never a model or device operation.
        with self.tx() as db:
            db.execute("DELETE FROM settings WHERE key='stopped'")
            self.audit(db, "dispatch_resumed", "owner_console")

    @staticmethod
    def require_running(db: sqlite3.Connection) -> None:
        if db.execute("SELECT 1 FROM settings WHERE key='stopped'").fetchone():
            raise PermissionError("Emergency stop is active; resume from the server console")

    def propose(self, action: Action, controller: str, ttl: int = 900) -> dict[str, Any]:
        validate_action(action)
        if not 30 <= ttl <= 900:
            raise ValueError("Task deadline must be 30..900 seconds")
        value, now, identity = action.model_dump(), time.time(), str(uuid.uuid4())
        with self.tx() as db:
            self.require_running(db)
            row = db.execute(
                "SELECT * FROM devices WHERE id=? AND role='worker' AND revoked=0",
                (action.device_id,),
            ).fetchone()
            if row is None or action.capability not in json.loads(row["capabilities"]):
                raise PermissionError("Device does not grant that capability")
            db.execute(
                "INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    identity,
                    canonical(value).decode(),
                    digest(value),
                    "awaiting_approval",
                    now,
                    now + ttl,
                    None,
                    None,
                    None,
                    controller,
                ),
            )
            self.audit(db, "task_proposed", identity, digest(value))
            db.execute(
                "INSERT INTO notifications(id,at,kind) VALUES(?,?,?)",
                (identity, now, "approval_required"),
            )
        return {
            "task_id": identity,
            "state": "awaiting_approval",
            "action_digest": digest(value),
            "action": value,
        }

    def tasks(self, identity: str | None = None) -> list[dict[str, Any]]:
        with self.tx() as db:
            now = time.time()
            db.execute(
                (
                    "UPDATE tasks SET state='expired' WHERE state IN ('awaiting_approv"
                    "al','ready') AND expires<=?"
                ),
                (now,),
            )
            db.execute(
                (
                    "UPDATE tasks SET state='outcome_unknown' WHERE state IN ('dispatc"
                    "hed','running','cancel_requested') AND lease_until<=?"
                ),
                (now,),
            )
            rows = db.execute(
                "SELECT * FROM tasks WHERE (? IS NULL OR id=?) ORDER BY created DESC LIMIT 100",
                (identity, identity),
            ).fetchall()
            return [
                {
                    **dict(r),
                    "action": json.loads(r["action"]),
                    "result": json.loads(r["result"]) if r["result"] else None,
                }
                for r in rows
            ]

    def approve(self, identity: str, expected_digest: str, controller: str) -> None:
        with self.tx() as db:
            self.require_running(db)
            row = db.execute("SELECT * FROM tasks WHERE id=?", (identity,)).fetchone()
            if row is None or row["state"] != "awaiting_approval" or row["expires"] <= time.time():
                raise ValueError("Task is absent, expired, or already handled")
            if not secrets.compare_digest(row["digest"], expected_digest):
                raise ValueError("Exact-action digest does not match")
            db.execute(
                "UPDATE tasks SET state='ready',approved_at=? WHERE id=?", (time.time(), identity)
            )
            self.audit(db, "task_approved", identity, controller + ":" + expected_digest)

    def cancel(self, identity: str) -> None:
        with self.tx() as db:
            db.execute(
                (
                    "UPDATE tasks SET state=CASE WHEN state IN ('awaiting_approval','r"
                    "eady') THEN 'cancelled' ELSE 'cancel_requested' END WHERE id=? AN"
                    "D state IN ('awaiting_approval','ready','dispatched','running')"
                ),
                (identity,),
            )
            self.audit(db, "task_cancel_requested", identity)

    def claim(self, device: str, signer: CommandSigner) -> dict[str, Any] | None:
        with self.tx() as db:
            self.require_running(db)
            if not db.execute(
                "SELECT id FROM devices WHERE id=? AND revoked=0 AND role='worker'", (device,)
            ).fetchone():
                raise PermissionError("Worker was revoked")
            now = time.time()
            active = db.execute(
                "SELECT action,lease_until FROM tasks WHERE state IN ('dispatched'"
                ",'running','cancel_requested','outcome_unknown') AND result IS NU"
                "LL"
            ).fetchall()
            for outstanding in active:
                if json.loads(outstanding["action"])["device_id"] == device:
                    # Never overlap an uncertain action with another device action.
                    # The owner must cancel/reconcile it before sending a new request.
                    return None
            # No automatically retried side effects. A lost dispatched job becomes uncertain.
            rows = db.execute(
                "SELECT * FROM tasks WHERE state='ready' AND expires>? ORDER BY created", (now,)
            ).fetchall()
            for row in rows:
                action = json.loads(row["action"])
                if action["device_id"] != device:
                    continue
                envelope = signer.sign(
                    {
                        "protocol": 1,
                        "task_id": row["id"],
                        "device_id": device,
                        "action": action,
                        "action_digest": row["digest"],
                        "issued_at": now,
                        "expires_at": min(now + 90, row["expires"]),
                        "nonce": secrets.token_hex(16),
                    }
                )
                db.execute(
                    "UPDATE tasks SET state='dispatched',lease_until=? WHERE id=?",
                    (now + 120, row["id"]),
                )
                self.audit(db, "task_dispatched", row["id"], row["digest"])
                return envelope
        return None

    def start(self, identity: str, device: str, expected_digest: str) -> None:
        with self.tx() as db:
            self.require_running(db)
            if not db.execute(
                "SELECT id FROM devices WHERE id=? AND revoked=0 AND role='worker'", (device,)
            ).fetchone():
                raise PermissionError("Worker was revoked")
            row = db.execute("SELECT * FROM tasks WHERE id=?", (identity,)).fetchone()
            if (
                row is None
                or row["state"] != "dispatched"
                or row["expires"] <= time.time()
                or row["lease_until"] <= time.time()
                or json.loads(row["action"])["device_id"] != device
                or row["digest"] != expected_digest
            ):
                raise PermissionError("Task no longer authorised")
            db.execute("UPDATE tasks SET state='running' WHERE id=?", (identity,))
            self.audit(db, "task_started", identity, device)

    def finish(self, identity: str, device: str, result: dict[str, Any]) -> None:
        if (
            not isinstance(result, dict)
            or len(canonical(result)) > 65536
            or result.get("status") not in {"succeeded", "failed", "outcome_unknown"}
        ):
            raise ValueError("Invalid or oversized task result")
        with self.tx() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (identity,)).fetchone()
            if row is None or json.loads(row["action"])["device_id"] != device:
                raise PermissionError("Wrong task owner")
            if row["result"]:
                if row["result"] == canonical(result).decode():
                    return
                raise ValueError("Conflicting result cannot overwrite execution evidence")
            if row["state"] not in {"running", "cancel_requested", "outcome_unknown"}:
                raise ValueError("Task is not running")
            db.execute(
                "UPDATE tasks SET state=?,result=? WHERE id=?",
                (result["status"], canonical(result).decode(), identity),
            )
            self.audit(db, "task_completed", identity, result["status"])
            db.execute(
                "INSERT OR REPLACE INTO notifications(id,at,kind) VALUES(?,?,?)",
                (identity, time.time(), "task_result"),
            )

    def reserve(self, category: str, amount: float, limit: float) -> str:
        import datetime

        if category not in {"text", "voice"} or not 0 < amount <= 9000 or not 0 < limit <= 9000:
            raise ValueError("Invalid quota reservation")
        day = datetime.datetime.now(datetime.UTC).date().isoformat()
        identity = str(uuid.uuid4())
        with self.tx() as db:
            used = db.execute(
                "SELECT used FROM budgets WHERE day=? AND category=?", (day, category)
            ).fetchone()
            total = db.execute(
                "SELECT COALESCE(SUM(used),0) FROM budgets WHERE day=?", (day,)
            ).fetchone()[0]
            if (used[0] if used else 0) + amount > limit or total + amount > 9000:
                raise ValueError("Daily free inference budget exhausted; no paid fallback")
            db.execute(
                (
                    "INSERT INTO budgets VALUES(?,?,?) ON CONFLICT(day,category) DO UP"
                    "DATE SET used=used+excluded.used"
                ),
                (day, category, amount),
            )
            db.execute(
                "INSERT INTO reservations VALUES(?,?,?,?,0)", (identity, day, category, amount)
            )
        return identity

    def settle(self, reservation: str, actual: float) -> None:
        if actual < 0 or actual != actual or actual == float("inf"):
            raise ValueError("Invalid measured usage")
        with self.tx() as db:
            row = db.execute(
                "SELECT * FROM reservations WHERE id=? AND settled=0", (reservation,)
            ).fetchone()
            if row is None:
                return
            db.execute(
                "UPDATE budgets SET used=MAX(0,used+?) WHERE day=? AND category=?",
                (actual - row["amount"], row["day"], row["category"]),
            )
            db.execute("UPDATE reservations SET settled=1 WHERE id=?", (reservation,))

    def usage(self) -> list[dict[str, Any]]:
        with self.tx() as db:
            return [dict(r) for r in db.execute("SELECT * FROM budgets ORDER BY day DESC LIMIT 14")]
