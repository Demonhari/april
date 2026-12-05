import base64
import io
import json
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import AsyncMock, patch

from artifacts import ArtifactError,file_bytes,validate
from artifact_quality import clear_owner,start_review,next_review,reviewed_file,prepare_feedback
from chart_render import render_chart,validate_chart
from csv_workbook import create_workbook
from diagram import flowchart_svg


def svg(value):
    start=value.index("<svg");end=value.index("</svg>",start)+6
    return ET.fromstring(value[start:end])


class StaticDiagramTests(unittest.TestCase):
    def test_flow_directions_decisions_labels_subgraphs_and_cycles(self):
        for direction in ("TD","TB","BT","LR","RL"):
            result=flowchart_svg("flowchart "+direction+'\nsubgraph Work[Current work]\nA[Start] --> B{Ready?}\nB -->|yes| C[Run]\nB -->|no| A\nC --> C\nend')
            self.assertIsNotNone(result,direction);root=svg(result)
            self.assertTrue(any(node.tag.endswith("polygon") for node in root.iter()))
            self.assertIn("Current work",result);self.assertIn("Ready?",result);self.assertIn("yes",result)
        self.assertIn("One",flowchart_svg('graph LR\nA[One] --> B[Two] --> C[Three]'))

    def test_sequence_relations_state_and_schedules_are_real_svg(self):
        examples={
            "sequenceDiagram":"participant U as User\nparticipant A as APRIL\nautonumber\nU->>+A: Read repository\nloop Check sources\nA-->>U: Source evidence\nend\nA-->>-U: Report\nNote over U,A: Review outcome",
            "classDiagram":"class Animal {\n+String name\n+walk()\n}\nAnimal <|-- Duck",
            "erDiagram":"CUSTOMER {\nstring name PK\n}\nCUSTOMER ||--o{ ORDER : places",
            "stateDiagram-v2":"[*] --> Idle\nstate choice <<choice>>\nIdle --> choice: begin\nchoice --> Active: valid\nActive --> Idle: pause\nActive --> [*]",
            "timeline":"title Delivery\nsection Development\nDecember : Build : Review\nJanuary : Release",
            "gantt":"dateFormat YYYY-MM-DD\ntitle Delivery\nsection Build\nImplementation :a, 2026-12-01, 3d\nReview :after a, 2d",
            "pie":"title Budget\n\"People\" : 70\n\"Services\" : 30",
            "xychart-beta":"title \"Sales\"\nx-axis [\"Jan\",\"Feb\"]\ny-axis \"Amount\" 0 --> 100\nbar [10,20]\nbar [12,24]",
        }
        for kind,body in examples.items():
            result=flowchart_svg(kind+"\n"+body)
            self.assertIsNotNone(result,kind);self.assertGreater(len(list(svg(result).iter())),5,kind)
        self.assertIn("2026-12-04 to 2026-12-06",flowchart_svg("gantt\ndateFormat YYYY-MM-DD\nFirst :a, 2026-12-01, 3d\nNext :after a, 2d"))

    def test_unicode_labels_and_state_markers_preserve_semantics(self):
        result=flowchart_svg('flowchart LR\nA["മലയാളം தமிழ் 😀"] --> B[Done]')
        svg(result);self.assertIn("മലയാളം தமிழ் 😀",result)
        for value in ("\ufffe","\uffff","\ud800"):
            self.assertIsNone(flowchart_svg('flowchart TD\nA["'+value+'"]'))
        state=flowchart_svg('stateDiagram-v2\nstate F <<fork>>\n[*] --> F\nF --> A\nF --> B')
        self.assertTrue(any(n.tag.endswith("rect") and n.get("height")=="12" for n in svg(state).iter()))
        grouped=flowchart_svg('stateDiagram-v2\n[*] --> Outer\nstate Outer {\n[*] --> Inner\nInner --> [*]\n}\nOuter --> [*]')
        self.assertEqual(sum(n.tag.endswith("circle") and n.get("r")=="10" for n in svg(grouped).iter()),4)
        relation=flowchart_svg('classDiagram\nA *-- B\nA o-- C')
        self.assertIn('class="diagram-arrow"',relation);self.assertIn('class="diagram-node"',relation)

    def test_markup_is_only_text_and_unsupported_control_is_not_rendered(self):
        result=flowchart_svg('flowchart TD\nA["<script>alert(1)</script>"] --> B[Done]')
        self.assertIsNotNone(result);root=svg(result)
        self.assertNotIn("<script>",result);self.assertNotIn("<foreignObject",result)
        allowed={"figure","svg","title","desc","rect","path","polygon","ellipse","circle","text"}
        for node in root.iter():
            self.assertIn(node.tag.rsplit("}",1)[-1],allowed)
            self.assertFalse(any(key.startswith("on") or key.endswith("href") for key in node.attrib))
        for extra in ['click A "https://example.com"','style A fill:red','%%{init:{"securityLevel":"loose"}}%%','classDef danger fill:red']:
            self.assertIsNone(flowchart_svg('flowchart TD\nA --> B\n'+extra))
        self.assertIsNone(flowchart_svg('flowchart TD\n'+"\n".join("N"+str(n)+" --> N"+str(n+1) for n in range(49))))
        self.assertIsNone(flowchart_svg('gantt\nexcludes weekends\nWork :a, 2026-12-01, 3d'))
        self.assertIsNone(flowchart_svg('xychart-beta\nx-axis ["a","b"]\ny-axis 0 --> 5\nbar [10,20]'))


