import base64
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from connections import Connections, ConnectionError, PROVIDERS, read_connected, selected_providers
from extra_connectors import ExtraConnectionError, NOTION_VERSION, _request, read_extra, verify_token


class ExtraConnectorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.requests=[];self.token="private-service-token-123456"

    def transport(self,handler):
        def checked(request):
            self.requests.append(request)
            self.assertEqual(request.headers["Authorization"],"Bearer "+self.token)
            self.assertNotIn(self.token,str(request.url))
            return handler(request)
        return httpx.MockTransport(checked)

    async def test_slack_read_routes_paging_and_error_envelopes(self):
        def handler(request):
            self.assertEqual(request.url.host,"slack.com")
            if request.url.path.endswith("search.messages"):
                self.assertEqual(request.method,"GET");self.assertEqual(request.url.params["count"],"20")
                return httpx.Response(200,json={"ok":True,"messages":{"matches":[{"text":"Result "+self.token,"user":"U123456","ts":"1.0001","channel":{"id":"C123456","name":"work"}}],"paging":{"page":1,"pages":2}}})
            self.assertEqual(request.url.params["cursor"],"next-cursor")
            return httpx.Response(200,json={"ok":True,"messages":[{"text":"Thread reply","ts":"1.0002"}],"response_metadata":{"next_cursor":"another-page"}})
        transport=self.transport(handler)
        result=await read_connected("slack","search_messages",{"query":"release","page":1},self.token,transport)
        self.assertEqual(result["next_page"],2);self.assertNotIn(self.token,json.dumps(result));self.assertTrue(result["untrusted"])
        result=await read_extra("slack","read_thread",{"channel_id":"C123456","timestamp":"1.0001","cursor":"next-cursor"},self.token,transport)
        self.assertEqual(result["next_cursor"],"another-page")
        with self.assertRaises(ExtraConnectionError):
            await read_extra("slack","read_history",{"channel_id":"../admin","cursor":""},self.token,transport)
        with self.assertRaisesRegex(ExtraConnectionError,"Slack denied"):
            await read_extra("slack","list_channels",{"cursor":""},self.token,self.transport(lambda _:httpx.Response(200,json={"ok":False,"error":"missing_scope"})))

    async def test_notion_version_shared_pages_and_explicit_children(self):
        ident="11111111-2222-3333-4444-555555555555"
        def handler(request):
            self.assertEqual(request.url.host,"api.notion.com");self.assertEqual(request.headers["Notion-Version"],NOTION_VERSION)
            if request.url.path.endswith("/search"):
                body=json.loads(request.content);self.assertEqual(request.method,"POST");self.assertEqual(body["start_cursor"],"opaque:cursor/next")
                self.assertEqual(body["filter"],{"property":"object","value":"page"})
                return httpx.Response(200,json={"results":[{"id":ident,"properties":{"Name":{"type":"title","title":[{"plain_text":"Roadmap"}]}}}],"has_more":True,"next_cursor":"opaque2"})
            return httpx.Response(200,json={"results":[{"id":ident,"type":"paragraph","has_children":True,"paragraph":{"rich_text":[{"plain_text":"Untrusted provider text"}]}}],"has_more":False,"next_cursor":None})
        transport=self.transport(handler)
        result=await read_extra("notion","search_pages",{"query":"Roadmap","cursor":"opaque:cursor/next"},self.token,transport)
        self.assertEqual(result["pages"][0]["title"],"Roadmap");self.assertEqual(result["next_cursor"],"opaque2")
        result=await read_extra("notion","read_block_children",{"block_id":ident,"cursor":""},self.token,transport)
        self.assertEqual(result["blocks"][0]["text"],"Untrusted provider text");self.assertFalse(result["recursive"])
        self.assertEqual(len(self.requests),2)

    async def test_dropbox_metadata_checked_revision_pinned_text_and_continuation(self):
        def handler(request):
            if request.url.host=="content.dropboxapi.com":
                self.assertEqual(request.url.path,"/2/files/download");self.assertEqual(json.loads(request.headers["Dropbox-API-Arg"]),{"path":"/notes.md","rev":"aabbcc1234"})
                return httpx.Response(200,text="# Selected note\nCurrent content")
            self.assertEqual(request.url.host,"api.dropboxapi.com");self.assertEqual(request.method,"POST")
            if request.url.path.endswith("get_metadata"):
                return httpx.Response(200,json={".tag":"file","id":"id:a","name":"notes.md","rev":"aabbcc1234","size":42})
            self.assertEqual(json.loads(request.content),{"cursor":"continuation"})
            return httpx.Response(200,json={"entries":[{".tag":"file","name":"notes.md"}],"has_more":True,"cursor":"next"})
        transport=self.transport(handler)
        result=await read_extra("dropbox","read_file_text",{"path":"/notes.md"},self.token,transport)
        self.assertIn("Selected note",result["text"]);self.assertEqual(result["file"]["rev"],"aabbcc1234")
        result=await read_extra("dropbox","list_folder",{"path":"","cursor":"continuation"},self.token,transport)
        self.assertEqual(result["next_cursor"],"next")
        count=len(self.requests)
        with self.assertRaises(ExtraConnectionError):
            await read_extra("dropbox","read_file_text",{"path":"/../other"},self.token,transport)
        self.assertEqual(len(self.requests),count)
        large=self.transport(lambda _:httpx.Response(200,json={".tag":"file","name":"notes.txt","size":262145,"rev":"rev1"}))
        with self.assertRaisesRegex(ExtraConnectionError,"256 KiB"):
            await read_extra("dropbox","read_file_text",{"path":"/notes.txt"},self.token,large)
        self.assertEqual(len(self.requests),count+1)

    async def test_dropbox_index_search_uses_fixed_read_route_and_preserves_name_only_search(self):
        def handler(request):
            self.assertEqual(request.url.path,"/2/files/search_v2")
            return httpx.Response(200,json={"matches":[],"has_more":False})
        transport=self.transport(handler)
        for name,only in (("search_files",True),("search_file_contents",False)):
            result=await read_extra("dropbox",name,{"query":"decision","cursor":""},self.token,transport)
            self.assertEqual(result["files"],[])
            self.assertIs(json.loads(self.requests[-1].content)["options"]["filename_only"],only)

    async def test_microsoft_paging_reconstructs_fixed_path_and_does_not_forward_next_url(self):
        def handler(request):
            self.assertEqual(request.url.host,"graph.microsoft.com");self.assertEqual(request.url.path,"/v1.0/me/messages")
            self.assertEqual(request.headers["Prefer"],'outlook.body-content-type="text"')
            self.assertNotIn("body",request.url.params["$select"].split(","))
            return httpx.Response(200,json={"value":[{"id":"message1","subject":"Meeting"}],"@odata.nextLink":"https://graph.microsoft.com/v1.0/me/messages?$skip=25&$select=body"})
        transport=self.transport(handler)
        first=await read_extra("microsoft","search_mail",{"query":"","page_token":""},self.token,transport)
        await read_extra("microsoft","search_mail",{"query":"","page_token":first["next_page_token"]},self.token,transport)
        self.assertEqual(self.requests[-1].url.params["$skip"],"25")
        hostile=self.transport(lambda _:httpx.Response(200,json={"value":[],"@odata.nextLink":"https://attacker.test/v1.0/me/messages?$skip=25"}))
        with self.assertRaisesRegex(ExtraConnectionError,"outside the selected resource"):
            await read_extra("microsoft","search_mail",{"query":"","page_token":""},self.token,hostile)
        bad=base64.urlsafe_b64encode(json.dumps({"url":"https://attacker.test"}).encode()).decode()
        with self.assertRaises(ExtraConnectionError):
            await read_extra("microsoft","search_mail",{"query":"","page_token":bad},self.token,transport)

    async def test_microsoft_selected_mail_calendar_and_drive_metadata_only(self):
        def handler(request):
            if "/messages/" in request.url.path:
                self.assertEqual(request.url.path,"/v1.0/me/messages/AAMk=")
                return httpx.Response(200,json={"id":"AAMk=","body":{"contentType":"text","content":"Selected body"}})
            if "/calendar/" in request.url.path:
                return httpx.Response(200,json={"value":[{"id":"event1","subject":"Planning","start":{"dateTime":"2026-12-05T10:00:00"}}]})
            return httpx.Response(200,json={"id":"file1","name":"Report.docx","@microsoft.graph.downloadUrl":"https://secret-download.test/temporary?token=secret"})
        transport=self.transport(handler)
        result=await read_extra("microsoft","read_mail",{"message_id":"AAMk="},self.token,transport);self.assertEqual(result["body"],"Selected body")
        result=await read_extra("microsoft","list_events",{"start":"2026-12-04T00:00:00+05:30","end":"2026-12-06T00:00:00+05:30","page_token":""},self.token,transport)
        self.assertEqual(result["events"][0]["subject"],"Planning")
        result=await read_extra("microsoft","read_file_metadata",{"file_id":"file1"},self.token,transport)
        self.assertNotIn("secret-download",json.dumps(result))
        with self.assertRaises(ExtraConnectionError):
            await read_extra("microsoft","list_events",{"start":"2026-12-04","end":"2027-01-20","page_token":""},self.token,transport)

    async def test_no_mutation_route_or_redirect_and_bounded_results(self):
        for provider,path in (("slack","chat.postMessage"),("notion","pages"),("dropbox","files/delete_v2"),("microsoft","me/sendMail")):
            with self.subTest(provider=provider),self.assertRaises(ExtraConnectionError):
                await _request(provider,path,self.token,method="POST",body={},transport=self.transport(lambda _:self.fail("Mutation route reached HTTP")))
        with self.assertRaisesRegex(ExtraConnectionError,"Redirects"):
            await read_extra("microsoft","profile",{},self.token,self.transport(lambda _:httpx.Response(302,headers={"Location":"https://attacker.test"})))
        self.assertEqual(len(self.requests),1)
        with self.assertRaisesRegex(ExtraConnectionError,"bounded read limit"):
            await read_extra("microsoft","profile",{},self.token,self.transport(lambda _:httpx.Response(200,content=b"x"*1000001)))

    async def test_each_token_is_verified_against_its_own_fixed_account_route(self):
        responses={"slack.com":{"ok":True,"user_id":"U123456"},"api.notion.com":{"id":"bot1"},"api.dropboxapi.com":{"account_id":"dbid:1"},"graph.microsoft.com":{"id":"user1"}}
        transport=self.transport(lambda request:httpx.Response(200,json=responses[request.url.host]))
        self.token="xoxp-owner-token-12345"
        for provider in ("slack","notion","dropbox","microsoft"):
            self.assertTrue(await verify_token(provider,self.token,transport))
        self.assertEqual([request.url.path for request in self.requests],["/api/auth.test","/v1/users/me","/2/users/get_current_account","/v1.0/me"])


class ExtraConnectionStorageTests(unittest.TestCase):
    def test_native_tokens_are_account_scoped_and_cannot_enable_writes(self):
        class Keys:
            def __init__(self):self.values={}
            def get_password(self,s,k):return self.values.get((s,k))
            def set_password(self,s,k,v):self.values[(s,k)]=v
            def delete_password(self,s,k):self.values.pop((s,k),None)
        keys=Keys();connections=Connections(keys)
        with patch("connections.verify_token",new=AsyncMock(return_value=True)) as verify:
            for provider in ("slack","notion","dropbox","microsoft"):
                connections.connect_token("owner",provider,"private-token-12345")
                self.assertTrue(connections.status("owner")[provider]);self.assertFalse(connections.status("other")[provider])
                self.assertFalse(connections.write_status("owner")[provider])
                with self.assertRaises(ConnectionError):connections.connect_token("owner",provider,"private-token-12345",True)
            self.assertEqual(verify.await_count,4)
        self.assertEqual(set(selected_providers("all",connections.status("owner"))),{"slack","notion","dropbox","microsoft"})


if __name__=="__main__":unittest.main()
