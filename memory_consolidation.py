"""Exact-source consolidation previews with one-use native review.

No model or similarity score chooses a correction. The owner chooses the keeper
and approves an immutable proposal; the original source revisions are retained
by MemoryStoreMixin.memory_reconcile.
"""
import hashlib
import json
import time
import uuid

from chat import ChatError
from memory_language import canonical_memory_key
from memory_selection import provenance


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


class MemoryConsolidationReviews:
    def __init__(self, store):
        self.store = store
        self.pending = {}

    def _sources(self, owner, revisions):
        rows = self.store._reviewed_memory_rows(owner, revisions)
        bindings, sources = [], []
        for row in rows:
            message = None
            if row["source_message"] is not None and row["source_chat"]:
                message = self.store.db.execute("""SELECT m.role,m.status,m.body FROM messages m
                    JOIN chats c ON c.id=m.chat_id WHERE c.owner=? AND m.chat_id=? AND m.id=?""",
                    (owner, row["source_chat"], row["source_message"])).fetchone()
            bindings.append({"memory": row, "source_message": _digest(dict(message)) if message else None})
            sources.append({"id": row["id"], "revision": row["revision"], "key": row["memory_key"],
                "content": row["content"], "state": row["state"], "source_quote": row["source_quote"],
                "provenance": provenance(row), "source_available": message is not None,
                "quote_in_source": bool(message and message["role"] == "user" and message["status"] == "complete"
                                        and row["source_quote"] and row["source_quote"] in message["body"])})
        return rows, sources, _digest(bindings)

    def prepare(self, owner, revisions, keep_id, relation="consolidates"):
        if relation not in {"consolidates", "corrects"} or not isinstance(keep_id, str):
            raise ChatError("Choose exact-source consolidation or your selected correction.")
        with self.store.lock:
            rows, _, _ = self._sources(owner, revisions)
            if keep_id not in {row["id"] for row in rows}:
                raise ChatError("Choose one of the selected memories as the keeper.")
            rows.sort(key=lambda row: row["id"] != keep_id)
            expected = [{"id": row["id"], "revision": row["revision"]} for row in rows]
            rows, sources, binding = self._sources(owner, expected)
            target = rows[0]
            if relation == "consolidates":
                keys = {}
                for row in rows:
                    keys.setdefault(canonical_memory_key(row["memory_key"]), set()).add(row["content"])
                if any(len(values) > 1 for values in keys.values()):
                    raise ChatError("Different statements share a memory key. Choose the correction to keep, or write your own reviewed wording below.")
            parts, offsets, cursor = [], {}, 0
            included = rows if relation == "consolidates" else [target]
            for row in included:
                content = row["content"]
                if content not in offsets:
                    if parts:
                        cursor += 2
                    offsets[content] = (cursor, cursor + len(content))
                    parts.append(content)
                    cursor += len(content)
            content = "\n\n".join(parts)
            if len(content) > 2000:
                raise ChatError("The exact source wording exceeds one memory's 2,000-character limit. Select fewer records or review your own shorter wording.")
            for source in sources:
                source["output_span"] = list(offsets[source["content"]]) if source["content"] in offsets else None
            expirations = [row["expires_at"] for row in rows if row["expires_at"] is not None]
            proposal = {"key": target["memory_key"], "content": content, "category": target["category"],
                        "relation": relation, "keeper": keep_id, "scope_project": target["scope_project"],
                        "expires_at": min(expirations) if expirations else None,
                        "pinned": any(row["pinned"] for row in rows)}
            review_text = ("Approve this exact memory?\n\n" + json.dumps(proposal, ensure_ascii=False, indent=2)
                + "\n\nSelected source revisions (other records will be superseded):\n"
                + json.dumps(sources, ensure_ascii=False, indent=2)
                + "\n\nOriginal source snapshots are retained. This is your approval of wording, not independent fact verification. Expiration is never extended.")
            if len(review_text) > 18000:
                raise ChatError("This review is too large for one native confirmation. Select fewer memories.")
            now = time.time()
            self.pending = {key: value for key, value in self.pending.items()
                            if value["owner"] == owner and value["expires"] > now}
            while len(self.pending) >= 20:
                self.pending.pop(next(iter(self.pending)))
            ident = uuid.uuid4().hex
            self.pending[ident] = {"owner": owner, "expires": now + 300, "revisions": expected,
                "binding": binding, "proposal": proposal, "review_text": review_text}
            return {"review_id": ident, "expires_at": now + 300, "proposal": dict(proposal), "sources": sources,
                "method": "Exact saved wording only; no paraphrase, inferred fact or automatic correction.",
                "note": "The native confirmation shows the exact result and every source. Changed or expired sources require a new preview."}

    def apply(self, owner, ident, confirm, current_owner):
        if not isinstance(ident, str) or len(ident) > 100:
            raise ChatError("Prepare a memory review first.")
        with self.store.lock:
            review = self.pending.get(ident)
            if not review or review["owner"] != owner or current_owner() != owner:
                raise ChatError("This memory review is unavailable in the current account. Prepare it again.")
            # Consume before opening a native dialog, including decline/error.
            self.pending.pop(ident)
            self._validate(owner, review)
        if confirm("Review memory consolidation", review["review_text"]) is not True:
            return {"approved": False, "note": "Memory was not changed. Prepare a new preview to review again."}
        with self.store.lock, self.store.db:
            if current_owner() != owner:
                raise ChatError("The account changed during memory review. Prepare it again.")
            self._validate(owner, review)
            proposal = review["proposal"]
            result = self.store.memory_reconcile(owner, review["revisions"], proposal["key"],
                proposal["content"], proposal["category"], proposal["relation"])
            return {"approved": True, **result}

    def _validate(self, owner, review):
        if time.time() >= review["expires"]:
            raise ChatError("The memory review expired. Prepare a new preview.")
        _, _, binding = self._sources(owner, review["revisions"])
        if binding != review["binding"]:
            raise ChatError("A memory or its original source changed. Prepare a new preview.")
