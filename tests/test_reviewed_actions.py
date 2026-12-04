import base64
import json
import unittest
from email import message_from_bytes
import httpx
from reviewed_actions import ActionQueue, ActionError, validate_action, execute_action
def mail():
    return {"provider":"gmail","action":"send_mail","arguments":{"to":["example@example.com"],"subject":"Hello","body":"Original"}}

class ReviewedTests(unittest.IsolatedAsyncioTestCase):
    async def test_review_is_exact_and_one_use(self):
        queue=ActionQueue()
        spec=mail()
        review=queue.add("owner",spec)
        spec["arguments"]["body"]="Changed"
        with self.assertRaises(ActionError):queue.take("other",review["id"])
        self.assertEqual(queue.take("owner",review["id"])["arguments"]["body"],"Original")
        with self.assertRaises(ActionError):queue.take("owner",review["id"])
    async def test_mail(self):
        spec=mail()
        spec["arguments"]["subject"]="Hello\r\nBcc: bad@example.com"
        with self.assertRaises(ActionError):validate_action(spec)
        def handler(req):
            self.assertEqual(req.method,"POST")
            self.assertEqual(req.url.host,"gmail.googleapis.com")
            self.assertEqual(req.headers["Authorization"],"Bearer fake")
            msg=message_from_bytes(base64.urlsafe_b64decode(json.loads(req.content)["raw"]))
            self.assertEqual(msg["To"],"example@example.com")
            return httpx.Response(200,json={"id":"message","secret":"ignore"})
        self.assertEqual((await execute_action(mail(),"fake",httpx.MockTransport(handler)))["id"],"message")
    async def test_render_reject_redirect(self):
        spec={"provider":"render","action":"deploy_commit","arguments":{"service_id":"srv-test","commit_sha":"a"*40,"clear_cache":False}}
        def handler(req):
            self.assertEqual(req.url.host,"api.render.com")
            self.assertEqual(json.loads(req.content)["commitId"],"a"*40)
            return httpx.Response(302,headers={"Location":"https://example.org"})
        with self.assertRaises(ActionError):await execute_action(spec,"fake",httpx.MockTransport(handler))
    async def test_merge_checks_head(self):
        spec={"provider":"github","action":"merge_pr","arguments":{"repository":"owner/repo","number":1,"base":"main","head_sha":"a"*40}}
        def handler(req):
            self.assertEqual(req.method,"GET")
            return httpx.Response(200,json={"state":"open","head":{"sha":"b"*40},"base":{"ref":"main"}})
        with self.assertRaises(ActionError):await execute_action(spec,"fake",httpx.MockTransport(handler))
    async def test_drive_and_calendar(self):
        spec={"provider":"drive","action":"create_document","arguments":{"title":"Report","body":"Text"}}
        def handler(req):
            self.assertEqual(req.url.host,"www.googleapis.com")
            self.assertIn(b"application/vnd.google-apps.document",req.content)
            return httpx.Response(200,json={"id":"doc"})
        self.assertEqual((await execute_action(spec,"fake",httpx.MockTransport(handler)))["id"],"doc")
        spec={"provider":"calendar","action":"create_event","arguments":{"title":"Review","start":"2026-12-04T16:00:00+05:30","end":"2026-12-04T17:00:00+05:30","description":"<b>x</b>","location":""}}
        def calendar(req):
            self.assertEqual(req.url.params["sendUpdates"],"none")
            self.assertEqual(json.loads(req.content)["description"],"&lt;b&gt;x&lt;/b&gt;")
            return httpx.Response(200,json={"id":"event"})
        self.assertEqual((await execute_action(spec,"fake",httpx.MockTransport(calendar)))["id"],"event")
