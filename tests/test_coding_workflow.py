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
from git_changes import ChangeError,validate_change,prepare_source_change,MAX_NATIVE_FILE_BYTES,MAX_NATIVE_CHANGE_BYTES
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

    async def test_explicit_direct_publication_binds_exact_bytes_connection_and_head(self):
        (self.folder/"app.py").write_text("print(123)\n")
        async def prepare():
            preview=await self.workflow.prepare("owner",self.workspace,"owner/repo","main","Reviewed edits",
                "scoped-token",self.chat,self.transport,direct=True)
            self.assertTrue(preview["direct"])
            self.assertEqual(preview["branch"],"main")
            row=self.workflow.take("owner",preview["id"])
            with self.assertRaises(ChangeError):
                self.workflow.take("owner",preview["id"])
            return row
        calls=[]
        def handle(request):
            if request.method=="GET":
                return self.handle(request)
            self.assertEqual(request.url.path,"/graphql")
            value=json.loads(request.content)["variables"]["input"]
            self.assertEqual(value["expectedHeadOid"],self.head)
            self.assertEqual(value["branch"],{"repositoryNameWithOwner":"owner/repo","branchName":"main"})
            self.assertEqual(base64.b64decode(value["fileChanges"]["additions"][0]["contents"]),
                             (self.folder/"app.py").read_bytes())
            calls.append(value)
            return httpx.Response(200,json={"data":{"createCommitOnBranch":{"commit":{
                "oid":"a"*40,"tree":{"oid":"b"*40},"parents":{"nodes":[{"oid":self.head}]}}}}})
        async def submit(row,key="scoped-token"):
            return await self.workflow.publish("owner",self.workspace,row,key,httpx.MockTransport(handle))
        row=await prepare()
        with self.assertRaises(ChangeError):
            await submit(row,"different")
        row=await prepare()
        self.remote_head="e"*40
        with self.assertRaises(ChangeError):
            await submit(row)
        self.assertEqual(calls,[])
        self.remote_head=self.head
        result=await submit(await prepare())
        self.assertEqual(result["operation"],"update_reviewed_branch")
        self.assertEqual(result["branch"],"main")
        self.assertEqual(len(calls),1)
        self.assertFalse(self.published)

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

    async def test_added_index_path_invalidates_test_evidence_after_edit(self):
        from coding_acceptance import AcceptanceChecks
        path = self.folder/"new.py"
        path.write_text("assert True\n")
        self.git("add", "new.py")
        checks = AcceptanceChecks(self.store)
        checks.save("owner", self.workspace, self.chat, [
            {"label":"tests", "kind":"command", "command":"python -m unittest discover"}])
        ticket = self.workflow.begin("owner", self.folder, self.chat)
        self.command(ticket)
        self.workflow.finish(ticket, {"status":"completed"})
        def status():
            source = capture_source(self.workspace, "owner")
            return self.workflow.evidence("owner", self.workspace, source)["acceptance"]["status"]
        self.assertEqual(status(), "passed")
        self.assertIn("+assert True", (await self.prepare())["diff"])
        path.write_text("assert False\n")
        self.assertEqual(status(), "pending")
        self.git("add","new.py")
        self.assertEqual(status(), "pending")
        with self.assertRaisesRegex(ChangeError,"acceptance"):
            await self.prepare()

    async def test_intent_to_add_never_becomes_a_published_empty_file(self):
        path = self.folder/"draft.py"
        path.write_text("draft")
        self.git("add","-N","draft.py")
        with self.assertRaisesRegex(ChatError,"intent-to-add"):
            capture_source(self.workspace,"owner",staged_only=True)
        path.write_text("")
        self.git("add","draft.py")
        data = capture_source(self.workspace,"owner",staged_only=True)
        self.assertEqual(data["changes"][0]["bytes"],0)

    async def test_rename_and_staged_only_review_use_index_bytes(self):
        self.git("mv","app.py","renamed.py")
        path = self.folder/"renamed.py"
        path.write_text("working copy\n")
        ticket = self.workflow.begin("owner",self.folder,self.chat)
        self.command(ticket)
        self.workflow.finish(ticket,{"status":"completed"})
        disk = await self.prepare()
        self.assertEqual({r["path"]:r["operation"] for r in disk["files"]},
                         {"app.py":"delete","renamed.py":"create"})
        self.assertIn("+working copy",disk["diff"])
        review = await self.workflow.prepare("owner",self.workspace,"owner/repo","main","Rename",
                                             "token",self.chat,self.transport,staged_only=True)
        self.assertIn("+print('before')",review["diff"])
        self.assertNotIn("+working copy",review["diff"])
        self.assertEqual(review["verification"]["commands"],[])
        self.git("add","renamed.py")
        with self.assertRaisesRegex(ChangeError,"changed after review"):
            await self.workflow.publish("owner",self.workspace,self.workflow.take("owner",review["id"]),
                                        "token",self.transport)
        self.assertFalse(self.published)

    async def test_staged_publication_ignores_unstaged_edits_and_checks_exact_tree(self):
        (self.folder/"new.bin").write_bytes(b"new\0file")
        self.git("add","new.bin")
        ticket = self.workflow.begin("owner",self.folder,self.chat)
        self.command(ticket)
        self.workflow.finish(ticket,{"status":"completed"})
        (self.folder/"app.py").write_text("not staged\n")
        review = await self.workflow.prepare("owner",self.workspace,"owner/repo","main","Binary",
                                             "token",self.chat,self.transport,staged_only=True)
        self.assertEqual(review["verification"]["successful_commands"],1)
        result = await self.workflow.publish("owner",self.workspace,self.workflow.take("owner",review["id"]),
                                             "token",self.transport)
        self.assertTrue(result["staged_only"])
        self.assertEqual(list(self.blobs.values()),[b"new\0file"])

    async def test_local_review_commit_pins_staged_bytes_and_preserves_index_and_head(self):
        from local_commit import commit_staged
        args = self.workspace,"owner","April Test","user@example.org","Review changes"
        self.git("mv","app.py","moved.py")
        index = self.git("ls-files","--stage")
        (self.folder/"moved.py").write_text("unrelated edits\n")
        self.assertFalse(commit_staged(*args,lambda *_:False))
        result = commit_staged(*args,lambda *_:True)
        self.assertTrue(result["branch"].startswith("april/review-"))
        self.assertEqual(self.git("show",result["branch"]+":moved.py"),b"print('before')\n")
        self.assertEqual(self.git("ls-files","--stage"),index)
        self.assertEqual(self.git("rev-parse","HEAD").decode().strip(),self.head)
        self.assertEqual((self.folder/"moved.py").read_text(),"unrelated edits\n")
        def stage(*_):
            self.git("add","moved.py")
            return True
        with self.assertRaisesRegex(ChatError,"changed"):
            commit_staged(*args,stage)

    async def test_protected_rename_does_not_publish_a_deletion(self):
        self.git("mv","app.py",".env")
        for staged in (False,True):
            with self.assertRaisesRegex(ChatError,"protected"):
                capture_source(self.workspace,"owner",staged_only=staged)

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

    async def test_binary_changes_publish_exact_bytes_with_hash_review(self):
        raw=b"\0binary\xffscoped-token"
        (self.folder/"binary.dat").write_bytes(raw)
        review=await self.prepare()
        summary=next(row for row in review["files"] if row["path"]=="binary.dat")
        self.assertEqual(summary["review_kind"],"binary_summary")
        self.assertEqual(summary["bytes"],len(raw))
        self.assertEqual(summary["sha256"],hashlib.sha256(raw).hexdigest())
        self.assertIn("Binary content summary (no textual diff)",review["diff"])
        self.assertIn("old: absent",review["diff"])
        self.assertNotIn("scoped-token",json.dumps(review))
        self.assertNotIn(base64.b64encode(raw).decode(),json.dumps(review))
        self.assertTrue(all(method=="GET" for method,_ in self.requests))
        await self.workflow.publish("owner",self.workspace,self.workflow.take("owner",review["id"]),"scoped-token",self.transport)
        self.assertEqual(self.blobs[summary["blob_sha"]],raw)
        self.assertTrue(self.published[0]["ref"].startswith("refs/heads/april/review-"))

    async def test_symlinks_still_fail_closed(self):
        (self.folder/"outside.txt").symlink_to(self.root/"private.txt")
        (self.root/"private.txt").write_text("outside secret")
        with self.assertRaisesRegex(ChatError,"symbolic link"):
            capture_source(self.workspace,"owner",include_bodies=True)

    async def test_binary_replacements_deletions_and_modes_are_verified(self):
        old=b"\x00original asset\xff"
        for name in ("asset.bin","deleted.bin"):(self.folder/name).write_bytes(old)
        self.git("add","asset.bin","deleted.bin");self.git("commit","-m","Assets")
        self.head=self.git("rev-parse","HEAD").decode().strip()
        self.tree=self.git("rev-parse","HEAD^{tree}").decode().strip();self.remote_head=self.head
        new=b"\x00updated asset\xfe"
        (self.folder/"asset.bin").write_bytes(new);(self.folder/"asset.bin").chmod(0o755)
        (self.folder/"deleted.bin").unlink()
        review=await self.prepare()
        files={row["path"]:row for row in review["files"]}
        self.assertEqual(files["asset.bin"]["base_sha256"],hashlib.sha256(old).hexdigest())
        self.assertEqual(files["asset.bin"]["base_bytes"],len(old))
        self.assertEqual(files["asset.bin"]["mode"],"100755")
        self.assertEqual(files["deleted.bin"]["operation"],"delete")
        self.assertIn("new: absent",review["diff"])
        await self.workflow.publish("owner",self.workspace,self.workflow.take("owner",review["id"]),"scoped-token",self.transport)
        entries={row["path"]:row for row in self.tree_posts[-1]["tree"]}
        self.assertEqual(self.blobs[entries["asset.bin"]["sha"]],new)
        self.assertEqual(entries["asset.bin"]["mode"],"100755")
        self.assertIsNone(entries["deleted.bin"]["sha"])

    async def test_large_utf8_blob_uses_bounded_native_reader_and_summary(self):
        old=b"original large text\n"*100000
        (self.folder/"large.txt").write_bytes(old)
        self.git("add","large.txt");self.git("commit","-m","Large text")
        self.head=self.git("rev-parse","HEAD").decode().strip()
        self.tree=self.git("rev-parse","HEAD^{tree}").decode().strip();self.remote_head=self.head
        new=old+b"updated last line\n"
        (self.folder/"large.txt").write_bytes(new)
        review=await self.prepare()
        self.assertEqual(review["files"][0]["review_kind"],"large_text_summary")
        self.assertIn("Large UTF-8 text content summary",review["diff"])
        self.assertNotIn("original large text",review["diff"])
        await self.workflow.publish("owner",self.workspace,self.workflow.take("owner",review["id"]),"scoped-token",self.transport)
        self.assertIn(new,self.blobs.values())

    async def test_native_payload_validation_rejects_malformed_bytes_before_network(self):
        (self.folder/"asset.bin").write_bytes(b"\0asset")
        source=capture_source(self.workspace,"owner",include_bodies=True)
        for mutation in ({"content_base64":"%%%"},{"content_base64":"\ud800"},{"bytes":True},{"sha256":"0"*64},{"blob_sha":"0"*40}):
            with self.subTest(mutation=repr(mutation)):
                changed={**source,"changes":[{**source["changes"][0],**mutation}]}
                with self.assertRaisesRegex(ChangeError,"Captured file"):
                    await prepare_source_change(changed,"owner/repo","main","Update","scoped-token",self.transport)
        (self.folder/"asset.bin").unlink();(self.folder/"note.txt").write_text("small")
        source=capture_source(self.workspace,"owner",include_bodies=True)
        source["changes"][0]["body"]="\ud800"
        with self.assertRaises(ChangeError):
            await prepare_source_change(source,"owner/repo","main","Update","scoped-token",self.transport)
        self.assertFalse(self.requests)

    async def test_remote_blob_corruption_size_and_mode_block_preparation(self):
        (self.folder/"app.py").write_text("changed\n")
        for failure in ("hash","size","mode","response_bound"):
            with self.subTest(failure=failure):
                def handle(request):
                    response=self.handle(request)
                    if request.method=="GET" and "/git/blobs/" in request.url.path:
                        body=json.loads(response.content)
                        if failure=="hash":body["content"]=base64.b64encode(b"x"*body["size"]).decode()
                        if failure=="size":body["size"]+=1
                        if failure=="response_bound":return httpx.Response(200,content=b"x"*(12*1024*1024+1))
                        return httpx.Response(200,json=body)
                    if failure=="mode" and request.method=="GET" and "/git/trees/" in request.url.path:
                        body=json.loads(response.content)
                        for row in body["tree"]:
                            if row["path"]=="app.py":row["mode"]="100755"
                        return httpx.Response(200,json=body)
                    return response
                with self.assertRaises(ChangeError):
                    await self.workflow.prepare("owner",self.workspace,"owner/repo","main","Update","scoped-token",self.chat,httpx.MockTransport(handle))
        self.assertTrue(all(method=="GET" for method,_ in self.requests))

    async def test_binary_post_review_changes_and_blob_confirmation_block_ref(self):
        for failure in ("local_change","remote_change","wrong_blob"):
            with self.subTest(failure=failure):
                (self.folder/"asset.bin").write_bytes(b"\0reviewed")
                self.remote_head=self.head
                review=await self.prepare()
                def handle(request):
                    response=self.handle(request)
                    if request.method=="POST" and request.url.path.endswith("/git/blobs") and failure=="wrong_blob":
                        return httpx.Response(201,json={"sha":"0"*40})
                    if request.method=="POST" and request.url.path.endswith("/git/commits"):
                        if failure=="local_change":(self.folder/"asset.bin").write_bytes(b"\0concurrent edit")
                        if failure=="remote_change":self.remote_head="0"*40
                    return response
                with self.assertRaises(ChangeError):
                    await self.workflow.publish("owner",self.workspace,self.workflow.take("owner",review["id"]),"scoped-token",httpx.MockTransport(handle))
                self.assertFalse(self.published)

    async def test_native_size_budgets_are_enforced_before_network(self):
        self.assertEqual(MAX_NATIVE_FILE_BYTES,8*1024*1024)
        self.assertEqual(MAX_NATIVE_CHANGE_BYTES,32*1024*1024)
        (self.folder/"oversize.bin").write_bytes(b"\0"*(MAX_NATIVE_FILE_BYTES+1))
        with self.assertRaisesRegex(ChatError,"8 MiB"):
            await self.prepare()
        (self.folder/"oversize.bin").unlink();(self.folder/"asset.bin").write_bytes(b"\0payload")
        with patch("git_workspace.MAX_SOURCE_CHANGE_BYTES",4):
            with self.assertRaisesRegex(ChatError,"32 MiB"):
                await self.prepare()
        source=capture_source(self.workspace,"owner",include_bodies=True)
        with patch("git_changes.MAX_NATIVE_CHANGE_BYTES",4):
            with self.assertRaisesRegex(ChangeError,"32 MiB"):
                await prepare_source_change(source,"owner/repo","main","Update","scoped-token",self.transport)
        self.assertFalse(self.requests)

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
        for row in ({"path":"asset.bin","content_base64":"AA=="},{"path":"large.txt","body":"x"*300001},{"path":"binary.bin","body":"\0data"}):
            with self.assertRaises(ChangeError):validate_change({**spec,"files":[row]})

    def test_source_snapshot_does_not_run_repository_filters(self):
        (self.folder/".gitattributes").write_text("*.py filter=unsafe\n")
        self.git("config","filter.unsafe.clean","touch FILTER_RAN; cat")
        (self.folder/"app.py").write_text("changed\n")
        capture_source(self.workspace,"owner",include_bodies=True)
        self.assertFalse((self.folder/"FILTER_RAN").exists())