class MultiSeriesChartTests(unittest.TestCase):
    def test_multiple_series_negative_stacking_and_accessible_values(self):
        data={"type":"bar","title":"Plan and actual","labels":["One","Two"],"stacked":True,
              "series":[{"name":"Plan","values":[10,-8]},{"name":"Actual","values":[7,-2]}],"x_label":"Period","y_label":"Amount"}
        result=render_chart(data);root=svg(result)
        self.assertIn('<th scope="col">Plan</th>',result);self.assertIn('<td>-8</td>',result)
        self.assertIn("Actual",result);self.assertIn("Period",result)
        bars=[node for node in root.iter() if node.tag.endswith("rect") and "height" in node.attrib and float(node.attrib["height"])!=12]
        self.assertEqual(len(bars),4);self.assertTrue(all(float(node.attrib["height"])>0 for node in bars))
        line={**data,"type":"line","stacked":False};self.assertEqual(render_chart(line).count("<polyline"),2)
        long={"type":"line","title":"History","labels":[str(i) for i in range(100)],"values":list(range(100))}
        self.assertIn('<td>99</td>',render_chart(long))

    def test_scatter_pie_legacy_and_rejection(self):
        scatter={"type":"scatter","title":"Measurements","series":[{"name":"A","points":[[1,4],{"x":3,"y":8,"label":"<script>"}]},{"name":"B","points":[[2,5]]}]}
        result=render_chart(scatter);self.assertIn("&lt;script&gt;",result);self.assertNotIn("<script>",result);svg(result)
        self.assertIn("<circle",render_chart({"type":"pie","title":"All","labels":["Only"],"values":[100]}))
        self.assertIn("View data",render_chart({"type":"bar","title":"Old schema","labels":["A"],"values":[1]}))
        for data in [
            {"type":"pie","title":"Bad","labels":["A"],"values":[0]},
            {"type":"bar","title":"Bad","labels":["A"],"values":[float("nan")]},
            {"type":"scatter","title":"Bad","series":[{"name":"A","points":[[True,2]]}]},
            {"type":"line","title":"Bad","labels":["A"],"values":[1],"onclick":"alert(1)"},
            {"type":"line","title":"Bad","labels":["A"],"values":[1],"y_min":5,"y_max":10},
            {"type":"line","title":"Bad","labels":["A"],"values":[10**1000]},
            {"type":"line","title":"Bad","labels":["\ufffe"],"values":[1]},
        ]:
            with self.assertRaises(ArtifactError):validate_chart(data)


