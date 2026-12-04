import tempfile
import unittest
from pathlib import Path
from workspace import WorkspaceStore
from chat import ChatError

class WorkItemTests(unittest.TestCase):
    def test_lifecycle_isolation_and_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"chat.db"
            store=WorkspaceStore(path)
            ident=store.work_add("a","Research","Find sources","research")
            self.assertEqual(store.work_list("a")[0]["status"],"queued")
            self.assertEqual(store.work_list("b"),[])
            with self.assertRaises(ChatError):store.work_get("b",ident)
            with self.assertRaises(ChatError):store.work_begin("b",ident,store.create("b"))
            chat=store.create("a")
            store.work_begin("a",ident,chat)
            self.assertEqual(store.work_get("a",ident)["chat_id"],chat)
            with self.assertRaises(ChatError):store.work_remove("a",ident)
            store.work_finish("b",ident,"complete")
            self.assertEqual(store.work_get("a",ident)["status"],"running")
            store.db.close()
            store=WorkspaceStore(path)
            self.assertEqual(store.work_get("a",ident)["status"],"stopped")
            store.work_begin("a",ident,chat)
            store.work_finish("a",ident,"complete")
            self.assertEqual(store.work_get("a",ident)["status"],"complete")
            store.work_remove("a",ident)
            self.assertEqual(store.work_list("a"),[])
            self.assertEqual(store.list("a")[0]["id"],chat)
            store.db.close()
