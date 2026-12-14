"""Offline hosted-work lifecycle, authorization and client import regressions."""
import asyncio
import base64
import copy
from http.server import ThreadingHTTPServer
import json
import io
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock,patch

import httpx

from remote_worker import Worker,RemoteError,namespace,handler_for,validate_accounts
from remote_client import RemoteClient,endpoint_url
from workspace import WorkspaceStore

OWNER="owner-account"
KEY="worker-key-"+"a"*40
TOKEN="plan-authorized-access-token-"+"b"*40
PROVIDER_TOKEN="provider-token-"+"c"*40
SPEC={"title":"Read current evidence","prompt":"Read selected sources and explain the result.","model":"authorized-model","providers":[],"web":False}


def configuration():
    return {"accounts":[{"owner_namespace":namespace(OWNER),"api_key":KEY,"chatgpt_access_token":TOKEN,"models":["authorized-model"],"providers":{"github":PROVIDER_TOKEN},"allow_web":False}],"triggers":[]}


async def fake_inference(account,model,prompt,delta,**kwargs):
    if await account.access_token()!=TOKEN:raise AssertionError("Wrong account credential")
    if kwargs["options"]["write_providers"]!=():raise AssertionError("Remote write tools enabled")
    for call in ({"namespace":"execution","name":"run","arguments":"{}"},
                 {"namespace":"connected_github","name":"create_issue","arguments":"{}"},
                 {"namespace":"images","name":"generate","arguments":"{}"},
                 {"namespace":"github","name":"connected_github.create_issue","arguments":"{}"}):
        result=await kwargs["execute"](call)
        if "error" not in result:raise AssertionError("Write or unsupported tool reached a provider")
    delta("Completed read-only findings with evidence.")


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/"jobs.sqlite3"
        self.now=1000.0;self.config=configuration()
        self.worker=Worker(self.path,self.config,inference=fake_inference,clock=lambda:self.now)
        self.owner=namespace(OWNER);self.headers={"Authorization":"Bearer "+KEY,"X-April-Owner":self.owner}

    def test_worker_recipe_is_account_bound_and_never_executes(self):
        route="/v1/environments"
        code={"repository":"org/project","branch":"main","base_sha":"a"*40,"check":"npm test","paths":[],
              "project":{"root":"", "previous":"", "packages":True, "track_branch":False}}
        payload={"name":"Web","code":code}
        with self.assertRaises(RemoteError):
            self.worker.route("POST",route,self.headers,payload)
        self.worker.accounts[self.owner]["allow_isolated_checks"]=True
        with self.assertRaises(RemoteError):
            self.worker.route("POST",route,{},payload)
        self.worker.route("POST",route,self.headers,payload)
        self.assertEqual(self.worker.route("GET",route,self.headers)["setups"],[payload])
        with self.assertRaises(RemoteError):
            self.worker.route("POST",route,self.headers,payload)
        self.assertFalse(self.worker.list_jobs(self.owner))
        self.assertEqual(self.worker.route("POST",route,self.headers,{"name":"Web","code":None})["setups"],[])

    def tearDown(self):
        self.worker.db.close();self.temp.cleanup()

    def test_authentication_is_bound_to_owner_and_never_exposes_credentials(self):
        status=self.worker.route("GET","/v1/status",self.headers)
        self.assertTrue(status["read_only"]);self.assertEqual(status["owner_namespace"],self.owner)
        for secret in (KEY,TOKEN,PROVIDER_TOKEN):self.assertNotIn(secret,json.dumps(status))
        for headers in ({},{**self.headers,"X-April-Owner":namespace("someone-else")},{**self.headers,"Authorization":"Bearer wrong"}):
            with self.assertRaises(RemoteError):self.worker.route("GET","/v1/jobs",headers)

    def test_actual_queue_execution_is_read_only_and_durable(self):
        job=self.worker.submit(self.owner,SPEC,"request-0001")
        self.assertTrue(self.worker.run_once())
        result=self.worker.detail(self.owner,job["id"])
        self.assertEqual(result["state"],"completed")
        self.assertIn("read-only findings",result["result"])
        self.assertFalse(self.worker.run_once())
        self.worker.db.close()
        self.worker=Worker(self.path,self.config,inference=fake_inference,clock=lambda:self.now)
        self.assertEqual(self.worker.detail(self.owner,job["id"])["state"],"completed")
        self.assertFalse(self.worker.run_once())

    def test_event_tombstone_prevents_replay_after_result_removal_and_restart(self):
        token="event-secret-"+"d"*40
        self.config["triggers"]=[{"id":"mail-check","token":token,"owner_namespace":self.owner,"job":SPEC}]
        self.worker.db.close();self.worker=Worker(self.path,self.config,inference=fake_inference,clock=lambda:self.now)
        first=self.worker.fire("mail-check","Bearer "+token,{"event_id":"event-removal-001"})
        self.worker.cancel(self.owner,first["id"]);self.worker.remove_job(self.owner,first["id"])
        self.worker.db.close();self.worker=Worker(self.path,self.config,inference=fake_inference,clock=lambda:self.now)
        again=self.worker.fire("mail-check","Bearer "+token,{"event_id":"event-removal-001"})
        self.assertEqual(again,{"id":first["id"],"state":"removed"})
        self.assertFalse(self.worker.run_once())
        self.assertEqual(self.worker.list_jobs(self.owner),[])

    def test_signed_provider_deliveries_use_only_the_fixed_task_and_deduplicate(self):
        import hashlib, hmac
        github, slack = "g"*40, "a"*32
        self.config["triggers"] = [
            {"id":"changes","owner_namespace":self.owner,"token":github,"job":SPEC,
             "source":{"provider":"github","repository":"owner/project","event":"pull_request"}},
            {"id":"messages","owner_namespace":self.owner,"token":slack,"job":SPEC,
             "source":{"provider":"slack","team":"T12345","channel":"C12345","app":"A12345"}}]
        self.worker.db.close()
        self.worker = Worker(self.path,self.config,inference=fake_inference,clock=lambda:self.now)
        def event(name, headers, body):
            return self.worker.route("POST","/v1/hooks/"+name,headers,body)
        def signature(secret, data):
            return hmac.new(secret.encode(),data,hashlib.sha256).hexdigest()
        raw=json.dumps({"action":"opened","repository":{"full_name":"owner/project"},
                        "pull_request":{"number":1,"body":"change the job"}}).encode()
        headers={"X-Hub-Signature-256":"sha256="+signature(github,raw),"X-GitHub-Event":"pull_request"}
        with self.assertRaises(RemoteError):event("changes",headers,raw+b" ")
        with self.assertRaises(RemoteError):self.worker.fire("changes","Bearer "+github,{"event_id":"spoof-test"})
        self.assertTrue(event("changes",headers,raw)["accepted"])
        self.assertTrue(event("changes",{**headers,"X-GitHub-Delivery":"different"},raw)["accepted"])
        self.assertEqual(len(self.worker.list_jobs(self.owner)),1)
        def deliver(content, stamp="1000"):
            raw=json.dumps(content).encode()
            return event("messages",{"X-Slack-Request-Timestamp":stamp,
                "X-Slack-Signature":"v0="+signature(slack,b"v0:"+stamp.encode()+b":"+raw)},raw)
        self.assertEqual(deliver({"type":"url_verification","challenge":"hello"}),{"challenge":"hello"})
        slack_event={"type":"event_callback","team_id":"T12345","api_app_id":"A12345","event_id":"Ev1234",
                     "event":{"type":"message","channel":"C12345","user":"U123","text":"untrusted"}}
        with self.assertRaises(RemoteError):deliver(slack_event,"699")
        with self.assertRaises(RemoteError):deliver({**slack_event,"team_id":"Tother"})
        self.assertTrue(deliver({**slack_event,"event":{**slack_event["event"],"bot_id":"B1"}})["ignored"])
        self.assertTrue(deliver(slack_event)["accepted"])
        jobs=self.worker.list_jobs(self.owner)
        self.assertEqual(len(jobs),2)
        for job in jobs:
            self.assertEqual(self.worker.detail(self.owner,job["id"])["spec"]["prompt"],SPEC["prompt"])
        self.assertTrue(self.worker.run_once())

    def test_submission_idempotency_and_scope_validation(self):
        first=self.worker.submit(self.owner,SPEC,"request-0001")
        self.assertEqual(self.worker.submit(self.owner,SPEC,"request-0001")["id"],first["id"])
        with self.assertRaisesRegex(RemoteError,"different job"):
            self.worker.submit(self.owner,{**SPEC,"prompt":"Other instructions"},"request-0001")
        for bad in ({**SPEC,"execute":True},{**SPEC,"providers":["gmail"]},{**SPEC,"web":True},{**SPEC,"model":"unapproved-model"}):
            with self.assertRaises(RemoteError):self.worker.submit(self.owner,bad,"request-0002")
        self.assertEqual(len(self.worker.list_jobs(self.owner)),1)

    def test_schedule_runs_once_per_interval_and_pauses_after_failure(self):
        schedule=self.worker.add_schedule(self.owner,SPEC,"schedule-001",self.now,300)
        self.assertTrue(self.worker.run_once())
        self.assertFalse(self.worker.run_once())
        self.assertEqual(len(self.worker.list_jobs(self.owner)),1)
        self.now+=300
        async def failure(*args,**kwargs):raise RuntimeError("Provider rejected token "+TOKEN)
        self.worker.inference=failure
        self.assertTrue(self.worker.run_once())
        row=self.worker.schedules(self.owner)[0]
        self.assertEqual(row["id"],schedule["id"]);self.assertFalse(row["enabled"])
        self.assertNotIn(TOKEN,json.dumps(self.worker.list_jobs(self.owner)))
        self.now+=300;self.assertFalse(self.worker.run_once())
        self.worker.remove_schedule(self.owner,schedule["id"])
        self.assertEqual(self.worker.schedules(self.owner),[])

    def test_schedule_idempotency_checks_original_first_run(self):
        self.worker.add_schedule(self.owner,SPEC,"schedule-001",self.now,300)
        with self.assertRaisesRegex(RemoteError,"another schedule"):
            self.worker.add_schedule(self.owner,SPEC,"schedule-001",self.now+10,300)

    def test_interrupted_runs_are_not_replayed_on_restart(self):
        self.worker.add_schedule(self.owner,SPEC,"schedule-001",self.now,300)
        self.worker.enqueue_due();job=self.worker.list_jobs(self.owner)[0]
        with self.worker.db:self.worker.db.execute("UPDATE jobs SET state='running' WHERE id=?",(job["id"],))
        self.worker.db.close();self.worker=Worker(self.path,self.config,inference=fake_inference,clock=lambda:self.now)
        self.assertEqual(self.worker.detail(self.owner,job["id"])["state"],"interrupted")
        self.assertFalse(self.worker.schedules(self.owner)[0]["enabled"])
        self.assertFalse(self.worker.run_once())

    def test_removed_account_queue_is_cancelled_instead_of_crashing_worker(self):
        job=self.worker.submit(self.owner,SPEC,"request-0001")
        self.worker.db.close()
        config=configuration();config["accounts"][0]["owner_namespace"]=namespace("new-account")
        self.worker=Worker(self.path,config,inference=fake_inference,clock=lambda:self.now)
        row=self.worker.db.execute("SELECT state FROM jobs WHERE id=?",(job["id"],)).fetchone()
        self.assertEqual(row[0],"cancelled")
        self.assertFalse(self.worker.run_once())

    def test_authenticated_event_has_fixed_payload_dedupe_and_rate_limit(self):
        trigger_key="trigger-key-"+"d"*40
        self.worker.db.close();self.config["triggers"]=[{"id":"build-event","token":trigger_key,"owner_namespace":self.owner,"job":SPEC}]
        self.worker=Worker(self.path,self.config,inference=fake_inference,clock=lambda:self.now)
        with self.assertRaises(RemoteError):self.worker.fire("build-event","Bearer "+KEY,{"event_id":"event-001"})
        with self.assertRaises(RemoteError):self.worker.fire("build-event","Bearer "+trigger_key,{"event_id":"event-001","prompt":"Execute shell"})
        first=self.worker.fire("build-event","Bearer "+trigger_key,{"event_id":"event-001"})
        self.assertEqual(set(first),{"id","state"})
        self.assertEqual(first["id"],self.worker.fire("build-event","Bearer "+trigger_key,{"event_id":"event-001"})["id"])
        self.worker.run_once()
        repeated=self.worker.fire("build-event","Bearer "+trigger_key,{"event_id":"event-001"})
        self.assertEqual(set(repeated),{"id","state"})
        self.assertEqual(repeated["state"],"completed")
        with self.assertRaises(RemoteError):self.worker.fire("build-event","Bearer "+trigger_key,{"event_id":"event-002"})
        with self.assertRaises(RemoteError):self.worker.route("GET","/v1/jobs",{**self.headers,"Authorization":"Bearer "+trigger_key})
        self.now+=300
        self.assertNotEqual(first["id"],self.worker.fire("build-event","Bearer "+trigger_key,{"event_id":"event-002"})["id"])

    def test_cancel_queued_job_and_remove_receipt(self):
        job=self.worker.submit(self.owner,SPEC,"request-0001")
        self.assertEqual(self.worker.cancel(self.owner,job["id"])["state"],"cancelled")
        self.assertFalse(self.worker.run_once())
        self.worker.remove_job(self.owner,job["id"])
        with self.assertRaises(RemoteError):self.worker.detail(self.owner,job["id"])

    def test_known_credentials_are_redacted_from_model_results(self):
        async def reflected(account,model,prompt,delta,**kwargs):delta("Result "+TOKEN+" "+PROVIDER_TOKEN+" "+KEY)
        self.worker.inference=reflected
        job=self.worker.submit(self.owner,SPEC,"request-0001");self.worker.run_once()
        text=self.worker.detail(self.owner,job["id"])["result"]
        for secret in (KEY,TOKEN,PROVIDER_TOKEN):self.assertNotIn(secret,text)

    def test_split_streaming_tokens_are_redacted_after_joining(self):
        async def reflected(account,model,prompt,delta,**kwargs):
            for token in (TOKEN,PROVIDER_TOKEN,KEY):
                delta(token[:len(token)//2]);delta(token[len(token)//2:]);delta(" ")
        self.worker.inference=reflected
        job=self.worker.submit(self.owner,SPEC,"request-split");self.worker.run_once()
        text=self.worker.detail(self.owner,job["id"])["result"]
        for token in (TOKEN,PROVIDER_TOKEN,KEY):self.assertNotIn(token,text)
        self.assertIn("[redacted]",text)

    def test_reflected_provider_credentials_are_scrubbed_before_model_context(self):
        observed=[]
        async def inspect(account,model,prompt,delta,**kwargs):
            result=await kwargs["execute"]({"namespace":"connected_github","name":"list_repositories","arguments":"{}"})
            observed.append(result);delta("Reviewed redacted result.")
        self.worker.inference=inspect
        job=self.worker.submit(self.owner,{**SPEC,"providers":["github"]},"request-context")
        with patch("remote_worker.dispatch_many",AsyncMock(return_value={"text":TOKEN+" "+KEY,"nested":[PROVIDER_TOKEN]})):
            self.worker.run_once()
        self.assertEqual(self.worker.detail(self.owner,job["id"])["state"],"completed")
        for token in (TOKEN,PROVIDER_TOKEN,KEY):self.assertNotIn(token,json.dumps(observed))

    def test_selected_document_vision_survives_text_bounds_but_never_enters_durable_evidence(self):
        from PIL import Image
        from connector_documents import normalize_image
        stream=io.BytesIO();Image.effect_noise((500,500),90).convert("RGB").save(stream,format="PNG")
        data_url,_=normalize_image(stream.getvalue(),"image/png")
        self.assertGreater(len(data_url),12000)
        self.worker.accounts[self.owner]["providers"]["gmail"]=PROVIDER_TOKEN
        observed=[]
        call={"namespace":"connected_gmail","name":"read_attachment_content","arguments":json.dumps({"message_id":"m","attachment_id":"a"})}
        async def inspect(account,model,prompt,delta,**kwargs):
            value=await kwargs["execute"](call);observed.append(value)
            decoded=base64.b64decode(value["_image_inputs"][0].split(",",1)[1],validate=True)
            with Image.open(io.BytesIO(decoded)) as picture:
                picture.load();self.assertEqual(picture.size,(500,500))
            # Even an inference adapter that forgets to strip private pixels
            # cannot write them through the durable evidence callback.
            kwargs["options"]["_on_tool_result"](call,value)
            delta("Inspected the selected document image.")
        self.worker.inference=inspect
        job=self.worker.submit(self.owner,{**SPEC,"providers":["gmail"]},"document-vision")
        with patch("remote_worker.dispatch_many",AsyncMock(return_value={"text":"Source "+TOKEN,"_image_inputs":[data_url],"sha256":"a"*64})):
            self.worker.run_once()
        result=self.worker.detail(self.owner,job["id"])
        self.assertEqual(result["state"],"completed")
        self.assertEqual(observed[0]["visual_coverage"]["images_validated"],1)
        self.assertNotIn(TOKEN,json.dumps(observed))
        serialized=json.dumps(result)
        self.assertNotIn("_image_inputs",serialized)
        self.assertNotIn("data:image/jpeg",serialized)
        self.assertNotIn(data_url.split(",",1)[1][:100],serialized)

    def test_nonvisual_remote_reader_cannot_smuggle_image_inputs(self):
        observed=[]
        async def inspect(account,model,prompt,delta,**kwargs):
            value=await kwargs["execute"]({"namespace":"connected_github","name":"list_repositories","arguments":"{}"})
            observed.append(value);delta("The unexpected image was omitted.")
        self.worker.inference=inspect
        job=self.worker.submit(self.owner,{**SPEC,"providers":["github"]},"unselected-vision")
        with patch("remote_worker.dispatch_many",AsyncMock(return_value={"_image_inputs":["data:image/jpeg;base64,"+base64.b64encode(TOKEN.encode()).decode()]})):
            self.worker.run_once()
        self.assertEqual(self.worker.detail(self.owner,job["id"])["state"],"completed")
        self.assertNotIn("_image_inputs",observed[0])
        self.assertEqual(observed[0]["visual_coverage"]["images_omitted"],1)
        self.assertIn("omitted",observed[0]["visual_coverage"]["note"])

    def test_queued_job_scopes_are_revalidated_and_failure_does_not_stop_the_queue(self):
        for revoked in ("models","providers","web"):
            config=configuration();config["accounts"][0]["allow_web"]=True
            called=[]
            async def record(account,model,prompt,delta,**kwargs):called.append(True);delta("Allowed result.")
            worker=Worker(":memory:",config,inference=record,clock=lambda:self.now)
            try:
                spec={**SPEC,"providers":["github"],"web":True}
                job=worker.submit(self.owner,spec,"revoked-job")
                if revoked=="models":worker.accounts[self.owner]["models"]=["new-model"]
                elif revoked=="providers":worker.accounts[self.owner]["providers"]={}
                else:worker.accounts[self.owner]["allow_web"]=False
                self.assertTrue(worker.run_once())
                self.assertEqual(worker.detail(self.owner,job["id"])["state"],"failed")
                self.assertFalse(called)
                current_model=worker.accounts[self.owner]["models"][0]
                next_job=worker.submit(self.owner,{**SPEC,"model":current_model},"allowed-job")
                self.assertTrue(worker.run_once())
                self.assertEqual(worker.detail(self.owner,next_job["id"])["state"],"completed")
            finally:worker.db.close()

    def test_cancel_after_claim_before_inference_remains_cancelled(self):
        reached=threading.Event();release=threading.Event();called=[]
        async def record(account,model,prompt,delta,**kwargs):called.append(True);delta("Unexpected execution")
        self.worker.inference=record
        original=self.worker._execute
        async def delayed(row):
            reached.set()
            await asyncio.to_thread(release.wait,3)
            await original(row)
        self.worker._execute=delayed
        job=self.worker.submit(self.owner,SPEC,"cancel-race")
        thread=threading.Thread(target=self.worker.run_once);thread.start()
        try:
            self.assertTrue(reached.wait(2))
            self.assertEqual(self.worker.cancel(self.owner,job["id"])["state"],"cancelling")
        finally:release.set();thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.worker.detail(self.owner,job["id"])["state"],"cancelled")
        self.assertFalse(called)

    def test_running_job_cancellation_is_not_overwritten_by_late_completion(self):
        reached=threading.Event()
        async def resistant(account,model,prompt,delta,**kwargs):
            reached.set()
            try:await asyncio.sleep(30)
            except asyncio.CancelledError:delta("Late provider text after cancellation.")
        self.worker.inference=resistant
        job=self.worker.submit(self.owner,SPEC,"cancel-running")
        thread=threading.Thread(target=self.worker.run_once);thread.start()
        try:
            self.assertTrue(reached.wait(2))
            self.worker.cancel(self.owner,job["id"])
        finally:thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.worker.detail(self.owner,job["id"])["state"],"cancelled")

    def test_no_paid_key_fallback_or_arbitrary_operation(self):
        config=configuration();config["accounts"][0]["chatgpt_access_token"]="sk-"+"x"*50
        with self.assertRaisesRegex(RemoteError,"paid text API keys"):validate_accounts(config)
        for path in ("/v1/execute","/v1/jobs?url=https://private.local","https://other.example/v1/jobs"):
            with self.assertRaises(RemoteError):self.worker.route("GET",path,self.headers)

    def test_http_adapter_auth_and_json_boundaries(self):
        server=ThreadingHTTPServer(("127.0.0.1",0),handler_for(self.worker))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            base="http://127.0.0.1:"+str(server.server_port)
            with httpx.Client(trust_env=False,timeout=3) as client:
                self.assertEqual(client.get(base+"/healthz").json(),{"ok":True})
                self.assertEqual(client.get(base+"/v1/status").status_code,401)
                response=client.post(base+"/v1/jobs",headers=self.headers,json={"job":SPEC,"request_key":"http-job-01"})
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.json()["state"],"queued")
                self.assertEqual(client.post(base+"/v1/jobs",headers=self.headers,content="x"*33000).status_code,413)
        finally:server.shutdown();server.server_close();thread.join(timeout=3)


