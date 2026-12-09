"""Owner/workspace/source-bound repair starts; no completion is inferred."""
import time
import uuid

from chat import ChatError
from coding_intelligence import failure_signature

MAX_SOURCE_ATTEMPTS = 3


class RepairHistory:
    def __init__(self, store):
        self.store = store
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS coding_repair_attempts(
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, folder TEXT NOT NULL,
                chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                source_digest TEXT NOT NULL, failure_id TEXT NOT NULL,
                signature TEXT NOT NULL, created REAL NOT NULL, status TEXT NOT NULL,
                UNIQUE(owner,folder,source_digest,failure_id))""")

    def _rows(self, owner, folder, source_digest):
        return [dict(row) for row in self.store.db.execute("""SELECT id,chat_id,failure_id,
            signature,created,status FROM coding_repair_attempts
            WHERE owner=? AND folder=? AND source_digest=? ORDER BY created,id""",
            (owner, folder, source_digest))]

    def annotate(self, owner, workspace, analysis):
        folder = str(workspace._require(owner))
        with self.store.lock:
            attempts = self._rows(owner, folder, analysis["source_digest"])
        used = len(attempts)
        failures = []
        for row in analysis["failures"]:
            signature = row.get("signature") or failure_signature(row)
            consumed = any(item["failure_id"] == row["id"] for item in attempts)
            reason = ("This exact failure receipt already started a reviewed repair. Inspect its conversation and fresh command evidence; it cannot be replayed."
                if consumed else "This source snapshot reached its three-start repair budget. Inspect the prior attempts and make a justified source change before another repair."
                if used >= MAX_SOURCE_ATTEMPTS else "A fresh exact receipt and a native review are required for each repair start.")
            failures.append({**row, "signature": signature, "repair": {
                "eligible": not consumed and used < MAX_SOURCE_ATTEMPTS,
                "reason": reason, "receipt_consumed": consumed,
                "signature_attempts": sum(item["signature"] == signature for item in attempts)}})
        return {**analysis, "failures": failures, "repair_history": {
            "used": used, "limit": MAX_SOURCE_ATTEMPTS, "remaining": max(0, MAX_SOURCE_ATTEMPTS - used),
            "attempts": attempts,
            "note": "Starts belong to this account, selected workspace and exact source snapshot. A start record does not establish completion or a successful check. Interrupted or unconfirmed starts remain consumed."}}

    def consume(self, owner, workspace, chat_id, prepared):
        folder = str(workspace._require(owner))
        ident = uuid.uuid4().hex
        # One conditional INSERT owns both the duplicate check and the budget.
        # SQLite serializes this write even with a second database connection.
        with self.store.lock, self.store.db:
            self.store._require(owner, chat_id)
            changed = self.store.db.execute("""INSERT INTO coding_repair_attempts
                (id,owner,folder,chat_id,source_digest,failure_id,signature,created,status)
                SELECT ?,?,?,?,?,?,?,?,? WHERE
                (SELECT COUNT(*) FROM coding_repair_attempts WHERE owner=? AND folder=? AND source_digest=?) < ?
                AND NOT EXISTS(SELECT 1 FROM coding_repair_attempts WHERE owner=? AND folder=? AND source_digest=? AND failure_id=?)""",
                (ident, owner, folder, chat_id, prepared["source_digest"], prepared["failure_id"],
                    prepared["failure_signature"], time.time(), "start_requested",
                    owner, folder, prepared["source_digest"], MAX_SOURCE_ATTEMPTS,
                    owner, folder, prepared["source_digest"], prepared["failure_id"])).rowcount
            if changed != 1:
                raise ChatError("This repair receipt was already consumed or its source reached the three-start budget. Refresh failure evidence and inspect earlier attempts.")
        return ident

    def record_start(self, owner, ident, accepted):
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE coding_repair_attempts SET status=? WHERE id=? AND owner=? AND status='start_requested'",
                ("start_accepted" if accepted is True else "start_unconfirmed", ident, owner))
