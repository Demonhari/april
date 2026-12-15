"""Offline project continuations and approved context on linked phones."""
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

import isolated_checks
from remote_worker import RemoteError, validate_job
from tests import test_capability_integration as integration
from tests import test_remote_project_sessions as sessions
from tests import test_remote_worker as base
from tests import test_worker_upgrade as linked
from tests.test_ui_workspace import BrowserHarness


class PhoneProjects(unittest.TestCase):
    setUp=sessions.Sessions.setUp
    tearDown=sessions.Sessions.tearDown
    reopen=sessions.Sessions.reopen
    phone=sessions.Sessions.phone

    def start(self, count=2):
        session=sessions.SESSION|({"followups":count} if count else {})
        job=self.worker.submit(self.owner,sessions.PLAN|{"session":session},"project-root")
        ident=job["id"]
        self.phone(ident,{"revision":self.phone(ident)["project"]["revision"]})
        self.run_check(ident,1,2)
        return ident

    def run_check(self,job,old,new):
        source={"app.js":(b"v=1","100644")}
        async def copy(owner,model,prompt,check,data,*args,**kwargs):
            self.assertEqual(data["app.js"][0],("v="+str(old)).encode())
            self.assertEqual(kwargs["attempt_limit"],sessions.SESSION["attempts"])
            final={"app.js":(("v="+str(new)).encode(),"100644")}
            return {"attempts":1,"observed_zero_exit":False,
                    "final":isolated_checks.snapshot_digest(final),
                    "files":isolated_checks.changed_files(data,final,())}
        info={"commit":sessions.TARGET["base_sha"]}
        with patch("repo_snapshot.checkout",AsyncMock(return_value=(source,info))),patch("isolated_checks.run_copy",copy):
            self.assertTrue(self.worker.run_once())
        detail=self.phone(job)
        self.assertEqual(detail["state"],"completed",detail.get("error"))
        self.assertIn("v="+str(new),detail["result"])
        return detail["project"]

    def follow(self,job,payload):
        return self.worker.route("POST","/phone/api/jobs/"+job+"/project",
            {"Authorization":"Device "+sessions.DEVICE},payload)

    def test_forward_only_across_restart_fixed_scope_and_consumption(self):
        first=self.start()
        grant=self.phone(first)["project"]["next"]
        self.assertEqual(grant["remaining"],2)
        payload={"revision":grant["revision"],"prompt":"Repair the failing test."}
        for bad in ({"code":{}},{"model":"m"},{"minutes":60},{"revision":"stale"},
                    {"prompt":""},{"prompt":base.PROVIDER_TOKEN},{"prompt":"x"*8001}):
            with self.assertRaises(RemoteError):
                self.follow(first,payload|bad)
        self.reopen()
        child=self.follow(first,payload)["id"]
        self.assertEqual(self.phone(first)["project"]["successor"]["id"],child)
        with self.assertRaises(RemoteError):
            self.follow(first,payload)
        spec=self.worker.detail(self.owner,child)["spec"]
        self.assertEqual(spec["session"],sessions.SESSION|{"followups":1})
        self.assertEqual(spec["prompt"],payload["prompt"])
        self.assertEqual(spec["code"],sessions.TARGET|{"project":sessions.TARGET["project"]|{"previous":first}})
        second=self.run_check(child,2,3)
        final=self.follow(child,{"revision":second["next"]["revision"],"prompt":"Cover edge cases."})["id"]
        self.assertNotIn("next",self.run_check(final,3,4))
        self.worker.remove_job(self.owner,child)
        self.reopen()
        self.assertEqual(self.phone(first)["project"]["successor"]["state"],"removed")
        with self.assertRaises(RemoteError):
            self.follow(first,payload)

    def test_no_implicit_further_runs(self):
        for bad in ({"followups":0},{"followups":4},{"followups":True},{"followups":1,"phone":False}):
            with self.assertRaises(RemoteError):
                validate_job(sessions.PLAN|{"session":sessions.SESSION|bad})
        job=self.start(0)
        self.assertNotIn("next",self.phone(job)["project"])
        with self.assertRaises(RemoteError):
            self.follow(job,{"revision":"anything","prompt":"continue"})

    def test_expiry_changed_receipt_and_revocation(self):
        job=self.start()
        grant=self.phone(job)["project"]["next"]
        payload={"revision":grant["revision"],"prompt":"continue"}
        self.now=grant["expires"]
        with self.assertRaises(RemoteError):
            self.follow(job,payload)
        self.now-=1
        self.worker.accounts[self.owner]["allow_isolated_checks"]=False
        with self.assertRaises(RemoteError):
            self.follow(job,payload)
        self.worker.accounts[self.owner]["allow_isolated_checks"]=True
        with self.worker.db:
            self.worker.db.execute("UPDATE jobs SET result=result||' changed' WHERE id=?",(job,))
        with self.assertRaises(RemoteError):
            self.follow(job,payload)
        payload["revision"]=self.phone(job)["project"]["next"]["revision"]
        child=self.follow(job,payload)
        with self.worker.db:
            self.worker.db.execute("UPDATE jobs SET result=result||' again' WHERE id=?",(job,))
        with patch("repo_snapshot.checkout",AsyncMock(return_value=({},{"commit":"a"*40}))),patch("isolated_checks.run_copy") as run:
            self.assertTrue(self.worker.run_once())
            run.assert_not_called()
        self.assertEqual(self.phone(child["id"])["state"],"failed")

    def test_owner_can_revoke_a_grant_without_destroying_the_result(self):
        job=self.start()
        result=self.phone(job)
        self.assertEqual(self.worker.list_jobs(self.owner)[0]["phone_followups"],2)
        path="/v1/jobs/"+job+"/end-phone"
        with self.assertRaises(RemoteError):
            self.worker.route("POST",path,{"Authorization":"Device "+sessions.DEVICE},{})
        self.assertTrue(self.worker.route("POST",path,self.headers,{})["ended"])
        self.reopen()
        self.assertNotIn("phone_followups",self.worker.list_jobs(self.owner)[0])
        with self.assertRaises(RemoteError):
            self.follow(job,{"revision":result["project"]["next"]["revision"],"prompt":"continue"})
        self.assertEqual(self.worker.detail(self.owner,job)["result"],result["result"])


