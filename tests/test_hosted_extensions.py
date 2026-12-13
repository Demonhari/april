"""No network. Exercise the actual queue, Git blob reads, edit handoff and finite watches."""
import base64
import json
import unittest
from unittest.mock import patch

import httpx
from git_changes import _blob_sha
import remote_coding
from remote_worker import Worker, RemoteError, validate_job
from tests import test_remote_worker as base
from tests.test_remote_work_ui import REMOTE_MOCK
from tests.test_ui_workspace import BrowserHarness

HEAD = "a"*40
TARGET = dict(repository="owner/repo", branch="main", base_sha=HEAD, paths=["hello.py","notes.txt"])
CODE = dict(base.SPEC,providers=["github"],code=TARGET)
ANSWER = {"message":"Change the greeting","edits":[
    {"path":"hello.py","before":"old","after":"new"},
    {"path":"notes.txt","before":None,"after":"read me"}]}
TEXT = b'print("old")\n'


class HostedJobsTests(unittest.TestCase):
    setUp = base.WorkerTests.setUp
    tearDown = base.WorkerTests.tearDown

    def run_code(self, answer=ANSWER, head=HEAD, text=TEXT, tamper=False):
        calls = []
        def reply(request):
            self.assertEqual(request.method,"GET")
            self.assertEqual(request.url.host,"api.github.com")
            self.assertEqual(request.headers["authorization"],"Bearer "+base.PROVIDER_TOKEN)
            name = request.url.path.split("/git/")[1]
            calls.append(name)
            sha = _blob_sha(text)
            paths = {"ref/heads/main":{"object":{"sha":head}}, "commits/"+HEAD:{"tree":{"sha":"f"*40}},
                     "trees/"+"f"*40:{"tree":[{"type":"blob","mode":"100644","sha":sha,"path":"hello.py"}]},
                     "blobs/"+sha:{"size":len(text),"encoding":"base64",
                                   "content":base64.b64encode(b"a"*len(text) if tamper else text).decode()}}
            return httpx.Response(200,json=paths[name])
        original = remote_coding.read_sources
        async def read(*args):
            return await original(*args, transport=httpx.MockTransport(reply))
        async def generate(account,model,prompt,delta,options):
            calls.append("model")
            self.assertEqual(await account.access_token(),base.TOKEN)
            self.assertEqual(options,{"web":False})
            self.assertNotIn(base.PROVIDER_TOKEN,str(prompt))
            self.assertIn("hello.py",str(prompt))
            delta(json.dumps(answer))
        self.worker.coding_inference=generate
        job = self.worker.submit(self.owner,CODE,"source-task-1")
        with patch.object(remote_coding,"read_sources",read):
            self.assertTrue(self.worker.run_once())
        return self.worker.detail(self.owner,job["id"]),calls

    def test_code_is_a_reviewable_proposal_and_no_tools_run(self):
        from rich import render_block
        value,calls=self.run_code()
        self.assertEqual(value["state"],"completed",value)
        self.assertEqual(calls.count("model"),1)
        self.assertEqual(value["evidence"][0]["result"]["files"][0]["blob"],_blob_sha(TEXT))
        self.assertTrue(value["evidence"][0]["result"]["files"][1]["absent"])
        self.assertFalse(value["evidence"][1]["result"]["executed"])
        raw=value["result"].split("```april-github-edit\n")[1].split("\n```")[0]
        self.assertIn("Proposed GitHub changes",render_block("april-github-edit",raw))
        self.assertEqual(json.loads(raw)["files"][0]["body"],'print("new")\n')
        self.assertEqual(json.loads(raw)["files"][1]["operation"],"create")

    def test_new_head_and_corrupt_blob_prevent_inference(self):
        value,calls=self.run_code(head="1"*40)
        self.assertEqual(value["state"],"failed")
        self.assertNotIn("model",calls)
        self.assertIn("branch moved",value["error"])

    def test_unverified_blob_is_not_sent(self):
        value,calls=self.run_code(tamper=True)
        self.assertEqual(value["state"],"failed")
        self.assertNotIn("model",calls)

    def test_source_with_secrets_is_rejected_before_model(self):
        value,calls=self.run_code(text=base.PROVIDER_TOKEN.encode())
        self.assertNotIn("model",calls)
        self.assertNotIn(base.PROVIDER_TOKEN,json.dumps(value))
        self.assertEqual(value["state"],"failed")

    def test_bad_model_output_is_never_promoted_or_retained(self):
        value,_=self.run_code(answer={"message":"malformed","edits":[dict(ANSWER["edits"][0],after='")(')]})
        self.assertEqual(value["state"],"failed")
        self.assertEqual(value["result"],"")

    def test_model_output_cannot_be_silently_redacted_into_a_different_patch(self):
        answer = dict(ANSWER,edits=[dict(ANSWER["edits"][0],after=base.PROVIDER_TOKEN)])
        value,_=self.run_code(answer=answer)
        self.assertEqual(value["state"],"failed")
        self.assertNotIn(base.PROVIDER_TOKEN,json.dumps(value))
        self.assertEqual(value["result"],"")
        with self.assertRaises(RemoteError):
            self.worker.recovery(self.owner,value["id"])

    def test_scope_and_exact_match_checks(self):
        for extra in ({"web":True},{"providers":[]},{"providers":["github","gmail"]},
                      {"code":dict(TARGET,paths=[".env"])},{"code":dict(TARGET,paths=["../x"])},
                      {"code":dict(TARGET,base_sha="main")},{"code":dict(TARGET,paths=["x","x"])}):
            with self.assertRaises(RemoteError):
                validate_job({**CODE,**extra})
        with self.assertRaises(RemoteError):
            self.worker.add_schedule(self.owner,CODE,"source-002",1000,300)
        for body in ["old old","unrelated"]:
            with self.assertRaises(remote_coding.ProposalError):
                remote_coding.proposal(TARGET,{"hello.py":body},json.dumps(ANSWER))
        with self.assertRaises(remote_coding.ProposalError):
            remote_coding.proposal(TARGET,{"hello.py":"old"},json.dumps(dict(ANSWER,edits=ANSWER["edits"][:1]*2)))

    def watch(self, stop="change", limit=3, carry=False, match=""):
        spec=dict(base.SPEC,providers=["github"],watch=dict(stop=stop,limit=limit,match=match,carry=carry))
        return self.worker.add_schedule(self.owner,spec,"schedule-watch-1",1000,300)["id"]

    def observe(self,text):
        prompts=[]
        async def run(account,model,prompt,delta,**kwargs):
            prompts.extend(prompt)
            kwargs["options"]["_on_tool_result"]({"namespace":"connected_github","name":"get_repo"},
                                                  {"summary":text,"fetched_at":self.now})
            delta("Brief "+str(self.now))
        self.worker.inference=run
        self.assertTrue(self.worker.run_once())
        self.now+=300
        return prompts

    def test_persistent_change_does_not_replay_and_carries_only_on_request(self):
        ident=self.watch(carry=True)
        self.assertEqual(len(self.observe("same")),1)
        self.worker.db.close()
        self.worker=Worker(self.path,self.config,clock=lambda:self.now)
        prompts=self.observe("same")
        self.assertIn("Brief 1000",prompts[0]["content"])
        self.assertEqual(self.worker.schedules(self.owner)[0]["watch"]["decision"],"unchanged")
        self.observe("different")
        row=self.worker.schedules(self.owner)[0]
        self.assertEqual(row["watch"],{"attempts":3,"decision":"changed","finished":1})
        self.assertFalse(row["enabled"])
        self.assertFalse(self.worker.run_once())
        with self.assertRaises(RemoteError):
            self.worker.change_schedule(self.owner,ident,True)

    def test_match_uses_evidence_and_not_model_prose(self):
        self.watch("match",5,False,"Brief")
        self.observe("ordinary")
        self.assertEqual(len(self.observe("BRIEF")),1)
        self.assertEqual(self.worker.schedules(self.owner)[0]["watch"]["decision"],"matched")
        self.assertFalse(self.worker.run_once())

    def test_interrupted_final_attempt_is_never_replayed(self):
        ident=self.watch("limit",1)
        self.worker.enqueue_due()
        job=self.worker.schedules(self.owner)[0]["last_job"]
        with self.worker.db:
            self.worker.db.execute("UPDATE jobs SET state='running' WHERE id=?",(job,))
        self.worker.db.close()
        self.worker=Worker(self.path,self.config,clock=lambda:self.now)
        saved=self.worker.schedules(self.owner)[0]
        self.assertEqual(saved["watch"],{"decision":"interrupted","attempts":1,"finished":1})
        self.assertFalse(saved["enabled"])
        with self.assertRaises(RemoteError):
            self.worker.change_schedule(self.owner,ident,True)
        self.assertFalse(self.worker.run_once())

    def test_partial_pages_and_field_names_do_not_trigger_watches(self):
        from remote_watches import evaluate
        watch={"stop":"match","match":"ready"}
        for value,expected in [({"ready":False},"no match"),({"value":"ready","next_cursor":"b"},"no complete evidence"),
                               ({"value":"READY","partial":True},"no complete evidence"),({"value":["Ready"]},"matched")]:
            receipt={"namespace":"connected_github","tool":"read","result":value}
            self.assertEqual(evaluate([receipt],0,watch,"")[0],expected)
            self.assertEqual(evaluate([receipt],1,watch,"")[0],"no complete evidence")

    def test_cancelled_watch_consumes_its_attempt(self):
        self.watch("limit",1)
        self.worker.enqueue_due()
        job=self.worker.schedules(self.owner)[0]["last_job"]
        self.worker.cancel(self.owner,job)
        self.assertTrue(self.worker.schedules(self.owner)[0]["watch"]["finished"])
        self.assertFalse(self.worker.run_once())


