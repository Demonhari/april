"""Regression coverage for non-voice workflows. No live model or provider calls."""
import hashlib
import io
import json
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

import httpx

from artifacts import file_bytes, validate
from artifact_export_audit import inspect_export
from chat import ChatError
from conversation_context import retrieval_query
from focused_chat import relevant_groups, standalone_public
from local_agenda import configure, next_step
from model_routing import choose
from pc_inference import ask, ENDPOINT
from project_access import shared_estimate, MODELS
from research_evidence import claim_signals
from schedules import Schedules
from tests import test_capability_integration as integration
from tests import test_browser_rediscovery as browser
from tests.test_desktop_upgrade import FakeAX
from tests.test_ui_workspace import BrowserHarness
from work_continuation import call_identity, continuation_prompt
from work_review import recovery_plan
from workspace import WorkspaceStore, recall_passages


def message(index, text):
    return {"id": index, "role": "user", "status": "complete", "body": text}


class ContextTests(TestCase):
    def test_only_standalone_preferences_qualify(self):
        from memory import memory_candidates
        from memory_autosave import eligible_preference
        for line in ("Always reply in the same language I use.", "Keep replies brief.",
                     "Use tables for comparisons", "ഞാൻ ഉപയോഗിക്കുന്ന ഭാഷയിൽ തന്നെ മറുപടി വേണം"):
            candidate, = memory_candidates(line)
            self.assertTrue(eligible_preference(candidate, line))
            self.assertFalse(eligible_preference(candidate, "They said " + line))
            self.assertFalse(eligible_preference(candidate, line + " Now run a task."))

    def test_site_acceptance_does_not_certify_a_partial_button_list(self):
        from site_acceptance import _control_match
        data = {"controls": [{"label": "Buy", "tag": "button"}]}
        self.assertTrue(_control_match(data, "button", "Buy"))
        for coverage in ({"next_offset": 80}, {"examined": 5, "total_candidates": 9}, {"offset": 10}):
            self.assertFalse(_control_match(dict(data, coverage=coverage), "button", "Buy"))

    def test_two_part_question_keeps_the_goal_and_priority_after_other_turns(self):
        start = message(1, "hey lets look at april. where are we now?")
        correction = message(2, "lets work on the voice at last. what about the rest? whats left to finish ?")
        for prompt in ("where are we now?", "what's left to finish?", correction["body"],
                       "what about the rest?", "what else is left?", "Can we do voice last? What else remains?",
                       "ഇനി എന്താണ് ബാക്കി?"):
            with self.subTest(prompt=prompt):
                result = retrieval_query(prompt, [start])
                self.assertEqual(result["source_message_ids"], [1])
                self.assertEqual(result["followup_kind"], "status")
        history = [start, correction, message(3, "Tell me more"), message(4, "Continue")]
        result = retrieval_query("ok . implement the rest of the above and the push implementation to the april git main branch", history)
        self.assertEqual(result["task_anchor"]["message_id"], 1)
        self.assertEqual(result["retained_constraints"][0]["message_id"], 2)
        self.assertFalse(retrieval_query("New topic. What about the rest?", history)["used_history"])
        self.assertFalse(retrieval_query("Where are we going in London?", history)["used_history"])

    def test_complete_focused_history_prefers_goal_and_latest_turn(self):
        turns = [[message(i, text), {"body": "Saved response"}] for i, text in enumerate(
            ["Unrelated order information", "New topic: Compare APRIL", "Tell me more", "Continue"])]
        groups = relevant_groups(turns + [[message(5, "What's left to finish?")]])
        self.assertEqual([g[0]["id"] for g in groups], [1, 3, 5])
        self.assertEqual(len(relevant_groups(turns + [[message(5, "New topic: SQL")]])), 1)

    def test_prior_decision_and_repository_synonyms(self):
        rows = [{"id": 3, "title": "Planning", "body": "We decided to review two repositories"}]
        self.assertEqual(recall_passages("തീരുമാനം", rows)[0][0], "Planning")
        self.assertEqual(recall_passages("repo", rows)[0][0], "Planning")

    def test_multi_clause_free_is_closed_and_bounded(self):
        for text in ("Could you please define gravity?", "Explain SQL and then compare Python and Java.",
                     "What is artificial intelligence? Explain neural networks with examples."):
            self.assertTrue(standalone_public(text), text)
        for text in ("What is gravity? Discuss Project X", "Explain SQL.\nMy employer", "Explain a secret",
                     "Explain SQL; what is my password?", "Explain SQL; Explain AI; Explain Java; Explain Rust",
                     "Define Python; Explain Smith", "Help me understand this"):
            self.assertFalse(standalone_public(text), text)

    def test_explicit_model_wins_and_diagnosis_uses_approved_pair(self):
        models = [{"slug": s} for s in ("small", "deep")]
        pair = {"everyday": "small", "complex": "deep"}
        opts = {"auto_route": True, "mode": "chat"}
        self.assertEqual(choose(models, models[0], pair, opts, "Find the root cause")[0], models[1])
        self.assertEqual(choose(models, models[0], pair, dict(opts, effort="low"), "Debug")[0], models[0])
        self.assertEqual(choose(models, models[0], pair, opts, "Hello")[0], models[0])

    def test_reservation_forecast_includes_wire_format_and_output(self):
        short = shared_estimate(MODELS["nano"], "Define SQL")
        longer = shared_estimate(MODELS["nano"], "Define SQL" * 10)
        self.assertGreater(longer["tokens"], short["tokens"])
        self.assertGreater(longer["hold"], short["hold"])
        self.assertEqual(short["pool"], "light")


