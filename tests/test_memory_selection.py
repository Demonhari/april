"""Offline regression tests for reviewable memory relevance and scope."""
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from chat import ChatError, guided_prompt
from memory_selection import rank_memories
from profile_backup import snapshot, validate, apply_profile, fingerprint
from project_sync import bundle_export, bundle_import, _open
from response_policy import DEFAULT_RESPONSE_PREFERENCES
from workspace import WorkspaceStore


class MemorySelectionTests(unittest.TestCase):
    def setUp(self):
        self.store=WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)
        for project in ("APRIL", "Travel"):
            self.store.save_project("owner",project,"")
        self.chat=self.store.create("owner","APRIL")

    def save(self,key,content,project="",expires=None,pinned=False):
        return self.store.memory_save("owner",key,content,policy={"scope_project":project,"expires_at":expires,"pinned":pinned})

    def row(self,ident):
        return next(row for row in self.store.memory_list("owner") if row["id"]==ident)

    def turn(self,text):
        mid,_,_=self.store.begin_turn("owner",self.chat,text)
        self.store.save("owner",self.chat,mid,"Acknowledged.","complete")
        return self.store.messages("owner",self.chat)[-2]["id"]

    def test_unrelated_memory_is_filtered_but_preferences_and_relevant_project_are_used(self):
        self.save("holiday","My next holiday is to Iceland")
        preference=self.save("response style","Explain tradeoffs")
        relevant=self.save("APRIL build","Build APRIL for Intel macOS",project="APRIL")
        wrong=self.save("Travel computer","Use an Intel Mac during travel",project="Travel",pinned=True)
        value=self.store.memory_context_details("owner","APRIL Intel build","APRIL")
        self.assertEqual({row["id"] for row in value["records"]},{preference,relevant})
        self.assertNotIn(wrong,{row["id"] for row in value["records"]})
        self.assertEqual(value["omitted"]["not_relevant"],1)
        self.assertEqual(value["omitted"]["other_project"],1)
        self.assertTrue(all(row["reasons"] for row in value["records"]))
        self.assertTrue(all(not row["provenance"]["verified_fact"] for row in value["records"]))
        self.assertEqual(self.store.memory_context("another","Intel","APRIL"),"")

    def test_project_specific_preference_overrides_global_only_in_that_project(self):
        self.save("response style","Prefer short responses")
        self.save("response style","Explain engineering decisions thoroughly",project="APRIL")
        first=self.store.personalization("owner",self.chat,"Review the architecture")
        self.assertIn("engineering decisions",first)
        self.assertNotIn("Prefer short responses",first)
        self.store.set_project("owner",self.chat,"Travel")
        second=self.store.personalization("owner",self.chat,"Review the architecture")
        self.assertNotIn("engineering decisions",second)
        self.assertIn("Prefer short responses",second)

    def test_expired_memory_is_never_used_even_if_pinned_and_reapproval_needs_review(self):
        expires=time.time()+1000
        ident=self.save("response style","Use an expired preference",expires=expires,pinned=True)
        with patch("memory.time.time",return_value=expires+1):
            self.assertEqual(self.store.memory_context("owner","expired preference"),"")
            self.assertTrue(self.row(ident)["expired"])
            with self.assertRaisesRegex(ChatError,"expired"):
                self.store.memory_review("owner",ident,"approve",1)
            self.store.memory_configure("owner",ident,1,{"scope_project":"","expires_at":None,"pinned":False})
            self.store.memory_review("owner",ident,"approve",2)
            self.assertIn("expired preference",self.store.memory_context("owner","style"))

    def test_scope_changes_keep_pending_suggestions_pending_and_validate_owner_project(self):
        self.store.save_settings("owner",{**self.store.settings("owner"),"auto_memory":True})
        self.turn("I prefer concise answers.")
        row=self.store.memory_list("owner")[0]
        self.store.memory_configure("owner",row["id"],1,{"scope_project":"APRIL","expires_at":None,"pinned":True})
        self.assertEqual(self.row(row["id"])["state"],"suggested")
        self.assertEqual(self.store.memory_context("owner","style","APRIL"),"")
        with self.assertRaisesRegex(ChatError,"changed"):
            self.store.memory_review("owner",row["id"],"approve",1)
        with self.assertRaises(ChatError):
            self.store.memory_configure("another",row["id"],2,{"scope_project":"APRIL","expires_at":None,"pinned":True})
        with self.assertRaises(ChatError):
            self.store.memory_configure("owner",row["id"],2,{"scope_project":"Other account project","expires_at":None,"pinned":True})

    def test_owner_edit_never_claims_the_replacement_is_an_original_user_quote(self):
        self.store.save_settings("owner",{**self.store.settings("owner"),"auto_memory":True})
        source=self.turn("I prefer concise answers.")
        row=self.store.memory_list("owner")[0]
        self.store.memory_save("owner","response style","Owner-edited preference","preference",row["id"],1)
        result=self.row(row["id"])
        self.assertEqual(result["provenance"]["kind"],"owner_edited_quote")
        self.assertEqual(result["source_message"],source)
        self.assertEqual(result["source_quote"],"I prefer concise answers.")
        text=self.store.memory_context("owner","style")
        self.assertIn("Owner edit; original quote retained",text)
        self.assertNotIn("[user message",text)

    def test_consolidation_requires_exact_revisions_and_retains_each_source_snapshot(self):
        first=self.save("build target","Intel macOS")
        second=self.save("build target","Intel macOS",pinned=True)
        groups=self.store.memory_duplicates("owner")
        self.assertEqual(len(groups),1)
        expected=[{"id":first,"revision":1},{"id":second,"revision":1}]
        with self.assertRaises(ChatError):self.store.memory_consolidate("another",first,expected)
        result=self.store.memory_consolidate("owner",first,expected)
        self.assertEqual(result["sources_preserved"],2)
        self.assertEqual(self.row(first)["state"],"active")
        self.assertTrue(self.row(first)["pinned"])
        self.assertEqual(self.row(second)["state"],"superseded")
        sources=json.loads(self.store.db.execute("SELECT snapshots FROM memory_consolidations WHERE target_id=?",(first,)).fetchone()[0])
        self.assertEqual({row["id"] for row in sources},{first,second})
        self.assertEqual({row["revision"] for row in sources},{1})
        with self.assertRaisesRegex(ChatError,"changed"):
            self.store.memory_consolidate("owner",first,expected)

    def test_distinct_claims_scopes_and_expiry_cannot_be_consolidated(self):
        first=self.save("first","Prefer Python")
        other=self.save("second","Prefer Rust")
        scoped=self.save("third","Prefer Python",project="APRIL")
        expiring=self.save("fourth","Prefer Python",expires=time.time()+1000)
        for second in (other,scoped,expiring):
            with self.assertRaisesRegex(ChatError,"exact duplicate"):
                self.store.memory_consolidate("owner",first,[{"id":first,"revision":1},{"id":second,"revision":1}])
        self.assertTrue(all(row["state"]=="active" for row in self.store.memory_list("owner")))

    def test_equal_values_in_different_concepts_remain_distinct(self):
        employer=self.save("employer","Swivel",pinned=True)
        project=self.save("project name","Swivel",pinned=True)
        self.assertEqual(self.store.memory_duplicates("owner"),[])
        selected=self.store.memory_context_details("owner","Swivel")
        self.assertEqual({row["id"] for row in selected["records"]},{employer,project})
        with self.assertRaisesRegex(ChatError,"memory key"):
            self.store.memory_consolidate("owner",employer,[{"id":employer,"revision":1},{"id":project,"revision":1}])

    def test_case_sensitive_paths_are_not_duplicate_claims(self):
        first=self.save("filename","Foo.py")
        second=self.save("other","foo.py")
        with self.store.db:self.store.db.execute("UPDATE memories SET memory_key='filename' WHERE id=?",(second,))
        self.assertEqual(self.store.memory_duplicates("owner"),[])
        with self.assertRaisesRegex(ChatError,"exact duplicate"):
            self.store.memory_consolidate("owner",first,[{"id":first,"revision":1},{"id":second,"revision":1}])

    def test_legacy_conflicts_are_withheld_instead_of_silently_choosing_a_fact(self):
        first=self.save("deadline","Friday")
        second=self.save("different key","Saturday")
        with self.store.db:
            self.store.db.execute("UPDATE memories SET memory_key='deadline' WHERE id=?",(second,))
        result=self.store.memory_context_details("owner","What is my deadline?")
        self.assertEqual(result["records"],[])
        self.assertEqual(result["omitted"]["conflicting"],2)

    def test_project_suggestions_inherit_project_without_becoming_global(self):
        self.store.save_settings("owner",{**self.store.settings("owner"),"auto_memory":True})
        quote="Remember that our project targets Intel Macs."
        source=self.turn(quote)
        row=next(row for row in self.store.memory_list("owner") if row["source_message"]==source)
        self.assertEqual(row["scope_project"],"APRIL")
        self.store.memory_review("owner",row["id"],"approve",1)
        self.assertIn("Intel",self.store.memory_context("owner","project Intel","APRIL"))
        self.assertNotIn("Intel",self.store.memory_context("owner","project Intel","Travel"))

    def test_malayalam_device_and_spending_question_ranks_english_memory_above_project_noise(self):
        from response_evaluation import cases
        query = next(c["prompt"] for c in cases() if c["id"] == "memory_multilingual_paraphrase")
        target = self.save("platform", "Project Lotus targets Intel Macs; spending ceiling is 750 credits.", "APRIL")
        self.save("platform", "Intel Macs; spending ceiling is 900 credits.", "Travel")
        for index in range(26):
            self.save("project note " + str(index), "Project colour " + str(index), "APRIL")
        result = self.store.memory_context_details("owner", query, "APRIL")
        first = result["records"][0]
        self.assertEqual(first["id"], target)
        self.assertTrue({"mac", "budget"} <= set(first["matched_terms"]))
        self.assertNotIn("900 credits", result["text"])

    def test_memory_selection_is_bounded_for_multilingual_content(self):
        for index in range(40):self.save("build "+str(index),"build "+str(index)+"മലയാളം "*150,pinned=True)
        value=self.store.memory_context_details("owner","build","APRIL")
        self.assertLessEqual(len(value["records"]),24)
        self.assertLessEqual(value["characters"],9000)
        self.assertGreater(value["omitted"]["budget"],0)