class HostedUI(BrowserHarness):
    EXTRA_MOCK = REMOTE_MOCK.replace('info:{models:', 'info:{proposals_supported:true,watch_supported:true,models:')
    def test_proposal_controls_are_scoped_to_files(self):
        p=self.page
        p.set_default_timeout(5000)
        p.locator("#remote-work-open").click()
        p.locator("#remote-work-endpoint").fill("https://worker.example.test")
        p.locator("#remote-work-connect").click()
        p.wait_for_function("state.capabilities.remote_worker.connected&&!localBusy")
        p.locator("#remote-work-title").fill("Code")
        p.locator("#remote-work-prompt").fill("Fix the greeting")
        p.locator("#remote-work-web").check()
        p.locator("#remote-code summary").click()
        p.locator("#remote-code-repo").fill("owner/repo")
        p.locator("#remote-code-sha").fill(HEAD)
        p.locator("#remote-code-paths").fill("hello.py\nnotes.txt")
        p.locator("#remote-code-go").click()
        p.wait_for_function("uiCalls.some(c=>c.name==='submit_remote_job')")
        value=p.evaluate("uiCalls.find(c=>c.name==='submit_remote_job').args[0]")
        self.assertEqual(value["code"],TARGET)
        self.assertFalse(value["web"])
        self.assertEqual(value["providers"],["github"])
        self.assertNotIn("limits",value)
