"""Two users can safely edit a single expiring copy over the sharing API."""
import os
import sqlite3
import unittest

from tests import test_shared_text as sharing


class LiveTests(unittest.TestCase):
    key = sharing.SharingServiceTests.key
    call = sharing.SharingServiceTests.call

    def setUp(self):
        sharing.SharingServiceTests.setUp(self)
        self.doc=self.call("create",{"title":"Live","body":"🐋 abc xyz","hours":1,"edit":True},expected=201)
        self.a={"version":1,"start":2,"remove":3,"text":"longer","request":"a"*32,"session":"1"*32}
        self.b={"version":1,"start":6,"remove":3,"text":"Z","request":"b"*32,"session":"2"*32}

    def edit(self,op,status=200):
        return self.call("splice",op,self.doc["edit"],status)

    def test_non_overlapping_unicode_edits(self):
        self.assertFalse(self.edit(self.a)["merged"])
        result=self.edit(self.b)
        self.assertTrue(result["merged"])
        self.assertEqual(result["body"],"🐋 longer Z")
        self.assertEqual(result["editors"],2)
        self.assertEqual(result["version"],3)
        self.assertEqual(self.call("read",key=self.doc["view"])["body"],result["body"])
        self.edit(self.b,409)
        self.edit({**self.b,"request":"c"*32,"start":4},409)

    def test_other_order_and_coincident_insertions(self):
        self.edit(self.b)
        self.assertEqual(self.edit(self.a)["body"],"🐋 longer Z")
        self.edit({**self.a,"version":3,"remove":0,"text":"X","request":"3"*32})
        last=self.edit({**self.b,"version":3,"start":2,"remove":0,"text":"Y","request":"4"*32})
        self.assertEqual(last["body"],"🐋 XYlonger Z")

    def test_overlaps_and_whole_document_replacements_stop_automerge(self):
        self.edit(self.a)
        for change in [{"start":3,"remove":0},{"start":1,"remove":4},{"version":12}]:
            self.edit({**self.b,**change},409)
        self.call("update",{"body":"complete","version":2},self.doc["edit"])
        self.edit(self.b,409)
        self.assertEqual(self.call("read",key=self.doc["view"])["body"],"complete")

    def test_rights_bounds_presence_and_revocation(self):
        self.call("splice",self.a,self.doc["view"],403)
        beat={"session":"7"*32,"version":1}
        self.call("read",beat,self.doc["view"],403)
        self.assertEqual(self.call("read",beat,self.doc["edit"])["editors"],1)
        for patch in [{"session":"oops"},{"start":True},{"extra":1},{"start":99},{"text":"\0"},
                      {"request":"abc"},{"text":"ü"*120001},{"remove":0,"text":""}]:
            self.edit({**self.a,**patch},400)
        self.assertEqual(self.edit(self.a)["editors"],2)
        self.assertEqual(self.call("read",beat,self.doc["edit"],now=1012)["editors"],1)
        self.call("revoke",{"id":self.doc["id"]},now=1013)
        self.edit(self.b,404)
        db=sqlite3.connect(os.environ["APRIL_SHARE_DB"])
        self.addCleanup(db.close)
        for table in ["edits","editors"]:
            self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],0)

    def test_history_bounded(self):
        for i in range(101):
            self.edit({**self.a,"version":i+1,"remove":0,"text":"x","request":f"{i:032x}"})
        self.edit(self.b,409)
        self.assertTrue(self.edit({**self.b,"version":2,"start":7})["body"].endswith("Z"))