class Checks(TestCase):
    def test_changed_evidence_invalidates_dependents_and_does_not_authorise_retry(self):
        items = [{"id": i, "title": i, "status": "ready_for_review", "acceptance": "Check "+i,
                  "depends_on": deps} for i, deps in (("a", []), ("b", ["a"]), ("c", ["b"]))]
        result = recovery_plan(items, [items[0]], 0, False)
        self.assertEqual(result["invalidated_dependents"], ["b", "c"])
        self.assertEqual([row["id"] for row in result["runnable"]], ["a"])
        self.assertIn("Check a", continuation_prompt({}, result))
        self.assertEqual(recovery_plan(items, [items[0]], 1, False)["runnable"], [])
        items[0]["status"] = "blocked"
        self.assertEqual(recovery_plan(items, [items[0]], 0, False)["action"], "resolve_blocker")
        self.assertTrue(recovery_plan([], [], 0, True)["requires_review"])

    def test_local_scheduled_alert_has_no_body_and_goes_stale(self):
        store = WorkspaceStore(":memory:")
        self.addCleanup(store.db.close)
        Schedules(store)
        with store.db as db:
            db.execute("""INSERT INTO schedules(id,owner,title,prompt,model,providers,web,next_due,
                    interval_seconds,enabled,state) VALUES('s','owner','PR update','secret prompt','m','[]',0,1,0,1,'queued')""")
            db.execute("INSERT INTO monitor_events VALUES('e','owner','s','changed','secret body',NULL,'abc',1,500)")
        for owner in ("owner", "other"):
            configure(store, owner, True, 0, 24)
            self.assertIsNone(next_step(store, owner, [], [], 600)["item"])
            configure(store, owner, True, 0, 24, True)
        self.assertIsNone(next_step(store, "other", [], [], 600)["item"])
        hint = next_step(store, "owner", [], [], 600)["item"]
        self.assertEqual(hint["kind"], "monitor")
        self.assertNotIn("secret", str(hint))
        self.assertIsNone(next_step(store, "owner", [], [], 90000)["item"])
        with store.db as db:
            db.execute("INSERT INTO monitor_events VALUES('e2','owner','s','unchanged','nothing',NULL,'abc',0,601)")
        self.assertIsNone(next_step(store, "owner", [], [], 605)["item"])

    def test_claim_warning_covers_missing_number_and_inverted_quote(self):
        signals = claim_signals("The bridge opened in 2020", [
            {"passage_id": "e1", "quote": "The bridge was not opened in 2023."}])
        self.assertEqual(signals["figures_missing_from_support"], ["2020"])
        self.assertEqual(signals["possible_negation"], ["e1"])
        self.assertEqual(signals["different_figures"], ["e1"])

    def test_office_and_pdf_outputs_reopen_without_losing_content(self):
        from docx import Document
        from openpyxl import load_workbook
        from pptx import Presentation
        headers = ["ID", "Description"]
        rows = [["4", "Text " * 22]]
        table = {"type": "table", "headers": headers, "rows": rows}
        for fmt in ("pdf", "docx", "pptx", "xlsx"):
            data = {"blocks": [table]}
            if fmt == "pptx":
                data = {"slides": [{"layout": "table", "title": "Evidence", "headers": headers, "rows": rows}]}
            if fmt == "xlsx":
                data = {"rows": [headers, *rows], "layout": {"column_widths": [8, 24]}}
            spec = validate({"title": "Report", "format": fmt, **data})
            raw = file_bytes(spec)
            inspect_export(spec, raw)
            stream = io.BytesIO(raw)
            if fmt == "docx":
                cols = Document(stream).tables[0].columns
                self.assertGreater(cols[1].width, cols[0].width)
            if fmt == "pptx":
                cols = next(s.table for s in Presentation(stream).slides[0].shapes if s.has_table).columns
                self.assertGreater(cols[1].width, cols[0].width)
            if fmt == "xlsx":
                book = load_workbook(stream)
                self.assertGreater(book.active.row_dimensions[2].height, 35)
                book.close()


