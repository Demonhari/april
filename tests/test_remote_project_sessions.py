"""Offline checks for the private worker, phone gate and resume controls."""
import asyncio
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

import isolated_checks
from remote_worker import validate_job, Worker, RemoteError
from tests import test_remote_worker as base
from tests.test_remote_work_ui import REMOTE_MOCK
from tests.test_ui_workspace import BrowserHarness

DEVICE="d"*43
DEVICE_HASH=hashlib.sha256(DEVICE.encode()).hexdigest()
TARGET={"repository":"org/project","branch":"main","base_sha":"a"*40,"paths":[],
        "check":"npm test","project":{"root":"ui","packages":False,"previous":"","track_branch":False}}
SESSION={"minutes":30,"attempts":4,"phone":True}
PLAN=base.SPEC|{"providers":["github"],"code":TARGET,"session":SESSION}


class Sessions(unittest.TestCase):
    tearDown=base.WorkerTests.tearDown

    def setUp(self):
        base.WorkerTests.setUp(self)
        self.config["accounts"][0].update(allow_isolated_checks=True,device_key_sha256=DEVICE_HASH)
        self.reopen()

    def reopen(self):
        self.worker.db.close()
        self.worker=Worker(self.path,self.config,clock=lambda:self.now)

    def create(self, key="project-task"):
        job=self.worker.submit(self.owner,PLAN,key)
        self.assertEqual(job["state"],"waiting_device")
        return job["id"]

    def phone(self, ident, launch=None, key=DEVICE):
        path="/phone/api/jobs/"+ident
        headers={"Authorization":"Device "+key}
        if launch is None:
            return self.worker.route("GET",path,headers)
        return self.worker.route("POST",path+"/launch",headers,launch)

    def test_limits_are_explicit_and_only_for_one_pinned_project(self):
        for changes in [{"minutes":61},{"attempts":7},{"attempts":False},{"phone":1},{"extra":"npm test"}]:
            with self.assertRaises(RemoteError):
                validate_job(PLAN|{"session":SESSION|changes})
        for bad in [base.SPEC|{"session":SESSION}, PLAN|{"watch":{"stop":"limit","carry":False,"match":"","limit":2}},
                    PLAN|{"web":True},PLAN|{"code":{k:v for k,v in TARGET.items() if k!="project"}}]:
            with self.assertRaises(RemoteError):
                validate_job(bad)
        del self.worker.accounts[self.owner]["device_key_sha256"]
        with self.assertRaises(RemoteError):
            self.create()
        self.assertNotIn("session",validate_job({k:v for k,v in PLAN.items() if k!="session"}))

    def test_gate_survives_restart_and_rejects_changes_or_replay(self):
        job=self.create()
        self.reopen()
        self.assertFalse(self.worker.run_once())
        with self.assertRaises(RemoteError):
            self.phone(job,key="x"*43)
        detail=self.phone(job)["project"]
        self.assertEqual(json.loads(detail["review"]),PLAN)
        approval={"revision":detail["revision"]}
        for bad in (approval|{"prompt":"other"},{"revision":"wrong"},{}):
            with self.assertRaises(RemoteError):
                self.phone(job,bad)
        self.assertEqual(self.phone(job,approval)["state"],"queued")
        with self.assertRaises(RemoteError):
            self.phone(job,approval)
        self.worker.accounts[self.owner]["device_key_sha256"]="e"*64
        with patch("repo_snapshot.checkout") as fetch:
            self.assertTrue(self.worker.run_once())
            fetch.assert_not_called()
        self.assertEqual(self.worker.detail(self.owner,job)["state"],"failed")

    def test_cancel_or_expiry_cannot_queue(self):
        job=self.create()
        approval={"revision":self.phone(job)["project"]["revision"]}
        self.worker.cancel(self.owner,job)
        with self.assertRaises(RemoteError):
            self.phone(job,approval)
        other=self.create("other-task")
        approval={"revision":self.phone(other)["project"]["revision"]}
        self.now+=86400
        with self.assertRaises(RemoteError):
            self.phone(other,approval)
        self.assertFalse(self.worker.run_once())
        self.assertEqual(self.worker.detail(self.owner,other)["state"],"cancelled")

    def test_project_attempts_output_and_diff_reflect_actual_snapshot(self):
        job=self.create()
        self.phone(job,{"revision":self.phone(job)["project"]["revision"]})
        outcomes=[1,1,0]
        prompts=[]
        class Runtime:
            def __init__(self,_): pass
            def enable(self,owner,root,auth):
                assert auth("isolated")
                self.root=root
            def revoke(self): pass
            async def run(self,owner,model,prompt,token,delta,on_event,ephemeral):
                prompts.append(prompt)
                (self.root/"app.js").write_text("const value=2;\n")
                item={"type":"commandExecution","id":"test","cwd":str(self.root),
                      "command":"npm test","exitCode":outcomes.pop(0),"aggregatedOutput":"result "+token}
                for phase in ("started","completed"):
                    on_event({"kind":"tool","phase":phase,"thread_id":"fake","item":item})
                return {"status":"completed"}
        original=isolated_checks.run_copy
        async def copied(*args,**kwargs):
            return await original(*args,**kwargs,factory=Runtime)
        info={"commit":"a"*40}
        source={"app.js":(b"const value=1;\n","100644")}
        with patch("repo_snapshot.checkout",AsyncMock(return_value=(source,info))),patch("isolated_checks.run_copy",copied):
            self.assertTrue(self.worker.run_once())
        result=self.phone(job)
        self.assertEqual(result["state"],"completed",result["error"])
        self.assertNotIn(base.TOKEN,json.dumps(result))
        self.assertNotIn(base.TOKEN,json.dumps(prompts))
        self.assertIn("result [redacted]",prompts[1])
        self.assertNotIn(DEVICE_HASH,json.dumps(result))
        events=result["project"]["events"]
        self.assertEqual([s["exit"] for s in events if s["step"]=="check"],[1,1,0])
        self.assertIn("+const value=2;",events[-1]["patch"])
        self.assertTrue(events[-2]["observed_zero_exit"])
        self.assertIn("ui/app.js",result["result"])
        import remote_coding
        continuation=TARGET|{"project":TARGET["project"]|{"previous":job}}
        with patch("repo_snapshot.checkout",AsyncMock(return_value=(dict(source),info))):
            files,before,_=asyncio.run(remote_coding.project_inputs(self.worker,self.owner,PLAN|{"code":continuation},"",()))
        self.assertEqual(files["app.js"][0],b"const value=2;\n")
        self.assertEqual(before,source)
        # A previously omitted or changed file makes this a different working copy.
        altered=source|{"other.js":(b"unreviewed","100644")}
        with patch("repo_snapshot.checkout",AsyncMock(return_value=(altered,info))):
            with self.assertRaisesRegex(remote_coding.ProposalError,"reconstructed files"):
                asyncio.run(remote_coding.project_inputs(self.worker,self.owner,PLAN|{"code":continuation},"",()))


