"""Offline regressions for the second desktop improvement batch."""
import json
import unittest
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from workspace import WorkspaceStore, recall_history_rows
from semantic_recall import rerank_recall
from task_guidance import execution_plan
from composer_predictions import predict_completions
from rich import render_block
from voice_metrics import summarize_turns
from artifact_design import quality_warnings


class RecallTests(unittest.TestCase):
    def test_older_relevant_messages_respect_owner_project_archive_and_status(self):
        store = WorkspaceStore(":memory:")
        self.addCleanup(store.db.close)
        store.save_project("owner","project","")
        store.save_project("owner","other","")
        current = store.create("owner","project")
        history = store.create("owner","project")
        archived = store.create("owner","project")
        other = store.create("owner","other")
        stranger = store.create("stranger")
        store.archive("owner",archived,True)
        with store.lock,store.db:
            def add(chat, body, status="complete"):
                return store.db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?,?,?,?)",
                                        (chat,"user",body,status)).lastrowid
            expected=add(history,"The zephyr calibration uses a blue fixture.")
            forbidden={add(archived,"zephyr archived"),add(other,"zephyr other project"),
                       add(stranger,"zephyr other owner"),add(history,"zephyr incomplete","stopped"),
                       add(current,"zephyr current chat")}
            for i in range(405):
                add(history,"Recent unrelated message "+str(i))
        rows=recall_history_rows(store.db,"owner",current,"project","zephyr calibration")
        ids={r["id"] for r in rows}
        self.assertIn(expected,ids)
        self.assertFalse(ids & forbidden)
        self.assertLessEqual(len(rows),520)
        prefs=store.settings("owner")
        prefs["recall"]=True
        store.save_settings("owner",prefs)
        prompt=store.personalization("owner",current,"zephyr calibration")
        self.assertIn("blue fixture",prompt)
        self.assertNotIn("zephyr archived",prompt)
        prefs["recall"]=False
        store.save_settings("owner",prefs)
        self.assertNotIn("blue fixture",store.personalization("owner",current,"zephyr calibration"))

    def test_opted_in_sampling_admits_old_paraphrase_without_keyword_overlap(self):
        store = WorkspaceStore(":memory:")
        self.addCleanup(store.db.close)
        current = store.create("owner")
        history = store.create("owner")
        stranger = store.create("stranger")
        with store.lock, store.db:
            def add(chat, body):
                return store.db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?,?,?,?)",
                                        (chat,"user",body,"complete")).lastrowid
            expected = add(history,"The audio allowance is separate.")
            forbidden = add(stranger,"The audio allowance is separate.")
            for i in range(405):
                add(history,"Unrelated message " + str(i))
        lexical = recall_history_rows(store.db,"owner",current,"","voice credits")
        self.assertNotIn(expected,{r["id"] for r in lexical})
        sampled = recall_history_rows(store.db,"owner",current,"","voice credits",semantic=True)
        self.assertNotIn(forbidden,{r["id"] for r in sampled})
        self.assertLessEqual(len(sampled),560)
        rows = [dict(row) for row in sampled]
        self.assertTrue(any(r["id"] == expected and r.get("_semantic_sample") for r in rows))
        def embed(text):
            return [1,0] if text in ("voice credits","The audio allowance is separate.") else [0,1]
        result = rerank_recall("voice credits",rows,[],embedder=embed)
        self.assertTrue(any(passage == "The audio allowance is separate." for _,passage in result["matches"]))
        self.assertLessEqual(result["semantic_candidates"],160)

    def test_semantic_sampling_reaches_older_rows_without_exceeding_budget(self):
        rows=[{"title":"Message "+str(i),"body":"unrelated "+str(i)} for i in range(199)]
        rows.append({"title":"Older evidence","body":"specific paraphrase"})
        calls=[]
        def embed(text):
            calls.append(text)
            return [1,0] if text in ("question","specific paraphrase") else [0,1]
        result=rerank_recall("question",rows,[],embedder=embed)
        self.assertEqual(result["matches"],[("Older evidence","specific paraphrase")])
        self.assertLessEqual(len(calls),161)
        self.assertEqual(result["history_rows_examined"],80)


