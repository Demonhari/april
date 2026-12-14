"""Mac-side worker publication with inert receipts and no live GitHub access."""
import copy
import json
from unittest import TestCase
from unittest.mock import patch, AsyncMock

from chat import ChatError
from isolated_checks import snapshot_digest
from tests import test_capability_integration as base
from tests.test_remote_work_ui import REMOTE_MOCK
from tests.test_ui_workspace import BrowserHarness
from worker_publication_capabilities import checked_result, reconstruct

JOB = "e"*32
TARGET = {"repository":"org/repo","branch":"main","base_sha":"a"*40,
          "paths":["add.py"],"project":{"root":"src","packages":False,"previous":"","track_branch":False},
          "check":"python3 -m unittest discover -s tests"}
SPEC = {"title":"Fix","prompt":"Test","model":"example","providers":["github"],"web":False,"code":TARGET}
BEFORE = {"one.py":(b"foo", "100755"), "add.py":None}
DIGEST = snapshot_digest({"one.py":(b"bar", "100755"), "add.py":(b"new","100644")})
PROPOSAL = {k:TARGET[k] for k in ("repository","branch","base_sha")} | {"message":"Test",
    "files":[{"operation":"replace","path":"src/one.py","body":"bar"},
             {"operation":"create","path":"src/add.py","body":"new"}]}
CHECK = {"namespace":"worker","tool":"isolated_check","result":{"commit":"a"*40,
        "check":TARGET["check"],"final":DIGEST,"observed_zero_exit":True,"changed_files":2,
        "receipts":[{"exit":0,"source":DIGEST}]}}
ROW = {"id":JOB,"state":"completed","spec":SPEC,"evidence":[CHECK],
       "result":"Worker report\n\n```april-github-edit\n"+json.dumps(PROPOSAL)+"\n```"}


class Checks(TestCase):
    def test_unverified_or_mismatched_results_are_blocked(self):
        target, proposal, digest = checked_result(ROW,JOB)
        reconstruct(BEFORE,target,proposal,digest,"mock-token")
        for change in ({"state":"failed"},{"id":"d"*32},{"result":ROW["result"]*2},{"evidence":[]},
                       {"evidence":[CHECK,CHECK]},{"result":ROW["result"].replace("org/repo","other/repo")}):
            with self.assertRaises(ChatError):
                checked_result({**ROW,**change},JOB)
        for updates in ({"observed_zero_exit":False},{"commit":"e"*40},{"check":"npm test"},
                        {"changed_files":3},{"receipts":[{"exit":False,"source":DIGEST}]},
                        {"receipts":[{"exit":0,"source":"f"*64}]}):
            with self.assertRaises(ChatError):
                checked_result(ROW|{"evidence":[CHECK|{"result":CHECK["result"]|updates}]},JOB)

    def test_count_cannot_be_a_boolean(self):
        one_file = {**PROPOSAL, "files":PROPOSAL["files"][:1]}
        row = ROW | {"result":ROW["result"].replace(json.dumps(PROPOSAL),json.dumps(one_file)),
                     "evidence":[CHECK | {"result":CHECK["result"] | {"changed_files":True}}]}
        with self.assertRaises(ChatError):
            checked_result(row,JOB)

    def test_reconstruct_requires_exact_bytes_mode_and_scope(self):
        for edits in ({"operation":"create"},{"body":"tampered"},{"path":"other/one.py"},
                      {"mode":"100644"},{"body":"github_pat_"+"a"*20}):
            bad=copy.deepcopy(PROPOSAL)
            bad["files"][0].update(edits)
            with self.assertRaises(ChatError):
                reconstruct(BEFORE,TARGET,bad,DIGEST,"mock-token")
        with self.assertRaises(ChatError):
            reconstruct(BEFORE|{"one.py":(b"foo","100644")},TARGET,PROPOSAL,DIGEST,"mock-token")


