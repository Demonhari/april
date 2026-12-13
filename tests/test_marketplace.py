"""Exercise the actual standalone marketplace, its CSP page and Mac import path."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy.marketplace import service
from plugin_catalog import discover
from plugin_catalog_sources import decode_catalog
from plugin_packages import decode_manifest
from tests.test_plugin_packages import example, Host
from tests.test_ui_workspace import BrowserHarness
from workspace import WorkspaceStore

KEY = "a"*46
ENTRY = {"category":"research","manifest":dict(example(),extensions=[],
         instructions="Verify sources first. <img id=untrusted>",name="Source detective")}


def transport(method,path,raw=b"",authorization="",mime="application/json"):
    response={}
    def start(status,headers):
        response.update(status=int(status[:3]),headers=dict(headers))
    env={"PATH_INFO":path,"REQUEST_METHOD":method,"CONTENT_LENGTH":str(len(raw)),
         "CONTENT_TYPE":mime,"HTTP_AUTHORIZATION":authorization,"wsgi.input":io.BytesIO(raw)}
    response["body"]=b"".join(service.application(env,start))
    return response


def configure(case):
    temp=tempfile.TemporaryDirectory()
    case.addCleanup(temp.cleanup)
    case.path=Path(temp.name)
    auth=patch.dict(os.environ,APRIL_CATALOG_KEY=KEY,APRIL_CATALOG_DB=str(case.path/"catalog.db"))
    auth.start()
    case.addCleanup(auth.stop)


class CatalogTests(unittest.TestCase):
    setUp=configure

    def post(self,op,payload=None,code=200,admin=False):
        value=transport("POST","/"+op,json.dumps(payload or {}).encode(),"Bearer "+KEY if admin else "")
        self.assertEqual(value["status"],code,value["body"][:200])
        return json.loads(value["body"])

    def public(self):
        value=transport("GET","/catalog.json")
        self.assertEqual(value["status"],200)
        self.assertIn("frame-ancestors 'none'",value["headers"]["Content-Security-Policy"])
        self.assertNotIn(KEY.encode(),value["body"])
        return value["body"]

    def test_review_lifecycle_and_native_install(self):
        initial=self.public()
        ticket=self.post("submit",ENTRY,201)
        self.assertEqual(initial,self.public())
        self.assertNotIn(b"Source detective",initial)
        for op in ("pending","reject","approve","withdraw","revision"):
            self.post(op,ticket,403)
        self.assertEqual(self.post("pending",admin=True)["pending"],[{**ticket,"entry":ENTRY}])
        self.post("approve",dict(ticket,digest="x"*64),409,True)
        self.post("approve",ticket,admin=True)
        self.post("approve",ticket,409,True)
        self.post("submit",ENTRY,409)
        snapshot=self.public()
        self.assertIn(ENTRY,decode_catalog(snapshot)["packages"])
        file=self.path/"marketplace.json"
        file.write_bytes(snapshot)
        store=WorkspaceStore(self.path/"local.db")
        self.addCleanup(store.db.close)
        host=Host(store,file)
        approvals=[]
        host._confirm_native=lambda title,text: approvals.append(text) or True
        host.plugin_catalog_import()
        result=host.plugin_packages_discover()["value"]["items"]
        self.assertEqual(len(result),len(discover()["items"])+1)
        listing=result[-1]
        review=host.review_catalog_package(listing["manifest"]["id"],listing["catalog_digest"])["value"]
        self.assertEqual(review["manifest"],ENTRY["manifest"])
        self.assertEqual(host._packages().list("owner"),[])
        self.assertEqual(approvals,[])
        self.assertIn("value",host.install_plugin_package(review["review_id"]))
        self.assertEqual(len(approvals),1)
        self.post("revision",ENTRY,409,True)
        updated=dict(ENTRY,manifest=dict(ENTRY["manifest"],version="2.0.0"))
        rev=self.post("revision",updated,201,True)
        self.assertEqual(snapshot,self.public())
        self.post("approve",rev,admin=True)
        self.post("withdraw",ticket,409,True)
        self.assertIn(updated,decode_catalog(self.public())["packages"])
        self.post("withdraw",rev,admin=True)
        self.assertEqual(self.public(),initial)
        self.post("submit",ENTRY,409)
        self.assertEqual(host._packages().list("owner")[0]["manifest"],ENTRY["manifest"])

    def test_rejection_expiry_format_and_secrets(self):
        for bad in [dict(ENTRY,category="x.js"),dict(ENTRY,manifest=example()),{},
                    *(dict(ENTRY,manifest=dict(ENTRY["manifest"],**fields)) for fields in
                      [{"id":"april.overwrite"},{"instructions":"token=private"},{"script":"forbidden"},
                       {"name":"a\u202eb"},{"extensions":[{}]},{"providers":["not-a-provider"]}])]:
            self.post("submit",bad,400)
        self.assertEqual(transport("POST","/submit",b'{"category":"x","category":"x"}')["status"],400)
        self.assertEqual(transport("POST","/submit",b"a"*131073)["status"],400)
        initial=self.public()
        ticket=self.post("submit",ENTRY,201)
        self.post("reject",ticket,admin=True)
        self.post("approve",ticket,409,True)
        with patch.object(service.time,"time",return_value=1000):
            expiring=self.post("submit",ENTRY,201)
        self.post("approve",expiring,409,True)
        self.assertEqual(self.public(),initial)

    def test_capacity_failure_rolls_back_and_health_fails_closed(self):
        ticket=self.post("submit",ENTRY,201)
        with patch("plugin_catalog_sources.MAX_CATALOG_PACKAGES",len(service.BUNDLED)):
            self.post("approve",ticket,409,True)
        self.assertEqual(len(self.post("pending",admin=True)["pending"]),1)
        self.assertNotIn(b"Source detective",self.public())
        self.assertEqual(transport("GET","/healthz")["status"],200)
        with patch.dict(os.environ,APRIL_CATALOG_KEY=""):
            self.assertEqual(transport("GET","/healthz")["status"],503)
        for path in ("/pending","/../service.py","/approve"):
            self.assertEqual(transport("GET",path)["status"],404)


class MarketplaceBrowserTests(BrowserHarness):
    EXTRA_MOCK = """
    window.pywebview.api=new Proxy(window.pywebview.api,{get(target,name){
      if(["plugin_packages_list","plugin_drafts_list"].includes(name))return async()=>({value:[]});
      if(name==="plugin_packages_discover")return async()=>({value:{items:[],categories:[],notice:"Local"}});
      return target[name];
    }});
    """

    def test_moderate_search_and_download_in_browser(self):
        from playwright.sync_api import expect
        configure(self)
        history=[]
        def respond(route):
            request=route.request
            path=request.url.split(".invalid")[-1]
            auth=request.headers.get("authorization","")
            history.append((path,auth))
            route.fulfill(**transport(request.method,path,request.post_data_buffer or b"",auth,
                                      request.headers.get("content-type","")))
        page=self.context.new_page()
        page.on("dialog",lambda dialog:dialog.accept())
        page.on("pageerror",lambda error:self.errors.append(str(error)))
        page.route("https://market.invalid/**",respond)
        page.set_default_timeout(5000)
        page.goto("https://market.invalid/")
        page.locator("#search").fill("detective")
        expect(page.locator("#count")).to_contain_text("0 of")
        page.locator("#contribute summary").click()
        page.locator("#group").fill(ENTRY["category"])
        page.locator("#manifest").fill(json.dumps(ENTRY["manifest"]))
        page.locator("#send").click()
        expect(page.locator("#result")).to_contain_text("Queued")
        page.locator("#curate summary").click()
        page.locator("#key").fill(KEY)
        page.locator("#review").click()
        page.get_by_role("button",name="Approve",exact=True).click()
        expect(page.locator("#cards article")).to_have_count(1)
        page.locator("#cards summary").click()
        expect(page.locator("#cards pre")).to_contain_text("<img")
        self.assertEqual(page.locator("#untrusted").count(),0)
        with page.expect_download() as pending:
            page.locator("#cards button").click()
        self.assertEqual(decode_manifest(pending.value.path().read_bytes()),ENTRY["manifest"])
        self.assertTrue(all(not auth for path,auth in history if path not in service.ADMIN))
        page.get_by_role("button",name="Withdraw",exact=True).click()
        expect(page.locator("#cards article")).to_have_count(0)
        page.locator("#clear").click()
        expect(page.locator("#key")).to_have_value("")

    def test_desktop_marketplace_is_an_explicit_external_link(self):
        page=self.page
        page.set_default_timeout(5000)
        for selector in ("#capabilities","#plugin-packages-open","#plugin-package-discover"):
            page.locator(selector).click()
        page.get_by_text("Community marketplace",exact=True).click()
        for url in ("http://market.invalid","https://key@market.invalid","https://market.invalid/?id=test"):
            page.locator("#plugin-market-url").fill(url)
            page.locator("#plugin-market-open").click()
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='open_link')"))
        page.locator("#plugin-market-url").fill("https://market.invalid")
        page.locator("#plugin-market-open").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='open_link'&&c.args[0]==='https://market.invalid')")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='install_plugin_package')"))
