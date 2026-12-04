import io
import json
import math
import tempfile
import unittest
import zipfile
from pathlib import Path
from chat import render
from rich import render_block, math_html
from artifacts import file_bytes, validate, ArtifactError, write_selected
from local_tools import calculate, summarize, ToolError, execute_tool

class RichTests(unittest.TestCase):
    def test_chart_and_injection(self):
        result=render_block("april-chart",json.dumps({"title":"<script>","labels":["A","B"],"values":[-1,2],"type":"bar"}))
        self.assertIn("<svg",result)
        self.assertIn("View data",result)
        self.assertNotIn("<script>",result)
        self.assertIsNone(render_block("april-chart",json.dumps({"title":"Bad","labels":["A"],"values":[float("nan")],"type":"bar"})))
    def test_draft_and_artifact_safe(self):
        out=render_block("april-draft",json.dumps({"title":"Draft","body":"</textarea><script>bad</script>"}))
        self.assertNotIn("<script>",out)
        self.assertIn("&lt;/textarea&gt;",out)
        out=render_block("april-artifact",json.dumps({"format":"docx","title":"Document","body":"Hello"}))
        self.assertIn("artifact-save",out)
        self.assertIsNone(render_block("april-artifact",'{"format":"sh","title":"Bad","body":"rm"}'))
    def test_math_and_highlight(self):
        self.assertIn("<math",math_html(r"\frac{1}{2}",{}))
        out=render("\x60\x60\x60python\nprint('hello')\n\x60\x60\x60")
        self.assertIn("language-python",out)
        self.assertIn("hl-",out)
    def test_data_only_files(self):
        for fmt in ("docx","pdf","md","txt"):
            raw=file_bytes({"format":fmt,"title":"Report","body":"## Heading\nHello <world>"})
            self.assertTrue(raw)
            if fmt=="pdf":self.assertTrue(raw.startswith(b"%PDF"))
            if fmt=="docx":
                with zipfile.ZipFile(io.BytesIO(raw)) as z:self.assertIn("word/document.xml",z.namelist())
        data=file_bytes({"format":"xlsx","title":"Sheet","rows":[["Name","Value"],["=1+1",42]]})
        from openpyxl import load_workbook
        book=load_workbook(io.BytesIO(data))
        self.assertEqual(book.active["A2"].data_type,"s")
        self.assertEqual(book.active["B2"].value,42)
        raw=file_bytes({"format":"pptx","title":"Deck","slides":[{"title":"One","bullets":["A","B"]}]})
        with zipfile.ZipFile(io.BytesIO(raw)) as z:self.assertIn("ppt/slides/slide1.xml",z.namelist())
    def test_invalid_files_and_no_overwrite(self):
        with self.assertRaises(ArtifactError):validate({"format":"xlsx","title":"Bad","rows":[[1,2],[3]]})
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"file.txt"
            write_selected(path,b"one")
            with self.assertRaises(ArtifactError):write_selected(path,b"two")
            self.assertEqual(path.read_bytes(),b"one")

class ToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_calculator_and_stats(self):
        self.assertEqual(calculate("2*(3+4)"),14)
        self.assertEqual(summarize([1,2,3])["median"],2)
        for expr in ("__import__('os')","2**999999","1/0","[1,2]","True"):
            with self.assertRaises(ToolError):calculate(expr)
        result=await execute_tool({"name":"calculate","namespace":"april","arguments":json.dumps({"expression":"3+5"})})
        self.assertEqual(result,{"value":8})
        self.assertIn("error",await execute_tool({"name":"shell","arguments":"{}"}))
