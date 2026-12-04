import asyncio
import base64
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

from artifacts import ArtifactError, file_bytes
from chat import ChatError
from document_edits import prepare_file_edit
from media import Images, IMAGE_MODEL, MediaError
from profile_backup import export_profile,read_profile,apply_profile,fingerprint,conflicts
from project_sync import bundle_export,bundle_import,SyncError,_open,_seal
from speech import SpeechChunks,SpeechStream
from workspace import WorkspaceStore


def png():
    output=io.BytesIO()
    Image.new("RGBA",(24,16),(20,70,190,140)).save(output,format="PNG")
    return output.getvalue()


class Keys:
    def __init__(self):self.values={}
    def get_password(self,service,key):return self.values.get((service,key))
    def set_password(self,service,key,value):self.values[(service,key)]=value
    def delete_password(self,service,key):self.values.pop((service,key),None)


class ImageIterationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.store=WorkspaceStore(Path(self.directory.name)/"a.db")
        self.images=Images(self.store,Keys())
        self.chat=self.store.create("owner")
        self.other_chat=self.store.create("owner")
        self.images.connect("owner","sk-image-workflow-test-key-123456789")
        self.raw=png()

    def tearDown(self):
        self.store.db.close();self.directory.cleanup()

    async def create(self):
        return await self.images.run("owner",self.chat,"generate",{"prompt":"Blue square","model":IMAGE_MODEL,"reference_indexes":[]},[],lambda *_:True,
            httpx.MockTransport(lambda _:httpx.Response(200,json={"data":[{"b64_json":base64.b64encode(self.raw).decode()}]})))

    async def test_saved_image_reuse_visual_feedback_and_settings(self):
        result=await self.create()
        self.assertTrue(result["_image_inputs"][0].startswith("data:image/jpeg;base64,"))
        self.assertLess(len(result["_image_inputs"][0]),3_000_000)
        listed=await self.images.run("owner",self.chat,"list_generated",{},[],None)
        self.assertEqual(listed["images"][0]["id"],result["image_id"])
        approvals=[]
        def handler(request):
            self.assertEqual(request.url.path,"/v1/images/edits")
            self.assertIn(self.raw,request.content)
            self.assertIn(b"1536x1024",request.content)
            self.assertIn(b"transparent",request.content)
            return httpx.Response(200,json={"data":[{"b64_json":base64.b64encode(self.raw).decode()}]})
        edited=await self.images.run("owner",self.chat,"generate",{"prompt":"Make it green","model":IMAGE_MODEL,"reference_indexes":[],"generated_image_ids":[result["image_id"]],
            "size":"1536x1024","quality":"high","background":"transparent"},[],lambda title,body:approvals.append(body) or True,httpx.MockTransport(handler))
        self.assertNotEqual(edited["image_id"],result["image_id"])
        self.assertIn("high quality",approvals[0])
        self.assertIn("transparent",approvals[0])

    async def test_saved_images_are_scoped_to_current_chat_and_owner(self):
        created=await self.create()
        for owner,chat in (("owner",self.other_chat),("another",self.chat)):
            with self.assertRaises((MediaError,ChatError)):
                await self.images.run(owner,chat,"inspect_generated",{"image_id":created["image_id"]},[],None)
        with self.assertRaises(MediaError):
            await self.images.run("owner",self.other_chat,"generate",{"prompt":"Edit","model":IMAGE_MODEL,"reference_indexes":[],"generated_image_ids":[created["image_id"]]},[],lambda *_:self.fail("Approval must not occur"))

    async def test_saved_reference_revoked_during_review_never_submits(self):
        created=await self.create()
        def approve(*_):
            with self.store.db:self.store.db.execute("DELETE FROM generated_images WHERE id=?",(created["image_id"],))
            return True
        with self.assertRaises(MediaError):
            await self.images.run("owner",self.chat,"generate",{"prompt":"Edit","model":IMAGE_MODEL,"reference_indexes":[],"generated_image_ids":[created["image_id"]]},[],approve,
                httpx.MockTransport(lambda _:self.fail("Deleted image must not be billed")))


