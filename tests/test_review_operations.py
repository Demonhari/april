import base64
import copy
import json
import unittest
from email import message_from_bytes

import httpx

from git_changes import prepare_change, apply_change, ReviewQueue, ChangeError
from reviewed_actions import validate_action, execute_action, ActionError


HEAD, TREE, BLOB, COMMIT = (char * 40 for char in "abcf")


class ReviewOperationTests(unittest.IsolatedAsyncioTestCase):
    async def test_rename_and_delete_require_real_sources_and_fresh_branch(self):
        sent = []
        spec = {"repository": "owner/repo", "branch": "main", "base_sha": HEAD, "message": "Move and remove files",
                "files": [{"path": "old.py", "new_path": "new.py", "operation": "rename"},
                          {"path": "unused.py", "operation": "delete"}]}
        def handler(request):
            path = request.url.path
            if path.endswith("/git/ref/heads/main"):
                return httpx.Response(200, json={"object": {"sha": HEAD}})
            if path.endswith("/git/commits/" + HEAD):
                return httpx.Response(200, json={"tree": {"sha": TREE}})
            if path.endswith("/git/trees/" + TREE):
                return httpx.Response(200, json={"tree": [{"path": p, "type": "blob", "mode": "100644", "sha": BLOB} for p in ("old.py", "unused.py")]})
            if path.endswith("/git/blobs/" + BLOB):
                return httpx.Response(200, json={"size": 9, "encoding": "base64", "content": base64.b64encode(b"print(1)\n").decode()})
            self.assertEqual(request.method, "POST")
            data = json.loads(request.content)
            sent.append((path, data))
            if path.endswith("/git/refs"):
                self.assertTrue(data["ref"].startswith("refs/heads/april/review-"))
                return httpx.Response(201, json={"ref": data["ref"], "object": {"sha": COMMIT}})
            return httpx.Response(201, json={"sha": COMMIT})
        transport = httpx.MockTransport(handler)
        prepared = await prepare_change(spec, "scoped", transport)
        self.assertIn("rename from old.py\nrename to new.py", prepared["diff"])
        self.assertIn("deleted file mode 100644\npath unused.py", prepared["diff"])
        queue = ReviewQueue()
        review = queue.add("owner", prepared)
        prepared["files"][0]["body"] = "tampered"
        result = await apply_change(queue.take("owner", review["id"]), "scoped", transport)
        entries = next(body["tree"] for path, body in sent if path.endswith("/git/trees"))
        self.assertEqual([r["path"] for r in entries if r["sha"] is None], ["old.py", "unused.py"])
        encoded = next(body["content"] for path, body in sent if path.endswith("/git/blobs"))
        self.assertEqual(base64.b64decode(encoded), b"print(1)\n")
        self.assertTrue(result["verified"])
        self.assertFalse(result["tests_run"])

    async def test_rename_cannot_overwrite_destination(self):
        spec = {"repository": "owner/repo", "branch": "main", "base_sha": HEAD, "message": "Rename",
                "files": [{"path": "old.py", "new_path": "existing.py", "operation": "rename"}]}
        def handler(request):
            path = request.url.path
            if "/git/ref/" in path:return httpx.Response(200, json={"object": {"sha": HEAD}})
            if "/git/commits/" in path:return httpx.Response(200, json={"tree": {"sha": TREE}})
            if "/git/trees/" in path:return httpx.Response(200, json={"tree": [{"path": p, "type": "blob", "mode": "100644", "sha": BLOB} for p in ("old.py", "existing.py")]})
            return httpx.Response(200, json={"size": 1, "encoding": "base64", "content": base64.b64encode(b"x").decode()})
        with self.assertRaisesRegex(ChangeError, "overwrite"):
            await prepare_change(spec, "scoped", httpx.MockTransport(handler))

    async def test_reviewed_comment_has_minimal_confirmed_receipt(self):
        spec = {"provider": "github", "action": "comment_issue", "arguments": {"repository": "owner/repo", "number": 7, "body": "Verified findings"}}
        def handler(request):
            self.assertEqual(request.url.path, "/repos/owner/repo/issues/7/comments")
            self.assertEqual(json.loads(request.content), {"body": "Verified findings"})
            return httpx.Response(201, json={"id": 99, "html_url": "https://github.com/owner/repo/issues/7#comment-99", "secret": "omit"})
        receipt = await execute_action(spec, "scoped", httpx.MockTransport(handler))
        self.assertTrue(receipt["verified"])
        self.assertEqual(receipt["operation"], "comment_issue")
        self.assertNotIn("secret", receipt)

    async def test_pr_review_rechecks_head_before_posting(self):
        spec = {"provider": "github", "action": "submit_review", "arguments": {"repository": "owner/repo", "number": 7, "head_sha": HEAD, "event": "COMMENT", "body": "Reviewed"}}
        def handler(request):
            self.assertEqual(request.method, "GET")
            return httpx.Response(200, json={"state": "open", "head": {"sha": "d" * 40}})
        with self.assertRaisesRegex(ActionError, "head changed"):
            await execute_action(spec, "scoped", httpx.MockTransport(handler))

    async def test_invitations_are_only_sent_for_reviewed_explicit_attendees(self):
        spec = {"provider": "calendar", "action": "create_event_in_calendar", "arguments": {
            "calendar_id": "team@example.com", "title": "Review", "start": "2026-12-04T16:00:00+05:30", "end": "2026-12-04T17:00:00+05:30",
            "description": "Discussion", "location": "", "attendees": ["colleague@example.com"]}}
        def handler(request):
            self.assertIn("team@example.com", request.url.path)
            self.assertEqual(request.url.params["sendUpdates"], "all")
            self.assertEqual(json.loads(request.content)["attendees"], [{"email": "colleague@example.com"}])
            return httpx.Response(200, json={"id": "event1", "status": "confirmed"})
        receipt = await execute_action(spec, "scoped", httpx.MockTransport(handler))
        self.assertEqual(receipt["calendar_id"], "team@example.com")
        bad = copy.deepcopy(spec)
        bad["arguments"]["attendees"] = ["bad@example.com\nBcc: another@example.com"]
        with self.assertRaises(ActionError):validate_action(bad)

    async def test_reply_verifies_thread_and_sets_provider_message_headers(self):
        spec = {"provider": "gmail", "action": "reply_mail", "arguments": {
            "message_id": "original", "thread_id": "thread1", "to": ["person@example.com"], "subject": "Re: Review", "body": "Confirmed"}}
        def handler(request):
            if request.method == "GET":
                return httpx.Response(200, json={"threadId": "thread1", "payload": {"headers": [{"name": "Message-ID", "value": "<original@example.com>"}]}})
            payload = json.loads(request.content)
            self.assertEqual(payload["threadId"], "thread1")
            message = message_from_bytes(base64.urlsafe_b64decode(payload["raw"]))
            self.assertEqual(message["In-Reply-To"], "<original@example.com>")
            return httpx.Response(200, json={"id": "reply1", "threadId": "thread1"})
        receipt = await execute_action(spec, "scoped", httpx.MockTransport(handler))
        self.assertEqual(receipt["id"], "reply1")

    async def test_render_creation_receipt_does_not_claim_success(self):
        spec = {"provider": "render", "action": "deploy_commit", "arguments": {"service_id": "srv-test", "commit_sha": HEAD, "clear_cache": False}}
        result = await execute_action(spec, "scoped", httpx.MockTransport(lambda request: httpx.Response(201, json={"id": "dep-test", "status": "created"})))
        self.assertTrue(result["deployment_started"])
        self.assertFalse(result["deployment_succeeded"])
        self.assertEqual(result["requested_commit"], HEAD)
