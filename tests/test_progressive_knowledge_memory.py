"""Real local source ranges and reviewed multilingual memory behavior."""
import base64
import io
import json
import unittest

from chat import ChatError
from document_index import extract_text
from document_ranges import read_range, IndexError
from knowledge_tools import run_tool as knowledge_tool, tools_for
from memory import memory_candidates, compact_messages
from memory_language import words
from memory_tools import run_tool as memory_tool
from workspace import WorkspaceStore


def attachment(data,name):
    return {"name":name,"size":len(data),"part":{"type":"input_file","filename":name,
            "file_data":"data:application/octet-stream;base64,"+base64.b64encode(data).decode()}}


class ProgressiveKnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.store=WorkspaceStore(":memory:"); self.addCleanup(self.store.db.close)
        self.store.save_project("a","Research","")
        self.chat=self.store.create("a","Research")

    def add(self,row):
        ident=self.store.library_add("a",[row])[0]
        self.store.project_file_link("a","Research",ident)
        self.store.set_project_retrieval("a","Research",True)
        return ident

    def test_pdf_original_range_reaches_beyond_initial_index(self):
        from reportlab.pdfgen.canvas import Canvas
        buf=io.BytesIO(); canvas=Canvas(buf)
        for number in range(1,131):
            canvas.drawString(30,700,"Page %d: %s"%(number,"Final contractual deadline is 31 May." if number==125 else "Ordinary context.")); canvas.showPage()
        canvas.save(); raw=buf.getvalue(); ident=self.add(attachment(raw,"contract.pdf"))
        index=self.store.library_file("a",ident)["index"]
        self.assertTrue(index["truncated"]); self.assertNotIn("31 May",index["text"])
        result=knowledge_tool(self.store,"a",self.chat,"read_range",{"file_id":ident,"unit":"pages","start":124,"end":126,"sheet":""})
        self.assertIn("31 May",result["text"]); self.assertEqual(result["next_start"],127)
        self.assertEqual(result["total_units"],130); self.assertEqual(len(result["source_sha256"]),64)
        self.store.set_project_retrieval("a","Research",False)
        self.assertEqual(tools_for(self.store,"a",self.chat),[])
        with self.assertRaises(ChatError):
            self.store.project_read_range("a","Research",ident,"pages",125,125)
        with self.assertRaises(ChatError):
            knowledge_tool(self.store,"b",self.chat,"sources",{})

    def test_more_passages_are_distinct_and_stale_cursors_rejected(self):
        text="\n".join("Quartz requirement %d. "%i+"Neutral background. "*80 for i in range(15))
        ident=self.add({"name":"requirements.txt","size":len(text),"part":{"type":"input_text","text":text}})
        first=self.store.project_retrieval("a","Research","Quartz requirement")
        second=self.store.project_retrieval("a","Research","Quartz requirement",cursor=first["next_cursor"])
        self.assertTrue(first["next_cursor"]); self.assertTrue(second["matches"])
        self.assertFalse({r["ordinal"] for r in first["matches"]}&{r["ordinal"] for r in second["matches"]})
        with self.assertRaisesRegex(ChatError,"changed"):
            self.store.project_retrieval("a","Research","different question",cursor=first["next_cursor"])
        self.store.project_file_link("a","Research",ident,False)
        with self.assertRaisesRegex(ChatError,"changed"):
            self.store.project_retrieval("a","Research","Quartz requirement",cursor=first["next_cursor"])

    def test_tamil_combining_marks_are_searchable_as_words(self):
        text="தமிழில் பதில்கள் வேண்டும். திட்டத்தின் காலக்கெடு வெள்ளிக்கிழமை."
        self.add({"name":"notes.txt","size":len(text),"part":{"type":"input_text","text":text}})
        self.assertIn("காலக்கெடு",words(text))
        result=self.store.project_retrieval("a","Research","deadline")
        self.assertIn("வெள்ளிக்கிழமை",result["matches"][0]["text"])

    def test_sheet_ranges_read_late_rows_and_keep_formula_text(self):
        from openpyxl import Workbook
        book=Workbook(); book.active.title="Costs"
        book.active.cell(2201,1,"Important late row"); book.active.cell(2201,2,"=SUM(1,2)")
        output=io.BytesIO(); book.save(output)
        row=attachment(output.getvalue(),"costs.xlsx")
        catalog=read_range(row,"rows",2200,2202)
        self.assertEqual(catalog["sheets"],["Costs"])
        result=read_range(row,"rows",2200,2202,"Costs")
        self.assertIn("Important late row",result["text"]); self.assertIn("=SUM(1,2)",result["text"])
        with self.assertRaises(IndexError):read_range(row,"rows",1,1000,"Costs")

    def test_slide_ranges_follow_visible_order_after_reordering(self):
        from artifacts import file_bytes
        from document_edits import prepare_file_edit
        source=attachment(file_bytes({"format":"pptx","title":"Deck","slides":[{"title":"Original first","bullets":[]},{"title":"Moved to first","bullets":[]}]}),"slides.pptx")
        edited=prepare_file_edit(source,{"format":"pptx","changes":[{"operation":"reorder_slides","order":[2,1]}]})["data"]
        result=read_range(attachment(edited,"slides.pptx"),"slides",1,1)
        self.assertIn("Moved to first",result["text"]);self.assertNotIn("Original first",result["text"])
        indexed=extract_text(edited,".pptx")["text"]
        self.assertLess(indexed.index("Moved to first"),indexed.index("Original first"))


