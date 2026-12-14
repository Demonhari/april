"""Offline tests for the shared typed planner, bound Apps Script and article compiler."""
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

from pypdf import PdfReader
from artifact_workspace import ArtifactWorkspaceMixin
from artifacts import ArtifactError
from latex_article import compile_article
from office_pane import sheets_sidebar

ROOT=Path(__file__).resolve().parents[1]
ARTICLE=r"""\documentclass{article}
\title{Numbers}
\begin{document}
\maketitle
\section{Geometry}
Here is \textbf{an example} and $x_1$.
\[ z = \sqrt{a^2 + b^2} \]
\newpage
<img src="file"> is literal.
\end{document}"""


class ArticleTests(unittest.TestCase):
    def test_pages_and_export(self):
        data,count=compile_article(ARTICLE)
        self.assertEqual(count,2)
        pages=PdfReader(io.BytesIO(data)).pages
        self.assertIn("Geometry",pages[0].extract_text())
        self.assertIn("<img",pages[1].extract_text())
        app=Mock()
        app._action.side_effect=lambda fn:fn()
        app._pick.return_value=None
        app._require.return_value="user"
        self.assertFalse(ArtifactWorkspaceMixin.latex_export(app,ARTICLE,"pdf"))
        app._save_bytes.assert_not_called()
        app._pick.return_value=Path("article")
        ArtifactWorkspaceMixin.latex_export(app,ARTICLE,"pdf")
        app._save_bytes.assert_called_once_with(Path("article.pdf"),data)
        app._require.side_effect=["old","new"]
        with self.assertRaises(ArtifactError):
            ArtifactWorkspaceMixin.latex_export(app,ARTICLE,"tex")
        self.assertEqual(app._save_bytes.call_count,1)

    def test_commands_and_boundaries(self):
        for bad in (r"\input{file}",r"\write18{cmd}",r"\usepackage{a}",r"\newcommand{a}{b}",
                    "$x^2", "{"*20+"x"+"}"*20, "x"*33000):
            with self.subTest(source=bad[:30]),self.assertRaises(ArtifactError):
                compile_article(ARTICLE.replace("Here",bad))


@unittest.skipUnless(shutil.which("node"),"Node unavailable")
class WorkbookTests(unittest.TestCase):
    def test_generated_script_shares_planner_and_rechecks_after_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            project=Path(tmp)/"apps"
            with self.assertRaises(ValueError):
                sheets_sidebar("https://worker.example.org/path",project)
            sheets_sidebar("https://worker.example.org",project)
            code=(project/"Code.gs").read_text()+(project/"Planner.gs").read_text()
            self.assertIn("https://worker.example.org",code)
            self.assertNotIn("getUserProperties",(project/"Sidebar.html").read_text())
            subprocess.run(["node","-e",code+r"""
const assert=require("node:assert/strict");
global.window={};require(process.argv[1]);
const {plan,sensitivity}=window.aprilWorkbook;
const entry={top:0,left:0,rows:300,cols:4,values:[[10,100,4]]};
const grid=sensitivity(entry,10);
assert.equal(grid[3][3],600);
assert.equal(grid[1][1],320);
assert.throws(()=>sensitivity(entry,Infinity));
const conditional={range:0,cell:[2,0],aggregate:"SUMIF",operator:">=",threshold:5,from:[0,0],to:[1,0]};
for(const planner of [plan,aprilPlan_]){
  const run=op=>planner(JSON.stringify([op]),[entry]);
  assert.equal(run(conditional)[0].formula,'=SUMIF(A1:A2,">=5")');
  for(const op of [{operator:'">=5")'},{threshold:"5"},{to:[2,1]},{aggregate:"WEBSERVICE"}])
    assert.throws(()=>run({...conditional,...op}));
  const ops=Array.from({length:250},(_,i)=>({range:0,cell:[i,0],value:1}));
  assert.equal(planner(JSON.stringify(ops),[entry]).length,250);
  assert.throws(()=>planner(JSON.stringify([...ops,ops[0]]),[entry]));
}
let fingerprint="a",writes=0;
const target={canEdit:()=>true,getA1Notation:()=>"A1:D300",getSheet:()=>({}),
  getCell:()=>({setFormula:()=>writes++})};
reviewed_=digest=>{if(fingerprint!==digest)throw Error("stale");return {...entry,target};};
const ui={Button:{YES:1},ButtonSet:{YES_NO:3},alert:()=>{fingerprint="b";return 1;}};
global.SpreadsheetApp={getUi:()=>ui,flush(){}};
global.LockService={getDocumentLock:()=>({waitLock(){},releaseLock(){}})};
assert.throws(()=>applyApril("a",JSON.stringify([conditional])),/stale/);
assert.equal(writes,0);
assert.equal(applyApril("b",JSON.stringify([conditional])),true);
assert.equal(writes,1);
""",str(ROOT/"deploy/remote-worker/excel.js")],check=True)