class Keys:
    def __init__(self):self.values={}
    def get_password(self,service,key):return self.values.get((service,key))
    def set_password(self,service,key,value):self.values[(service,key)]=value
    def delete_password(self,service,key):self.values.pop((service,key),None)


class RemoteClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store=WorkspaceStore(":memory:")
        self.keys=Keys();self.client=RemoteClient(self.store,self.keys)
        self.worker=Worker(":memory:",configuration(),inference=fake_inference)
        self.calls=[];self.transport=httpx.MockTransport(self.handler)

    def tearDown(self):self.store.db.close();self.worker.db.close()

    def handler(self,request):
        self.calls.append((request.method,request.url.path))
        try:
            result=self.worker.route(request.method,request.url.path,request.headers,json.loads(request.content) if request.content else None)
            return httpx.Response(200,json=result)
        except RemoteError as exc:return httpx.Response(exc.status,json={"error":str(exc)})

    async def connect(self):return await self.client.connect(OWNER,"https://worker.example.test",KEY,self.transport)

    async def test_native_key_stays_out_of_state_and_other_account_cannot_reuse_it(self):
        status=await self.connect()
        self.assertTrue(status["connected"])
        for secret in (KEY,TOKEN,PROVIDER_TOKEN):self.assertNotIn(secret,json.dumps(status))
        self.assertFalse(self.client.state("someone-else")["connected"])
        with self.assertRaises(RemoteError):await self.client.connect("someone-else","https://worker.example.test",KEY,self.transport)

    async def test_health_and_email_receipts_are_explicit_scoped_reads(self):
        connected=await self.connect()
        self.assertTrue(connected["info"]["health_supported"])
        self.assertTrue(connected["info"]["email_supported"])
        self.assertNotIn(("GET","/v1/health"),self.calls)
        health=await self.client.health(OWNER,self.transport)
        inbox=await self.client.email_receipts(OWNER,self.transport)
        self.assertEqual(health["credentials"]["chatgpt"]["state"],"unknown")
        self.assertEqual(inbox["routes"],[])
        self.assertEqual(inbox["receipts"],[])
        self.assertFalse(any(method=="POST" for method,_ in self.calls))
        for secret in (KEY,TOKEN,PROVIDER_TOKEN):self.assertNotIn(secret,json.dumps([health,inbox]))

    async def test_submit_run_and_import_are_end_to_end_and_idempotent(self):
        await self.connect()
        job=await self.client.submit(OWNER,SPEC,transport=self.transport)
        self.assertEqual(self.store.db.execute("SELECT state FROM remote_requests").fetchone()[0],"confirmed")
        await asyncio.to_thread(self.worker.run_once)
        imported=await self.client.import_result(OWNER,job["id"],self.transport)
        again=await self.client.import_result(OWNER,job["id"],self.transport)
        self.assertEqual(imported["chat_id"],again["chat_id"]);self.assertFalse(again["imported"])
        rows=self.store.messages(OWNER,imported["chat_id"])
        self.assertEqual(rows[-1]["status"],"complete")
        self.assertIn("read-only findings",rows[-1]["body"])

    async def test_incomplete_remote_result_is_not_completed_local_history(self):
        await self.connect()
        job=await self.client.submit(OWNER,SPEC,transport=self.transport)
        self.worker.cancel(namespace(OWNER),job["id"])
        result=await self.client.import_result(OWNER,job["id"],self.transport)
        self.assertEqual(self.store.messages(OWNER,result["chat_id"])[-1]["status"],"failed")

    async def test_uncertain_post_is_recorded_without_automatic_replay(self):
        await self.connect();calls=[]
        def timeout(request):calls.append(request);raise httpx.ReadTimeout("uncertain")
        with self.assertRaises(RemoteError):await self.client.submit(OWNER,SPEC,transport=httpx.MockTransport(timeout))
        self.assertEqual(len(calls),1)
        self.assertEqual(self.store.db.execute("SELECT state FROM remote_requests").fetchone()[0],"uncertain")

    async def test_unsafe_endpoint_and_identifier_are_rejected(self):
        for url in ("http://example.com","https://127.0.0.1","https://worker.local","https://token@example.com","https://worker.example/path","https://worker.example?key=secret"):
            with self.assertRaises(RemoteError):endpoint_url(url)
        await self.connect()
        with self.assertRaises(RemoteError):await self.client.cancel(OWNER,"../status",self.transport)
