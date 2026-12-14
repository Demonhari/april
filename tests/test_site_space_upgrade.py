"""Offline checks for hosted consent, revocation, named links and explicit mention review."""
import base64
import hashlib
import json
import os
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx

from deploy.sharing.service import execute
from site_host import configuration
import site_runtime as site
from space_collaboration import exchange, invitation
from tests.test_ui_workspace import BrowserHarness
from tests.test_space_ui import MOCK


class Consent(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, SITE_ORIGIN="https://host.example.org",
            SITE_CONNECTIONS_JSON="{}", SITE_GOOGLE_CLIENT_ID="google-id",
            SITE_GOOGLE_CLIENT_SECRET="google-secret", SITE_GITHUB_CLIENT_ID="git-id",
            SITE_GITHUB_CLIENT_SECRET="git-secret"))
        self.enterContext(patch.object(site,"pending",{}))
        self.enterContext(patch.object(site,"grants",{}))

    def start(self, app):
        start, proof=site.authorize("alice",app)
        self.assertNotIn("secret",start["url"])
        params=parse_qs(urlsplit(start["url"]).query)
        self.assertEqual(params["code_challenge_method"],["S256"])
        self.assertEqual(params["redirect_uri"],["https://host.example.org/_april/oauth/"+app])
        path="/_april/oauth/"+app+"?code=auth&state="+params["state"][0]
        return path,site.FLOW_COOKIE+"="+proof,params["code_challenge"][0]

    def test_browser_binding_pkce_replay_and_revocation(self):
        path,cookie,challenge=self.start("calendar")
        with patch.object(site,"provider_request") as send:
            for p,c in ((path,""),(path,cookie+"a"),(path+"&code=again",cookie),
                        (path.replace("calendar","github"),cookie)):
                with self.assertRaises((ValueError,PermissionError)):
                    site.finish(p,c)
            send.assert_not_called()
            send.return_value=dict(access_token="user-secret",token_type="Bearer",scope=site.CALENDAR_SCOPE)
            site.finish(path,cookie)
            host,route,fields=send.call_args.args
            self.assertEqual((host,route),("oauth2.googleapis.com","/token"))
            digest=hashlib.sha256(fields["code_verifier"].encode()).digest()
            self.assertEqual(challenge,base64.urlsafe_b64encode(digest).decode().rstrip("="))
            with self.assertRaises(PermissionError):
                site.finish(path,cookie)
            with self.assertRaises(PermissionError):
                site.member_read("bob","calendar")
            self.assertTrue(site.disconnect("alice","calendar")["revoked"])
            send.assert_called_with("oauth2.googleapis.com","/revoke",{"token":"user-secret"})
            self.assertFalse(site.grants)

    def test_timeout_and_redirect(self):
        path,cookie,_=self.start("github")
        with patch("http.client.HTTPSConnection") as conn:
            conn.return_value.getresponse.return_value.status=302
            with self.assertRaises(ValueError):
                site.finish(path,cookie)
            conn.assert_called_once_with("github.com",timeout=8)
        self.assertFalse(site.grants)
        path,cookie,_=self.start("github")
        with patch.object(site,"provider_request",return_value=dict(
                access_token="ghu_visitor",token_type="bearer",expires_in=99999)):
            site.finish(path,cookie)
        with patch("site_runtime.time.monotonic",return_value=site.time.monotonic()+3601):
            site.expire()
        self.assertFalse(site.grants)
        export=configuration("host.example.org","public",True)
        self.assertIn("SITE_GOOGLE_CLIENT_ID",export["compose.yaml"])
        self.assertNotIn("google-secret",str(export))