class MemoryTransferAndResponseTests(unittest.TestCase):
    def setUp(self):
        self.a=WorkspaceStore(":memory:");self.b=WorkspaceStore(":memory:")
        self.addCleanup(self.a.db.close);self.addCleanup(self.b.db.close)
        self.a.save_project("owner","APRIL","")

    def test_encrypted_profile_preserves_scope_and_expiry_and_missing_projects_need_review(self):
        future=time.time()+1000
        ident=self.a.memory_save("owner","build","Intel macOS",policy={"scope_project":"APRIL","expires_at":future,"pinned":True})
        payload=snapshot(self.a,"owner")
        result=apply_profile(self.b,"owner",payload,fingerprint(self.b,"owner"))
        self.assertEqual(result["memories_pending"],1)
        row=self.b.memory_list("owner")[0]
        self.assertEqual(row["scope_project"],"APRIL")
        self.assertEqual(row["expires_at"],future)
        self.assertTrue(row["pinned"])
        self.assertEqual(self.b.memory_context("owner","Intel macOS"),"")
        with self.assertRaises(ChatError):self.b.memory_review("owner",row["id"],"approve",1)
        self.b.save_project("owner","APRIL","")
        self.b.memory_review("owner",row["id"],"approve",1)
        self.assertEqual(self.b.memory_context("owner","Intel macOS"),"")
        self.assertIn("Intel",self.b.memory_context("owner","build","APRIL"))
        with patch("memory.time.time",return_value=future+1):
            self.assertEqual(self.b.memory_context("owner","build","APRIL"),"")

    def test_old_profile_defaults_and_shared_project_dont_leak_memories(self):
        self.a.memory_save("owner","private","PRIVATE-MEMORY",policy={"scope_project":"APRIL","expires_at":None,"pinned":True})
        old={**snapshot(self.a,"owner"),"schema":1}
        old["preferences"]={key:value for key,value in old["preferences"].items() if key!="response_preferences"}
        old["memories"]=[{key:row[key] for key in ("key","content","category")} for row in old["memories"]]
        upgraded=validate(old)
        self.assertEqual(upgraded["schema"],2)
        self.assertEqual(upgraded["memories"][0]["scope_project"],"")
        data=bundle_export(self.a,"owner","APRIL","correct-password-long")
        self.assertNotIn("PRIVATE-MEMORY",json.dumps(_open(data,"correct-password-long")))
        bundle_import(self.b,"different",data,"correct-password-long",as_shared=True)
        self.assertEqual(self.b.memory_list("different"),[])

    def test_response_preferences_are_adopted_per_turn_and_old_form_does_not_reset_them(self):
        chat=self.a.create("owner")
        first=self.a.personalization("owner",chat,"What changed?")
        self.assertIn("Automatically match the current user's language",first)
        self.a.memory_save("owner","response language","Reply in Tamil","preference")
        for request in ("Explain the design", "രൂപകൽപ്പന വിശദീകരിക്കൂ"):
            context=self.a.personalization("owner",chat,request)
            self.assertIn("Old language memories do not override the language of this turn",context)
            prompt=guided_prompt([{"role":"user","content":request}])
            self.assertTrue(prompt[-1]["content"].endswith(request))
            self.assertIn("An explicit language or format request in this turn wins",prompt[-1]["content"])
        chosen={"detail":"detailed","language":"malayalam","tone":"professional"}
        self.a.save_settings("owner",{**self.a.settings("owner"),"response_preferences":chosen})
        second=self.a.personalization("owner",chat,"Answer in English for this request")
        self.assertIn("Default to Malayalam",second)
        self.assertIn("An explicit request to reply in another language always wins",second)
        self.assertIn("Explain the important reasoning",second)
        old_form={key:value for key,value in self.a.settings("owner").items() if key!="response_preferences"}
        self.a.save_settings("owner",old_form)
        self.assertEqual(self.a.settings("owner")["response_preferences"],chosen)
        self.assertEqual(self.a.settings("another")["response_preferences"],DEFAULT_RESPONSE_PREFERENCES)

    def test_model_context_accounts_for_actual_personalization_and_persists_only_diagnostics(self):
        chat=self.a.create("owner")
        self.a.save_settings("owner",{**self.a.settings("owner"),"instructions":"Specific requirement "*150})
        for _ in range(8):
            mid,_,_=self.a.begin_turn("owner",chat,"Earlier detail "*160)
            self.a.save("owner",chat,mid,"Earlier answer "*100,"complete")
        _,prompt,dropped=self.a.begin_turn("owner",chat,"Explain our requirements",model={"slug":"small","context_window":16000})
        row=self.a.db.execute("SELECT data FROM context_diagnostics WHERE owner=? AND chat_id=?",("owner",chat)).fetchone()
        data=json.loads(row[0])
        self.assertTrue(dropped)
        self.assertGreater(data["personalization_tokens"],3000)
        self.assertLessEqual(data["retained_upper_bound"],data["input_tokens"])
        self.assertGreater(data["omitted_messages"],0)
        self.assertNotIn("Specific requirement",row[0])
        self.assertNotIn("Explain our requirements",row[0])
        self.assertTrue(prompt[-1]["content"].endswith("Explain our requirements"))

    def test_large_supported_request_uses_bounded_relevance_without_rejection(self):
        chat=self.a.create("owner")
        body="A"*120001
        mid,prompt,_=self.a.begin_turn("owner",chat,body,model={"slug":"gpt-6.2-sol"})
        self.assertEqual(prompt[-1]["content"],body)
        self.assertEqual(self.a.messages("owner",chat)[-1]["status"],"streaming")

    def test_personalization_overflow_preflight_leaves_no_orphan_and_preserves_retry(self):
        chat=self.a.create("owner")
        self.a.save_settings("owner",{**self.a.settings("owner"),"auto_memory":True,"instructions":"x"*8000})
        with self.assertRaisesRegex(ChatError,"safe context budget"):
            self.a.begin_turn("owner",chat,"Hello",model={"slug":"small","context_window":16000})
        self.assertEqual(self.a.messages("owner",chat),[])
        self.assertEqual(self.a.memory_list("owner"),[])
        mid,_,_=self.a.begin_turn("owner",chat,"Hello")
        self.a.save("owner",chat,mid,"Preserve this completed answer","complete")
        before=self.a.messages("owner",chat)
        with self.assertRaisesRegex(ChatError,"safe context budget"):
            self.a.begin_turn("owner",chat,model={"slug":"small","context_window":16000})
        self.assertEqual(self.a.messages("owner",chat),before)

    def test_new_columns_migrate_existing_memories_without_expanding_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"old.db"
            db=sqlite3.connect(path)
            db.execute("CREATE TABLE memories(id TEXT PRIMARY KEY, owner TEXT NOT NULL, memory_key TEXT NOT NULL, content TEXT NOT NULL, category TEXT NOT NULL, state TEXT NOT NULL, source_chat TEXT, source_message INTEGER, source_quote TEXT NOT NULL DEFAULT '',revision INTEGER NOT NULL DEFAULT 1,created REAL NOT NULL,updated REAL NOT NULL)")
            db.execute("INSERT INTO memories(id,owner,memory_key,content,category,state,created,updated) VALUES('old','owner','response style','Be clear','preference','active',1,1)")
            db.commit();db.close()
            store=WorkspaceStore(path)
            try:
                row=store.memory_list("owner")[0]
                self.assertEqual(row["scope_project"],"")
                self.assertIsNone(row["expires_at"])
                self.assertFalse(row["pinned"])
                self.assertIn("Be clear",store.memory_context("owner","hello"))
            finally:store.db.close()


if __name__=="__main__":unittest.main()