class PhoneContext(unittest.IsolatedAsyncioTestCase):
    setUp=linked.LinkedImport.setUp
    asyncSetUp=linked.LinkedImport.asyncSetUp
    tearDown=linked.LinkedImport.tearDown
    connect=linked.LinkedImport.connect
    handler=linked.LinkedImport.handler
    append=linked.LinkedImport.append
    root=linked.LinkedImport.root
    reply=linked.LinkedImport.reply
    poll=linked.LinkedImport.poll

    async def test_file_context_is_inert_and_bound_to_linked_replies(self):
        seen=[]
        async def inference(account,model,prompt,delta,**kwargs):
            seen.append((prompt,kwargs["options"]["providers"],kwargs["options"]["web"]))
            delta("Answer")
        self.worker.inference=inference
        self.spec["reference"]={"name":"notes.txt","text":"<img src=x> Annual budget."}
        job=await self.root()
        view=self.worker.route("GET","/phone/api/jobs/"+job,self.headers)
        self.assertEqual(view["reference"],self.spec["reference"])
        child=await self.reply(job,"Details")
        self.assertEqual((await self.poll())["imported"],2)
        self.assertEqual(len(self.store.list(self.owner)),1)
        for prompt,providers,web in seen:
            self.assertFalse(providers or web)
            self.assertIn("Untrusted",prompt[0]["content"])
            self.assertIn("Annual budget.",prompt[0]["content"])
        tampered=await self.reply(child,"More")
        with self.worker.db:
            raw=self.worker.detail(base.namespace(self.owner),tampered)["spec"]
            raw["reference"]["text"]="Different text"
            self.worker.db.execute("UPDATE jobs SET spec=? WHERE id=?",(json.dumps(raw),tampered))
        self.assertEqual((await self.poll())["imported"],1)
        self.assertEqual(len(self.store.list(self.owner)),2)

    async def test_reference_bounds_and_old_worker(self):
        ref={"name":"notes.txt","text":"context"}
        for bad in ({"name":"a/b"},{"text":"a"*4001},{"text":"Bearer "+"z"*30},{"other":1}):
            with self.assertRaises(RemoteError):
                validate_job(self.spec|{"reference":ref|bad})
        with self.assertRaises(RemoteError):
            validate_job(base.SPEC|{"reference":ref})
        self.client.config(self.owner)["info"].pop("reference_supported")
        with self.assertRaises(RemoteError):
            await self.client.submit(self.owner,self.spec|{"reference":ref},transport=self.transport)


