import json
import unittest
from unittest.mock import patch

from chat import ChatError
from attachments import message_text
from context_window import digest_char_budget
from generation import generation_options
from memory import compact_messages, memory_candidates
from memory_language import terms, words, classify_sentence
from model_capabilities import public_model, reasoning_levels, validate_effort, context_budget, estimate_tokens
from workspace import WorkspaceStore, recall_passages


class ModelCapabilityTests(unittest.TestCase):
    def test_catalog_filters_unknown_fields_and_overrides_known_defaults(self):
        row = {"slug":"gpt-6.2-sol", "display_name":"Sol", "supported_reasoning_levels":[{"effort":"low"},{"effort":"max"},{"effort":"ultra"}],
               "context_window":64000,"access_token":"SECRET", "system_prompt":"PRIVATE"}
        result = public_model(row)
        self.assertEqual(result["reasoning_levels"],["low","max"])
        self.assertEqual(result["context_window"],64000)
        self.assertNotIn("SECRET",json.dumps(result)); self.assertNotIn("PRIVATE",json.dumps(result))
        self.assertEqual(validate_effort(result,"max"),"max")
        with self.assertRaises(ValueError):validate_effort(result,"high")

    def test_no_ultra_alias_or_guess_from_name(self):
        for row in ({"slug":"new-thinking-model"},{"slug":"gpt-6.2-sol-fake"}):
            self.assertEqual(reasoning_levels(row),[])
            self.assertIsNone(validate_effort(row,"auto"))
            with self.assertRaises(ValueError):validate_effort(row,"high")
        with self.assertRaises(ValueError):validate_effort({"slug":"gpt-6.2-sol"},"ultra")
        with self.assertRaises(ValueError):validate_effort(None,"max")
        self.assertEqual(validate_effort(None,"high"),"high")

    def test_documented_fallbacks_and_explicit_malformed_capabilities(self):
        self.assertIn("max",reasoning_levels({"slug":"gpt-6.1-sol"}))
        self.assertNotIn("max",reasoning_levels({"slug":"gpt-5.5"}))
        for value in (None,"high",{},["ultra"],[] ):
            self.assertEqual(reasoning_levels({"slug":"gpt-6.2-sol","supported_reasoning_levels":value}),[])
        self.assertEqual(reasoning_levels({"slug":"gpt-6.2-sol","supports_reasoning":False}),[])
        self.assertEqual(reasoning_levels({"slug":"new","capabilities":{"reasoning":{"efforts":["low","max"]}}}),["low","max"])
        for value in (True,"1000000",-1,9000000):
            self.assertNotIn("context_window",public_model({"slug":"new","context_window":value}))

    def test_generation_validation_is_catalog_aware_but_old_signature_works(self):
        self.assertEqual(generation_options({"effort":"high"})["effort"],"high")
        self.assertEqual(generation_options({"effort":"max"},{"slug":"gpt-6.2-sol"})["effort"],"max")
        with self.assertRaises(ChatError):generation_options({"effort":"max"},{"slug":"unknown"})
        with self.assertRaises(ChatError):generation_options({"effort":"ultra"})
        with self.assertRaises(ChatError):generation_options({"_model_capabilities":{"slug":"gpt-6.2-sol"}})

    def test_context_budget_uses_limits_and_utf8_not_english_char_estimate(self):
        small=context_budget({"slug":"small","context_window":16000})
        large=context_budget({"slug":"gpt-6.2-sol"})
        self.assertLess(small["input_tokens"],16000-small["output_reserve"])
        self.assertGreater(large["input_tokens"],small["input_tokens"])
        self.assertLessEqual(context_budget({"slug":"large","context_window":200000,"max_input_tokens":32000})["input_tokens"],32000)
        self.assertGreater(estimate_tokens("മലയാളം"),len("മലയാളം"))


