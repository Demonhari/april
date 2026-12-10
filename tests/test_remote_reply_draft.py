import copy
import unittest

from remote_client import RemoteClient
from remote_worker import namespace, RemoteError


class StubClient(RemoteClient):
    def __init__(self):
        self.settings = {"endpoint": "https://worker.example.com", "api_key": "example-test-key",
                         "connection_id": "test", "info": {"email_supported": True}}
        self.calls = []
        self.receipt = {"id": "a"*64, "route_id": "route", "job_id": "b"*32,
                        "sender": "owner@example.com", "recipient": "april@example.com",
                        "subject": "Review", "state": "completed", "received": 1,
                        "attachment_count": 0, "attachment_omitted": 0}
        self.route = {"id": "route", "recipient": "april@example.com", "title": "Work",
                      "providers": [], "senders": ["owner@example.com"], "enabled": True, "web": False}
        self.job = {"id": "b"*32, "source": "email", "state": "completed", "result": "Findings"}
        self.rotate = False

    def config(self, owner):
        return self.settings

    async def request(self, owner, method, path, payload=None, *, config=None, transport=None):
        self.calls.append((method, path))
        if path == "/v1/email":
            return {"owner_namespace": namespace(owner), "read_only": True,
                    "receipts": [copy.deepcopy(self.receipt)], "routes": [copy.deepcopy(self.route)]}
        if self.rotate:
            self.settings["connection_id"] = "changed"
        return copy.deepcopy(self.job)


class RemoteReplyDraftTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_read_requests_and_no_send(self):
        client = StubClient()
        result = await client.prepare_email_reply("owner", "a"*64)
        self.assertEqual(result["to"], "owner@example.com")
        self.assertEqual(result["subject"], "Re: Review")
        self.assertFalse(result["sent"])
        self.assertEqual(result["body"], "Findings")
        self.assertEqual(client.calls, [("GET", "/v1/email"), ("GET", "/v1/jobs/"+"b"*32)])

    async def test_reject_invalid_receipt_address_header_and_job(self):
        for field, value in (("state", "failed"), ("sender", "other@example.com"),
                             ("subject", "Hello\nBcc: other@example.com")):
            client = StubClient()
            client.receipt[field] = value
            with self.assertRaises(RemoteError):
                await client.prepare_email_reply("owner", "a"*64)
        client = StubClient()
        client.job["source"] = "manual"
        with self.assertRaises(RemoteError):
            await client.prepare_email_reply("owner", "a"*64)
        client = StubClient()
        client.rotate = True
        with self.assertRaises(RemoteError):
            await client.prepare_email_reply("owner", "a"*64)

    async def test_long_result_is_disclosed(self):
        client = StubClient()
        client.job["result"] = "x"*18000
        draft = await client.prepare_email_reply("owner", "a"*64)
        self.assertTrue(draft["truncated"])
        self.assertEqual(len(draft["body"]), 16000)
