import json
import os
import tempfile
import unittest
from pathlib import Path
from workspace_files import snapshot_folder, dispatch_workspace, WorkspaceError

def call(name,args):
    return {"namespace":"workspace","name":name,"arguments":json.dumps(args)}

@unittest.skipUnless(hasattr(os,"O_NOFOLLOW"),"requires secure Unix folder API")
class FolderTests(unittest.TestCase):
    def test_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"project"
            root.mkdir()
            (root/"src").mkdir()
            (root/"src"/"app.py").write_text("first\nhello world\nthird")
            (root/".env").write_text("secret")
            (root/"credentials.json").write_text("secret")
            outside=Path(tmp)/"outside.txt"
            outside.write_text("private")
            (root/"link.txt").symlink_to(outside)
            (root/"linked").symlink_to(Path(tmp),target_is_directory=True)
            s=snapshot_folder(root)
            self.assertEqual(dispatch_workspace(s,call("list_files",{}))["files"],["src/app.py"])
            self.assertEqual(dispatch_workspace(s,call("read_file",{"path":"src/app.py","start":2,"end":2}))["text"],"hello world")
            self.assertEqual(dispatch_workspace(s,call("search_files",{"query":"hello"}))["matches"][0]["line"],2)
            self.assertIn("error",dispatch_workspace(s,call("read_file",{"path":"../outside.txt","start":1,"end":2})))
            self.assertIn("error",dispatch_workspace(None,call("list_files",{})))
            self.assertIn("error",dispatch_workspace(s,call("write_file",{})))
    def test_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(WorkspaceError):snapshot_folder(tmp)