class ReviewedMultilingualMemoryTests(unittest.TestCase):
    def setUp(self):
        self.store=WorkspaceStore(":memory:");self.addCleanup(self.store.db.close)
        self.chat=self.store.create("a")
        self.store.save_settings("a",{**self.store.settings("a"),"auto_memory":True})

    def message(self,text):
        assistant,_,_=self.store.begin_turn("a",self.chat,text)
        self.store.save("a",self.chat,assistant,"Acknowledged.","complete")
        return self.store.messages("a",self.chat)[-2]["id"]

    def test_local_tamil_tanglish_and_english_remain_pending(self):
        samples=["என் பெயர் ஹரி.","எனக்கு சுருக்கமான பதில்கள் வேண்டும்.","Enakku Tamil la reply venum.","I would prefer concise answers."]
        for text in samples:
            self.assertTrue(memory_candidates(text),text); self.message(text)
        rows=self.store.memory_list("a")
        self.assertTrue(all(r["state"]=="suggested" for r in rows))
        self.assertEqual(self.store.memory_context("a","Tamil"),"")
        self.assertTrue(any(r["memory_key"]=="response language" for r in rows))

    def test_model_can_categorize_exact_general_quote_but_not_invent_or_approve(self):
        quote="My project uses a blue and green visual style."
        ident=self.message(quote)
        result=memory_tool(self.store,"a",self.chat,"suggest",{"source_message":ident,"quote":quote,"key":"project design","category":"project"})
        self.assertEqual(result["state"],"suggested"); self.assertTrue(result["review_required"])
        row=self.store.memory_list("a")[0]; self.assertEqual(row["source_quote"],quote)
        self.assertEqual(self.store.memory_context("a","project"),"")
        with self.assertRaises(ChatError):
            self.store.memory_suggest_quote("a",self.chat,ident,"My budget is 10000.","budget")
        self.store.memory_review("a",row["id"],"approve",row["revision"])
        self.assertIn(quote,self.store.memory_context("a","project"))

    def test_quotes_code_secrets_and_cross_chat_cannot_supply_suggestions(self):
        for body,quote in [('> My name is Someone.', 'My name is Someone.'),('```\nMy name is Someone.\n```','My name is Someone.'),('என் கடவுச்சொல் secret123.','என் கடவுச்சொல் secret123.')]:
            ident=self.message(body)
            with self.assertRaises(ChatError):self.store.memory_suggest_quote("a",self.chat,ident,quote,"name")
        other=self.store.create("a");ident=self.message("My project is local.")
        with self.assertRaises(ChatError):self.store.memory_suggest_quote("a",other,ident,"My project is local.","project")

    def test_digest_preserves_many_distinct_constraints_and_later_tamil_correction(self):
        rows=[{"id":1,"role":"user","status":"complete","body":"\n".join("Must preserve requirement %d."%n for n in range(10))},
              {"id":2,"role":"user","status":"complete","body":"பதிலாக பச்சை நிறம் வேண்டும். அடுத்து வெளியீட்டை சரிபார்க்க வேண்டும்."}]
        result=compact_messages(rows,5000)
        for n in range(10):self.assertIn("requirement %d"%n,result["text"])
        self.assertTrue(result["sections"]["decisions"]);self.assertTrue(result["sections"]["outstanding"])


if __name__=="__main__":unittest.main()
