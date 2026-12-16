"""Regression tests for the seventh integrated desktop batch."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

from audio_review import review_audio
from native_voice import VoiceError, VoiceSession
from dictation import Dictation
from dataset_analysis import Dataset, analyze, dispatch_dataset
from data_analysis import DataError
from workspace_files import snapshot_folder, combine_snapshots, snapshot_metadata, dispatch_workspace, WorkspaceError
from plugin_capabilities import PluginCapabilitiesMixin
from plugin_packages import PluginPackages
from workspace import WorkspaceStore


def call(name,args):
    return {"namespace":"workspace","name":name,"arguments":json.dumps(args)}


@unittest.skipUnless(hasattr(os,"O_NOFOLLOW"),"Requires secure Unix folder reads")
class MultiFolderTests(unittest.TestCase):
    def test_same_paths_balanced_results_and_no_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            roots=[]
            for i in range(4):
                root=Path(tmp)/str(i)/"repo"
                root.mkdir(parents=True)
                (root/"same.py").write_text("keyword first\n"*70 if i==0 else "keyword peer\n")
                (root/".env").write_text("private")
                roots.append(snapshot_folder(root))
            selected=combine_snapshots(roots[0],roots[1])
            self.assertEqual(snapshot_metadata(selected)["folder_count"],2)
            self.assertEqual(list(roots[0]["files"]),["same.py"])
            self.assertEqual(dispatch_workspace(selected,call("list_files",{}))["files"],["root-1/same.py","root-2/same.py"])
            result=dispatch_workspace(selected,call("search_files",{"query":"keyword"}))
            self.assertIn("root-2/same.py",[row["path"] for row in result["matches"]])
            self.assertTrue(result["limited"])
            read=dispatch_workspace(selected,call("read_file",{"path":"root-2/same.py","start":1,"end":1}))
            self.assertEqual(read["text"],"keyword peer")
            self.assertEqual(read["captured_text_sha256"],hashlib.sha256(b"keyword peer\n").hexdigest())
            self.assertIn("error",dispatch_workspace(selected,call("read_file",{"path":"root-2/.env","start":1,"end":1})))
            with self.assertRaises(WorkspaceError):combine_snapshots(selected,roots[0])
            selected=combine_snapshots(selected,roots[2])
            with self.assertRaises(WorkspaceError):combine_snapshots(selected,roots[3])


class PipelineTests(unittest.TestCase):
    def test_pipeline_is_deterministic_and_reports_invalid_rows(self):
        original=Dataset("id","orders.csv","a"*64,50,("region","revenue","units"),(
            (" A ","10","2"),("A","10","2"),("B","20","0"),("B","bad","4"),("","6","3")))
        spec={"operation":"pipeline","steps":[
            {"op":"trim","column":"region"},
            {"op":"drop_duplicates","columns":["region","revenue","units"]},
            {"op":"fill_missing","column":"region","value":"Unknown"},
            {"op":"derive","name":"unit_price","left":"revenue","operator":"divide","right":{"column":"units"}},
        ],"query":{"operation":"rows"}}
        result=analyze(original,spec)
        self.assertEqual(result["analysis"]["rows"],[["A","10","2","5"],["B","20","0",""],["B","bad","4",""],["Unknown","6","3","2"]])
        self.assertEqual(result["steps"][-1]["invalid_derived_values"],2)
        self.assertEqual(result["source_sha256"],original.sha256)
        self.assertEqual(result["derived_sha256"],analyze(original,spec)["derived_sha256"])
        self.assertEqual(original.rows[0][0]," A ")
        self.assertEqual(original.columns,("region","revenue","units"))
        denied=dispatch_dataset({},{"name":"datasets.analyze","arguments":json.dumps({"dataset_id":"id","query_json":json.dumps(spec)})})
        self.assertIn("error",denied)
        for step in ({"op":"exec","code":"open('file')"},{"op":"select","columns":["unknown"]},{"op":"derive","name":"x","left":"units","operator":"divide","right":{"number":True}}):
            with self.assertRaises(DataError):
                analyze(original,{"operation":"pipeline","steps":[step],"query":{"operation":"rows"}})
        with self.assertRaises(DataError):
            analyze(original,{"operation":"pipeline","steps":spec["steps"],"query":spec})


class FakeSpeech:
    def start(self,locale,result,error,ready):
        self.result=result
        self.error=error
        self.stopped=False
        ready()
    def finish(self):
        self.result("Final words",True)
    def stop(self):
        self.stopped=True


class DictationTests(unittest.TestCase):
    def setUp(self):
        self.adapter=FakeSpeech()
        self.d=Dictation(lambda **kw:VoiceSession(adapter=self.adapter,**kw))
        self.addCleanup(self.d.cancel)

    def test_explicit_finish_and_chat_account_binding(self):
        row=self.d.start("owner","chat","en-US")
        self.adapter.result("Final words",True)
        self.assertFalse(self.d.status("owner")["ready"])
        self.assertEqual(self.d.status("owner")["state"],"holding")
        self.assertTrue(self.adapter.stopped)
        self.assertFalse(self.d.status("another")["active"])
        with self.assertRaises(VoiceError):self.d.take("owner",row["id"],"chat")
        self.d.finish("owner",row["id"])
        self.assertTrue(self.d.status("owner")["ready"])
        with self.assertRaises(VoiceError):self.d.take("owner",row["id"],"different")
        with self.assertRaises(VoiceError):self.d.take("other",row["id"],"chat")
        self.assertEqual(self.d.take("owner",row["id"],"chat")["text"],"Final words")
        self.assertFalse(self.d.active())

    def test_interrupted_short_dictation_keeps_its_words_for_explicit_review(self):
        row=self.d.start("owner",None,"en-US")
        self.adapter.result("Hey April",False)
        self.adapter.error("The microphone changed.")
        self.adapter.result("Late speech",True)
        draft=self.d.status("owner")
        self.assertEqual(draft["state"],"holding")
        self.assertEqual(draft["text"],"Hey April")
        self.assertIn("incomplete",draft["error"])
        self.assertFalse(draft["ready"])
        self.assertEqual(self.d.status("another"),{"active":False})
        self.d.finish("owner",row["id"])
        self.assertEqual(self.d.take("owner",row["id"],None)["text"],"Hey April")

    def test_cancel_rejects_stale_callbacks(self):
        row=self.d.start("owner",None,"en-US")
        callback=self.adapter.result
        self.assertFalse(self.d.cancel("other",row["id"]))
        self.assertTrue(self.d.cancel("owner",row["id"]))
        callback("Late words",True)
        self.assertFalse(self.d.active())


@unittest.skipUnless(hasattr(os,"O_NOFOLLOW"),"Requires secure Unix file reads")
class AudioReviewTests(unittest.TestCase):
    def test_selected_bytes_bound_to_transcript_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"original.wav"
            path.write_bytes(b"test sound")
            copied=[]
            def transcriber(local,locale):
                copied.append(local)
                self.assertNotEqual(local,path)
                self.assertEqual(local.read_bytes(),b"test sound")
                path.write_bytes(b"new source")
                return {"text":"Hello","name":local.name,"locale":locale,"seconds":1,"on_device":True}
            result=review_audio(path,"en-US",transcriber)
            self.assertEqual(result["name"],"original.wav")
            self.assertEqual(result["sha256"],hashlib.sha256(b"test sound").hexdigest())
            self.assertFalse(copied[0].exists())
            link=Path(tmp)/"link.wav";link.symlink_to(path)
            with self.assertRaises(VoiceError):review_audio(link,"en-US",transcriber)
            with self.assertRaises(VoiceError):review_audio(path,"en-US",lambda *_:{"text":"Cloud"})


class PluginEditorHost(PluginCapabilitiesMixin):
    def __init__(self,store):
        self.store=store
        self.owner="owner"
        self.approve=False
    def _require(self):
        return self.owner
    def _action(self,fn,**kwargs):
        try:return {"value":fn()}
        except Exception as exc:return {"error":str(exc)}
    def _confirm_native(self,*args):
        return self.approve


class PluginEditorTests(unittest.TestCase):
    def test_visual_draft_is_revision_reviewed_and_not_a_grant(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=WorkspaceStore(Path(tmp)/"history.db")
            try:
                host=PluginEditorHost(store)
                manifest={"schema_version":1,"id":"personal.editor","version":"1.0.0","name":"Editor",
                          "instructions":"Inspect selected evidence.","providers":["github"],"extensions":[]}
                value=host.review_plugin_draft(manifest)["value"]
                self.assertEqual(PluginPackages(store).list("owner"),[])
                self.assertIsNone(host.install_plugin_package(value["review_id"])["value"])
                host.approve=True
                self.assertIn("error",host.install_plugin_package(value["review_id"]))
                value=host.review_plugin_draft(manifest)["value"]
                host.owner="other"
                self.assertIn("error",host.install_plugin_package(value["review_id"]))
                host.owner="owner"
                value=host.review_plugin_draft(manifest)["value"]
                installed=host.install_plugin_package(value["review_id"])["value"]
                self.assertEqual(installed["manifest"]["providers"],["github"])
                self.assertEqual(PluginPackages(store).list("other"),[])
                self.assertIn("error",host.review_plugin_draft({**manifest,"script":"bad"}))
            finally:store.db.close()


if __name__=="__main__":
    unittest.main()
