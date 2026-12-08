"""Offline regression checks for the next integrated desktop improvements."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from data_analysis import DataError
from dataset_analysis import Dataset, analyze, dispatch_dataset
from recall_index import initialize, extend_index, indexed_matches, merge_matches, clear_owner
from rich_components import render
from artifacts import ArtifactError
from space_formula_preview import calculated_rows
from workspace import WorkspaceStore


class RecallIndexTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
            CREATE TABLE chats(id TEXT PRIMARY KEY,owner TEXT,project TEXT,title TEXT,archived INTEGER DEFAULT 0);
            CREATE TABLE messages(id INTEGER PRIMARY KEY,chat_id TEXT REFERENCES chats(id) ON DELETE CASCADE,
                role TEXT,body TEXT,status TEXT);
        """)
        initialize(self.db)
        self.db.executemany("INSERT INTO chats(id,owner,project,title) VALUES(?,?,?,?)",[
            ("source","a","p","Prior"),("current","a","p","Current"),
            ("other","b","p","Other account"),("project","a","q","Other project")])
        self.db.executemany("INSERT INTO messages VALUES(?,?,?,?,?)",[
            (1,"source","user","orchard harvest","complete"),
            (2,"source","assistant","historic answer","complete"),
            (3,"other","user","private other owner","complete"),
            (4,"project","user","private other project","complete"),
            (5,"source","assistant","partial","stopped"),
            (6,"current","user","current turn","complete")])
        self.db.commit()

    @staticmethod
    def embed(text):
        return [1.,0.] if text in ("fruit","orchard harvest") else [0.,1.]

    def test_scoped_incremental_index_and_invalidation(self):
        with self.db:
            self.assertEqual(extend_index(self.db,"a","p","current","fruit",
                embedder=self.embed,model_key="test",budget=1),1)
        self.assertEqual(indexed_matches(self.db,"a","p","current","fruit",
            embedder=self.embed,model_key="test")["eligible"],2)
        with self.db:
            self.assertEqual(extend_index(self.db,"a","p","current","fruit",
                embedder=self.embed,model_key="test"),1)
        found=indexed_matches(self.db,"a","p","current","fruit",embedder=self.embed,model_key="test")
        self.assertEqual(found["indexed"],2)
        self.assertEqual([p for _,p in found["matches"]],["orchard harvest"])
        self.assertEqual(indexed_matches(self.db,"a","p","current","fruit",
            embedder=self.embed,model_key="changed")["indexed"],0)
        self.assertEqual(indexed_matches(self.db,"b","p","other","fruit",
            embedder=self.embed,model_key="test")["indexed"],0)
        with self.db:
            self.db.execute("UPDATE messages SET body='new words' WHERE id=1")
        self.assertEqual(indexed_matches(self.db,"a","p","current","fruit",
            embedder=self.embed,model_key="test")["matches"],[])
        with self.db:
            self.db.execute("UPDATE chats SET archived=1 WHERE id='source'")
        self.assertEqual(self.db.execute("SELECT count(*) FROM recall_vectors").fetchone()[0],0)

    def test_delete_and_owner_clear(self):
        with self.db:
            extend_index(self.db,"a","p","current","fruit",embedder=self.embed,model_key="test")
            extend_index(self.db,"b","p","not-current","fruit",embedder=self.embed,model_key="test")
            clear_owner(self.db,"a")
        self.assertEqual(self.db.execute("SELECT owner FROM recall_vectors").fetchall()[0][0],"b")
        with self.db:
            self.db.execute("DELETE FROM chats WHERE id='other'")
        self.assertEqual(self.db.execute("SELECT count(*) FROM recall_vectors").fetchone()[0],0)
        self.assertEqual(merge_matches([("one","same"),("two","unique")],[("one","same")])[0],("one","same"))

    def test_store_opt_in_and_disable(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=WorkspaceStore(Path(tmp)/"chat.db")
            try:
                self.assertFalse(store.settings("a")["indexed_recall"])
                original=store.create("a")
                mid,_,_=store.begin_turn("a",original,"orchard harvest")
                store.save("a",original,mid,"historic answer","complete")
                current=store.create("a")
                prefs=store.settings("a")
                store.save_settings("a",{**prefs,"recall":True,"semantic_recall":True,"indexed_recall":True})
                with store.lock,store.db:
                    extend_index(store.db,"a","",current,"fruit",embedder=self.embed,model_key="test")
                self.assertGreater(store.db.execute("SELECT count(*) FROM recall_vectors").fetchone()[0],0)
                store.save_settings("a",{**store.settings("a"),"recall":False})
                self.assertFalse(store.settings("a")["indexed_recall"])
                self.assertEqual(store.db.execute("SELECT count(*) FROM recall_vectors").fetchone()[0],0)
            finally:
                store.db.close()


class AnalyticsTests(unittest.TestCase):
    @staticmethod
    def dataset(rows):
        return Dataset("id","data.csv","a"*64,20,("x","y"),tuple(rows))

    def test_forecast_all_complete_pairs_and_regular_cadence(self):
        data=self.dataset([("3","7"),("1","3"),("2","5"),("4","9"),("bad","100")])
        result=analyze(data,{"operation":"forecast","columns":["x","y"],"horizon":2})
        self.assertEqual(result["paired_rows"],4)
        self.assertEqual(result["excluded_rows"],1)
        self.assertAlmostEqual(result["forecast"][0]["projected_y"],11)
        self.assertAlmostEqual(result["forecast"][1]["projected_y"],13)
        self.assertEqual(result["forecast"][1]["x"],6)
        self.assertAlmostEqual(result["r_squared"],1)
        for xs in (("1","1","2"),("1","2","4")):
            bad=self.dataset([(x,str(i)) for i,x in enumerate(xs)])
            result=analyze(bad,{"operation":"forecast","columns":["x","y"]})
            self.assertFalse(result["forecast"])
        with self.assertRaises(DataError):
            analyze(data,{"operation":"forecast","columns":["x","y"],"horizon":31})

    def test_outliers_paged_and_numeric_only(self):
        data=self.dataset([(str(i),n) for i,n in enumerate(["-100","1","1","1","1","1","100","bad"])])
        spec={"operation":"outliers","columns":["y"],"limit":1}
        a=analyze(data,spec)
        b=analyze(data,{**spec,"offset":a["next_offset"]})
        self.assertEqual(a["outlier_count"],2)
        self.assertEqual(a["excluded_count"],1)
        self.assertEqual([a["outliers"][0]["value"],b["outliers"][0]["value"]],[-100,100])
        self.assertIsNone(b["next_offset"])
        self.assertEqual(dispatch_dataset({},{"name":"datasets.analyze","arguments":'{"dataset_id":"id","query_json":"{}"}'})["error"],
            "That dataset was not selected for this turn.")


class InteractiveTests(unittest.TestCase):
    def test_formula_additions_and_shape_guard(self):
        rows=[[2,4,{"formula":"=PRODUCT(A1:B1)"},{"formula":"=STDEV.P(A1:B1)"},
               {"formula":"=VAR.P(A1:B1)"},{"formula":"=MOD(-5,3)"},{"formula":"=TRUNC(-2.59,1)"}],
              [3,5,{"formula":"=SUMPRODUCT(A1:B1,A2:B2)"},{"formula":"=SUMPRODUCT(A1:B1,A1:A2)"}]]
        result=calculated_rows({"rows":rows})[0]["rows"]
        self.assertEqual([cell.split(" → ")[-1] for cell in result[0][2:]],["8","1","1","1","-2.5"])
        self.assertEqual(result[1][2].split(" → ")[-1],"26")
        self.assertEqual(result[1][3].split(" → ")[-1],"Not calculated locally")

    def test_multi_select_is_data_only(self):
        spec={"title":"Preferences","fields":[{"id":"choices","label":"Choose","type":"multi_select",
                "options":["First","<script>no</script>"],"required":True}]}
        html=render("april-form",spec)
        self.assertIn("multiple",html)
        self.assertIn("&lt;script&gt;",html)
        self.assertNotIn("<script>",html)
        self.assertIn("Nothing is sent automatically",html)
        with self.assertRaises(ArtifactError):
            render("april-form",{"title":"Bad","fields":[{"id":"choices","label":"Choose",
                   "type":"multi_select","options":["A","A"]}]})


if __name__ == "__main__":
    unittest.main()
