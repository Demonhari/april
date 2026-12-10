import unittest

from memory import memory_candidates
from memory_overview import memory_overview
from workspace import WorkspaceStore


class FollowthroughMemoryTests(unittest.TestCase):
    def test_professional_context_is_reviewed_not_active(self):
        store = WorkspaceStore(":memory:")
        self.addCleanup(store.db.close)
        chat = store.create("owner")
        store.save_settings("owner", {**store.settings("owner"), "auto_memory": True})
        store.memory_set_autosave("owner", True)
        statement = "My current project goal is to ship APRIL 3"
        self.assertEqual(memory_candidates(statement), [
            {"key": "current work goal", "content": statement, "category": "project"}])
        self.assertEqual(memory_candidates("I work as a software engineer.")[0]["category"], "fact")
        for bad in ("Translate this:\n" + statement, '"' + statement + '"',
                    "My current project goal is to document my API key",
                    "Do not remember this. " + statement):
            self.assertEqual(memory_candidates(bad), [])
        with store.lock, store.db:
            mid = store.db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?,'user',?,'complete')",
                                   (chat, statement)).lastrowid
        store.memory_extract("owner", chat, mid)
        self.assertEqual(store.memory_list("owner")[0]["state"], "suggested")
        self.assertEqual(store.memory_list("other"), [])

    def test_overview_only_shows_reviewed_nonexpired_entries(self):
        def row(ident, state, **kwargs):
            return {"id": ident, "state": state, "memory_key": ident, "content": ident,
                    "category": "fact", **kwargs}
        value = memory_overview([row("private project", "active", scope_project="project"),
                                 row("pinned", "active", pinned=True),
                                 row("pending", "suggested"), row("expired", "active", expired=True),
                                 row("rejected", "rejected"), row("superseded", "superseded")])
        self.assertEqual((value["active"], value["pending"], value["expired"]), (2, 1, 1))
        self.assertEqual(value["groups"][0]["entries"][0]["id"], "pinned")
        self.assertEqual(value["groups"][1]["project"], "project")
        self.assertNotIn("rejected", str(value))
        self.assertEqual(memory_overview([row(str(i), "active") for i in range(90)])["shown"], 60)