class MacReview(TestCase):
    tearDown=base.CapabilityIntegrationTests.tearDown

    def setUp(self):
        base.CapabilityIntegrationTests.setUp(self)
        b=self.bridge
        b.connection_state["github"]=b.write_state["github"]=True
        b.connections.set("owner","github",{"allow_reviewed_writes":True,"token":"local-token"})
        self.worker="initial"
        b.remote_work.connection_identity=lambda owner:self.worker
        b.remote_work.request=AsyncMock(return_value=ROW)
        self.enterContext(patch("worker_publication_capabilities.checkout",
                                AsyncMock(return_value=(BEFORE,{"omitted":2}))))
        ready={**PROPOSAL,"new_branch":"april/review-abc","diff":"actual patch","tree":"b"*40}
        self.prepare=self.enterContext(patch("worker_publication_capabilities.prepare_change",
                                             AsyncMock(return_value=ready)))
        self.receipt={"branch":"april/review-abc","base_branch":"main","repository":"org/repo",
                      "commit":"c"*40,"tree":"d"*40,"base_sha":"a"*40,"url":"https://github.com/org/repo"}
        self.write=self.enterContext(patch("worker_publication_capabilities.apply_change",
                                           AsyncMock(return_value=self.receipt)))

    def review(self):
        r=self.bridge.prepare_worker_publication(JOB,self.chat,"Reviewed repair")
        self.assertIn("value",r,r)
        return r["value"]

    def test_publication_records_new_branch_once_with_ci_binding(self):
        review=self.review()
        self.assertEqual(review["diff"],"actual patch")
        self.assertNotIn("local-token",str(review))
        self.assertEqual(self.prepare.await_args.args[0]["message"],"Reviewed repair")
        self.write.assert_not_called()
        result=self.bridge.approve_worker_publication(review["id"])
        self.assertIn("value",result,result)
        saved=self.bridge.code_workflow.publication("owner",result["value"]["id"])
        self.assertEqual(saved["source_digest"],DIGEST)
        self.assertEqual(saved["chat_id"],self.chat)
        self.assertEqual(saved["verification"]["job"],JOB)
        self.assertIn("error",self.bridge.approve_worker_publication(review["id"]))
        self.write.assert_awaited_once()
        self.bridge.remote_work.request.assert_awaited_once_with("owner","GET","/v1/jobs/"+JOB)

    def test_explicit_review_and_connection_binding(self):
        native=self.bridge._window.create_confirmation_dialog
        native.return_value=False
        self.assertFalse(self.review())
        self.prepare.assert_not_called()
        native.return_value=True
        job=self.review()
        native.return_value=False
        self.assertFalse(self.bridge.approve_worker_publication(job["id"])["value"])
        native.return_value=True
        self.assertIn("error",self.bridge.approve_worker_publication(job["id"]))
        for changed in ("worker","github"):
            job=self.review()
            if changed=="worker": self.worker="another worker"
            else: self.bridge.connections.set("owner","github",{"allow_reviewed_writes":True,"token":"other"})
            self.assertIn("error",self.bridge.approve_worker_publication(job["id"]))
        self.write.assert_not_called()

    def test_uncertain_write_is_consumed_and_recorded(self):
        job=self.review()
        self.write.side_effect=RuntimeError("untrusted error text")
        for _ in range(2):
            result=self.bridge.approve_worker_publication(job["id"])
            self.assertIn("error",result)
            self.assertNotIn("untrusted",str(result))
        self.write.assert_awaited_once()
        self.assertEqual(self.bridge.work_details(self.chat)["value"]["receipts"][0]["status"],"uncertain")


class ReviewUI(BrowserHarness):
    EXTRA_MOCK=REMOTE_MOCK.replace('health_supported:true','health_supported:true,project_supported:true').replace(
        'title:"Completed research"', 'title:"Completed research",project_check:true')+"""
    const beforePublish=pywebview.api;
    pywebview.api=new Proxy(beforePublish,{get(target,name){
      if(name==='worker_environment')return async()=>({value:{events:[{observed_zero_exit:true,final:"hash",changed_files:1}],code:{}}});
      if(name==='prepare_worker_publication')return async(...args)=>{
        uiCalls.push({name,args});
        return {value:{verification:{check:"npm test",omitted:1},repository:"org/example",base_sha:"a",diff:"<img src=x>",branch:"april/review-demo",message:"Fix",id:"exact"}};
      };
      if(name==='approve_worker_publication')return async(...args)=>{
        uiCalls.push({name,args});
        return {value:{id:"published",commit:"abc",branch:"april/review-demo"}};
      };
      return target[name];
    }});
    """

    def test_exact_draft_and_distinct_confirmation(self):
        page=self.page
        page.set_default_timeout(5500)
        page.locator("#remote-work-open").click()
        page.locator("#remote-work-endpoint").fill("https://worker.example.test")
        page.locator("#remote-work-connect").click()
        page.locator("#remote-work-refresh").click()
        page.get_by_text("Inspect project checks",exact=True).click()
        page.locator("#remote-work-jobs input").fill("Repair")
        page.get_by_text("Compare with GitHub",exact=True).click()
        page.get_by_text("<img src=x>",exact=True).wait_for()
        self.assertEqual(page.locator("#remote-work-jobs img").count(),0)
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='approve_worker_publication')"))
        page.get_by_text("Approve new review branch",exact=True).click()
        page.locator("#remote-work-jobs").get_by_text("Check CI and prepare PR",exact=True).wait_for()
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='approve_worker_publication').args"),["exact"])
