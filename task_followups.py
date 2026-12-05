"""Durable, account-scoped input for a running task.

Queued text is never a permission grant. The worker consumes it at a model/tool
boundary, preserves its previous partial answer as stopped, and opens a new
assistant message. Pending input survives a crash without starting paid work.
"""
import asyncio
import threading
import time
import uuid

from chat import ChatError
from execution import ExecutionError


class FollowupQueue:
    def __init__(self, store):
        self.store = store
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS task_followups(
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, chat_id TEXT NOT NULL
                REFERENCES chats(id) ON DELETE CASCADE, run_id TEXT NOT NULL,
                body TEXT NOT NULL, created REAL NOT NULL, status TEXT NOT NULL,
                forwarded INTEGER NOT NULL DEFAULT 0)""")

    def list(self, owner, chat_id, run_id=None):
        with self.store.lock:
            self.store._require(owner, chat_id)
            where, args = "owner=? AND chat_id=? AND status='pending'", [owner, chat_id]
            if run_id is not None:
                where += " AND run_id=?"; args.append(run_id)
            return [dict(row) for row in self.store.db.execute(
                "SELECT id,body,created,run_id,forwarded FROM task_followups WHERE " + where + " ORDER BY rowid", args)]

    def add(self, owner, chat_id, run_id, text):
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 8000 or "\x00" in text:
            raise ChatError("Enter a follow-up of one to 8,000 characters.")
        with self.store.lock, self.store.db:
            pending = self.list(owner, chat_id)
            if len(pending) >= 12 or sum(len(row["body"]) for row in pending) + len(text) > 64000:
                raise ChatError("Twelve follow-ups or 64,000 queued characters are already waiting. Review them first.")
            ident = uuid.uuid4().hex
            self.store.db.execute("INSERT INTO task_followups VALUES(?,?,?,?,?,?,?,0)",
                (ident, owner, chat_id, run_id, text.strip(), time.time(), "pending"))
            return ident

    def mark_forwarding(self, owner, ident):
        """Record possible delivery before any asynchronous runtime request."""
        with self.store.lock, self.store.db:
            return self.store.db.execute("UPDATE task_followups SET forwarded=2 WHERE owner=? AND id=? AND status='pending' AND forwarded=0",
                (owner, ident)).rowcount == 1

    def mark_forwarded(self, owner, ident):
        with self.store.lock, self.store.db:
            # The outer worker may consume an attempted delivery before its
            # acknowledgement. Its copy already carries 2 (uncertain), while
            # this durable receipt can still record the later confirmation.
            self.store.db.execute("UPDATE task_followups SET forwarded=1 WHERE owner=? AND id=? AND status IN ('pending','applied') AND forwarded=2", (owner, ident))

    def discard(self, owner, chat_id, ident):
        with self.store.lock, self.store.db:
            self.store._require(owner, chat_id)
            return self.store.db.execute("UPDATE task_followups SET status='discarded' WHERE owner=? AND chat_id=? AND id=? AND status='pending'",
                (owner, chat_id, ident)).rowcount == 1

    def apply(self, owner, chat_id, run_id, message_id, partial):
        """Commit the new input and answer slot together, or leave all pending."""
        message_ids = []
        with self.store.lock, self.store.db:
            rows = self.list(owner, chat_id, run_id)
            if not rows:
                return message_id, []
            result = self.store.db.execute("UPDATE messages SET body=?,status='stopped' WHERE id=? AND chat_id=? AND role='assistant' AND status='streaming'",
                (partial, message_id, chat_id))
            if result.rowcount != 1:
                raise ChatError("The running answer changed. Pending follow-ups remain available for review.")
            for row in rows:
                cursor = self.store.db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?,?,?,'complete')", (chat_id, "user", row["body"]))
                message_ids.append(cursor.lastrowid)
                self.store.db.execute("UPDATE task_followups SET status='applied' WHERE id=? AND owner=?", (row["id"], owner))
            mid = self.store.db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?, 'assistant', '', 'streaming')", (chat_id,)).lastrowid
            self.store.db.execute("UPDATE chats SET updated=? WHERE id=?", (time.time(), chat_id))
            # Applied text lives in normal conversation history. Bound auxiliary
            # receipts without ever deleting pending input or conversation data.
            self.store.db.execute("DELETE FROM task_followups WHERE owner=? AND status!='pending' AND id NOT IN (SELECT id FROM task_followups WHERE owner=? ORDER BY created DESC LIMIT 100)", (owner, owner))
        # Memory helpers own their transactions. Running one inside the history
        # transaction would commit a half-applied queue on a later failure.
        # The source messages are durable even if optional extraction fails.
        for message in message_ids:
            try:
                self.store.memory_extract(owner, chat_id, message)
            except Exception:
                pass
        return mid, rows


class FollowupCapabilitiesMixin:
    def _followups_for(self, store):
        queues = getattr(self, "_task_followup_queues", None)
        if queues is None:
            queues = self._task_followup_queues = {}
        if store not in queues:
            queues[store] = FollowupQueue(store)
        return queues[store]

    def send_followup(self, chat_id, text):
        with self.guard:
            try:
                owner = self._require()
                selected = self._chat_store(owner, chat_id)
                rows = self.tasks.active(owner, chat_id)
                if not rows or rows[0].cancelled or not rows[0].accepting_input:
                    raise ChatError("This task is finishing or stopped. Send your text as a new message.")
                if self.pending_files or self.pending_workspace:
                    raise ChatError("Running-task follow-ups use text. Send new attachments in the next turn.")
                running = rows[0]
                queue = self._followups_for(selected)
                ident = queue.add(owner, chat_id, running.id, text)
                # A coding tool may stay active for minutes. Forward the same
                # instruction to its current turn; the outer agent still gets
                # the durable input and knows it must inspect, not replay, work.
                target = None
                if "execute" in running.resources:
                    try:
                        target = self.execution.steering_target(owner)
                    except ExecutionError:
                        pass  # The durable outer input remains available.
                if target is not None and queue.mark_forwarding(owner, ident):
                    def forward():
                        try:
                            with self.guard:
                                if self.owner != owner or running.cancelled or running not in self.tasks.active(owner, chat_id):
                                    return
                            if asyncio.run(self.execution.steer(owner, text, expected=target)):
                                queue.mark_forwarded(owner, ident)
                        except Exception:
                            # A timeout may still mean delivery. Preserve 2 so
                            # the outer worker inspects state before acting;
                            # automatic steering is never retried.
                            pass
                    try:
                        threading.Thread(target=forward, daemon=True).start()
                    except RuntimeError:
                        pass  # Keep the queued input and conservative receipt.
                return {"value": {"id": ident, "queued": True, "note": "Queued for the next task step. Current tool permissions stay the same."}}
            except ChatError as exc:
                return {"error": str(exc)}

    def task_followups(self, chat_id):
        with self.guard:
            try:
                owner = self._require()
                selected = self._chat_store(owner, chat_id)
                return {"value": self._followups_for(selected).list(owner, chat_id)}
            except ChatError as exc:
                return {"error": str(exc)}

    def discard_followup(self, chat_id, ident):
        with self.guard:
            try:
                owner = self._require()
                selected = self._chat_store(owner, chat_id)
                return {"value": self._followups_for(selected).discard(owner, chat_id, ident)}
            except ChatError as exc:
                return {"error": str(exc)}

    def task_progress(self, chat_id):
        """A status check never interrupts inference or spends model usage."""
        with self.guard:
            try:
                owner = self._require()
                selected = self._chat_store(owner, chat_id)
                return {"value": {"task": self.tasks.view(owner, chat_id),
                    "queued": self._followups_for(selected).list(owner, chat_id),
                    "evidence": self._ledger_for(selected).detail(owner, chat_id)}}
            except ChatError as exc:
                return {"error": str(exc)}