class StreamingSpeechTests(unittest.TestCase):
    def test_incremental_sentences_skip_split_code_fences_and_flush(self):
        stream=SpeechChunks()
        self.assertEqual(stream.feed("First sentence. Second"),["First sentence."])
        self.assertEqual(stream.feed(" sentence.\n`"),["Second sentence."])
        self.assertEqual(stream.feed("``python\nprint('secret')\n``"),[])
        self.assertEqual(stream.feed("`\nFinal words"),[])
        self.assertEqual(stream.feed("",final=True),["Final words"])

    def test_stream_plays_before_finish_in_order_and_stop_drops_queue(self):
        started=threading.Event();playing=threading.Event();spoken=[]
        class FakeSpeaker:
            def _say(self,text,can_start):
                if not can_start():return False
                spoken.append(text);playing.set();started.set();return True
            def _native_speaking(self):return playing.is_set()
        stream=SpeechStream(FakeSpeaker())
        stream.feed("First sentence. Next sentence.")
        self.assertTrue(started.wait(2))
        self.assertEqual(spoken,["First sentence."])
        stream.cancel();playing.clear();stream.finish();stream.thread.join(2)
        self.assertFalse(stream.thread.is_alive())
        self.assertEqual(spoken,["First sentence."])

    def test_owner_revocation_prevents_queued_speech(self):
        class FakeSpeaker:
            def _say(self,*_):raise AssertionError("Revoked speech played")
            def _native_speaking(self):return False
        stream=SpeechStream(FakeSpeaker(),lambda:False)
        stream.feed("Do not play.");stream.finish();stream.thread.join(2)
        self.assertTrue(stream.done)


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.folder=Path(self.directory.name)
        self.a=WorkspaceStore(self.folder/"a.db");self.b=WorkspaceStore(self.folder/"b.db")
        self.a.save_project("owner","Project","");self.chat=self.a.create("owner","Project")
        self.images=Images(self.a,Keys());self.raw=png();self.password="a-strong-profile-password"
        with self.a.db:self.a.db.execute("INSERT INTO generated_images VALUES(?,?,?,?,?,?,?,?)",("image1","owner",self.chat,"Blue square",IMAGE_MODEL,"image/png",self.raw,10.0))
    def tearDown(self):
        self.a.db.close();self.b.db.close();self.directory.cleanup()

    def test_project_images_sync_roundtrip_shared_remap_and_idempotence(self):
        data=bundle_export(self.a,"owner","Project",self.password)
        result=bundle_import(self.b,"owner",data,self.password)
        self.assertEqual(result["images_added"],1)
        self.assertEqual(bundle_import(self.b,"owner",data,self.password)["images_added"],0)
        self.assertEqual(self.b.db.execute("SELECT data FROM generated_images WHERE owner='owner'").fetchone()[0],self.raw)
        shared=bundle_import(self.b,"recipient",data,self.password,as_shared=True)
        image=self.b.db.execute("SELECT id,chat_id FROM generated_images WHERE owner='recipient'").fetchone()
        self.assertNotEqual(image["id"],"image1")
        self.assertNotEqual(image["chat_id"],self.chat)
        self.assertEqual(shared["images_added"],1)

    def test_malformed_or_remote_image_content_rolls_back_project_import(self):
        payload=_open(bundle_export(self.a,"owner","Project",self.password),self.password)
        payload["images"][0]["data"]="https://example.org/image.png"
        with self.assertRaises(SyncError):bundle_import(self.b,"owner",_seal(payload,self.password),self.password)
        self.assertEqual(self.b.list("owner"),[])

    def test_profile_review_merges_without_grants_and_preserves_conflicts(self):
        from extension_skills import InstructionSkills
        self.a.save_settings("owner",{**self.a.settings("owner"),"instructions":"Incoming instructions","memory":"Profile note","recall":True,"auto_memory":True})
        self.a.memory_save("owner","response style","Use brief replies","preference")
        InstructionSkills(self.a).save("owner","Review","Check assumptions")
        self.b.save_settings("owner",{**self.b.settings("owner"),"instructions":"Keep local instructions"})
        self.b.memory_save("owner","response style","Use detailed replies","preference")
        data=export_profile(self.a,"owner",self.password)
        self.assertNotIn(b"Incoming instructions",data)
        with self.assertRaises(SyncError):read_profile(data,self.password,"someone-else")
        payload=read_profile(data,self.password,"owner")
        result=apply_profile(self.b,"owner",payload,fingerprint(self.b,"owner"))
        self.assertEqual(self.b.settings("owner")["instructions"],"Keep local instructions")
        self.assertEqual(self.b.settings("owner")["memory"],"Profile note")
        self.assertFalse(self.b.settings("owner")["recall"])
        self.assertFalse(self.b.settings("owner")["auto_memory"])
        self.assertEqual(result["memories_pending"],1)
        self.assertEqual(len(conflicts(self.b,"owner")),1)
        self.assertEqual(len(InstructionSkills(self.b).list("owner")),1)
        before=fingerprint(self.b,"owner")
        self.b.memory_save("owner","another","Changed after review")
        with self.assertRaisesRegex(SyncError,"changed during review"):apply_profile(self.b,"owner",payload,before)

    def test_profile_skill_conflicts_are_idempotent_and_quota_failure_is_atomic(self):
        from extension_skills import InstructionSkills
        from profile_backup import snapshot
        InstructionSkills(self.a).save("owner","Review","Incoming reviewed instructions")
        InstructionSkills(self.b).save("owner","Review","Keep local reviewed instructions")
        self.a.memory_save("owner","response style","Use brief replies","preference")
        self.a.save_settings("owner",{**self.a.settings("owner"),"instructions":"Imported instructions"})
        payload=read_profile(export_profile(self.a,"owner",self.password),self.password,"owner")
        for number in range(300):
            self.b.memory_save("owner","existing "+str(number),"Already approved "+str(number))
        before=snapshot(self.b,"owner")
        with self.assertRaisesRegex(SyncError,"memory limit"):
            apply_profile(self.b,"owner",payload,fingerprint(self.b,"owner"))
        self.assertEqual(snapshot(self.b,"owner"),before)
        with self.b.db:self.b.db.execute("DELETE FROM memories WHERE owner='owner'")
        first=apply_profile(self.b,"owner",payload,fingerprint(self.b,"owner"))
        again=apply_profile(self.b,"owner",payload,fingerprint(self.b,"owner"))
        self.assertEqual(first["skills_added"],1)
        self.assertEqual(again["skills_added"],0)
        self.assertEqual(again["memories_added"],0)
        self.assertEqual({row["title"] for row in InstructionSkills(self.b).list("owner")},{"Review","Review (imported copy)"})


