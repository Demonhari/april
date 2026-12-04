import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from attachments import prepare_file
from artifacts import validate, file_bytes, ArtifactError
from chat import chat_with_tools
from data_analysis import grouped_csv, DataError
from local_tools import execute_tool
from workspace import WorkspaceStore, recall_passages

class RetrievalTests(unittest.TestCase):
    def test_matching_passage_and_irrelevant_query(self):
        rows=[{"id":1,"title":"Notes","body":"Unrelated filler. "*120+"deployment rollback is ready"}]
        self.assertIn("deployment rollback",recall_passages("deployment rollback",rows)[0][1])
        self.assertEqual(recall_passages("what is the",rows),[])
        self.assertEqual(recall_passages("astronomy",rows),[])

    def test_account_and_project_recall(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=WorkspaceStore(Path(tmp)/"chats.db")
            try:
                store.save_project("a","One","")
                store.save_project("a","Two","")
                store.save_settings("a",{"instructions":"","memory":"","recall":True,"theme":"system"})
                for owner,project,body in [("a","One","release alpha"),("a","Two","release beta"),("b","","release gamma")]:
                    chat=store.create(owner,project)
                    mid,_,_=store.begin_turn(owner,chat,body)
                    store.save(owner,chat,mid,"ok","complete")
                context=store.personalization("a",store.create("a","One"),"release")
                self.assertIn("release alpha",context)
                self.assertNotIn("release beta",context)
                self.assertNotIn("release gamma",context)
            finally:
                store.db.close()

    def test_library_search_local_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=WorkspaceStore(Path(tmp)/"chats.db")
            try:
                path=Path(tmp)/"report.txt"
                path.write_text("quarterly forecast")
                ident=store.library_add("a",[prepare_file(path)])[0]
                self.assertEqual(store.library_search("a","QUARTERLY forecast")[0]["id"],ident)
                self.assertEqual(store.library_search("a","report.txt")[0]["id"],ident)
                self.assertEqual(store.library_search("b","forecast"),[])
                self.assertNotIn("excerpt",store.library_search("a","forecast")[0])
            finally:
                store.db.close()

class DataAndArtifactsTests(unittest.IsolatedAsyncioTestCase):
    async def test_grouped_csv_dispatch(self):
        text="region,sales\nA,1\nA,3\nA,\nB,9\nB,no"
        out=await execute_tool({"namespace":"april","name":"grouped_csv","arguments":json.dumps({"text":text,"group_column":"region","value_column":"sales"})})
        self.assertEqual(out["groups"][0]["mean"],2)
        self.assertEqual(out["groups"][0]["missing_count"],1)
        self.assertEqual(out["groups"][1]["nonnumeric_count"],1)
        self.assertEqual(out["groups"][1]["q1"],9)
        with self.assertRaises(DataError):
            grouped_csv(text,"missing","sales")
        with self.assertRaises(DataError):
            grouped_csv("a,b\n1","a","b")

    def test_excel_chart(self):
        from openpyxl import load_workbook
        spec={"format":"xlsx","title":"Sales","rows":[["Month","Sales"],["Jan",5],["Feb",8]],
              "chart":{"type":"bar","title":"Sales","category_column":1,"value_column":2}}
        book=load_workbook(io.BytesIO(file_bytes(spec)))
        self.assertEqual(len(book.active._charts),1)
        self.assertEqual(book.active["B3"].value,8)
        spec["chart"]["value_column"]=3
        with self.assertRaises(ArtifactError):
            validate(spec)
        spec["chart"]["value_column"]=2
        spec["rows"][1][1]="=1+1"
        with self.assertRaises(ArtifactError):
            validate(spec)

    async def test_read_cache_is_per_turn(self):
        class Account:
            async def access_token(self):
                return "test"
        call={"type":"function_call","namespace":"april","name":"calculate","arguments":'{"expression":"1+2"}'}
        execute=AsyncMock(return_value={"value":3})
        rounds=[([{**call,"call_id":"first"}],0),([{**call,"call_id":"second"}],0),([],3)]
        with patch("chat._stream_round",side_effect=rounds):
            await chat_with_tools(Account(),"model",[{"role":"user","content":"Calculate arithmetic."}],lambda _:None,execute=execute,options={"mode":"work"})
        execute.assert_awaited_once()