class LargeWorkbookTests(unittest.TestCase):
    def test_structured_workbook_exceeds_old_rows_and_width_with_literal_strings(self):
        from openpyxl import load_workbook
        rows=[["Column "+str(i) for i in range(40)]]+[[n]*40 for n in range(2500)]
        rows[2][4]="=HYPERLINK(\"https://example.com\")"
        raw=file_bytes({"format":"xlsx","title":"Larger workbook","rows":rows})
        book=load_workbook(io.BytesIO(raw),read_only=True)
        data=list(book.active.values)
        self.assertEqual(len(data),2501);self.assertEqual(len(data[0]),40);self.assertEqual(data[2][4],rows[2][4]);book.close()

    def test_pure_formula_expansion_keeps_references_bounded(self):
        from openpyxl import load_workbook
        spec={"format":"xlsx","title":"Calculations","rows":[["Team","Amount"],["A",4],["A",6],["B",3],["Total",{"formula":'=SUMIFS(B2:B4,A2:A4,"A")'}],["Lookup",{"formula":'=VLOOKUP("B",A2:B4,2,FALSE)'}]]}
        book=load_workbook(io.BytesIO(file_bytes(spec)));self.assertEqual(book.active["B5"].value,'=SUMIFS(B2:B4,A2:A4,"A")');book.close()
        for formula in ['=WEBSERVICE("https://example.com")','=INDIRECT("B2")','=OFFSET(B2,1,0)','=SUM(B6:B9)',"='[other.xlsx]Sheet'!A1"]:
            bad={**spec,"rows":[["A",1],["B",{"formula":formula}]]}
            with self.assertRaises(ArtifactError):validate(bad)

    def test_native_csv_path_handles_more_than_structured_row_limit_and_preserves_ids(self):
        from openpyxl import load_workbook
        source=b"ID,Value,Label\n00123,4.25,=2+2\n"+b"00124,8,example\n"*25000
        result=create_workbook(source)
        self.assertEqual(result["rows"],25002);self.assertEqual(result["columns"],3)
        book=load_workbook(io.BytesIO(result["data"]),read_only=True)
        rows=book.active.iter_rows();next(rows);row=next(rows)
        self.assertEqual(row[0].value,"00123");self.assertEqual(row[1].value,4.25);self.assertEqual(row[2].data_type,"s");self.assertEqual(row[2].value,"=2+2");book.close()
        self.assertNotEqual(result["sha256"],result["source_sha256"])
        for source in (b"a,b\n1,2,3",b"a\n\x00",b"a\n\xff"):
            with self.assertRaises(ArtifactError):create_workbook(source)
        with patch("csv_workbook.MAX_ROWS",2):
            with self.assertRaises(ArtifactError):create_workbook(b"a\n1\n2")

    def test_unicode_roundtrip_and_real_utf8_budget(self):
        from openpyxl import load_workbook
        source="Name,Value\nമലയാളം தமிழ் 😀,12\n".encode()
        book=load_workbook(io.BytesIO(create_workbook(source)["data"]),read_only=True)
        self.assertEqual(list(book.active.values)[1][0],"മലയാളം தமிழ் 😀");book.close()
        for bad in ("\ufffe","\uffff"):
            with self.assertRaises(ArtifactError):create_workbook(("Name\n"+bad).encode())
        with patch("artifact_schema.MAX_WORKBOOK_TEXT",10):
            with self.assertRaises(ArtifactError):validate({"format":"xlsx","title":"Text","rows":[["മലയാളം"]]})


