import json
import unittest
import httpx
from connections import Connections, read_connected, dispatch, connection_tools, ConnectionError
from github_read import read_repository

class FakeKeychain:
    def __init__(self):self.data={}
    def get_password(self,service,key):return self.data.get((service,key))
    def set_password(self,service,key,value):self.data[(service,key)]=value
    def delete_password(self,service,key):del self.data[(service,key)]

class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_separate_account_credentials(self):
        c=Connections(FakeKeychain())
        c.set("a","github",{"token":"github_pat_fake"})
        self.assertTrue(c.status("a")["github"])
        self.assertFalse(c.status("b")["github"])
        self.assertEqual(c.token("a","github"),"github_pat_fake")
        c.remove("a","github")
        self.assertFalse(c.status("a")["github"])
    async def test_only_selected_connector(self):
        async def forbidden():self.fail("Token was read for unauthorized tool")
        call={"namespace":"connected","name":"read_mail","arguments":'{"message_id":"x"}'}
        self.assertIn("error",await dispatch(call,"render",forbidden))
        self.assertIn("error",await dispatch(call,"",None))
        self.assertEqual(connection_tools(""),[])
    async def test_render_bounded_read(self):
        def handler(req):
            self.assertEqual(req.method,"GET")
            self.assertEqual(req.url.host,"api.render.com")
            self.assertEqual(req.headers["Authorization"],"Bearer test")
            return httpx.Response(200,json=[{"service":{"name":"Swico","id":"srv-test","envVars":{"secret":"never expose"}}}])
        result=await read_connected("render","list_services",{"name":""},"test",httpx.MockTransport(handler))
        self.assertEqual(result,{"services":[{"id":"srv-test","name":"Swico"}]})
    async def test_private_github_token_never_forwarded_to_other_hosts(self):
        head="a"*40
        def handler(req):
            self.assertEqual(req.method,"GET")
            self.assertEqual(req.url.host,"api.github.com")
            self.assertEqual(req.headers["Authorization"],"Bearer fake")
            if req.url.path.endswith("/commits"):
                return httpx.Response(200,json=[{"sha":head,"commit":{"message":"Commit"}}])
            if req.url.path.endswith("/contents"):return httpx.Response(200,json=[])
            if req.url.path.endswith("/branches"):return httpx.Response(200,json=[])
            if req.url.path.endswith("/actions/runs"):return httpx.Response(200,json={"workflow_runs":[]})
            return httpx.Response(200,json={"private":True,"default_branch":"main"})
        result=await read_repository({"repository":"owner/private","path":"","ref":""},httpx.MockTransport(handler),token="fake")
        self.assertEqual(result["visibility"],"private")
        self.assertEqual(result["access"],"read_only")
    async def test_calendar_range_and_read(self):
        with self.assertRaises(ConnectionError):
            await read_connected("calendar","list_events",{"start":"2026-12-01","end":"2027-02-01"},"test",httpx.MockTransport(lambda _:self.fail("invalid range")))
        def handler(req):
            self.assertEqual(req.url.host,"www.googleapis.com")
            self.assertEqual(req.method,"GET")
            return httpx.Response(200,json={"items":[{"id":"meeting","summary":"Meeting"}]})
        result=await read_connected("calendar","list_events",{"start":"2026-12-01T00:00:00+05:30","end":"2026-12-02T00:00:00+05:30"},"test",httpx.MockTransport(handler))
        self.assertEqual(result["events"][0]["summary"],"Meeting")