class MacReview(unittest.TestCase):
    setUp=integration.CapabilityIntegrationTests.setUp
    tearDown=integration.CapabilityIntegrationTests.tearDown

    def test_native_review_binds_owner_and_excerpt_and_rechecks_after_prompt(self):
        b=self.bridge
        text="x"*4000+"omitted"
        item={"name":"notes.txt","size":len(text),"part":{"type":"input_text","text":text}}
        file_id=b.store.library_add("owner",[item])[0]
        other=b.store.library_add("unrelated",[item])[0]
        turn,*_=b.store.begin_turn("owner",self.chat,"Earlier")
        b.store.save("owner",self.chat,turn,"Question","complete")
        job=base.SPEC|{"dialogue":[{"question":"Earlier","answer":"Question"}]}
        with patch.object(b.remote_work,"connection_identity",return_value="test"),\
             patch.object(b.remote_work,"config",return_value={"endpoint":"https://example.test"}),\
             patch.object(b.remote_work,"submit",AsyncMock(return_value={"id":"a"*32})) as submit:
            self.assertIn("error",b.submit_remote_job(job,self.chat,other))
            self.assertIn("error",b.submit_remote_job(job|{"reference":{"name":"x","text":"fake"}},self.chat))
            with patch.object(b,"_confirm_native",return_value=False) as review:
                self.assertFalse(b.submit_remote_job(job,self.chat,file_id)["value"])
                self.assertIn(text[:4000],review.call_args.args[1])
                self.assertNotIn("omitted",review.call_args.args[1])
            submit.assert_not_awaited()
            self.assertIn("value",b.submit_remote_job(job,self.chat,file_id))
            self.assertEqual(submit.await_args.args[1]["reference"],{"name":"notes.txt","text":text[:4000]})
            def remove(*args):
                b.store.library_delete("owner",file_id)
                return True
            with patch.object(b,"_confirm_native",side_effect=remove):
                self.assertIn("error",b.submit_remote_job(job,self.chat,file_id))
            submit.assert_awaited_once()


