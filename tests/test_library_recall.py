import tempfile
import unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from workspace import WorkspaceStore
from attachments import prepare_file
from chat import ChatError

class LocalLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=WorkspaceStore(Path(self.tmp.name)/"chat.db")
    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()
    def test_library_isolation_and_reuse(self):
        path=Path(self.tmp.name)/"report.txt"
        path.write_text("Example source")
        row=prepare_file(path)
        ident=self.store.library_add("a",[row])[0]
        self.assertEqual(self.store.library_list("a")[0]["name"],"report.txt")
        self.assertEqual(self.store.library_list("b"),[])
        with self.assertRaises(ChatError):self.store.library_file("b",ident)
        with self.assertRaises(ChatError):self.store.library_delete("b",ident)
        chat=self.store.create("a")
        mid,p,_=self.store.begin_turn("a",chat,"Read",[self.store.library_file("a",ident)])
        self.assertIn("Example source",p[-1]["content"][1]["text"])
        self.store.library_delete("a",ident)
        self.assertEqual(self.store.library_list("a"),[])
        self.assertEqual(self.store.display_messages("a",chat)[0]["attachments"][0]["name"],"report.txt")
        self.assertTrue(path.exists())
    def test_recurring_reminder_rolls_forward(self):
        when=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
        ident=self.store.add_reminder("a","Daily",when,1)
        due=self.store.reminders("a")[0]["due"]
        self.store.finish_reminder("b",ident)
        self.assertEqual(self.store.reminders("a")[0]["due"],due)
        self.store.finish_reminder("a",ident)
        self.assertEqual(self.store.reminders("a")[0]["due"],due+86400)
        self.assertEqual(self.store.reminders("a")[0]["done"],0)
        with self.assertRaises(ChatError):self.store.add_reminder("a","Invalid",when,2)
    def test_compaction_retains_exact_excerpt(self):
        rows=[{"id":1,"status":"complete","role":"user","body":"Original decision"},
              {"id":2,"status":"complete","role":"assistant","body":"A useful explanation"},
              {"id":3,"status":"complete","role":"user","body":"New question"}]
        with patch("workspace.CONTEXT_CHARS",15):
            prompt,dropped=self.store._prompt(rows)
        self.assertTrue(dropped)
        self.assertIn("Original decision",prompt[0]["content"])
        self.assertIn("New question",prompt[0]["content"])
