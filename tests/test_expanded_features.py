import io,json,unittest
import httpx
from artifacts import file_bytes,validate,ArtifactError
from local_tools import compare_numbers
from rich import render_block
from git_changes import prepare_change,ChangeError
from openpyxl import load_workbook

class RichExpansionTests(unittest.TestCase):
    def test_typed_formula_and_literal_string(self):
        spec={"format":"xlsx","title":"Sheet","rows":[["Name","Value"],["=SUM(A1:A2)",3],["B",5],["Total",{"formula":"=SUM(B2:B3)"}]]}
        book=load_workbook(io.BytesIO(file_bytes(spec)))
        self.assertEqual(book.active["A2"].data_type,"s")
        self.assertEqual(book.active["B4"].data_type,"f")
        self.assertEqual(book.active["B4"].value,"=SUM(B2:B3)")
        for bad in ('=WEBSERVICE("https://example.com")',"=SUM(B2:B4)","=SUM(Z1:Z2)","=SUM([external]B2:B3)"):
            spec["rows"][-1][-1]={"formula":bad}
            with self.assertRaises(ArtifactError):validate(spec)
    def test_checklist_is_inert(self):
        html=render_block("april-checklist",json.dumps({"title":"<script>","items":["<img onerror=x>","Safe"]}))
        self.assertIn("checklist-block",html)
        self.assertNotIn("<img",html)
        self.assertNotIn("<script>",html)
    def test_numeric_comparison(self):
        result=compare_numbers([1,2,3],[2,4,6])
        self.assertAlmostEqual(result["correlation"],1)
        self.assertEqual(result["total_percent_change"],100)
        self.assertIsNone(compare_numbers([0],[2])["total_percent_change"])

class CreateReviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_file_is_reviewed_not_written(self):
        head="a"*40
        tree="b"*40
        spec={"repository":"owner/repo","branch":"main","base_sha":head,"message":"Add test",
              "files":[{"path":"test_new.py","operation":"create","body":"assert True\n"}]}
        def handler(request):
            self.assertEqual(request.method,"GET")
            path=request.url.path
            if path.endswith("/git/ref/heads/main"):return httpx.Response(200,json={"object":{"sha":head}})
            if path.endswith("/git/commits/"+head):return httpx.Response(200,json={"tree":{"sha":tree}})
            return httpx.Response(200,json={"tree":[]})
        proposal=await prepare_change(spec,"test",httpx.MockTransport(handler))
        self.assertIn("/dev/null",proposal["diff"])
        self.assertIn("+assert True",proposal["diff"])
        self.assertEqual(proposal["files"][0]["mode"],"100644")
