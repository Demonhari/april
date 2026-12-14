"""Local composer, request context review, and revision-bound memory timeline."""
from chat import ChatError
from assistant_quality import request_contract
from composer_predictions import predict_completions, predict_after_reply
from conversation_context import retrieval_query


class IntelligenceExperienceMixin:
    def _experience_preferences(self, owner):
        with self.store.lock, self.store.db:
            self.store.db.execute("""CREATE TABLE IF NOT EXISTS intelligence_preferences(
                owner TEXT PRIMARY KEY, composer_predictions INTEGER NOT NULL DEFAULT 0,
                revision INTEGER NOT NULL DEFAULT 1)""")
            row = self.store.db.execute("SELECT composer_predictions,revision FROM intelligence_preferences WHERE owner=?", (owner,)).fetchone()
            return {"composer_predictions": bool(row["composer_predictions"]) if row else False,
                    "revision": row["revision"] if row else 0}

    def get_intelligence_preferences(self):
        return self._action(lambda: self._experience_preferences(self._require()), allow_during_work=True)

    def set_composer_predictions(self, enabled, expected_revision):
        def action():
            owner = self._require()
            if type(enabled) is not bool or type(expected_revision) is not int:
                raise ChatError("Choose whether to use local composer predictions.")
            with self.store.lock, self.store.db:
                current = self._experience_preferences(owner)
                if current["revision"] != expected_revision:
                    raise ChatError("The prediction preference changed. Reload it before saving.")
                self.store.db.execute("""INSERT INTO intelligence_preferences(owner,composer_predictions,revision) VALUES(?,?,1)
                    ON CONFLICT(owner) DO UPDATE SET composer_predictions=excluded.composer_predictions,revision=intelligence_preferences.revision+1""",
                    (owner, int(enabled)))
                return {"composer_predictions": enabled, "revision": expected_revision + 1}
        return self._action(action, allow_during_work=True)

    @staticmethod
    def _experience_rows(store, owner, chat_id):
        with store.lock:
            store._require(owner, chat_id)
            # One extra row makes the resolver's 80-row coverage limit honest.
            return list(reversed([dict(row) for row in store.db.execute(
                "SELECT id,role,status,substr(body,1,6000) AS body FROM messages WHERE chat_id=? AND role='user' AND status='complete' ORDER BY id DESC LIMIT 81",
                (chat_id,))]))

    def predict_composer(self, chat_id, text):
        def action():
            owner = self._require()
            enabled = self._experience_preferences(owner)["composer_predictions"]
            selected = self._chat_store(owner, chat_id) if chat_id is not None else None
            rows = self._experience_rows(selected, owner, chat_id) if selected is not None and enabled else []
            return predict_completions(text, rows, enabled=enabled)
        return self._action(action, allow_during_work=True)

    def predict_next_message(self, chat_id, message_id):
        """Never read a different turn or an incomplete response as the source."""
        def action():
            owner = self._require()
            if (not isinstance(chat_id, str) or not chat_id or type(message_id) is not int
                    or getattr(self, "_private_view_chat", None)
                    or not self._experience_preferences(owner)["composer_predictions"]
                    or self._chat_store(owner, chat_id) is not self.store):
                return None
            with self.store.lock:
                if self.store._require(owner, chat_id)["archived"]:
                    return None
                rows = self.store.db.execute("""
                    SELECT id,role,status,substr(body,1,12001) AS body
                    FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT 2""", (chat_id,)).fetchall()
                if (len(rows) != 2 or rows[0]["id"] != message_id or rows[0]["role"] != "assistant"
                        or rows[1]["role"] != "user" or any(r["status"] != "complete" for r in rows)):
                    return None
                draft = predict_after_reply(rows[1]["body"], rows[0]["body"])
            if draft:
                return {"message_id": message_id, "text": draft, "local_only": True, "grants_changed": False}
            return None
        return self._action(action, allow_during_work=True)

    def inspect_request_context(self, chat_id, text):
        def action():
            owner = self._require()
            if not isinstance(text, str) or len(text) > 16000:
                raise ChatError("Preview a request of at most 16,000 characters.")
            selected = self._chat_store(owner, chat_id) if chat_id is not None else None
            rows = self._experience_rows(selected, owner, chat_id) if selected is not None else []
            context = retrieval_query(text, rows)
            history = context["sources"]
            memory = None
            if selected is not None:
                with selected.lock:
                    project = selected._require(owner, chat_id)["project"]
                    memory = selected.memory_context_details(owner, context["query"], project)
            return {"request": request_contract(text), "followup": context, "history": history,
                    "memory": memory, "local_only": True, "grants_changed": False,
                    "note": "This local preview explains request extraction, current-chat continuity and reviewed memory relevance. It does not score the model or prove response correctness; project files and remote sources are not fetched."}
        return self._action(action, allow_during_work=True)

    def get_memory_timeline(self, ident=None, before=None):
        return self._action(lambda: self.store.memory_timeline(self._require(), ident, before=before), allow_during_work=True)

    def restore_memory_revision(self, ident, event_id, expected_revision):
        def action():
            from memory_history import restore_revision
            return restore_revision(self.store, self._require(), ident, event_id, expected_revision)
        return self._action(action)