class MalayalamMemoryTests(unittest.TestCase):
    def setUp(self):
        self.store=WorkspaceStore(":memory:");self.addCleanup(self.store.db.close)
        self.chat=self.store.create("hari")
        self.store.save_settings("hari",{**self.store.settings("hari"),"auto_memory":True})

    def turn(self,text,answer="Acknowledged."):
        mid,_,_=self.store.begin_turn("hari",self.chat,text)
        self.store.save("hari",self.chat,mid,answer,"complete")
        return self.store.messages("hari",self.chat)[-2]["id"]

    def test_malayalam_and_manglish_are_reviewed_and_not_tamil(self):
        for text in ("എന്റെ പേര് ഹരി.","എനിക്ക് മലയാളത്തിൽ മറുപടി വേണം.","Default language മലയാളം ആക്കണം.","Enikku Malayalam reply venam.","മലയാളത്തിൽ തന്നെ മറുപടി പറയണം."):
            self.assertTrue(memory_candidates(text),text);self.turn(text)
        self.assertEqual(self.store.memory_context("hari","language"),"")
        candidates=self.store.memory_list("hari")
        self.assertTrue(all(row["state"]=="suggested" for row in candidates))
        self.assertTrue(any(row["memory_key"]=="response language" for row in candidates))
        self.assertIn("മലയാളത്തിൽ",words("എനിക്ക് മലയാളത്തിൽ മറുപടി വേണം"))
        self.assertIn("malayalam",terms("മലയാളത്തിൽ"));self.assertNotIn("tamil",terms("മലയാളത്തിൽ"))

    def test_language_correction_is_prioritized_and_requires_conflict_review(self):
        self.store.memory_save("hari","preferred language","Reply in Tamil","preference")
        quote="ഇനി തമിഴിലല്ല, മലയാളത്തിൽ തന്നെ മറുപടി പറയണം."
        source=self.turn(quote)
        row=next(row for row in self.store.memory_list("hari") if row["state"]=="suggested")
        self.assertEqual(row["source_message"],source)
        with self.assertRaisesRegex(ChatError,"conflict"):
            self.store.memory_review("hari",row["id"],"approve",row["revision"])
        self.store.memory_review("hari",row["id"],"approve",row["revision"],True)
        for index in range(35):self.store.memory_save("hari","project %s"%index,"Very relevant release project %s"%index)
        context=self.store.memory_context("hari","release project")
        self.assertIn(quote,context);self.assertNotIn("Reply in Tamil",context)
        self.assertLess(context.index("response language"),context.index("project"))
        self.assertIn("current user's explicit corrections",context)

    def test_mixed_style_and_language_and_sensitive_quotes(self):
        self.assertEqual({row["key"] for row in memory_candidates("I prefer detailed answers in Malayalam.")},{"response style","response language"})
        self.assertNotIn("response language",{row["key"] for row in memory_candidates("I prefer Malayalam films.")})
        for text in ("എന്റെ പാസ്വേഡ് abc123.","എന്റെ ബാങ്ക് അക്കൗണ്ട് 123456.","> എനിക്ക് മലയാളത്തിൽ മറുപടി വേണം.","അവൾ പറയുന്നു എനിക്ക് മലയാളത്തിൽ മറുപടി വേണം.","```\nഎനിക്ക് മലയാളത്തിൽ മറുപടി വേണം.\n```",'"എനിക്ക് മലയാളത്തിൽ മറുപടി വേണം."'):
            self.assertEqual(memory_candidates(text),[],text)
        source=self.turn("എനിക്ക് മലയാളത്തിൽ മറുപടി വേണം.")
        with self.assertRaises(ChatError):self.store.memory_suggest_quote("other",self.chat,source,"എനിക്ക് മലയാളത്തിൽ മറുപടി വേണം.","response language")

    def test_unicode_keyword_recall_is_same_fallback_as_semantic_unavailable(self):
        other=self.store.create("hari")
        mid,_,_=self.store.begin_turn("hari",other,"എനിക്ക് മലയാളത്തിൽ മറുപടി വേണം.")
        self.store.save("hari",other,mid,"Acknowledged.","complete")
        self.store.save_settings("hari",{**self.store.settings("hari"),"recall":True,"semantic_recall":True})
        with patch("semantic_recall._system_embedder",return_value=(None,"Unavailable")):
            context=self.store.personalization("hari",self.chat,"What was my preferred response language?")
        self.assertIn("മലയാളത്തിൽ",context);self.assertIn("keyword recall",context)
        self.assertNotIn("semantic recall",context)
        matches=recall_passages("Malayalam response",[{"id":1,"title":"Preferences","body":"എനിക്ക് മലയാളത്തിൽ മറുപടി വേണം."}])
        self.assertTrue(matches)

    def test_invalid_candidate_vectors_do_not_claim_semantic_retrieval(self):
        from semantic_recall import rerank_recall
        query="Malayalam response"
        matches=[("Preferences","എനിക്ക് മലയാളത്തിൽ മറുപടി വേണം.")]
        value=rerank_recall(query,[{"title":matches[0][0],"body":matches[0][1]}],matches,
                            embedder=lambda text:[1.,0.] if text==query else None)
        self.assertEqual(value["mode"], "keyword")
        self.assertEqual(value["matches"], matches)
        self.assertEqual(value["reason"], "Keyword recall; no usable local sentence similarities.")