class SessionClient(unittest.IsolatedAsyncioTestCase):
    setUp=base.RemoteClientTests.setUp
    tearDown=base.RemoteClientTests.tearDown
    handler=base.RemoteClientTests.handler
    connect=base.RemoteClientTests.connect

    async def test_new_controls_require_current_worker(self):
        self.worker.accounts[base.namespace(base.OWNER)].update(allow_isolated_checks=True)
        await self.connect()
        with self.assertRaises(RemoteError):
            await self.client.submit(base.OWNER,PLAN,transport=self.transport)
        self.worker.accounts[base.namespace(base.OWNER)].update(device_key_sha256=DEVICE_HASH)
        await self.connect()
        job=await self.client.submit(base.OWNER,PLAN,transport=self.transport)
        self.assertEqual(job["state"],"waiting_device")


class SessionBrowser(BrowserHarness):
    EXTRA_MOCK=REMOTE_MOCK.replace('health_supported:true','health_supported:true,project_supported:true,checks_supported:true,proposals_supported:true,device_supported:true,session_supported:true')

    def test_session_is_opt_in_and_sends_approved_limits(self):
        p=self.page
        p.set_default_timeout(4000)
        p.locator("#remote-work-open").click()
        p.locator("#remote-work-endpoint").fill("https://worker.example.test")
        p.locator("#remote-work-connect").click()
        p.wait_for_function("state.capabilities.remote_worker.connected&&!localBusy")
        p.locator("#remote-work-title").fill("Check")
        p.locator("#remote-work-prompt").fill("Repair")
        p.locator("#remote-code summary").click()
        p.locator("#remote-code-repo").fill(TARGET["repository"])
        p.locator("#remote-code-sha").fill(TARGET["base_sha"])
        p.locator("#remote-entire").check()
        p.locator("#remote-check").select_option("npm test")
        self.assertFalse(p.locator("#remote-session-enable").is_checked())
        p.locator("#remote-session-enable").check()
        p.locator("#remote-wait").check()
        p.locator("#remote-attempts").fill("4")
        p.locator("#remote-session-minutes").fill("30")
        p.locator("#remote-code-go").click()
        p.wait_for_function("uiCalls.some(c=>c.name==='submit_remote_job')")
        self.assertEqual(p.evaluate("uiCalls.find(c=>c.name==='submit_remote_job').args[0].session"),SESSION)

    def test_phone_preview_is_inert_and_launch_sends_only_revision(self):
        p=self.page
        p.set_default_timeout(4500)
        base_path=Path(__file__).resolve().parents[1]/"deploy"/"remote-worker"
        def page_route(route):
            name=route.request.url.split("/")[-1] or "phone.html"
            if name not in {"app.js","style.css","phone.html"}:
                route.abort()
            else:
                route.fulfill(path=str(base_path/name))
        p.route("**/*", lambda r: r.abort())
        p.route("https://worker.example.test/phone/**",page_route)
        p.goto("https://worker.example.test/phone/")
        p.evaluate("""()=>{
          window.calls=[];
          window.fetch=async(path,opts)=>{
            const project={review:"<img src=x>",events:[{step:"diff",patch:"<img src=y>"}],expires:1000};
            if(!calls.length)project.revision="exact";
            if(opts.method==="POST")calls.push({path,payload:JSON.parse(opts.body)});
            return {ok:true,json:async()=>path.endsWith("status")?{models:["m"]}:
              path.endsWith("jobs")?{jobs:[{title:"Project review",id:"job",state:"waiting_device"}]}:
              {title:"Project review",id:"job",state:calls.length?"queued":"waiting_device",project}};
          };
        }""")
        p.locator("#device").fill(DEVICE)
        p.locator("#connect").click()
        p.locator("#list button").click()
        p.locator("#launch").wait_for()
        self.assertEqual(p.locator("#project img").count(),0)
        self.assertIn("<img src=y>",p.locator("#checks").inner_text())
        p.once("dialog",lambda d:d.dismiss())
        p.locator("#launch").click()
        self.assertEqual(p.evaluate("calls"),[])
        p.once("dialog",lambda d:d.accept())
        p.locator("#launch").click()
        p.locator("#launch").wait_for(state="hidden")
        self.assertEqual(p.evaluate("calls"),[{"path":"/phone/api/jobs/job/launch","payload":{"revision":"exact"}}])
