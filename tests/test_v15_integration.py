import json
import unittest
from local_tools import execute_tool
from rich import render_block
from connections import Connections
class FakeKeychain:
    def __init__(self):self.data={}
    def get_password(self,service,key):return self.data.get((service,key))
    def set_password(self,service,key,value):self.data[(service,key)]=value
    def delete_password(self,service,key):del self.data[(service,key)]

class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_csv_model_tool(self):
        result=await execute_tool({"namespace":"april","name":"analyze_csv","arguments":json.dumps({"text":"x\n2\n4"})})
        self.assertEqual(result["columns"][0]["mean"],3)
    async def test_old_connections_stay_read_only(self):
        conn=Connections(FakeKeychain())
        conn.set("a","github",{"token":"github_pat_example"})
        self.assertFalse(conn.write_status("a")["github"])
        conn.set("a","github",{"token":"github_pat_example","allow_reviewed_writes":True})
        self.assertTrue(conn.write_status("a")["github"])
        self.assertFalse(conn.write_status("b")["github"])
    async def test_action_is_data_only(self):
        spec={"provider":"gmail","action":"send_mail","arguments":{"to":["a@example.com"],"subject":"Test","body":"<script>alert(1)</script>"}}
        block=render_block("april-action",json.dumps(spec))
        self.assertIn("action-review",block)
        self.assertNotIn("<script>",block)
        self.assertIn("error",await execute_tool({"namespace":"april","name":"send_mail","arguments":"{}"}))
