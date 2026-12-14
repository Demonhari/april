"""Adaptive scheduling and opt-in linked conversation regressions."""
import asyncio
import hashlib
import unittest

import test_remote_worker as remote
import remote_threads
from remote_poll import RemoteResultImporter
from remote_worker import RemoteError, Worker


class LinkedImport(unittest.IsolatedAsyncioTestCase):
    setUp = remote.RemoteClientTests.setUp
    tearDown = remote.RemoteClientTests.tearDown
    handler = remote.RemoteClientTests.handler
    connect = remote.RemoteClientTests.connect

    async def asyncSetUp(self):
        self.owner = remote.OWNER
        key = "d"*43
        self.worker.accounts[remote.namespace(self.owner)]["device_key_sha256"] = hashlib.sha256(key.encode()).hexdigest()
        await self.connect()
        self.headers = {"Authorization":"Device "+key}
        self.chat = self.store.create(self.owner)
        self.append("Original")
        self.spec = remote.SPEC | {"dialogue":[{"question":"Original","answer":"Answer"}]}
        self.importer = RemoteResultImporter(self.store)
        self.importer.configure(self.owner,self.client,True)

    def append(self, text):
        mid, *_ = self.store.begin_turn(self.owner,self.chat,text)
        self.store.save(self.owner,self.chat,mid,"Answer","complete")

    async def root(self):
        grant = remote_threads.prepare(self.store,self.owner,self.chat,self.spec)
        job = await self.client.submit(self.owner,self.spec,linked=grant,transport=self.transport)
        self.assertTrue(await asyncio.to_thread(self.worker.run_once))
        return job["id"]

    async def reply(self, parent, prompt):
        path = "/phone/api/jobs/"+parent
        info = self.worker.route("GET",path,self.headers)
        result = self.worker.route("POST",path+"/reply",self.headers,
            {"revision":info["revision"],"request_key":"request-"+prompt,"model":self.spec["model"],"prompt":prompt})
        self.assertTrue(await asyncio.to_thread(self.worker.run_once))
        return result["id"]

    async def poll(self):
        return await self.importer.poll(self.owner,self.client,lambda:None,transport=self.transport)

    async def test_automatic_parent_first_import_and_concurrent_branch(self):
        start = await self.root()
        child = await self.reply(start,"Mobile")
        await self.reply(child,"Later")
        self.assertEqual((await self.poll())["imported"],3)
        messages = self.store.messages(self.owner,self.chat)
        self.assertEqual([m["body"] for m in messages[::2]],["Original",remote.SPEC["prompt"],"Mobile","Later"])
        await self.reply(start,"Sibling")
        self.assertEqual((await self.poll())["imported"],1)
        self.assertEqual((await self.poll())["imported"],0)
        self.assertEqual(len(self.store.list(self.owner)),2)
        self.assertEqual(self.store.messages(self.owner,self.chat),messages)

    async def test_local_changes_reconnect_or_stale_review_do_not_append(self):
        await self.root()
        self.append("Local")
        with self.assertRaises(RemoteError):
            remote_threads.prepare(self.store,self.owner,self.chat,self.spec)
        self.assertEqual((await self.poll())["imported"],1)
        self.assertEqual(len(self.store.messages(self.owner,self.chat)),4)
        self.spec["dialogue"][0]["question"]="Local"
        job = await self.root()
        await self.connect()
        result = await self.client.import_result(self.owner,job,self.transport)
        self.assertNotEqual(result["chat_id"],self.chat)


class AdaptiveWorker(unittest.TestCase):
    setUp = remote.WorkerTests.setUp
    tearDown = remote.WorkerTests.tearDown

    def test_bounded_restart_event_and_stop(self):
        async def infer(account,model,prompt,delta,**kwargs):
            self.assertIn("NEXT STOP",prompt[-1]["content"])
            delta("Progress\nNEXT 4" if self.now==1000 else "Done\nNEXT STOP")
        self.config["triggers"]=[{"id":"issue","token":"e"*43,"owner_namespace":self.owner,"job":remote.SPEC}]
        def reopen():
            self.worker.db.close()
            self.worker = Worker(self.path,self.config,inference=infer,clock=lambda:self.now)
        reopen()
        watch={"limit":5,"stop":"limit","match":"","carry":True,"adaptive":True,"wake":"issue"}
        for changes in ({"limit":21},{"carry":False},{"wake":"unconfigured"}):
            with self.assertRaises(RemoteError):
                self.worker.add_schedule(self.owner,remote.SPEC|{"watch":watch|changes},"bad-request",self.now,900)
        self.worker.add_schedule(self.owner,remote.SPEC|{"watch":watch},"schedule-100",self.now,900)
        self.assertTrue(self.worker.run_once())
        reopen()
        state = lambda:self.worker.schedules(self.owner)[0]
        self.assertEqual(state()["next_due"],4600)
        event = {"event_id":"example-id"}
        with self.assertRaises(RemoteError):
            self.worker.fire("issue","Bearer wrong",event)
        self.assertEqual(state()["next_due"],4600)
        self.worker.fire("issue","Bearer "+"e"*43,event)
        self.assertEqual(state()["next_due"],1900)
        self.assertTrue(self.worker.run_once())  # separately configured trigger job
        self.assertFalse(self.worker.run_once())
        self.now=1900
        self.assertTrue(self.worker.run_once())
        self.assertFalse(state()["enabled"])
        self.assertEqual(state()["watch"]["decision"],"task ended")

    def test_extended_budget_requires_explicit_opt_in(self):
        watch={"limit":96,"stop":"limit","match":"","carry":True,"adaptive":True}
        for changes in ({},{"extended":1},{"extended":True,"limit":97},
                        {"extended":True,"limit":20},{"extended":True,"adaptive":False}):
            with self.assertRaises(RemoteError):
                self.worker.add_schedule(self.owner,remote.SPEC|{"watch":watch|changes},"bad-limit",self.now,900)
        spec = remote.SPEC|{"watch":watch|{"extended":True}}
        self.worker.add_schedule(self.owner,spec,"approved-extended",self.now,900)
        self.assertEqual(self.worker.schedules(self.owner)[0]["spec"],spec)

    def test_ambiguous_response_fails_closed(self):
        watch={"limit":3,"stop":"limit","match":"","carry":True,"adaptive":True}
        self.worker.add_schedule(self.owner,remote.SPEC|{"watch":watch},"schedule-100",self.now,900)
        self.assertTrue(self.worker.run_once())
        self.assertFalse(self.worker.schedules(self.owner)[0]["enabled"])
