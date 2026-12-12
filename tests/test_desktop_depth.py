"""End-to-end boundaries for the December desktop update, without live services."""
import asyncio
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from chat import ChatError
from attachments import AttachmentError
from generation import generation_options
from git_staging import change_index, list_hunks
from linked_live import LinkedLiveSession, _updates
from realtime_voice import RealtimeVoiceError
from recording_analysis import video_coverage
from source_windows import prepare_window
from turn_assistance import project_handoff
from verification_loop import failed_test
from workflow_router import route_options
from workspace import WorkspaceStore


class Routing(unittest.TestCase):
    def test_intent_and_explicit_limits(self):
        options = {"smart_web":True, "auto_route":True, "mode":"chat", "web":False}
        for query in ("Run the tests now", "Check the current file", "Only use these files to check current prices",
                      "Don't go online. Review the latest commits.", "No network. Today's price?",
                      "Use only these files to check current prices", "Latest logs", "Fix the bug now"):
            self.assertFalse(route_options(query, options)["web"], query)
        for query in ("Compare APRIL and ChatGPT now", "What's the weather?", "Look up current rates",
                      "Search the web for the latest version"):
            self.assertTrue(route_options(query, options)["web"], query)
        self.assertFalse(options["web"])

    def test_selects_relevant_earlier_exchange_and_declines_irrelevance(self):
        store = WorkspaceStore(":memory:")
        self.addCleanup(store.db.close)
        store.save_project("owner","Work","")
        for topic in ("Fix voice interruption", "Change the sidebar color"):
            chat = store.create("owner","Work")
            mid, *_ = store.begin_turn("owner",chat,topic)
            store.save("owner",chat,mid,"Evidence "+topic,"complete")
        active = store.create("owner","Work")
        def latest(q):
            return project_handoff(store.db,"owner","Work",active,q)
        self.assertIn("voice interruption",latest("Continue fixing voice interruption"))
        self.assertNotIn("sidebar",latest("Resume the voice work"))
        self.assertIn("sidebar",latest("continue"))
        self.assertEqual(latest("resume payment reconciliation"),"")

    def test_repair_identity_and_limits(self):
        for command in ("npm run build","npm run lint","npm run test:unit","npx vitest run","pnpm run check"):
            item = dict(command=command, source_before="d", source_after="d", stable_source=True,
                        status="failed", exit_code=1, matches_final_source=True, cwd="/repo")
            receipt = dict(status="completed", commands=[item], source_digest="d")
            self.assertEqual(failed_test(receipt,"/repo"),(command,"/repo"))
            for suffix in (" --fix", " && echo 1", "; date", "\n", " --watch"):
                self.assertIsNone(failed_test({**receipt, "commands":[{**item,"command":command+suffix}]},"/repo"))
        self.assertEqual(generation_options({"repair_attempts":5})["repair_attempts"],5)


class Sources(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_search_large_input_across_chunk_boundary_and_after_initial_limit(self):
        path = self.folder/"example.log"
        with path.open("wb") as f:
            f.seek(34*1024*1024-2)
            f.write(b"LOST-MESSAGE followed by evidence")
        result = prepare_window(path,34*1024*1024-1,"LOST-MESSAGE")
        self.assertIn("followed by evidence", result["part"]["text"])
        self.assertLess(result["size"],200000)
        with self.assertRaises(AttachmentError):
            prepare_window(path,1,"missing")
        link = self.folder/"link.log"
        link.symlink_to(path)
        with self.assertRaises(AttachmentError):
            prepare_window(link,1)

    def test_local_pdf_word_and_slide_windows(self):
        from docx import Document
        from pptx import Presentation
        from reportlab.pdfgen.canvas import Canvas
        pdf,word,slides=[self.folder/("test."+suffix) for suffix in ("pdf","docx","pptx")]
        canvas=Canvas(str(pdf))
        doc=Document()
        deck=Presentation()
        for i in range(3):
            text="Position "+str(i+1)
            canvas.drawString(50,100,text)
            canvas.showPage()
            doc.add_paragraph(text)
            deck.slides.add_slide(deck.slide_layouts[1]).shapes.title.text=text
        canvas.save()
        doc.save(word)
        deck.save(slides)
        for path in (pdf,word,slides):
            excerpt=prepare_window(path,2,"position 2")["part"]["text"]
            self.assertIn("Position 2",excerpt)
            self.assertNotIn("Position 1",excerpt)
            self.assertNotIn("Position 3",excerpt)

    def test_zip_search_beyond_initial_sample(self):
        path = self.folder/"source.zip"
        with zipfile.ZipFile(path,"w") as z:
            for i in range(222):
                z.writestr("src/code%03d.py"%i,"module"+str(i))
            for p in ("../code.py","secret.py",".git/key.py","dist/test.py"):
                z.writestr(p,"not-for-inference")
        self.assertIn("module221", prepare_window(path,221)["part"]["text"])
        self.assertIn("module195", prepare_window(path,1,"code195")["part"]["text"])
        self.assertNotIn("not-for-inference",prepare_window(path,1)["part"]["text"])
        with self.assertRaises(AttachmentError):
            prepare_window(path,223)

    @unittest.skipUnless(shutil.which("git"), "Needs local Git")
    def test_partial_stage_unstage_decline_and_stale_index(self):
        p = self.folder
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=p)
        git("init","-q")
        path = p/"code.py"
        raw = [f"line{i}\n" for i in range(25)]
        path.write_text("".join(raw))
        git("add","code.py")
        git("-c","user.name=Test","-c","user.email=test@example.org","commit","-qm","seed")
        path.write_text("first\n"+"".join(raw[1:-1])+"last\n")
        w = SimpleNamespace(_require=lambda _:p, identity=(p.stat().st_dev,p.stat().st_ino))
        args = (w,"owner","code.py")
        check = list_hunks(*args,False)
        self.assertEqual(check["count"],2)
        self.assertFalse(change_index(*args,False,check["digest"],[0],lambda *_:False))
        self.assertTrue(change_index(*args,False,check["digest"],[0],lambda *_:True))
        self.assertEqual(git("show",":code.py").decode(),"first\n"+"".join(raw[1:]))
        with self.assertRaises(ChatError):
            change_index(*args,False,check["digest"],[1],lambda *_:True)
        fresh = list_hunks(*args,True)
        self.assertTrue(change_index(*args,True,fresh["digest"],[0],lambda *_:True))
        self.assertEqual(git("show",":code.py").decode(),"".join(raw))
        self.assertTrue(path.read_text().endswith("last\n"))


