import base64
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from artifacts import file_bytes, validate, ArtifactError
from attachments import prepare_file
from document_edits import prepare_file_edit, edit_file_bytes
from image_text import extract_image_text
from rich import render_block


def image_asset():
    from PIL import Image
    buf=io.BytesIO();Image.new("RGB",(100,60),"white").save(buf,format="PNG")
    return {"name":"selected.png","size":len(buf.getvalue()),"part":{"type":"input_image","image_url":"data:image/png;base64,"+base64.b64encode(buf.getvalue()).decode()}},buf.getvalue()


class RicherArtifactTests(unittest.TestCase):
    def test_document_tables_and_selected_images(self):
        from docx import Document
        from pypdf import PdfReader
        asset,_=image_asset()
        spec={"format":"docx","title":"Quarterly report","blocks":[
            {"type":"heading","level":1,"text":"Revenue"},
            {"type":"table","headers":["Region","Total"],"rows":[["South",4200],["North",2700]]},
            {"type":"image","attachment":0,"caption":"Selected source image"}]}
        doc=Document(io.BytesIO(file_bytes(spec,[asset])))
        self.assertEqual(doc.tables[0].cell(1,1).text,"4200")
        self.assertEqual(len(doc.inline_shapes),1)
        mixed=Document(io.BytesIO(file_bytes(spec,[{"name":"notes.txt","part":{"type":"input_text","text":"notes"}},asset])))
        self.assertEqual(len(mixed.inline_shapes),1)
        with self.assertRaises(ArtifactError):
            file_bytes(spec)
        spec["format"]="pdf"
        pdf=PdfReader(io.BytesIO(file_bytes(spec,[asset])))
        self.assertIn("4200","".join(p.extract_text() for p in pdf.pages))

    def test_multi_sheet_formulas_charts_and_literal_cells(self):
        from openpyxl import load_workbook
        spec={"format":"xlsx","title":"Sales","sheets":[
            {"name":"Sales","rows":[["Units","Unit price","Amount"],[3,4,{"formula":"=A2*B2"}],
                                      ["Total",None,{"formula":"=SUM(C2:C2)"}]]},
            {"name":"Summary","rows":[["Region","Actual","Target"],["South",12,15],["North",20,19],
                                         ["Imported",{"formula":"=Sales!C3"},{"value":"=WEBSERVICE(\"x\")","number_format":"General"}]]},
            {"name":"Chart","rows":[["Region","Actual","Target"],["South",12,15],["North",20,19]],
             "charts":[{"type":"bar","title":"Results","category_column":1,"value_columns":[2,3]},
                       {"type":"line","title":"Trend","category_column":1,"value_column":2}]}]}
        book=load_workbook(io.BytesIO(file_bytes(spec)))
        self.assertEqual(book.sheetnames,["Sales","Summary","Chart"])
        self.assertEqual(book["Sales"]["C2"].value,"=A2*B2")
        self.assertEqual(book["Summary"]["B4"].value,"=Sales!C3")
        self.assertEqual(book["Summary"]["C4"].data_type,"s")
        self.assertEqual(len(book["Chart"]._charts),2)
        for bad in ('=WEBSERVICE("https://evil.invalid")','=INDIRECT("A1")','=Summary!B4','=C3+1',"='[outside.xlsx]Sheet1'!A1"):
            spec["sheets"][0]["rows"][1][2]={"formula":bad}
            with self.assertRaises(ArtifactError,msg=bad):
                validate(spec)

    def test_varied_presentation_layouts(self):
        from pptx import Presentation
        asset,_=image_asset()
        spec={"format":"pptx","title":"Review","theme":"dark","slides":[
            {"title":"Quarterly review","layout":"title","subtitle":"Evidence and decisions"},
            {"title":"Options","layout":"two_column","left":["Option A"],"right":["Option B"]},
            {"title":"Results","layout":"table","headers":["Month","Sales"],"rows":[["Jan",5],["Feb",7]]},
            {"title":"Growth","layout":"chart","chart":{"type":"line","labels":["Jan","Feb"],"series":[{"name":"Sales","values":[5,7]}]}},
            {"title":"Reference","layout":"image","attachment":0,"caption":"Source","notes":"Approved source"}]}
        deck=Presentation(io.BytesIO(file_bytes(spec,[asset])))
        self.assertEqual(len(deck.slides),5)
        self.assertTrue(any(s.has_table for s in deck.slides[2].shapes))
        self.assertTrue(any(s.has_chart for s in deck.slides[3].shapes))
        self.assertIn("Approved source",deck.slides[4].notes_slide.notes_text_frame.text)

    def test_edit_existing_docx_preserves_runs_and_rejects_changed_source(self):
        from docx import Document
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"source.docx"
            doc=Document();p=doc.add_paragraph();p.add_run("Ship ").bold=True;p.add_run("next week").italic=True
            doc.add_table(rows=1,cols=1).cell(0,0).text="Untouched table"
            doc.save(path)
            original=path.read_bytes()
            spec={"format":"docx","title":"Updated","source_name":"source.docx","changes":[{"find":"next week","replace":"tomorrow","expected_occurrences":1}]}
            result=prepare_file_edit(prepare_file(path),spec)
            updated=Document(io.BytesIO(result["data"]))
            self.assertEqual(updated.paragraphs[0].text,"Ship tomorrow")
            self.assertTrue(updated.paragraphs[0].runs[0].bold)
            self.assertTrue(updated.paragraphs[0].runs[1].italic)
            self.assertEqual(updated.tables[0].cell(0,0).text,"Untouched table")
            self.assertEqual(path.read_bytes(),original)
            spec["changes"][0]["expected_occurrences"]=2
            with self.assertRaises(ArtifactError):
                edit_file_bytes(prepare_file(path),spec)

    def test_edit_existing_workbook_and_presentation(self):
        from openpyxl import Workbook,load_workbook
        from openpyxl.styles import Font
        from pptx import Presentation
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"source.xlsx"
            book=Workbook();book.active["A1"]="Budget";book.active["B2"]=5;book.active["A1"].font=Font(bold=True);book.create_sheet("Keep")["A1"]=42;book.save(path)
            spec={"format":"xlsx","title":"New budget","changes":[{"sheet":"Sheet","cell":"B2","value":"=1+1","expected_value":5}]}
            changed=load_workbook(io.BytesIO(edit_file_bytes(prepare_file(path),spec)))
            self.assertEqual(changed["Sheet"]["B2"].data_type,"s")
            self.assertTrue(changed["Sheet"]["A1"].font.bold)
            self.assertEqual(changed["Keep"]["A1"].value,42)
            path=Path(folder)/"source.pptx"
            deck=Presentation();slide=deck.slides.add_slide(deck.slide_layouts[1]);slide.shapes.title.text="Old title";deck.save(path)
            spec={"format":"pptx","title":"Updated","changes":[{"find":"Old title","replace":"New title","expected_occurrences":1}]}
            changed=Presentation(io.BytesIO(edit_file_bytes(prepare_file(path),spec)))
            self.assertEqual(changed.slides[0].shapes.title.text,"New title")

    def test_ocr_adapter_and_rich_edit_block(self):
        import json
        _,raw=image_asset()
        result=extract_image_text(raw,recognizer=lambda data:["Invoice 4200"])
        self.assertEqual(result["text"],"Invoice 4200")
        out=render_block("april-file-edit",json.dumps({"format":"docx","title":"Edited","changes":[{"find":"old","replace":"new","expected_occurrences":1}]}))
        self.assertIn("file-edit-review",out)
        out=render_block("april-artifact",json.dumps({"format":"xlsx","title":"Book","sheets":[{"name":"Data","rows":[[1]]}]}))
        self.assertIn("1 sheets",out)


if __name__=="__main__":
    unittest.main()
