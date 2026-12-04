"""Native bridge methods for reviewed memory, work prerequisites and monitors."""
from chat import ChatError


class MemoryWorkCapabilitiesMixin:
    def _memory_work_state(self):
        if not self.owner:
            return {"memory": {"auto": False, "active": 0, "suggested": 0}, "work_ready": [], "monitor_events": []}
        with self.store.lock:
            counts = {r["state"]: r["count"] for r in self.store.db.execute(
                "SELECT state,count(*) AS count FROM memories WHERE owner=? GROUP BY state", (self.owner,))}
        return {"memory": {"auto": self.store.settings(self.owner).get("auto_memory", False),
                           "active": counts.get("active", 0), "suggested": counts.get("suggested", 0)},
                "work_ready": self.store.work_plan(self.owner)["ready"],
                "monitor_events": self.schedules.monitor_events(self.owner)[:12]}

    def memory_state(self):
        def action():
            owner = self._require()
            return {"auto": self.store.settings(owner).get("auto_memory", False),
                    "records": self.store.memory_list(owner), "limit": 300,
                    "method": "Conservative local extraction from explicit user preferences; suggestions require review."}
        return self._action(action)

    def set_auto_memory(self, enabled):
        def action():
            owner = self._require()
            if not isinstance(enabled, bool):
                raise ChatError("Choose whether to suggest memories automatically.")
            settings = self.store.settings(owner)
            self.store.save_settings(owner, {**settings, "auto_memory": enabled})
            return True
        return self._action(action)

    def save_memory(self, key, content, category="fact", ident=None, expected_revision=None, replace_conflicts=False):
        return self._action(lambda: self.store.memory_save(self._require(), key, content, category,
                                                           ident, expected_revision, replace_conflicts))

    def review_memory(self, ident, decision, revision, replace_conflicts=False):
        return self._action(lambda: self.store.memory_review(self._require(), ident, decision,
                                                             revision, replace_conflicts))

    def get_conversation_summary(self, chat_id, refresh=False):
        def action():
            owner = self._require()
            if not isinstance(refresh, bool):
                raise ChatError("Invalid summary refresh choice.")
            store = self._chat_store(owner, chat_id)
            return store.conversation_summary(owner, chat_id, refresh)
        return self._action(action)

    def set_work_dependencies(self, ident, depends_on):
        return self._action(lambda: self.store.work_set_dependencies(self._require(), ident, depends_on))

    def get_work_plan(self):
        return self._action(lambda: self.store.work_plan(self._require()))

    def get_resume_plan(self, chat_id):
        def action():
            owner = self._require()
            store = self._chat_store(owner, chat_id)
            ledger = self.temporary_ledger if store is self.temporary else self.ledger
            return ledger.resume_plan(owner, chat_id)
        return self._action(action)

    def resume_ready_work(self, model, options):
        # Reuse the existing reviewed per-task execution entry point and limits.
        with self.guard:
            if self.busy:
                return {"error": "Another action is running."}
            try:
                owner = self._require()
                ready = self.store.work_plan(owner)["ready"]
                if not ready:
                    raise ChatError("No task is ready. Review completed prerequisites or add a task.")
            except ChatError as exc:
                return {"error": str(exc)}
            return self.run_work_item(ready[0], model, options)

    def configure_monitor(self, schedule_id, mode="change", match_text=""):
        return self._action(lambda: self.schedules.configure_monitor(self._require(), schedule_id, mode, match_text))

    def monitor_events(self, schedule_id=None):
        return self._action(lambda: self.schedules.monitor_events(self._require(), schedule_id))