class LinkedVoice(unittest.IsolatedAsyncioTestCase):
    async def test_lease_transcript_boundary_and_reviewed_result(self):
        active = True
        session = LinkedLiveSession("test","owner",None,chat_id="chat",transcript=True,
                                    scope_current=lambda:active,voice="gleam")
        session._ready = True
        session._phase = "listening"
        for text in ("Please ", "compare"):
            await session.handle_event({"type":"session.input_transcript.delta","delta":text},None)
        self.assertEqual(session.status()["transcript"][0]["status"],"pending")
        await session.handle_event({"type":"session.output_transcript.delta","delta":"Reply"},None)
        row = session.status()["transcript"][0]
        self.assertEqual((row["text"],row["status"]),("Please compare","complete"))
        scheduled=[]
        session._schedule=scheduled.append
        task = {"task_id":"check1","kind":"status","status":"running","activity":"Reading","error":""}
        self.assertTrue(session.submit_task_context(task)["submitted"])
        self.assertEqual(scheduled[-1][1]["type"],"session.commentary.append")
        with self.assertRaises(RealtimeVoiceError):
            session.submit_task_context(task)
        active = False
        with self.assertRaises(asyncio.CancelledError):
            await session.handle_event({"type":"session.input_transcript.delta","delta":"stale"},None)

    async def test_handshake_checks_all_context_before_capture(self):
        events = [{"item":{"role":"user","content":[{"text":"പറയൂ"*300}]}}]
        session = LinkedLiveSession("test","owner",None,chat_id="chat",context_events=events)
        queue = asyncio.Queue()
        async def send(raw):
            data=json.loads(raw)
            if data["type"]=="session.start":
                queue.put_nowait(json.dumps({"type":"session.started","session":data["session"]}))
            else:
                self.assertEqual(data["type"],"session.thinking.append")
                queue.put_nowait(json.dumps({"type":"session.thinking.appended","client_event_id":data["event_id"]}))
        await session._handshake(SimpleNamespace(send=send,recv=queue.get))
        self.assertFalse(session._context_events)
        text="🎧"*2000
        chunks=list(_updates(text))
        self.assertTrue(all(len(c["content"].encode())<=440 for c in chunks))
        self.assertEqual("".join(c["content"] for c in chunks),text)

    def test_audio_gaps_differ_from_visual_sampling(self):
        result=video_coverage(10,[{"start_seconds":0,"end_seconds":10,"frame_times_seconds":[2,8],
                                    "frame_count":2,"audio_returned":False,"state":"read"}])
        self.assertEqual(result["audio_gaps"],[[0,10]])
        self.assertEqual(result["largest_frame_gaps"][0],[2,8])
        self.assertEqual(result["outside_read_windows"],[])