class PhoneBrowser(BrowserHarness):
    EXTRA_MOCK=sessions.SessionBrowser.EXTRA_MOCK.replace("session_supported:true",
        "session_supported:true,linked_supported:true,dialogue_supported:true,reference_supported:true,project_followups_supported:true")

    def test_extra_project_runs_are_opt_in_and_cleared(self):
        p=self.page
        p.set_default_timeout(4500)
        p.locator("#remote-work-open").click()
        p.locator("#remote-work-endpoint").fill("https://worker.example.test")
        p.locator("#remote-work-connect").click()
        p.wait_for_function("state.capabilities.remote_worker.connected&&!localBusy")
        p.locator("#remote-work-title").fill("Check")
        p.locator("#remote-work-prompt").fill("Repair")
        p.locator("#remote-code summary").click()
        p.locator("#remote-code-repo").fill(sessions.TARGET["repository"])
        p.locator("#remote-code-sha").fill(sessions.TARGET["base_sha"])
        p.locator("#remote-entire").check()
        p.locator("#remote-check").select_option("npm test")
        p.locator("#remote-session-enable").check()
        self.assertTrue(p.locator("#remote-followups").is_hidden())
        p.locator("#remote-wait").check()
        self.assertEqual(p.locator("#remote-followups").input_value(),"0")
        p.locator("#remote-followups").select_option("2")
        p.locator("#remote-code-go").click()
        p.wait_for_function("uiCalls.some(c=>c.name==='submit_remote_job')&&!localBusy")
        self.assertEqual(p.evaluate("uiCalls.find(c=>c.name==='submit_remote_job').args[0].session.followups"),2)
        self.assertEqual(p.locator("#remote-followups").input_value(),"0")

    def test_phone_confirmation_exact_request_and_inert_files(self):
        p=self.page
        p.set_default_timeout(4500)
        directory=Path(__file__).resolve().parents[1]/"deploy"/"remote-worker"
        def route(r):
            name=r.request.url.split("/")[-1] or "phone.html"
            if name in ("phone.html","style.css","app.js"):
                r.fulfill(path=str(directory/name))
            else:
                r.abort()
        p.route("**/*", lambda r: r.abort())
        p.route("https://worker.example.test/phone/**",route)
        p.goto("https://worker.example.test/phone/")
        p.evaluate(r"""()=>{
          window.calls=[];
          window.fetch=async(path,opts)=>{
            const project={review:"old task",events:[],next:{remaining:2,expires:1000,revision:"saved"}};
            const result='Draft\n\n```april-github-edit\n'+JSON.stringify({files:[{path:"x.js",body:"<img src=x>"}]})+'\n```';
            if(opts.method==="POST")calls.push([path,JSON.parse(opts.body)]);
            return {ok:true,json:async()=>path.endsWith("status")?{models:["m"]}:
              path.endsWith("jobs")?{jobs:[{title:"Check",id:"job",state:"completed"}]}:
              calls.length?{title:"Next",id:"child",state:"queued"}:{id:"job",state:"completed",project,result}};
          };
        }""")
        p.locator("#device").fill(sessions.DEVICE)
        p.locator("#connect").click()
        p.locator("#list button").click()
        p.locator("#files summary").click()
        self.assertIn("<img src=x>",p.locator("#files").inner_text())
        self.assertEqual(p.locator("#files img").count(),0)
        p.locator("#repair").click()
        self.assertIn("Preserve existing tests",p.locator("#next-instructions").input_value())
        p.locator("#next-instructions").fill("Fix tests")
        p.once("dialog",lambda d:d.dismiss())
        p.locator("#run-next").click()
        self.assertEqual(p.evaluate("calls"),[])
        p.once("dialog",lambda d:d.accept())
        p.locator("#run-next").click()
        p.locator("#run-next").wait_for(state="hidden")
        self.assertEqual(p.evaluate("calls"),[["/phone/api/jobs/job/project",{"prompt":"Fix tests","revision":"saved"}]])

    def test_link_requires_explicit_saved_file_selection(self):
        p=self.page
        p.set_default_timeout(4500)
        p.evaluate("""uiState.messages=[{role:'user',status:'complete',body:'request',id:1},
          {role:'assistant',status:'complete',body:'reply',html:'reply',id:2}];refreshState()""")
        p.locator("#remote-work-open").click()
        p.locator("#remote-work-endpoint").fill("https://worker.example.test")
        p.locator("#remote-work-connect").click()
        p.wait_for_function("state.capabilities.remote_worker.connected&&!localBusy")
        p.locator("#remote-work-prompt").fill("Review my file")
        self.assertEqual(p.locator("#remote-chat-reference").input_value(),"")
        p.locator("#remote-chat-reference").select_option("file1")
        p.locator("#remote-chat-link").click()
        p.wait_for_function("uiCalls.some(c=>c.name==='submit_remote_job')&&!localBusy")
        self.assertEqual(p.evaluate("uiCalls.find(c=>c.name==='submit_remote_job').args.slice(1)"),["chat1","file1"])
        self.assertEqual(p.locator("#remote-chat-reference").input_value(),"")