class ArtifactFeedbackTests(unittest.TestCase):
    def setUp(self):
        clear_owner("feedback-owner");self.addCleanup(lambda:clear_owner("feedback-owner"))
        self.spec={"format":"pdf","title":"Reviewed report","blocks":[{"type":"paragraph","text":"Keep original."},{"type":"page_break"},{"type":"paragraph","text":"Second page."}]}
        self.ident=start_review("feedback-owner","chat",self.spec)

    @staticmethod
    def render_pages(pdf,pages):
        from PIL import Image
        for number in pages:
            out=io.BytesIO();Image.new("RGB",(240,320),"white").save(out,format="JPEG");yield number,out.getvalue()

    def test_comments_bind_to_real_review_and_prepare_images_without_changing_file(self):
        original=reviewed_file("feedback-owner","chat",self.ident)
        region={"page":1,"comment":"Shorten this paragraph.","x":.1,"y":.2,"width":.6,"height":.2}
        with self.assertRaises(ArtifactError):prepare_feedback("feedback-owner","chat",self.ident,[region],"Revise this report")
        with patch("artifact_review._rasterize",side_effect=self.render_pages):
            next_review("feedback-owner","chat",self.ident)
            result=prepare_feedback("feedback-owner","chat",self.ident,[region],"Revise this report")
        self.assertEqual(result["sha256"],original["sha256"]);self.assertEqual(result["pages"],[1])
        self.assertEqual(len(result["attachments"]),2);self.assertEqual(result["attachments"][0]["part"]["type"],"input_image")
        self.assertIn(original["sha256"],result["attachments"][1]["part"]["text"])
        self.assertIn("Keep original.",result["attachments"][1]["part"]["text"])
        self.assertEqual(reviewed_file("feedback-owner","chat",self.ident)["data"],original["data"])
        from PIL import Image
        raw=base64.b64decode(result["attachments"][0]["part"]["image_url"].split(",",1)[1])
        with Image.open(io.BytesIO(raw)) as image:self.assertNotEqual(image.getextrema(),((255,255),(255,255),(255,255)))

    def test_cross_account_chat_geometry_and_forged_pixels_are_rejected(self):
        with patch("artifact_review._rasterize",side_effect=self.render_pages):next_review("feedback-owner","chat",self.ident)
        for owner,chat in [("other","chat"),("feedback-owner","other")]:
            with self.assertRaises(ArtifactError):prepare_feedback(owner,chat,self.ident,[{"page":1,"comment":"Change"}],"Revise")
        for row in [{"page":1,"comment":"Change","image_url":"file:///private"},{"page":3,"comment":"Change"},
                    {"page":1,"comment":"Change","x":.9,"y":0,"width":.2,"height":.3},
                    {"page":1,"comment":"Change","x":float("nan"),"y":0,"width":.2,"height":.3}]:
            with self.assertRaises(ArtifactError):prepare_feedback("feedback-owner","chat",self.ident,[row],"Revise")


class ArtifactFeedbackBridgeTests(unittest.TestCase):
    from tests.test_capability_integration import CapabilityIntegrationTests as _Fixture
    setUp=_Fixture.setUp
    tearDown=_Fixture.tearDown
    send=_Fixture.send

    def test_prepared_review_cannot_move_to_another_chat_and_remains_pending(self):
        self.addCleanup(lambda:clear_owner("owner"))
        spec={"format":"pdf","title":"Reviewed report","blocks":[{"type":"paragraph","text":"Reviewed content."}]}
        ident=start_review("owner",self.chat,spec)
        with patch("artifact_review._rasterize",side_effect=ArtifactFeedbackTests.render_pages):
            next_review("owner",self.chat,ident)
            prepared=self.bridge.prepare_artifact_feedback(self.chat,ident,[{"page":1,"comment":"Improve the title."}],"Revise the title")
        self.assertIn("value",prepared)
        pending=list(self.bridge.pending_files)
        self.assertEqual(len(pending),2)
        self.assertTrue(all(item["artifact_review_chat_id"]==self.chat for item in pending))
        other=self.bridge.new_chat()["value"]
        before=self.bridge.store.messages("owner",other)
        provider=AsyncMock()
        with patch("app.chat_with_tools",provider),patch.object(self.bridge.store,"begin_turn",wraps=self.bridge.store.begin_turn) as begin:
            result=self.bridge.send(other,"Revise the title","model",{})
        self.assertIn("another conversation",result["error"])
        begin.assert_not_called();provider.assert_not_awaited()
        self.assertEqual(self.bridge.store.messages("owner",other),before)
        self.assertEqual(self.bridge.pending_files,pending)
        self.assertFalse(self.bridge.tasks.active())
        async def response(account,model,prompt,delta,**kwargs):
            self.assertEqual(len(kwargs["options"]["_turn_files"]),2)
            delta("The revision is ready.")
        self.assertTrue(self.send("Revise the title",{},response)["value"])
        self.assertEqual(self.bridge.pending_files,[])


if __name__=="__main__":unittest.main()