class IndependentReview(unittest.TestCase):
    from tests.test_capability_integration import CapabilityIntegrationTests as Harness
    setUp, tearDown = Harness.setUp, Harness.tearDown

    def test_three_distinct_read_only_workers_and_summary(self):
        from tests.test_capability_integration import ImmediateThread
        calls, outputs = [], []
        async def respond(account,model,prompt,delta,**kwargs):
            options=kwargs["options"]
            if options.get("_delegation_child"):
                self.assertEqual(options["write_providers"],())
                calls.append(prompt[0]["content"])
                delta("A lead https://example.org/article")
                return
            outputs.append(await kwargs["execute"]({"namespace":"research","name":"review",
                "arguments":json.dumps({"question":"Compare","proposal":"A proposal"})}))
            delta("Reviewed")
        with patch("app.chat_with_tools",respond),patch("app.threading.Thread",ImmediateThread):
            result=self.bridge.send(self.chat,"Research this","model",{"mode":"work","parallel":True})
        self.assertIn("value",result)
        self.assertEqual(len(set(calls)),3)
        self.assertEqual(outputs[0]["shared_hosts"],["example.org"])
        self.assertEqual(outputs[0]["missing_reviews"],[])


class ReviewedDocuments(unittest.TestCase):
    def test_office_operations_and_calculations(self):
        from docx import Document
        from openpyxl import Workbook
        from pptx import Presentation
        from artifacts import validate, ArtifactError
        from document_structure import apply_operation, validate_operation
        from space_formula_preview import calculated_rows
        doc=Document()
        para=doc.add_paragraph("One ")
        para.add_run("two").bold=True
        spec=validate_operation("docx",dict(operation="replace_run",paragraph=1,run=2,expected="two",replacement="three"))
        apply_operation(doc,"docx",spec)
        self.assertEqual(para.text,"One three")
        self.assertTrue(para.runs[1].bold)
        with self.assertRaises(ArtifactError):
            apply_operation(doc,"docx",spec)
        book=Workbook()
        book.active.append([12,22])
        bar=validate_operation("xlsx",dict(operation="data_bar",sheet="Sheet",range="A1:B1",color="00AA99"))
        apply_operation(book,"xlsx",bar)
        self.assertEqual(len(book.active.conditional_formatting),1)
        deck=Presentation()
        slide=deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text="Heading"
        first=slide.shapes.add_textbox(8000,1000,2000,2000)
        second=slide.shapes.add_textbox(3000,5000,2500,2000)
        first.text,second.text="First","Second"
        move=validate_operation("pptx",dict(operation="align_text",slide=1,expected_title="Heading",texts=["First","Second"],edge="left"))
        apply_operation(deck,"pptx",move)
        self.assertEqual(first.left,second.left)
        cells=validate({"format":"xlsx","title":"Plan","rows":[[{"formula":expr} for expr in
            ("=PMT(0,12,1200)","=FV(0,12,-100)","=PV(0,12,-100)")]]})
        results=calculated_rows(cells)[0]["rows"][0]
        self.assertEqual([c.split(" → ")[-1] for c in results],["-100","1200","1200"])

    def test_feedback_only_matches_exact_content_and_deduplicates(self):
        from space_reviews import merge_notes, portable_notes, threads
        from space_workspace import SpaceWorkspace
        store=WorkspaceStore(":memory:")
        self.addCleanup(store.db.close)
        space=SpaceWorkspace(store)
        args=[]
        for user in ("a","b"):
            chat=store.create(user,"")
            item=space.save(user,chat,"page","Review",{"body":"DO NOT EXPORT BODY"})
            args.append((space,user,item["id"],1))
        threads(*args[0],{"text":"Review totals"})
        packet=portable_notes(*args[0])
        self.assertNotIn("DO NOT EXPORT BODY",json.dumps(packet))
        self.assertEqual(merge_notes(*args[1],packet,["Review totals"]),1)
        self.assertEqual(portable_notes(*args[1],packet),[])
        with self.assertRaises(ChatError):
            portable_notes(*args[1],{**packet,"content_digest":"stale"})

    def test_catalog_changes_and_matched_review_priorities(self):
        from plugin_catalog import discover
        from response_evaluation import capture_template,evaluate
        entry=discover()["items"][0]
        saved={**entry["manifest"],"version":"0.9.0","instructions":"Older instructions"}
        result=discover(installed=[{"manifest":saved}])["items"][0]
        self.assertEqual(result["comparison"],"Update available")
        self.assertTrue(result["instructions_changed"])
        rows=[dict(id="case1", prompt="Test",history=[],checks={},rubric=["evidence"])]
        records=capture_template(rows)
        for item in records:
            item.update(model="matched",mode="research",response="sample",
                human_review={"scores":{"evidence":1 if item["surface"]=="april" else 3},"verdict":"meets_criteria",
                              "response_sha256":hashlib.sha256(b"sample").hexdigest()})
        self.assertEqual(evaluate(rows,records)["paired_observations"]["review_priorities"][0]["largest_gap"],2)
        records[0]["response"]="changed"
        self.assertFalse(evaluate(rows,records)["paired_observations"]["review_priorities"])