class TaskTests(unittest.TestCase):
    def test_actual_connector_names_and_review_only(self):
        schemas=[{"type":"namespace","name":"connected_github","tools":[{"name":"fetch_file"}]},
                 {"type":"namespace","name":"connected_gmail","tools":[{"name":"search"}]},
                 {"type":"namespace","name":"execution","tools":[{"name":"run"}]}]
        plan=execution_plan("Compare the repository and review the current code",{},schemas)
        self.assertIn("connected_github.fetch_file",plan["steps"][0]["tools"])
        self.assertIn("connected_gmail.search",plan["steps"][0]["tools"])
        self.assertNotIn("change",[s["phase"] for s in plan["steps"]])
        changed=execution_plan("Implement the fix in the repository and run tests",{},schemas)
        self.assertIn("change",[s["phase"] for s in changed["steps"]])
        self.assertFalse(changed["grants_changed"])

    def test_contextual_completion_uses_fixed_wording_and_no_sensitive_text(self):
        rows=[{"id":1,"role":"user","status":"complete","body":"Review the repository structure"}]
        suggestions=predict_completions("Compare",rows,enabled=True)["suggestions"]
        self.assertEqual(suggestions[0]["text"],"Compare the implementation with the requested behavior.")
        self.assertFalse(predict_completions("Compare",rows)["suggestions"])
        rows[0]["body"]="My password secret is unusual-marker"
        self.assertNotIn("unusual-marker",str(predict_completions("Compare",rows,enabled=True)))


class _Links(HTMLParser):
    def __init__(self,html):
        super().__init__()
        self.urls=[]
        self.feed(html)
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if "data-external-url" in attrs:
            self.urls.append(attrs["data-external-url"])


def _source():
    return {"title":"Source","url":"https://example.com/data",
            "checked_at":datetime.now(timezone.utc).replace(microsecond=0).isoformat()}


class OutputTests(unittest.TestCase):
    def test_ordered_route_only_on_explicit_request(self):
        places=[{"name":name,"address":name+" Road","source":_source()}
                for name in ("First","Middle","Last")]
        data={"title":"Trip","places":places,"transport":"walking"}
        render=lambda value:render_block("april-places",json.dumps(value))
        self.assertFalse(any("google.com" in u for u in _Links(render(data)).urls))
        route=render({**data,"ordered_route":True})
        links=[u for u in _Links(route).urls if urlsplit(u).hostname=="www.google.com"]
        self.assertEqual(len(links),1)
        self.assertEqual(parse_qs(urlsplit(links[0]).query),
            {"api":["1"],"origin":["First Road"],"destination":["Last Road"],
             "travelmode":["walking"],"waypoints":["Middle Road"]})
        self.assertIn("No travel time",route)
        self.assertIsNone(render({**data,"ordered_route":"true"}))

    def test_product_matrix_preserves_escaped_values_and_missing_prices(self):
        data={"title":"Compare","criteria":["Weight"],"products":[
            {"name":"<A>","values":["100 g"],"price":{"currency":"INR","amount":250},"source":_source()},
            {"name":"B","values":["Unknown"],"source":_source()}]}
        output=render_block("april-products",json.dumps(data))
        self.assertIn("Compare side by side",output)
        self.assertIn('<th scope="col" data-product-index="0">&lt;A&gt;</th>',output)
        self.assertIn('<td data-product-index="1">Not supplied</td>',output)
        self.assertIn('<td data-product-index="0">INR 250.00</td>',output)
        self.assertIn('<td data-product-index="1">Unknown</td>',output)

    def test_partial_shape_overlap_is_reported_as_heuristic(self):
        text={"type":"text","x":1,"y":1,"width":4,"height":2,"font_size":18,
              "text":"Review this content","color":"000000"}
        shape={"type":"shape","shape":"rectangle","x":3,"y":1,"width":3,"height":2,"fill":"FFFFFF"}
        warnings=quality_warnings({"format":"pptx","slides":[{"title":"Test","layout":"custom","elements":[text,shape]}]})
        self.assertTrue(any("overlaps part" in row["check"] and row["source"]=="layout heuristic" for row in warnings))

    def test_voice_metrics_separate_mode_and_timeout_counts(self):
        result=summarize_turns([
            {"endpointing":"fixed","completion_reason":"recognizer_final","finalization_ms":100},
            {"endpointing":"adaptive","completion_reason":"finalization_timeout","finalization_ms":700},
            {"endpointing":"adaptive","completion_reason":"recognizer_final","finalization_ms":300}])
        modes=result["endpointing_modes"]
        self.assertEqual(modes["fixed"]["timeout_count"],0)
        self.assertEqual(modes["adaptive"]["timeout_count"],1)
        self.assertEqual(modes["adaptive"]["metrics"]["finalization_ms"]["median"],500)


if __name__=="__main__":
    unittest.main()
