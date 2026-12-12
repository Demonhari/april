"""Bounded automatic collection, stale grants, persistence and idempotent imports."""
import asyncio
import json
import threading
import unittest

import httpx

from remote_client import RemoteClient
from remote_poll import RemoteResultImporter
from remote_worker import RemoteError, Worker, namespace
from workspace import WorkspaceStore
from tests.test_remote_worker import OWNER, KEY, SPEC, Keys, configuration, fake_inference


class RemotePollTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.client = RemoteClient(self.store, Keys())
        self.worker = Worker(":memory:", configuration(), inference=fake_inference)
        self.now = 1000
        self.importer = RemoteResultImporter(self.store, clock=lambda: self.now)
        self.calls = []
        self.after_read = None
        self.live = True
        self.guard = threading.RLock()
        self.transport = httpx.MockTransport(self.handle)

    def tearDown(self):
        self.store.db.close(); self.worker.db.close()

    def handle(self, request):
        self.calls.append((request.method, request.url.path))
        self.assertEqual(request.url.host, "worker.example.test")
        try:
            result = self.worker.route(request.method, request.url.path, request.headers,
                json.loads(request.content) if request.content else None)
            if self.after_read:
                self.after_read(request)
            return httpx.Response(200, json=result)
        except RemoteError as error:
            return httpx.Response(error.status, json={"error": str(error)})

    def current(self):
        if not self.live:
            raise RemoteError("Account changed")

    async def connect(self):
        await self.client.connect(OWNER, "https://worker.example.test", KEY, self.transport)

    async def complete(self, count=1):
        jobs = []
        for index in range(count):
            job = self.worker.submit(namespace(OWNER), SPEC, "completed-job-" + str(index))
            await asyncio.to_thread(self.worker.run_once)
            jobs.append(job["id"])
        return jobs

    async def poll(self):
        return await self.importer.poll(OWNER, self.client, self.current, commit_lock=self.guard, transport=self.transport)

    async def test_completed_work_behind_a_full_page_is_reachable(self):
        await self.connect()
        completed, = await self.complete(1)
        with self.worker.db:
            for n in range(100):
                job=self.worker.submit(namespace(OWNER),SPEC,"later-cancelled-job-"+str(n))
                self.worker.cancel(namespace(OWNER),job["id"])
        self.importer.configure(OWNER,self.client,True,60)
        self.calls.clear()
        self.assertEqual((await self.poll())["imported"],1)
        self.assertEqual(self.calls[0],("GET","/v1/jobs"))
        self.assertTrue(self.calls[1][1].startswith("/v1/jobs/before/"))
        self.assertEqual(self.calls[-1],("GET","/v1/jobs/"+completed))
        self.assertTrue(all(method=="GET" for method,_ in self.calls))

    async def test_off_by_default_and_no_provider_request_before_opt_in(self):
        await self.connect(); self.calls.clear()
        self.assertFalse(self.importer.state(OWNER, self.client)["enabled"])
        self.assertFalse((await self.poll())["checked"])
        self.assertEqual(self.calls, [])

    async def test_collects_five_completed_jobs_per_poll_and_persists_idempotency(self):
        await self.connect(); await self.complete(7)
        self.importer.configure(OWNER, self.client, True, 60)
        self.calls.clear()
        self.assertEqual((await self.poll())["imported"], 5)
        self.assertEqual(len(self.calls), 6)
        self.assertTrue(all(method == "GET" for method, _ in self.calls))
        self.assertEqual((await self.poll())["imported"], 2)
        self.importer = RemoteResultImporter(self.store, clock=lambda: self.now)
        self.calls.clear()
        self.assertEqual((await self.poll())["imported"], 0)
        self.assertEqual(self.calls, [("GET", "/v1/jobs")])
        self.assertEqual(len(self.store.list(OWNER)), 7)
        self.assertEqual(self.importer.state(OWNER, self.client)["imported_count"], 7)
        for row in self.store.list(OWNER):
            self.assertEqual(self.store.messages(OWNER, row["id"])[-1]["status"], "complete")

    async def test_partial_and_cancelled_results_stay_manual(self):
        await self.connect()
        job = self.worker.submit(namespace(OWNER), SPEC, "cancelled-job")
        self.worker.cancel(namespace(OWNER), job["id"])
        self.importer.configure(OWNER, self.client, True)
        self.calls.clear()
        self.assertEqual((await self.poll())["imported"], 0)
        self.assertEqual(self.calls, [("GET", "/v1/jobs")])
        self.assertEqual(self.store.list(OWNER), [])

    async def test_connection_replacement_during_result_fetch_cannot_import_or_relabel(self):
        await self.connect(); await self.complete()
        self.importer.configure(OWNER, self.client, True)
        def replace(request):
            if request.url.path.startswith("/v1/jobs/"):
                old = self.client.config(OWNER)
                self.client.cache[namespace(OWNER)] = {**old, "endpoint": "https://new-worker.example.test", "connection_id": "f" * 32}
        self.after_read = replace
        with self.assertRaisesRegex(RemoteError, "changed"):
            await self.poll()
        self.assertEqual(self.store.list(OWNER), [])
        self.assertFalse(self.importer.state(OWNER, self.client)["enabled"])

    async def test_account_change_or_revoked_opt_in_blocks_the_final_import(self):
        await self.connect(); await self.complete()
        self.importer.configure(OWNER, self.client, True)
        def revoke(request):
            if request.url.path.startswith("/v1/jobs/"):
                self.importer.disable(OWNER)
        self.after_read = revoke
        with self.assertRaises(RemoteError): await self.poll()
        self.assertEqual(self.store.list(OWNER), [])
        self.assertFalse(self.importer.state(OWNER, self.client)["enabled"])
        self.importer.configure(OWNER, self.client, True)
        def signout(request):
            if request.url.path.startswith("/v1/jobs/"):
                self.live = False
        self.after_read = signout
        with self.assertRaises(RemoteError): await self.poll()
        self.assertEqual(self.store.list(OWNER), [])

    async def test_reconnecting_same_endpoint_requires_new_import_consent(self):
        await self.connect(); self.importer.configure(OWNER, self.client, True)
        self.assertTrue(self.importer.state(OWNER, self.client)["enabled"])
        await self.connect()
        self.assertFalse(self.importer.state(OWNER, self.client)["enabled"])
        self.calls.clear()
        self.assertFalse((await self.poll())["checked"])
        self.assertEqual(self.calls, [])

    async def test_authorization_failure_pauses_and_transient_failure_backs_off(self):
        await self.connect(); self.importer.configure(OWNER, self.client, True, 60)
        denied = httpx.MockTransport(lambda _: httpx.Response(401, json={"error": "private-provider-message"}))
        result = await self.importer.poll(OWNER, self.client, self.current, transport=denied)
        self.assertTrue(result["paused"])
        state = self.importer.state(OWNER, self.client)
        self.assertFalse(state["enabled"])
        self.assertNotIn("private-provider-message", str(state))
        self.importer.configure(OWNER, self.client, True, 60)
        def timeout(_):
            raise httpx.ReadTimeout("private-host-information")
        result = await self.importer.poll(OWNER, self.client, self.current, transport=httpx.MockTransport(timeout))
        state = self.importer.state(OWNER, self.client)
        self.assertTrue(state["enabled"]); self.assertTrue(result["failed"])
        self.assertEqual(state["next_check"], self.now + 120)
        self.assertNotIn("private-host-information", str(state))
