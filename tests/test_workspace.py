import tempfile
import unittest
from pathlib import Path
import zipfile
import json
import httpx
from workspace import WorkspaceStore
from chat import ChatError, stream
from attachments import prepare_file, AttachmentError

class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)
        self.store=WorkspaceStore(self.path/"chat.db")
    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()
    def test_search_projects_branch_archive_isolation(self):
        self.store.save_project("a","Work","Project context")
        chat=self.store.create("a","Work")
        mid,prompt,dropped=self.store.begin_turn("a",chat,"A unique phrase")
        self.store.save("a",chat,mid,"Detailed answer","complete")
        self.assertEqual(self.store.list("a","detailed")[0]["id"],chat)
        self.assertEqual(self.store.list("b","detailed"),[])
        rows=self.store.messages("a",chat)
        branch=self.store.fork("a",chat,rows[0]["id"],"Edited")
        self.assertEqual(self.store.messages("a",chat)[0]["body"],"A unique phrase")
        _,p,_=self.store.begin_turn("a",branch,continue_user=True)
        self.assertEqual(p[-1]["content"],"Edited")
        self.store.archive("a",chat,True)
        self.assertEqual(next(row["archived"] for row in self.store.list("a","unique") if row["id"]==chat),1)
        with self.assertRaises(ChatError):
            self.store.fork("b",chat,rows[0]["id"])
    def test_preferences_and_recall(self):
        prefs={"instructions":"Be concise","memory":"My project is April","recall":True,"theme":"dark"}
        self.store.save_settings("a",prefs)
        old=self.store.create("a")
        mid,_,_=self.store.begin_turn("a",old,"deployment issue")
        self.store.save("a",old,mid,"solved","complete")
        new=self.store.create("a")
        context=self.store.personalization("a",new,"deployment")
        self.assertIn("Be concise",context)
        self.assertIn("deployment issue",context)
        self.assertNotIn("Be concise",self.store.personalization("b",self.store.create("b"),"deployment"))
    def test_attachment_and_retry(self):
        file=self.path/"note.txt"
        file.write_text("hello data")
        prepared=prepare_file(file)
        chat=self.store.create("a")
        mid,p,_=self.store.begin_turn("a",chat,"Read this",[prepared])
        self.assertEqual(p[-1]["content"][0]["text"],"Read this")
        self.assertIn("hello data",p[-1]["content"][1]["text"])
        self.assertEqual(self.store.display_messages("a",chat)[0]["attachments"][0]["name"],"note.txt")
        self.store.save("a",chat,mid,"answer","complete")
        _,retry,_=self.store.begin_turn("a",chat)
        self.assertEqual(retry,p)
    def test_archive_never_extracts(self):
        path=self.path/"sample.zip"
        with zipfile.ZipFile(path,"w") as z:
            z.writestr("readme.md","safe")
            z.writestr("../outside.txt","not allowed")
        part=prepare_file(path)["part"]["text"]
        self.assertIn("safe",part)
        self.assertNotIn("not allowed",part)
        self.assertFalse((self.path.parent/"outside.txt").exists())

class ProviderOptions(unittest.IsolatedAsyncioTestCase):
    async def test_search_and_effort(self):
        class Account:
            async def access_token(self):return "test"
        def handler(request):
            body=json.loads(request.content)
            self.assertEqual(body["tools"],[{"type":"web_search"}])
            self.assertEqual(body["reasoning"],{"effort":"high"})
            events=[{"type":"response.output_text.delta","delta":"Found"},
                    {"type":"response.output_item.done","item":{"type":"message","content":[{"type":"output_text","text":"Found","annotations":[{"type":"url_citation","url":"https://example.com/a","title":"Source"}]}]}},
                    {"type":"response.completed"}]
            return httpx.Response(200,headers={"content-type":"text/event-stream"},
                content="".join("data: "+json.dumps(e)+"\n\n" for e in events).encode())
        parts=[]
        await stream(Account(),"model",[{"role":"user","content":"Search"}],parts.append,httpx.MockTransport(handler),{"web":True,"effort":"high"})
        self.assertIn("https://example.com/a","".join(parts))