class ModelAwareContextTests(unittest.TestCase):
    def setUp(self):
        self.store=WorkspaceStore(":memory:");self.addCleanup(self.store.db.close)
        self.chat=self.store.create("a")

    def add(self,text,answer="Acknowledged.",status="complete"):
        mid,_,_=self.store.begin_turn("a",self.chat,text)
        self.store.save("a",self.chat,mid,answer,status)

    def test_long_chat_preserves_old_requirements_and_latest_malayalam_correction(self):
        self.add("Our goal is an Intel Mac desktop application. Must preserve all existing user data.")
        self.add("ഇനി തമിഴിലല്ല, മലയാളത്തിൽ തന്നെ മറുപടി പറയണം.")
        for _ in range(20):self.add("Ordinary background "*200,"Historical explanation "*100)
        self.add("A failed attempt","UNVERIFIED FAILED RESULT",status="failed")
        _,prompt,dropped=self.store.begin_turn("a",self.chat,"What requirements must we preserve?",model={"slug":"small","context_window":16000})
        text="\n".join(message_text(item) for item in prompt)
        self.assertTrue(dropped);self.assertIn("Intel Mac",text);self.assertIn("existing user data",text)
        self.assertIn("മലയാളത്തിൽ",text);self.assertNotIn("UNVERIFIED FAILED RESULT",text)
        self.assertTrue(prompt[-1]["content"].endswith("What requirements must we preserve?"))
        self.assertLessEqual(sum(estimate_tokens(message_text(item)) for item in prompt),context_budget({"slug":"small","context_window":16000})["input_tokens"])
        summary=self.store.conversation_summary("a",self.chat)
        self.assertTrue(summary["source_ids"])

    def test_larger_model_keeps_more_full_context(self):
        for index in range(15):self.add("Topic %s " % index+"Context "*700)
        rows=self.store.messages("a",self.chat)
        small,_=self.store._prompt(rows,"a",self.chat,{"slug":"small","context_window":16000})
        large,dropped=self.store._prompt(rows,"a",self.chat,{"slug":"gpt-6.2-sol"})
        self.assertGreater(len(large),len(small));self.assertFalse(dropped)

    def test_overlarge_latest_turn_rejects_atomically_without_truncating(self):
        with self.assertRaisesRegex(ChatError,"safe context budget"):
            self.store.begin_turn("a",self.chat,"മലയാളം "*1000,model={"slug":"tiny","context_window":4096})
        self.assertEqual(self.store.messages("a",self.chat),[])

    def test_unicode_digest_and_corrections_are_bounded(self):
        rows=[{"id":index,"role":"user","status":"complete","body":"എനിക്ക് വിശദമായ മറുപടി വേണം. "*10} for index in range(1,10)]
        _,digest=digest_char_budget(rows,1200)
        self.assertLessEqual(estimate_tokens(digest["text"]),1200)
        self.assertEqual(classify_sentence("ഇനി മലയാളത്തിൽ മറുപടി പറയണം."),"decisions")


if __name__=="__main__":unittest.main()
