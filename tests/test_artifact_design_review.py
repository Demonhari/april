"""Native editable layouts and progressive review of immutable exported bytes."""
import base64
import hashlib
import io
import json
import unittest
from unittest.mock import patch

from artifacts import ArtifactError,file_bytes,validate
from artifact_preview import template,preview
from artifact_quality import start_review,next_review,reviewed_file,run_review,clear_owner
from document_edits import prepare_file_edit


class ArtifactDesignTests(unittest.TestCase):
    def test_custom_slide_is_editable_geometry_not_a_flattened_picture(self):
        from pptx import Presentation
        spec=template("custom-story");raw=file_bytes(spec)
        deck=Presentation(io.BytesIO(raw));slide=deck.slides[0]
        texts=[shape for shape in slide.shapes if shape.has_text_frame and shape.text]
        self.assertEqual(len(texts),3)
        title=next(shape for shape in texts if shape.text=="Show the outcome")
        self.assertAlmostEqual(title.left/914400,5.2,places=2)
        self.assertEqual(title.text_frame.paragraphs[0].font.size.pt,36)
        self.assertIn("Product story",preview(spec))
        bad={**spec,"slides":[{"title":"Bad","layout":"custom","elements":[{"type":"text","text":"off page","x":12,"y":1,"width":5,"height":1}]}]}
        with self.assertRaises(ArtifactError):file_bytes(bad)
        with self.assertRaises(ArtifactError):validate({**spec,"design":{"background":"url(file:///private)"}})

    def test_docx_and_pdf_design_changes_are_real_and_paginate(self):
        from docx import Document
        from pypdf import PdfReader
        spec=template("branded-report")
        spec["design"].update(orientation="landscape",margin=.5,page_size="Letter")
        doc=Document(io.BytesIO(file_bytes(spec)))
        self.assertGreater(doc.sections[0].page_width,doc.sections[0].page_height)
        self.assertAlmostEqual(doc.sections[0].left_margin.inches,.5)
        self.assertIn("PROJECT RESEARCH",doc.sections[0].header.paragraphs[0].text)
        self.assertTrue(any(p.style.name=="List Number" for p in doc.paragraphs))
        spec["format"]="pdf"
        reader=PdfReader(io.BytesIO(file_bytes(spec)))
        self.assertEqual(len(reader.pages),2)
        self.assertGreater(float(reader.pages[0].mediabox.width),float(reader.pages[0].mediabox.height))
        self.assertIn("Evidence and recommendations",reader.pages[1].extract_text())

    def test_workbook_layout_and_text_formatting_preserve_native_values(self):
        from openpyxl import load_workbook
        from docx import Document
        spec={"format":"xlsx","title":"Budget","design":{"accent":"155544"},"rows":[["Item","Value"],["Service",2]],
              "layout":{"column_widths":[30,15],"freeze_panes":"B2","autofilter":False,"orientation":"landscape","tab_color":"337755"}}
        raw=file_bytes(spec);book=load_workbook(io.BytesIO(raw));sheet=book.active
        self.assertEqual(sheet["B2"].value,2);self.assertEqual(sheet.freeze_panes,"B2");self.assertIsNone(sheet.auto_filter.ref)
        self.assertEqual(sheet.column_dimensions["A"].width,30);self.assertEqual(sheet["A1"].fill.fgColor.rgb,"00155544")
        book.close()
        original=file_bytes({"format":"docx","title":"Draft","body":"Exact sentence."})
        source={"name":"draft.docx","part":{"type":"input_file","filename":"draft.docx","file_data":"data:application/octet-stream;base64,"+base64.b64encode(original).decode()}}
        change={"operation":"format_text","text":"Exact sentence.","expected_occurrences":1,"font":"Arial","font_size":14,"bold":True,"italic":False,"color":"112233","align":"center"}
        result=prepare_file_edit(source,{"format":"docx","changes":[change]})
        paragraph=next(p for p in Document(io.BytesIO(result["data"])).paragraphs if p.text=="Exact sentence.")
        self.assertTrue(paragraph.runs[0].bold);self.assertEqual(paragraph.runs[0].font.size.pt,14)
        change["expected_occurrences"]=2
        with self.assertRaises(ArtifactError):prepare_file_edit(source,{"format":"docx","changes":[change]})


class ExactArtifactReviewTests(unittest.TestCase):
    def setUp(self):
        clear_owner("owner");self.addCleanup(lambda:clear_owner("owner"))
        self.spec={"format":"pdf","title":"Long report","blocks":[]}
        for n in range(7):
            if n:self.spec["blocks"].append({"type":"page_break"})
            self.spec["blocks"].append({"type":"paragraph","text":"Evidence page "+str(n+1)})

    def test_real_rendering_progresses_without_recreating_export_and_save_is_identical(self):
        import artifact_review
        if not artifact_review.availability()["pdf"]:self.skipTest("A PDF rasterizer is unavailable")
        ident=start_review("owner","chat",self.spec)
        raw=reviewed_file("owner","chat",ident)["data"]
        seen=[]
        with patch("artifact_quality.file_bytes",side_effect=AssertionError("Review must not regenerate file")):
            while True:
                result=next_review("owner","chat",ident)
                self.assertTrue(all(p["data_url"].startswith("data:image/jpeg;base64,") for p in result["pages"]))
                self.assertEqual(result["sha256"],hashlib.sha256(raw).hexdigest())
                seen.extend(result["rendered_pages"])
                if not result["next_review_id"]:break
        self.assertEqual(len(seen),7);self.assertEqual(set(seen),set(range(1,8)))
        self.assertTrue(result["all_pages_rendered"])
        self.assertEqual(reviewed_file("owner","chat",ident)["data"],raw)
        self.assertEqual(next_review("owner","chat",ident)["pages"],[])

    def test_account_chat_expiry_and_failed_render_do_not_claim_coverage(self):
        ident=start_review("owner","chat",self.spec)
        for owner,chat in [("other","chat"),("owner","other")]:
            with self.assertRaises(ArtifactError):next_review(owner,chat,ident)
        with patch("artifact_review._rasterize",return_value=iter([])):
            with self.assertRaisesRegex(ArtifactError,"every selected page"):next_review("owner","chat",ident)
        self.assertEqual(len(reviewed_file("owner","chat",ident)["remaining_pages"]),7)
        clear_owner("owner")
        with self.assertRaises(ArtifactError):reviewed_file("owner","chat",ident)

    def test_tool_cannot_substitute_a_changed_spec_into_existing_review(self):
        ident=start_review("owner","chat",self.spec)
        with self.assertRaises(ArtifactError):run_review("owner","chat",{"spec_json":json.dumps({**self.spec,"title":"Changed"}),"review_id":ident})
        with self.assertRaises(ArtifactError):run_review("owner","chat",{"spec_json":"{}","review_id":"","path":"/private/file"})


if __name__=="__main__":unittest.main()
