"""Offline integration of the worker, private viewer, Office pane, and project membership."""
import base64
import hashlib
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import threading
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import office_pane
import private_site
from remote_worker import RemoteError,handler_for,validate_accounts
from site_bundle import bundle
from tests import test_remote_worker as fixtures
from tests.test_ui_workspace import BrowserHarness

ROOT=Path(__file__).resolve().parents[1]
KEY="A"*43


class ServiceTests(unittest.TestCase):
    setUp=fixtures.WorkerTests.setUp
    tearDown=fixtures.WorkerTests.tearDown

    def test_office_only_access(self):
        office={"Authorization":"Office "+KEY}
        route="/office/api/draft"
        body={"id":"d"*32,"selection":"a paragraph","prompt":"Improve phrasing"}
        with self.assertRaises(RemoteError):
            self.worker.route("POST",route,office,body)
        account=self.config["accounts"][0]
        account["office_key_sha256"]=hashlib.sha256(account["api_key"].encode()).hexdigest()
        with self.assertRaises(RemoteError):
            validate_accounts(self.config)
        digest=hashlib.sha256(KEY.encode()).hexdigest()
        account["office_key_sha256"]=digest
        validate_accounts(self.config)
        self.worker.accounts[self.owner]["office_key_sha256"]=digest
        with self.assertRaises(RemoteError):
            self.worker.route("GET","/v1/jobs",office)
        job=self.worker.route("POST",route,office,body)
        self.worker.run_once()
        result=self.worker.route("GET",route+"/"+job["id"],office)
        self.assertEqual(result,{"state":"completed","text":"Completed read-only findings with evidence."})
        other=self.worker.submit(self.owner,fixtures.SPEC,"b"*32)
        with self.assertRaises(RemoteError):
            self.worker.route("GET",route+"/"+other["id"],office)
        with self.assertRaises(RemoteError):
            self.worker.route("POST",route,office,body|{"selection":KEY})
        root=ET.fromstring(office_pane.manifest("https://worker.example.org"))
        self.assertEqual({i.attrib["Name"] for i in root.findall(".//{*}Host")},{"Document","Workbook","Presentation"})
        with self.assertRaises(ValueError):
            office_pane.manifest("http://bad.example/path")

    def test_project_search_scopes_latest_file_discussion_and_context(self):
        from deploy.sharing.team import team
        accounts={"Alice":{"sha256":hashlib.sha256(KEY.encode()).hexdigest(),"projects":{"demo":"owner"}}}
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        with patch.dict(os.environ,APRIL_TEAM_ACCOUNTS=json.dumps(accounts)):
            def call(action,**fields):
                return team(db,KEY,{"project":"demo","action":action,**fields},1000)
            call("save",version=0,file="report.md",body="obsolete connector")
            call("save",version=1,file="report.md",body="connector release")
            call("message",version=2,file="report.md",body="connector updates")
            status,data=call("search",query="connector")
            self.assertEqual(status,200)
            self.assertEqual({r["text"] for r in data["results"]},{"connector release","connector updates"})
            self.assertEqual(call("search",query="connector",project="private")[0],403)


class WebTests(BrowserHarness):
    def setUp(self):
        fixtures.WorkerTests.setUp(self)
        self.page=self.browser.new_page()
        self.page.set_default_timeout(4000)
        self.addCleanup(self.page.close)

    tearDown=fixtures.WorkerTests.tearDown

    def test_encrypted_link_expires_and_can_be_revoked(self):
        server=ThreadingHTTPServer(("127.0.0.1",0),handler_for(self.worker))
        self.addCleanup(server.server_close)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join,3)
        self.addCleanup(server.shutdown)
        base="http://127.0.0.1:%d/preview/"%server.server_port
        def publish():
            source,_=bundle({"index.html":b'<h1>Confidential</h1><script>document.querySelector("h1").append("!")</script>'})
            ident,key,raw=private_site.pack(source)
            self.assertNotIn(b"Confidential",raw)
            result=self.worker.route("POST","/v1/previews",self.headers,
                {"id":ident,"part":0,"final":True,"data":base64.b64encode(raw).decode()})
            self.assertEqual(result,{"received":0,"ready":True})
            return ident,base+"#"+ident+"."+key.hex()
        ident,url=publish()
        self.page.goto(url)
        self.assertEqual(self.page.frame_locator("iframe").locator("h1").inner_text(),"Confidential!")
        self.assertEqual(self.page.url,base)
        self.assertEqual(self.page.frames[1].evaluate("self.origin"),"null")
        self.worker.route("POST","/v1/previews",self.headers,{"id":ident,"revoke":True})
        self.assertEqual(self.page.request.get(base+ident).status,404)
        ident,url=publish()
        self.now+=601
        self.assertEqual(self.page.request.get(base+ident).status,404)

    def test_excel_stale_and_formula_replacements_are_rejected(self):
        self.page.route("**/*",lambda r:r.abort())
        self.page.set_content((ROOT/"deploy/remote-worker/office.html").read_text().split("<body>")[1])
        self.page.evaluate("""()=>{
          window.Office={HostType:{Excel:'excel'},onReady:fn=>fn({host:'excel'})};
          window.cell={rowCount:1,columnCount:1,values:[['A']],formulas:[['A']],address:'Sheet!A1',load(){}};
          window.Excel={run:fn=>fn({sync:async()=>{},workbook:{getSelectedRange:()=>cell}})};
        }""")
        self.page.add_script_tag(path=str(ROOT/"deploy/remote-worker/office.js"))
        self.page.click("#read")
        self.page.fill("#draft"," =1+2")
        self.page.click("#apply")
        self.assertEqual(self.page.evaluate("cell.values"),[["A"]])
        self.page.fill("#draft","B")
        self.page.evaluate("cell.address='Sheet!A2'")
        self.page.click("#apply")
        self.assertEqual(self.page.evaluate("cell.values"),[["A"]])
        self.page.evaluate("cell.address='Sheet!A1'")
        self.page.click("#apply")
        self.assertEqual(self.page.evaluate("cell.values"),[["B"]])

    def test_merge_separate_fields_and_keep_conflicts_for_review(self):
        source=(ROOT/"deploy/sharing/ui.js").read_text()
        self.page.add_script_tag(content=source[source.index("function structuredMerge"):source.index("async function structuredSave")])
        for fmt in ["xlsx","pptx"]:
            def doc(a,b):
                return json.dumps({"format":fmt,"content":[[a,b]]})
            merge="""data=>{try{return JSON.parse(structuredMerge(...data)).content}catch{return 'conflict'}}"""
            self.assertEqual(self.page.evaluate(merge,[doc(0,0),doc(0,1),doc(2,0)]),[[2,1]])
            self.assertEqual(self.page.evaluate(merge,[doc(0,0),doc(0,1),doc(0,2)]),"conflict")