class PCTests(IsolatedAsyncioTestCase):
    async def test_only_explicit_text_sent_to_loopback(self):
        seen = []
        def offline(req):
            seen.append(req)
            return httpx.Response(200, json={"done": True, "model": "april-local:latest", "done_reason": "length",
                                            "message": {"role": "assistant", "content": "Partial"}})
        result = await ask("My question", transport=httpx.MockTransport(offline))
        self.assertEqual(result, {"text": "Partial", "truncated": True})
        self.assertEqual(len(seen), 1)
        self.assertEqual(str(seen[0].url), ENDPOINT)
        self.assertNotIn("Authorization", seen[0].headers)
        self.assertEqual(json.loads(seen[0].content)["messages"], [{"role": "user", "content": "My question"}])

    async def test_redirect_incomplete_tool_and_oversized_replies_fail_closed(self):
        for response in [httpx.Response(307, headers={"Location": "https://remote.invalid/"}),
                         httpx.Response(200, json={"done": False}),
                         httpx.Response(200, json={"done": True, "model": "april-local",
                             "message": {"role": "assistant", "content": "OK", "tool_calls": [{}]}}),
                         httpx.Response(200, json={"data": "x" * 530000})]:
            seen = []
            with self.assertRaises(ChatError):
                await ask("question", transport=httpx.MockTransport(lambda r: seen.append(r) or response))
            self.assertEqual(len(seen), 1)

    async def test_browser_map_reports_ambiguity_without_replaying(self):
        session, handles = browser.RediscoveryTests().fixture(["Next", "Name", "Name"])
        data = await session._perform("map_controls", {"labels": ["Next", "Name", "Email"]})
        self.assertEqual([i["status"] for i in data["labels"]], ["matched", "ambiguous", "not_seen"])
        self.assertFalse(data["all_matched"])
        self.assertNotIn("id", data["labels"][1])
        self.assertEqual(data["performed_actions"], 0)
        self.assertIsNone(call_identity({"namespace": "browser", "name": "map_controls", "arguments": "{}"}))
        handles[1].evaluate.side_effect = RuntimeError("detached")
        partial = await session._perform("map_controls", {"labels": ["Next"]})
        self.assertEqual(partial["labels"][0]["status"], "partial")
        self.assertNotIn("id", partial["labels"][0])

    async def test_desktop_cross_app_discovery_and_filtered_snapshot(self):
        from desktop_workspace import DesktopWorkspace
        adapter = FakeAX()
        desktop = DesktopWorkspace("owner", [{"name": "A", "pid": 1}, {"name": "B", "pid": 2}],
                                   lambda *_: self.fail("Unexpected approval"), adapter)
        self.addCleanup(desktop.close)
        async def call(name, **kwargs):
            return await desktop.run("owner", {"name": name, "arguments": json.dumps(kwargs)})
        windows = await call("find_windows", query="Document")
        self.assertEqual(windows["match_count"], 2)
        mapping = await call("map_controls", labels=["Document body", "Password"])
        self.assertEqual([r["status"] for r in mapping["labels"]], ["matched", "not_seen"])
        self.assertNotIn("Original", str(mapping))
        self.assertNotIn("never read", str(mapping))
        adapter.children = lambda ref: [2] + [3] * 59 + [2] if ref == 1 else []
        partial = await call("map_controls", labels=["Save"])
        self.assertEqual(partial["labels"][0]["status"], "partial")
        self.assertNotIn("id", partial["labels"][0])
        self.assertFalse(adapter.actions)

    async def test_temporary_github_failure_retries_once_only(self):
        from github_read import _get, GitHubReadError
        for status, expected in ((503, 2), (403, 1), (429, 1), (404, 1)):
            seen = []
            def respond(request):
                seen.append(request)
                return httpx.Response(status if len(seen) == 1 else 200, json={"ok": True})
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                if status == 503:
                    self.assertEqual(await _get(client, "/repos/example/project"), {"ok": True})
                else:
                    with self.assertRaises(GitHubReadError):
                        await _get(client, "/repos/example/project")
            self.assertEqual(len(seen), expected)


