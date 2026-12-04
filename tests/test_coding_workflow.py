"""Real offline Git snapshots composed with controlled GitHub responses."""
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import httpx
from chat import ChatError
from code_workspace import CodingWorkspace
from coding_workflow import CodingWorkflow
from git_workspace import capture_source
from git_changes import ChangeError,validate_change
from workspace import WorkspaceStore


@unittest.skipUnless(shutil.which("git"),"Git is unavailable")
class CodingWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.folder=self.root/"project";self.folder.mkdir()
        self.data=self.root/"data";self.data.mkdir()
        self.git("init","-b","main")
        self.git("config","user.email","test@example.invalid")
        self.git("config","user.name","Offline Test")
        (self.folder/"app.py").write_text("print('before')\n")
        (self.folder/".gitignore").write_text("node_modules/\n.venv/\n")
        self.git("add","app.py",".gitignore");self.git("commit","-m","Base")
        self.head=self.git("rev-parse","HEAD").decode().strip()
        self.tree=self.git("rev-parse","HEAD^{tree}").decode().strip()
        self.store=WorkspaceStore(":memory:")
        self.chat=self.store.create("owner")
        self.workspace=CodingWorkspace(self.store,self.data)
        self.workspace.enable("owner",self.folder,lambda _:True)
        self.workflow=CodingWorkflow(self.store,self.data)
        self.requests=[];self.remote_head=self.head;self.published=[];self.blobs={};self.tree_posts=[]
        self.transport=httpx.MockTransport(self.handle)

    def tearDown(self):
        self.workflow.clear();self.store.db.close();self.temp.cleanup()

    def git(self,*args):
        return subprocess.run([shutil.which("git"),*args],cwd=self.folder,capture_output=True,check=True).stdout

    def handle(self,request):
        self.assertEqual(request.url.host,"api.github.com")
        self.requests.append((request.method,request.url.path))
        path=request.url.path
        if request.method=="GET":
            if "/git/ref/heads/" in path:return httpx.Response(200,json={"object":{"sha":self.remote_head}})
            if path.endswith("/git/commits/"+self.head):return httpx.Response(200,json={"tree":{"sha":self.tree}})
            if "/git/trees/" in path:
                sha=path.rsplit("/",1)[1]
                entries=[]
                for line in self.git("ls-tree","-z",sha).split(b"\0"):
                    if not line:continue
                    meta,name=line.split(b"\t",1);mode,kind,blob=meta.decode().split()
                    entries.append({"path":name.decode(),"mode":mode,"type":kind,"sha":blob})
                return httpx.Response(200,json={"tree":entries})
            if "/git/blobs/" in path:
                raw=self.git("cat-file","blob",path.rsplit("/",1)[1])
                return httpx.Response(200,json={"encoding":"base64","size":len(raw),"content":base64.b64encode(raw).decode()})
            self.fail("Unexpected read "+path)
        self.assertEqual(request.method,"POST")
        body=json.loads(request.content)
        if path.endswith("/git/blobs"):
            raw=base64.b64decode(body["content"])
            sha=hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()
            self.blobs[sha]=raw
            return httpx.Response(201,json={"sha":sha})
        if path.endswith("/git/trees"):
            self.tree_posts.append(body)
            return httpx.Response(201,json={"sha":"e"*40})
        if path.endswith("/git/commits"):
            self.assertEqual(body["parents"],[self.head])
            return httpx.Response(201,json={"sha":"f"*40})
        if path.endswith("/git/refs"):
            self.published.append(body)
            return httpx.Response(201,json={"ref":body["ref"],"object":{"sha":body["sha"]}})
        self.fail("Unexpected mutation "+path)

    def command(self,ident,number="one",during=None,code=0):
        item={"id":number,"type":"commandExecution","command":"python -m unittest discover","cwd":str(self.folder)}
        self.workflow.event(ident,{"kind":"tool","phase":"started","thread_id":"thread","item":item})
        if during:during()
        self.workflow.event(ident,{"kind":"tool","phase":"completed","thread_id":"thread","item":{**item,"status":"completed","exitCode":code,"aggregatedOutput":"Ran meaningful tests\nOK"}})

    async def prepare(self):
        return await self.workflow.prepare("owner",self.workspace,"owner/repo","main","Implement behavior","scoped-token",self.chat,self.transport)

    async def test_actual_workspace_and_matching_execution_are_published_together(self):
        (self.folder/"app.py").write_text("print('implemented')\n")
        ticket=self.workflow.begin("owner",self.folder,self.chat)
        self.command(ticket)
        proof=self.workflow.finish(ticket,{"status":"completed"})
        self.assertTrue(proof["commands"][0]["matches_final_source"])
        review=await self.prepare()
        self.assertIn("+print('implemented')",review["diff"])
        self.assertEqual(review["verification"]["successful_commands"],1)
        self.assertTrue(all(method=="GET" for method,_ in self.requests))
        row=self.workflow.take("owner",review["id"])
        result=await self.workflow.publish("owner",self.workspace,row,"scoped-token",self.transport)
        self.assertIn(b"print('implemented')\n",self.blobs.values())
        self.assertEqual(result["verification_binding"]["source_digest"],review["source_digest"])
        self.assertEqual(result["verification_binding"]["published_tree"],"e"*40)
        self.assertEqual(result["base_branch"],"main")
        self.assertFalse(result["tests_run"],"An arbitrary command exit code is not a test certification")
        self.assertTrue(self.published[0]["ref"].startswith("refs/heads/april/review-"))
        self.assertEqual(self.workflow.publication("owner",result["id"])["commit"],"f"*40)
        with self.assertRaises(ChangeError):self.workflow.publication("different",result["id"])
        with self.assertRaises(ChangeError):self.workflow.take("owner",review["id"])

    async def test_later_source_edit_does_not_inherit_earlier_success(self):
        ticket=self.workflow.begin("owner",self.folder,self.chat)
        self.command(ticket)
        (self.folder/"app.py").write_text("untested final change\n")
        proof=self.workflow.finish(ticket,{"status":"completed"})
        self.assertFalse(proof["commands"][0]["matches_final_source"])
        review=await self.prepare()
        self.assertEqual(review["verification"]["commands"],[])
        self.assertIn("does not certify",review["verification"]["note"])

    async def test_command_that_changes_source_cannot_certify_its_after_state(self):
        ticket=self.workflow.begin("owner",self.folder,self.chat)
        self.command(ticket,during=lambda:(self.folder/"app.py").write_text("new source\n"))
        proof=self.workflow.finish(ticket,{"status":"completed"})
        self.assertFalse(proof["commands"][0]["stable_source"])
        self.assertEqual((await self.prepare())["verification"]["successful_commands"],0)

    async def test_changes_during_owner_review_block_publication_without_a_ref(self):
        (self.folder/"app.py").write_text("reviewed\n")
        review=await self.prepare()
        (self.folder/"app.py").write_text("concurrent edit\n")
        with self.assertRaisesRegex(ChangeError,"changed after review"):
            await self.workflow.publish("owner",self.workspace,self.workflow.take("owner",review["id"]),"scoped-token",self.transport)
        self.assertFalse(self.published)
        self.assertTrue(all(method=="GET" for method,_ in self.requests))

    async def test_remote_base_advance_invalidates_prepared_review(self):
        (self.folder/"app.py").write_text("reviewed\n")
        review=await self.prepare();self.remote_head="0"*40
        with self.assertRaisesRegex(ChangeError,"base branch moved"):
            await self.workflow.publish("owner",self.workspace,self.workflow.take("owner",review["id"]),"scoped-token",self.transport)
        self.assertFalse(self.published)

    async def test_snapshot_contains_safe_dotfiles_deletions_empty_files_and_modes(self):
        (self.folder/"app.py").unlink()
        (self.folder/".gitignore").write_text("node_modules/\n.venv/\ncoverage/\n")
        workflow_dir=self.folder/".github"/"workflows";workflow_dir.mkdir(parents=True)
        (workflow_dir/"ci.yml").write_text("name: Safe workflow\n")
        (self.folder/"empty.txt").write_text("")
        script=self.folder/"check.sh";script.write_text("#!/bin/sh\nexit 0\n");script.chmod(0o755)
        review=await self.prepare()
        files={row["path"]:row for row in review["files"]}
        self.assertEqual(files["app.py"]["operation"],"delete")
        self.assertEqual(files["empty.txt"]["operation"],"create")
        self.assertEqual(files["check.sh"]["mode"],"100755")
        self.assertIn(".github/workflows/ci.yml",files)
        await self.workflow.publish("owner",self.workspace,self.workflow.take("owner",review["id"]),"scoped-token",self.transport)
        entries={row["path"]:row for row in self.tree_posts[-1]["tree"]}
        self.assertIsNone(entries["app.py"]["sha"])
        self.assertEqual(entries["check.sh"]["mode"],"100755")

    async def test_secret_paths_are_excluded_without_reading_or_uploading_content(self):
        (self.folder/"app.py").write_text("changed\n")
        (self.folder/".env").write_text("PRIVATE-CREDENTIAL-CONTENT")
        capture=capture_source(self.workspace,"owner",include_bodies=True)
        self.assertIn(".env",[row["path"] for row in capture["excluded"]])
        self.assertNotIn("PRIVATE-CREDENTIAL-CONTENT",json.dumps(capture))
        review=await self.prepare()
        self.assertEqual([row["path"] for row in review["files"]],["app.py"])

    async def test_binary_changes_and_symlinks_fail_closed(self):
        (self.folder/"binary.dat").write_bytes(b"\0binary")
        with self.assertRaisesRegex(ChangeError,"binary"):
            await self.prepare()
        (self.folder/"binary.dat").unlink()
        (self.folder/"outside.txt").symlink_to(self.root/"private.txt")
        (self.root/"private.txt").write_text("outside secret")
        with self.assertRaisesRegex(ChatError,"symbolic link"):
            capture_source(self.workspace,"owner",include_bodies=True)

    async def test_failed_or_cancelled_execution_does_not_create_verified_evidence(self):
        (self.folder/"app.py").write_text("changed\n")
        ticket=self.workflow.begin("owner",self.folder,self.chat)
        self.command(ticket)
        self.assertIsNone(self.workflow.finish(ticket,{"status":"interrupted"}))
        self.assertEqual((await self.prepare())["verification"]["commands"],[])

    async def test_run_with_failure_preserves_the_failed_command_receipt(self):
        (self.folder/"app.py").write_text("changed\n")
        ticket=self.workflow.begin("owner",self.folder,self.chat)
        self.command(ticket,code=1)
        self.workflow.finish(ticket,{"status":"completed"})
        proof=(await self.prepare())["verification"]
        self.assertEqual(proof["successful_commands"],0)
        self.assertEqual(proof["failed_commands"],1)

    def test_larger_review_bounds_and_sensitive_dotfile_rules(self):
        files=[{"path":"part"+str(i)+".py","body":"x"*70000} for i in range(12)]
        spec={"repository":"owner/repo","branch":"main","base_sha":self.head,"message":"Larger change","files":files}
        self.assertEqual(len(validate_change(spec)["files"]),12)
        for name in (".npmrc",".ssh/config",".env.local",".github/access-token.txt","credentials.json"):
            with self.assertRaises(ChangeError):validate_change({**spec,"files":[{"path":name,"body":"private"}]})

    def test_source_snapshot_does_not_run_repository_filters(self):
        (self.folder/".gitattributes").write_text("*.py filter=unsafe\n")
        self.git("config","filter.unsafe.clean","touch FILTER_RAN; cat")
        (self.folder/"app.py").write_text("changed\n")
        capture_source(self.workspace,"owner",include_bodies=True)
        self.assertFalse((self.folder/"FILTER_RAN").exists())