class AccountLinks(unittest.IsolatedAsyncioTestCase):
    async def test_two_credentials_enforced_and_revocable(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("PRAGMA foreign_keys=ON")
        accounts={name:dict(sha256=hashlib.sha256((name*43).encode()).hexdigest(),projects={})
                  for name in "ab"}
        admin="p"*48
        self.enterContext(patch.dict(os.environ,APRIL_TEAM_ACCOUNTS=json.dumps(accounts)))
        def call(op,data,token=admin,user=None):
            return execute(db,op,data,token,admin,1000,user)
        _,page=call("create",dict(title="Doc",body="draft",hours=1,edit=True,restricted=True))
        self.assertNotIn("view",page)
        self.assertNotIn("edit",page)
        doc={"id":page["id"]}
        _,result=call("invite",dict(**doc,name="a",role="edit"))
        key=result["token"]
        for op in ("read","splice","update","comment"):
            for user in (None,"b"*43):
                self.assertEqual(call(op,{},key,user)[0],403)
        origin,link=invitation("https://host.example.org/#team."+key)
        def handler(request):
            self.assertNotIn(key,str(request.url))
            code,value=call("read",{},request.headers["Authorization"][7:],request.headers["X-April-Account"])
            return httpx.Response(code,json=value)
        row=await exchange(origin,link[5:],"read",{},httpx.MockTransport(handler),account_key="a"*43)
        self.assertTrue(row["editable"])
        self.assertEqual(call("update",dict(version=1,body="review"),key,"a"*43)[0],200)
        member=call("members",doc)[1]["items"][0]
        call("remove",dict(**doc,member=member["id"]))
        self.assertEqual(call("read",{},key,"a"*43)[0],404)


class Mention(BrowserHarness):
    EXTRA_MOCK=MOCK

    def test_review_before_prepare(self):
        p=self.page
        p.click("#space-open")
        p.click('[data-space-id="page1"]')
        p.click("#space-discussion summary")
        p.fill("#space-note","@APRIL <img id=unsafe> shorten this")
        p.click("#space-note-add")
        p.get_by_role("button",name="Review @APRIL request").click(timeout=5000)
        self.assertEqual(p.locator("#unsafe").count(),0)
        self.assertIn("untrusted comment",p.input_value("#space-instruction"))
        self.assertFalse(p.evaluate("uiCalls.some(c=>c.name==='space_revision_prompt')"))
        p.click("#space-revise")
        p.wait_for_function("document.getElementById('input').value.includes('shorten this')",timeout=5000)

    def test_named_browser_link_and_comment(self):
        from deploy.sharing.service import application
        import io
        from pathlib import Path
        import tempfile

        tmp=self.enterContext(tempfile.TemporaryDirectory())
        path=str(Path(tmp)/"db")
        account_key="b"*43
        admin="x"*43
        digest=hashlib.sha256(account_key.encode()).hexdigest()
        self.enterContext(patch.dict(os.environ,APRIL_PUBLISH_KEY=admin,APRIL_SHARE_DB=path,
            APRIL_TEAM_ACCOUNTS=json.dumps({"bob":{"sha256":digest,"projects":{}}})))
        def serve(route):
            request=route.request
            raw=request.post_data_buffer or b""
            environ={"REQUEST_METHOD":request.method,"PATH_INFO":urlsplit(request.url).path,
                     "wsgi.input":io.BytesIO(raw),"CONTENT_LENGTH":str(len(raw)),
                     "CONTENT_TYPE":request.headers.get("content-type",""),
                     "HTTP_AUTHORIZATION":request.headers.get("authorization",""),
                     "HTTP_X_APRIL_ACCOUNT":request.headers.get("x-april-account","")}
            response={}
            def start(status,headers):
                response.update(status=int(status[:3]),headers=dict(headers))
            body=b"".join(application(environ,start))
            route.fulfill(body=body,**response)
        p=self.context.new_page()
        p.set_default_timeout(4500)
        p.route("https://sharing.invalid/**",serve)
        p.goto("https://sharing.invalid/")
        p.fill("#key",admin)
        p.fill("#title","Plan")
        p.fill("#source","Protected")
        p.check("#restricted")
        p.on("dialog",lambda dialog:dialog.accept())
        p.click("#create")
        p.click("#pages summary")
        p.fill("#pages input","bob")
        p.select_option("#pages select","comment")
        p.get_by_role("button",name="Create individual link").click()
        link=p.get_by_text("Requires this team account.").inner_text().split()[-1]
        self.assertTrue(link.startswith("https://sharing.invalid/#team."))
        p.goto("about:blank")
        p.goto(link)
        p.fill("#identity-key","z"*43)
        p.click("#identify")
        p.get_by_text("Use the team key assigned to this invitation.").wait_for()
        self.assertTrue(p.is_hidden("#page"))
        p.fill("#identity-key",account_key)
        p.click("#identify")
        p.get_by_text("Protected",exact=True).wait_for()
        self.assertTrue(p.is_hidden("#save"))
        p.click("#discussion summary")
        p.fill("#note","@APRIL Add timing")
        p.click("#comment")
        p.get_by_text("Comment saved.").wait_for()