class AccountTests(TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown

    def test_pc_is_explicit_isolated_and_drops_late_results(self):
        scope = hashlib.sha256(b"owner").hexdigest()
        async def exchange(text):
            self.bridge._project_keys.clear()
            return {"text": text}
        with patch("pc_inference.ask", new=AsyncMock(side_effect=exchange)) as service:
            self.assertIn("error", self.bridge.ask_ai_pc("other", "question"))
            self.assertIn("error", self.bridge.ask_ai_pc(scope, "sk-proj-" + "x" * 32))
            service.assert_not_called()
            self.assertIn("error", self.bridge.ask_ai_pc(scope, "test"))
            service.assert_awaited_once()
        self.assertFalse(self.bridge.store.messages("owner", self.chat))


class CompletionUI(BrowserHarness):
    EXPANDED_SHELL = False
    EXTRA_MOCK = """
    const desktopBase=window.pywebview.api;
    window.pywebview.api=new Proxy(desktopBase,{get:(target,name)=>name==='ask_ai_pc'?async(...args)=>{
      uiCalls.push({name,args});return {value:{text:'<img src=bad>plain response'}};
    }:target[name]});
    """

    def test_pc_panel_never_copies_the_composer_and_displays_only_text(self):
        page = self.page
        page.set_default_timeout(4000)
        page.locator("#input").fill("private draft")
        page.locator("#intel-open").click()
        page.locator("#pc-panel summary").click()
        self.assertEqual(page.locator("#pc-question").input_value(), "")
        page.locator("#pc-question").fill("separate")
        page.locator("#pc-ask").click()
        page.wait_for_function("document.querySelector('#pc-answer').textContent.includes('plain response')")
        self.assertEqual(page.locator("#pc-answer img").count(), 0)
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='ask_ai_pc').args[1]"), "separate")
        page.keyboard.press("Escape")
        page.wait_for_function("!document.querySelector('#pc-question').value")
        self.assertEqual(page.locator("#input").input_value(), "private draft")
