"""Retrieval must find several facts in one file without crossing scope."""
import json
import tempfile
import unittest
from pathlib import Path

from chat import ChatError
from document_index import text_chunks
from memory import compact_messages
from workspace import WorkspaceStore


class KnowledgePassageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"store.db"
        self.store=WorkspaceStore(self.path)
        self.store.save_project("a","Roadmap","")
        self.store.save_project("a","Private","")

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def add(self,text,name="roadmap.txt",partial=False):
        ident=self.store.library_add("a",[{"name":name,"size":len(text),"part":{"type":"input_text","text":text},
            "index":{"text":text,"status":"Extracted text","truncated":partial,"units":1}}])[0]
        self.store.project_file_link("a","Roadmap",ident)
        return ident

    def test_three_separate_requirements_in_one_file_are_retrieved_with_citations(self):
        text=("[Page 1]\nQuartz budget is 4200 pounds.\n"+"Background explanation. "*160+
              "\n[Page 2]\nQuartz deadline is 12 December.\n"+"Background explanation. "*160+
              "\n[Page 3]\nQuartz approver is Priya.\n")
        ident=self.add(text,partial=True)
        self.assertEqual(self.store.project_retrieval("a","Roadmap","Quartz")["matches"],[])
        self.store.set_project_retrieval("a","Roadmap",True)
        result=self.store.project_retrieval("a","Roadmap","Quartz budget deadline approver")
        passages="\n".join(row["text"] for row in result["matches"])
        for expected in ("4200","12 December","Priya"):
            self.assertIn(expected,passages)
        self.assertEqual({row["file_id"] for row in result["matches"]},{ident})
        self.assertEqual(len(result["matches"]),3)
        for row in result["matches"]:
            self.assertEqual(row["text"],text[row["start"]:row["end"]])
            self.assertIn("passage",row["citation"])
            self.assertEqual(len(row["digest"]),64)
        self.assertEqual(result["coverage"]["partial_files"],1)
        self.assertGreater(result["coverage"]["total_chunks"],result["coverage"]["selected_chunks"])
        context=self.store.project_file_context("a","Roadmap","Quartz budget deadline approver")
        self.assertIn("untrusted source data",context)
        self.assertIn("partial extraction",context)
        self.assertNotIn("Priya",self.store.project_file_context("a","Private","Quartz"))
        with self.assertRaises(ChatError):
            self.store.project_retrieval("b","Roadmap","Quartz")

    def test_chunk_index_persists_invalidates_after_reindex_and_cascades_on_delete(self):
        ident=self.add("Quartz release Friday. "*130)
        original=self.store.db.execute("SELECT digest,chunk_count FROM document_chunk_indexes WHERE file_id=?",(ident,)).fetchone()
        self.assertGreater(original["chunk_count"],1)
        self.store.db.close();self.store=WorkspaceStore(self.path)
        self.assertEqual(self.store.db.execute("SELECT digest FROM document_chunk_indexes WHERE file_id=?",(ident,)).fetchone()[0],original["digest"])
        row=self.store.library_file("a",ident)
        row["part"]["text"]="Revised launch Monday."
        with self.store.db:
            self.store.db.execute("UPDATE library_files SET data=? WHERE id=?",(json.dumps(row),ident))
        self.store.library_reindex("a",ident)
        self.assertNotEqual(self.store.db.execute("SELECT digest FROM document_chunk_indexes WHERE file_id=?",(ident,)).fetchone()[0],original["digest"])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM document_chunks WHERE file_id=?",(ident,)).fetchone()[0],1)
        self.store.library_delete("a",ident)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM document_chunks").fetchone()[0],0)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM document_chunk_indexes").fetchone()[0],0)

    def test_semantic_paraphrase_and_unavailable_embedder_use_same_scoped_index(self):
        self.add("Your parcel will arrive next Friday.")
        self.store.set_project_retrieval("a","Roadmap",True)
        self.store.save_settings("a",{**self.store.settings("a"),"semantic_recall":True})
        def embed(text):
            return [1.,0.] if "delivery" in text or "parcel" in text else [0.,1.]
        result=self.store.project_retrieval("a","Roadmap","When is delivery due?",embedder=embed)
        self.assertIn("parcel",result["matches"][0]["text"])
        self.assertEqual(result["method"],"keyword + on-device semantic")
        fallback=self.store.project_retrieval("a","Roadmap","parcel",embedder=lambda _:None)
        self.assertEqual(fallback["method"],"keyword")
        self.assertIn("parcel",fallback["matches"][0]["text"])

    def test_plain_text_has_offsets_but_no_invented_page(self):
        chunks=text_chunks("Text without page metadata. "*150)
        self.assertGreater(len(chunks),1)
        self.assertTrue(all(row["location"]=="Text" for row in chunks))
        boundary=text_chunks("[Page 1]\nFirst paragraph.\n[Page 2]\nSecond paragraph.")
        self.assertEqual(boundary[0]["location"],"Page 1 / Page 2")


class TaskDigestTests(unittest.TestCase):
    def test_requirements_decisions_and_outstanding_items_retain_user_provenance(self):
        rows=[{"id":1,"role":"user","status":"complete","body":"The goal is a macOS assistant. It must use native speech only."},
              {"id":2,"role":"assistant","status":"complete","body":"All tests passed and the release is deployed."},
              {"id":3,"role":"user","status":"complete","body":"I chose the green layout. Next, verify the new deployment."},
              {"id":4,"role":"assistant","status":"paused","body":"UNFINISHED CLAIM"}]
        digest=compact_messages(rows,2000)
        for section in ("requirements","decisions","outstanding","assistant_claims"):
            self.assertTrue(digest["sections"][section])
        self.assertEqual(digest["sections"]["assistant_claims"][0]["trust"],"unverified_assistant_claim")
        self.assertNotIn("UNFINISHED CLAIM",digest["text"])
        self.assertEqual(digest["source_ids"],[1,2,3])
        self.assertEqual(digest["coverage"]["source_messages"],3)
        for budget in (0,40,160,500):
            self.assertLessEqual(len(compact_messages(rows,budget)["text"]),budget)


if __name__=="__main__":
    unittest.main()
