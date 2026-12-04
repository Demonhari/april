import base64
import json
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
import httpx
from git_changes import validate_change,prepare_change,apply_change,ChangeError,ReviewQueue
from workspace import WorkspaceStore

HEAD="a"*40
TREE="b"*40
BLOB="c"*40
NEWBLOB="d"*40
NEWTREE="e"*40
COMMIT="f"*40
SPEC={"repository":"owner/repo","branch":"main","base_sha":HEAD,"message":"Fix text",
      "files":[{"path":"app.py","body":"print(2)\n"}]}
class ChangeTests(unittest.IsolatedAsyncioTestCase):
    async def test_prepare_only_reads_apply_publishes_new_branch(self):
        requests=[]
        def handler(request):
            requests.append((request.method,request.url.path))
            self.assertEqual(request.url.host,"api.github.com")
            self.assertEqual(request.headers["Authorization"],"Bearer test")
            path=request.url.path
            if "/git/ref/heads/main" in path:return httpx.Response(200,json={"object":{"sha":HEAD}})
            if path.endswith("/git/commits/"+HEAD):return httpx.Response(200,json={"tree":{"sha":TREE}})
            if path.endswith("/git/trees/"+TREE):return httpx.Response(200,json={"tree":[{"path":"app.py","mode":"100644","type":"blob","sha":BLOB}]})
            if path.endswith("/git/blobs/"+BLOB):return httpx.Response(200,json={"encoding":"base64","size":9,"content":base64.b64encode(b"print(1)\n").decode()})
            self.assertEqual(request.method,"POST")
            body=json.loads(request.content)
            if path.endswith("/git/blobs"):return httpx.Response(201,json={"sha":NEWBLOB})
            if path.endswith("/git/trees"):
                self.assertEqual(body["base_tree"],TREE)
                return httpx.Response(201,json={"sha":NEWTREE})
            if path.endswith("/git/commits"):
                self.assertEqual(body["parents"],[HEAD])
                return httpx.Response(201,json={"sha":COMMIT})
            self.assertTrue(path.endswith("/git/refs"))
            self.assertTrue(body["ref"].startswith("refs/heads/april/review-"))
            return httpx.Response(201,json={"ref":body["ref"],"object":{"sha":COMMIT}})
        transport=httpx.MockTransport(handler)
        review=await prepare_change(SPEC,"test",transport)
        self.assertTrue(all(method=="GET" for method,_ in requests))
        self.assertIn("-print(1)",review["diff"])
        self.assertIn("+print(2)",review["diff"])
        queue=ReviewQueue()
        row=queue.add("owner",review)
        with self.assertRaises(ChangeError):queue.take("other",row["id"])
        result=await apply_change(queue.take("owner",row["id"]),"test",transport)
        self.assertEqual(result["commit"],COMMIT)
        with self.assertRaises(ChangeError):queue.take("owner",row["id"])
        self.assertFalse(any(method=="PATCH" for method,_ in requests))
    async def test_moved_base_and_sensitive_paths_rejected(self):
        with self.assertRaisesRegex(ChangeError,"moved"):
            await prepare_change(SPEC,"test",httpx.MockTransport(lambda _:httpx.Response(200,json={"object":{"sha":"0"*40}})))
        for path in (".env",".github/secrets.json","../secret","keys.pem"):
            with self.assertRaises(ChangeError):validate_change({**SPEC,"files":[{"path":path,"body":"hello"}]})
        allowed=validate_change({**SPEC,"files":[{"path":".github/workflows/ci.yml","body":"name: Offline tests\n"}]})
        self.assertEqual(allowed["files"][0]["path"],".github/workflows/ci.yml")

class ReminderTests(unittest.TestCase):
    def test_reminders_are_owner_scoped(self):
        with tempfile.TemporaryDirectory() as folder:
            store=WorkspaceStore(Path(folder)/"test.db")
            when=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
            rid=store.add_reminder("a","Test",when)
            self.assertEqual(store.reminders("b"),[])
            store.finish_reminder("b",rid,True)
            self.assertEqual(store.reminders("a")[0]["done"],0)
            store.finish_reminder("a",rid)
            self.assertEqual(store.reminders("a")[0]["done"],1)
            store.db.close()