def attachment(data,name):
    return {"name":name,"size":len(data),"part":{"type":"input_file","filename":name,"file_data":"data:application/octet-stream;base64,"+base64.b64encode(data).decode()}}


class DocumentWorkflowTests(unittest.TestCase):
    def test_structural_docx_edit_preserves_original_and_exact_anchor(self):
        from docx import Document
        raw=file_bytes({"format":"docx","title":"Plan","body":"Opening\nExisting text"})
        changes=[{"operation":"insert_blocks","after_text":"Opening","blocks":[{"type":"heading","text":"New section","level":2},{"type":"paragraph","text":"New content"}]},
            {"operation":"paragraph_style","text":"Existing text","style":"Heading 1","expected_occurrences":1}]
        prepared=prepare_file_edit(attachment(raw,"plan.docx"),{"format":"docx","changes":changes})
        paragraphs=Document(io.BytesIO(prepared["data"])).paragraphs
        texts=[p.text for p in paragraphs]
        self.assertLess(texts.index("New section"),texts.index("Existing text"))
        self.assertEqual(next(p.style.name for p in paragraphs if p.text=="Existing text"),"Heading 1")
        self.assertNotIn("New section",[p.text for p in Document(io.BytesIO(raw)).paragraphs])
        changes[0]["after_text"]="Missing anchor"
        with self.assertRaises(ArtifactError):prepare_file_edit(attachment(raw,"plan.docx"),{"format":"docx","changes":changes})

    def test_workbook_structural_rows_remain_literal_and_count_guarded(self):
        from openpyxl import load_workbook
        raw=file_bytes({"format":"xlsx","title":"Data","rows":[["Name","Value"],["A",1]]})
        changes=[{"operation":"append_rows","sheet":"Data","expected_rows":2,"rows":[["=WEBSERVICE(\"https://example.org\")",4]]},
            {"operation":"format_range","sheet":"Data","range":"A1:B1","number_format":"General","bold":True},
            {"operation":"add_sheet","sheet":"Review","rows":[["Status"],["Done"]]}]
        result=prepare_file_edit(attachment(raw,"data.xlsx"),{"format":"xlsx","changes":changes})
        book=load_workbook(io.BytesIO(result["data"]));self.assertEqual(book["Data"]["A3"].data_type,"s");self.assertTrue(book["Data"]["A1"].font.bold);self.assertIn("Review",book.sheetnames);book.close()
        changes[0]["expected_rows"]=3
        with self.assertRaises(ArtifactError):prepare_file_edit(attachment(raw,"data.xlsx"),{"format":"xlsx","changes":changes})

    def test_slides_reorder_append_notes_and_guarded_delete(self):
        from pptx import Presentation
        raw=file_bytes({"format":"pptx","title":"Deck","slides":[{"title":"First","bullets":["A"]},{"title":"Second","bullets":["B"]}]})
        changes=[{"operation":"reorder_slides","order":[2,1]},
            {"operation":"slide_notes","slide":1,"expected_title":"Second","text":"Review this"},
            {"operation":"append_slide","title":"Third","bullets":["Next"],"notes":"New"}]
        result=prepare_file_edit(attachment(raw,"deck.pptx"),{"format":"pptx","changes":changes})
        deck=Presentation(io.BytesIO(result["data"]));self.assertEqual(len(deck.slides),3);self.assertEqual(deck.slides[0].notes_slide.notes_text_frame.text,"Review this")
        with self.assertRaises(ArtifactError):prepare_file_edit(attachment(raw,"deck.pptx"),{"format":"pptx","changes":[{"operation":"delete_slide","slide":1,"expected_title":"Wrong"}]})

    def test_actual_export_render_contract_and_page_validation(self):
        from artifact_review import preview_export
        spec={"format":"docx","title":"Report","body":"Example report"}
        captured=[]
        def convert(raw,fmt):
            self.assertEqual(fmt,"docx");self.assertTrue(raw.startswith(b"PK"));captured.append(raw)
            return file_bytes({"format":"pdf","title":"Rendered","body":"Page one"})
        result=preview_export(spec,converter=convert,rasterizer=lambda data,pages:((n,png()) for n in pages))
        self.assertEqual(result["page_count"],1);self.assertEqual(len(result["pages"]),1);self.assertEqual(len(result["sha256"]),64)
        with self.assertRaises(ArtifactError):preview_export(spec,pages=[2],converter=convert,rasterizer=lambda *_:())
        with self.assertRaisesRegex(ArtifactError,"every selected page"):preview_export(spec,converter=convert,rasterizer=lambda *_:())

    def test_automatic_export_inspection_caps_images_and_reports_partial_coverage(self):
        from artifact_review import inspect_export
        from pypdf import PdfWriter
        writer=PdfWriter()
        for _ in range(5):writer.add_blank_page(width=612,height=792)
        raw=io.BytesIO();writer.write(raw)
        spec={"format":"pdf","title":"Five-page review","body":"Generated content"}
        args={"spec_json":json.dumps(spec),"pages":[]}
        rendered=[]
        def rasterize(data,pages):
            self.assertEqual(data,raw.getvalue())
            rendered.extend(pages)
            return ((number,png()) for number in pages)
        with patch("artifact_review.file_bytes",return_value=raw.getvalue()),patch("artifact_review._rasterize",side_effect=rasterize):
            result=inspect_export(args)
            self.assertEqual(rendered,[1,2,3])
            self.assertEqual(result["rendered_pages"],[1,2,3])
            self.assertEqual(result["page_count"],5)
            self.assertTrue(result["limited"])
            self.assertEqual(len(result["_image_inputs"]),3)
            self.assertNotIn("pages",result)
            self.assertIn("unrendered pages",result["inspection"])
            for pages in ([1,2,3,4],[1,1],[True],[0],[6]):
                with self.assertRaises(ArtifactError):inspect_export({**args,"pages":pages})
            with self.assertRaises(ArtifactError):inspect_export({**args,"path":"/private/file.pdf"})


if __name__=="__main__":unittest.main()
