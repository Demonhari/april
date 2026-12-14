"""No external accounts, service creation, logins or project code needed."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from zipfile import ZipFile

from browser_tools import BrowserError, BrowserSession
from chat import ChatError
from remote_coding import validate_target, ProposalError
from remote_worker import validate_job, RemoteError
from scripts import setup_inbox
from tests import test_remote_worker as fixtures
import worker_wheels


class WorkerExtensions(unittest.TestCase):
    setUp=fixtures.WorkerTests.setUp
    tearDown=fixtures.WorkerTests.tearDown

    def test_daily_briefs_use_only_approved_completed_history(self):
        seen=[]
        async def inference(account,model,prompt,delta,**kwargs):
            seen.append(prompt)
            delta(f"Report {len(seen)}")
        self.worker.inference=inference
        watch={"stop":"limit","limit":5,"match":"","carry":True,"history":3}
        for invalid in ({"history":0},{"history":6},{"history":True},{"carry":False}):
            with self.assertRaises(RemoteError):
                validate_job(fixtures.SPEC|{"watch":watch|invalid})
        for name in ("daily","separate"):
            self.worker.add_schedule(self.owner,fixtures.SPEC|{"watch":watch},name+"-routine-12",self.now,86400)
            if name=="daily":
                for _ in range(5):
                    self.assertTrue(self.worker.run_once())
                    self.now+=86400
        self.worker.run_once()
        self.assertEqual(len(seen),6)
        self.assertEqual(len(seen[0]),1)
        self.assertEqual(len(seen[5]),1)
        recent=seen[4][0]["content"]
        self.assertIn("Report 2",recent)
        self.assertIn("Report 4",recent)
        self.assertNotIn("Report 1",recent)
        self.assertIn("untrusted",recent)

    def test_inbox_new_route_requires_review_and_exact_subscription(self):
        plan=setup_inbox.prepare(self.config,self.owner,"mail.example.org","owner@example.org",
            "https://worker.example.org","us-east-1","123456789012","active",True)
        with self.assertRaises(ValueError):
            setup_inbox.check_installed(plan,self.config)
        self.config["email_routes"]=[plan["route"]]
        setup_inbox.check_installed(plan,self.config)
        route=plan["route"]
        arn=route["topic_arn"]
        aws=MagicMock()
        aws.get_caller_identity.return_value={"Account":"123456789012"}
        aws.get_identity_verification_attributes.return_value={"VerificationAttributes":{"mail.example.org":{"VerificationStatus":"Success"}}}
        aws.describe_active_receipt_rule_set.return_value={"Metadata":{"Name":"active"},"Rules":[]}
        aws.get_paginator.return_value.paginate.return_value=[{"Topics":[]}]
        aws.create_topic.return_value={"TopicArn":arn}
        aws.get_topic_attributes.return_value={"Attributes":{"SignatureVersion":"2"}}
        approvals=[]
        setup_inbox.deploy(plan,"subscribe",lambda _:aws,approvals.append)
        self.assertTrue(aws.subscribe.called)
        self.assertFalse(aws.create_receipt_rule.called)
        self.assertIn(route["id"],aws.create_topic.call_args.kwargs["Attributes"]["Policy"])
        sub={"Protocol":"https","Endpoint":aws.subscribe.call_args.kwargs["Endpoint"],"SubscriptionArn":"PendingConfirmation"}
        aws.list_subscriptions_by_topic.return_value={"Subscriptions":[sub]}
        with self.assertRaises(ValueError):
            setup_inbox.deploy(plan,"activate",lambda _:aws,approvals.append)
        self.assertFalse(aws.create_receipt_rule.called)
        sub["SubscriptionArn"]=arn+":confirmed"
        setup_inbox.deploy(plan,"activate",lambda _:aws,approvals.append)
        self.assertEqual(len(approvals),2)
        rule=aws.create_receipt_rule.call_args.kwargs["Rule"]
        self.assertEqual(rule["Recipients"],[route["recipient"]])
        self.assertTrue(rule["ScanEnabled"])
        self.assertEqual(rule["Actions"],[{"SNSAction":{"TopicArn":arn,"Encoding":"UTF-8"}}])

    def test_pinned_wheels_offline_account_hash_and_traversal_checks(self):
        code={"repository":"org/project","branch":"main","base_sha":"a"*40,"check":"python3 -m pytest","paths":[],
              "project":{"root":"", "previous":"", "packages":False,"wheels":True, "track_branch":False}}
        self.assertTrue(validate_target(code)["project"]["wheels"])
        with self.assertRaises(ProposalError):
            validate_target(code|{"check":"npm test"})
        folder=Path(self.temp.name).resolve()
        destination=folder/"copy"
        destination.mkdir()
        cache=folder/self.owner
        cache.mkdir(mode=0o700)
        wheel=cache/"hello-1.2-py3-none-any.whl"
        def build(member):
            with ZipFile(wheel,"w") as archive:
                archive.writestr(member,b'value=1')
            lock={wheel.name:hashlib.sha256(wheel.read_bytes()).hexdigest()}
            return {"april-wheels.json":(json.dumps(lock).encode(),"100644")}
        with patch.dict("os.environ",APRIL_WHEELHOUSE=str(folder)):
            for path in ("../escape","sitecustomize.py","scripts/hook.pth","/absolute","../bad.py"):
                with self.assertRaises(ChatError):
                    worker_wheels.stage(destination,build(path),self.owner)
            contents=build("hello/__init__.py")
            with self.assertRaises(ChatError):
                worker_wheels.stage(destination,contents,"c"*64)
            with self.assertRaises(ChatError):
                worker_wheels.stage(destination,contents|{"hello/exists.py":None},self.owner)
            self.assertEqual(worker_wheels.stage(destination,contents,self.owner),1)
            self.assertEqual((destination/"hello/__init__.py").read_bytes(),b"value=1")
            wheel.write_bytes(b"modified")
            with self.assertRaises(ChatError):
                worker_wheels.stage(destination,contents,self.owner)
        self.assertFalse((folder/"escape").exists())


class BrowserHostTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_tunnel_disallows_host_secrets_profile_forms_and_files(self):
        key="b"*64
        for settings in ({"allow_local":True},{"profile":object()},{"pick_upload":lambda:True},{"allow_websockets":True}):
            with self.assertRaises(BrowserError):
                BrowserSession("owner",lambda *_:True,host_key=key,**settings)
        with self.assertRaises(BrowserError):
            BrowserSession("owner",lambda *_:True,host_key="https://other.invalid")
        session=BrowserSession("owner",lambda *_:True,host_key=key)
        self.addCleanup(session.close)
        for name,args in (("handoff",{"reason":"login"}),("type",{"element":"x","text":"1"}),("downloads",{}),
                          ("press_key",{"element":"x","key":"Enter"}),("upload",{"element":"x"})):
            result=await session.run("owner",{"name":name,"arguments":json.dumps(args)})
            self.assertIn("local browser",result["error"])
        self.assertNotIn(key,str(session.status()))
        route=MagicMock()
        route.abort=AsyncMock()
        route.request.method="POST"
        route.request.is_navigation_request.return_value=False
        await session._route(route)
        route.abort.assert_awaited_once()

    async def test_fresh_context_no_remote_access_to_mac_network_or_downloads(self):
        session=BrowserSession("owner",lambda *_:True,host_key="a"*64)
        self.addCleanup(session.close)
        driver=MagicMock()
        context=MagicMock()
        context.route=AsyncMock()
        context.route_web_socket=AsyncMock()
        context.close=AsyncMock()
        browser=MagicMock()
        browser.new_context=AsyncMock(return_value=context)
        browser.close=AsyncMock()
        driver.chromium.connect=AsyncMock(return_value=browser)
        driver.stop=AsyncMock()
        starter=MagicMock()
        starter.start=AsyncMock(return_value=driver)
        with patch("playwright.async_api.async_playwright",return_value=starter),patch.object(session,"_new_page",AsyncMock()):
            await session._ensure()
        driver.chromium.connect.assert_awaited_once_with("ws://127.0.0.1:18768/"+"a"*64,timeout=12000)
        self.assertFalse(browser.new_context.call_args.kwargs["accept_downloads"])
        self.assertIsNone(browser.new_context.call_args.kwargs["storage_state"])
        context.route.assert_awaited_once()
        context.route_web_socket.assert_awaited_once()
