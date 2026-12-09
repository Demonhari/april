import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from assistant_profiles import (AssistantProfiles, StudyDecks, validate_assistant_selection,
                                validate_deck, validate_profile, review_schedule)
from chat import ChatError
from intelligence_capabilities import IntelligenceCapabilitiesMixin
from task_guidance import composer_suggestions, selected_capabilities, tool_inventory_guidance, workflow_guidance
from workspace import WorkspaceStore


PROFILE = {"title":"Research partner", "description":"Compare evidence", "instructions":"Explain disagreements and cite claims.",
           "knowledge":"Owner notes are not independently verified.", "recommended_tools":["web","github"]}
DECK = {"title":"Cell biology", "description":"A reviewed local deck", "cards":[
    {"front":"What stores hereditary information?", "back":"DNA.", "source":"My reviewed notes"},
    {"front":"What is a cell membrane?", "back":"A selective boundary around a cell."}]}


class IntelligenceStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "workspace.db"
        self.store = WorkspaceStore(self.path)
        self.profiles = AssistantProfiles(self.store)
        self.now = 1000000
        self.decks = StudyDecks(self.store, lambda: self.now)

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def test_assistant_owner_isolation_version_and_local_metadata(self):
        row = self.profiles.save("a", PROFILE)
        self.assertEqual(row["revision"], 1)
        metadata = self.profiles.list("a")[0]
        self.assertNotIn("instructions", metadata)
        self.assertNotIn("knowledge", metadata)
        self.assertEqual(self.profiles.list("b"), [])
        for operation in (lambda: self.profiles.get("b", row["id"]),
                          lambda: self.profiles.save("b", PROFILE, row["id"], 1),
                          lambda: self.profiles.remove("b", row["id"], 1)):
            with self.assertRaises(ChatError): operation()
        selection = {"id":row["id"],"revision":1}
        self.assertIn("not grants", self.profiles.context("a", selection))
        changed = self.profiles.save("a", {**PROFILE,"instructions":"Use short examples."}, row["id"], 1)
        self.assertEqual(changed["revision"], 2)
        for operation in (lambda: self.profiles.context("a", selection),
                          lambda: self.profiles.save("a", PROFILE, row["id"], 1),
                          lambda: self.profiles.remove("a", row["id"], 1)):
            with self.assertRaises(ChatError): operation()
        self.assertTrue(self.profiles.remove("a", row["id"], 2))
        self.assertEqual(self.profiles.list("a"), [])

    def test_profile_fields_are_bounded_and_cannot_embed_authority_fields(self):
        source = copy.deepcopy(PROFILE)
        source["recommended_tools"] = ["web", "web"]
        self.assertEqual(validate_profile(source)["recommended_tools"], ["web"])
        self.assertEqual(source["recommended_tools"], ["web", "web"])
        for patch in ({"credentials":"secret"}, {"providers":["github"]}, {"execute":True},
                      {"title":""}, {"instructions":"x" * 12001}, {"knowledge":[]},
                      {"recommended_tools":["shell"]}, {"recommended_tools":[{}]}):
            with self.subTest(patch=list(patch)), self.assertRaises(ChatError): validate_profile({**PROFILE, **patch})
        for selection in ({"id":"a"*32,"revision":True}, {"id":"a"*32,"revision":0},
                          {"id":"../owner","revision":1}, {"id":"a"*32,"revision":1,"tools":["web"]}, []):
            with self.subTest(selection=selection), self.assertRaises(ChatError): validate_assistant_selection(selection)
        selected = {"id":"a"*32,"revision":1}
        self.assertEqual(validate_assistant_selection(selected), selected)
        self.assertIsNot(validate_assistant_selection(selected), selected)

    def test_profile_storage_limit_applies_per_owner(self):
        for index in range(50): self.profiles.save("a", {**PROFILE,"title":str(index)})
        with self.assertRaises(ChatError): self.profiles.save("a", PROFILE)
        self.assertEqual(self.profiles.save("b", PROFILE)["revision"], 1)

    def test_study_grade_persists_and_list_does_not_expose_card_content(self):
        deck = self.decks.save("a", DECK)
        card = deck["cards"][0]
        self.assertEqual(deck["due"], 2)
        self.assertEqual(self.decks.list("a")[0]["due"], 2)
        result = self.decks.review("a", deck["id"], 1, card["id"], 0, "good")
        self.assertTrue(result["self_graded"])
        self.assertEqual(result["progress"]["due"], self.now + 86400)
        metadata = self.decks.list("a")[0]
        self.assertEqual((metadata["due"], metadata["reviewed"]), (1,1))
        self.assertNotIn("cards", metadata)
        self.store.db.close()
        self.store = WorkspaceStore(self.path)
        restarted = StudyDecks(self.store, lambda: self.now)
        loaded = restarted.get("a", deck["id"])
        self.assertEqual(loaded["cards"][0]["progress"], result["progress"])
        self.now += 86401
        self.assertEqual(restarted.list("a")[0]["due"], 2)

    def test_deck_account_isolation_and_stale_or_duplicate_review(self):
        deck = self.decks.save("a", DECK)
        card = deck["cards"][0]
        for operation in (lambda: self.decks.get("b", deck["id"]),
                          lambda: self.decks.review("b", deck["id"], 1, card["id"], 0, "good"),
                          lambda: self.decks.remove("b", deck["id"], 1)):
            with self.assertRaises(ChatError): operation()
        self.assertEqual(self.decks.list("b"), [])
        self.decks.review("a", deck["id"], 1, card["id"], 0, "hard")
        with self.assertRaises(ChatError): self.decks.review("a", deck["id"], 1, card["id"], 0, "easy")
        self.assertEqual(self.decks.get("a", deck["id"])["cards"][0]["progress"]["reviews"], 1)
        updated = self.decks.save("a", DECK, deck["id"], 1)
        self.assertEqual(updated["revision"], 2)
        with self.assertRaises(ChatError): self.decks.review("a", deck["id"], 1, card["id"], 1, "good")
        for revision in (True, 0, None, "2"):
            with self.assertRaises(ChatError): self.decks.remove("a", deck["id"], revision)
        self.decks.remove("a", deck["id"], 2)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM study_card_progress").fetchone()[0], 0)

    def test_unchanged_card_progress_survives_reorder_and_edited_card_resets(self):
        deck = self.decks.save("a", DECK)
        first, second = deck["cards"]
        self.decks.review("a", deck["id"], 1, first["id"], 0, "easy")
        reversed_data = {**DECK,"cards":list(reversed(DECK["cards"]))}
        changed = self.decks.save("a", reversed_data, deck["id"], 1)
        self.assertEqual(changed["cards"][1]["progress"]["reviews"], 1)
        self.assertEqual(changed["cards"][0]["id"], second["id"])
        revised = copy.deepcopy(DECK)
        revised["cards"][0]["back"] = "DNA, with specific exceptions in some viruses."
        changed = self.decks.save("a", revised, deck["id"], 2)
        self.assertNotEqual(changed["cards"][0]["id"], first["id"])
        self.assertEqual(changed["cards"][0]["progress"]["reviews"], 0)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM study_card_progress").fetchone()[0], 0)

    def test_deck_limits_and_malformed_imports_are_rejected_before_write(self):
        for cards in ([], [DECK["cards"][0]] * 2, [{}], [{"front":"Q", "back":"A", "execute":True}],
                      [{"front":"Q", "back":False}], [{"front":"x"*1501,"back":"A"}],
                      [{"front":str(i),"back":"A"} for i in range(201)],
                      [{"front":str(i),"back":"A"*3000} for i in range(70)]):
            with self.subTest(count=len(cards)), self.assertRaises(ChatError): self.decks.save("a", {**DECK,"cards":cards})
        self.assertEqual(self.decks.list("a"), [])
        with self.assertRaises(ChatError): validate_deck({**DECK,"owner":"b"})

    def test_grading_intervals_and_cross_helper_cache_invalidation(self):
        deck = self.decks.save("a", DECK)
        self.assertEqual(self.decks.list("a")[0]["due"], 2)
        other = StudyDecks(self.store, lambda: self.now)
        other.review("a", deck["id"], 1, deck["cards"][0]["id"], 0, "again")
        self.assertEqual(self.decks.list("a")[0]["due"], 1)
        first = review_schedule({}, "good", 100)
        second = review_schedule(first, "good", 200)
        third = review_schedule(second, "again", 300)
        self.assertEqual([first["interval_seconds"],second["interval_seconds"],third["interval_seconds"]], [86400,259200,600])
        self.assertEqual((third["streak"],third["lapses"],third["reviews"]), (0,1,3))
        huge = review_schedule({"interval_seconds":31536000,"streak":30}, "easy", 0)
        self.assertEqual(huge["interval_seconds"], 31536000)
        for grade in ("mastered", True, [], None):
            with self.assertRaises(ChatError): review_schedule({}, grade, 100)

    def test_invalid_system_clock_does_not_save_a_deck(self):
        for now in (True, float("inf"), float("nan"), -1):
            self.now = now
            with self.assertRaises(ChatError): self.decks.save("a", DECK)


class TestBridge(IntelligenceCapabilitiesMixin):
    __test__ = False
    def __init__(self, store):
        self.store, self.owner = store, "a"
        self.connection_state = {"github":True,"gmail":False}
        self.execution = SimpleNamespace(status=lambda:{"enabled":False})
        self.browser = self.desktop = None
    def _require(self):
        if not self.owner: raise ChatError("Sign in first.")
        return self.owner
    def _action(self, fn, allow_during_work=False):
        try: return {"value":fn()}
        except ChatError as exc: return {"error":str(exc)}


class IntelligenceGuidanceTests(unittest.TestCase):
    def test_contextual_suggestions_are_deterministic_and_do_not_grant_tools(self):
        selected = {"web":False,"execute":False,"providers":(),"study":False}
        before = copy.deepcopy(selected)
        result = composer_suggestions("Debug the repo", {"github"}, selected_capabilities(selected), ["browser"])
        self.assertTrue(result["local_only"])
        self.assertEqual(result["kind"], "code")
        self.assertEqual([(row["capability"],row["ready"]) for row in result["suggestions"]], [("github",True),("execution",False),("browser",False)])
        self.assertEqual(result, composer_suggestions("Debug the repo", {"github"}, (), ["browser"]))
        self.assertEqual(selected, before)
        self.assertEqual(composer_suggestions("Latest evidence", {"web"}, {"web"})["suggestions"], [])
        with self.assertRaises(ChatError): composer_suggestions("x"*16001)

    def test_guidance_adapts_to_selected_mode_and_available_schema_inventory(self):
        research = workflow_guidance("Tell me more", {"mode":"research","web":True})
        self.assertIn("dated sources", research)
        self.assertIn("Selected optional capabilities: Web search", research)
        study = workflow_guidance("Explain DNA", {"study":True})
        self.assertIn("direct answer if requested", study)
        self.assertIn("must review and save", study)
        inventory = tool_inventory_guidance([{"type":"namespace","name":"datasets","tools":[{"type":"function","name":"analyze"}]},
                                             {"type":"function","name":"calculate"}, {"name":"<script>"}, {"name":{}}, None], web=True)
        self.assertIn("datasets.analyze, calculate, web_search", inventory)
        self.assertNotIn("<script>", inventory)
        self.assertNotIn("execution.run", inventory)

    def test_native_methods_are_owner_scoped_and_stale_selection_stops_guidance(self):
        with tempfile.TemporaryDirectory() as directory:
            store = WorkspaceStore(Path(directory)/"db")
            try:
                bridge = TestBridge(store)
                row = bridge.save_assistant(PROFILE)["value"]
                options = {"assistant":{"id":row["id"],"revision":1},"study":True,"web":False,"execute":False}
                before = copy.deepcopy(options)
                first = bridge._intelligence_fingerprint("a", options)
                self.assertIn("not grants", bridge._intelligence_guidance("a", options, "Compare findings"))
                bridge._intelligence_guidance("a", options, "Continue the task")
                self.assertEqual(first, bridge._intelligence_fingerprint("a", options))
                self.assertEqual(options, before)
                bridge.save_assistant({**PROFILE,"knowledge":"Updated notes"}, row["id"], 1)
                with self.assertRaises(ChatError): bridge._intelligence_guidance("a", options, "Continue")
                with self.assertRaises(ChatError): bridge._intelligence_fingerprint("a", options)
                bridge.owner = "b"
                state = bridge._intelligence_state()
                self.assertEqual((state["assistants"], state["study_decks"]), ([], []))
                self.assertIsNone(state["default_assistant"]["selection"])
                self.assertIn("error", bridge.get_assistant(row["id"]))
                with self.assertRaises(ChatError): bridge._intelligence_guidance("a", {}, "Continue")
                bridge.owner = None
                self.assertIn("error", bridge.save_study_deck(DECK))
            finally: store.db.close()

    def test_native_composer_preview_does_not_start_inference_or_enable_capabilities(self):
        with tempfile.TemporaryDirectory() as directory:
            store = WorkspaceStore(Path(directory)/"db")
            try:
                bridge = TestBridge(store)
                result = bridge.composer_guidance("Debug the repository", {"connector":""})["value"]
                self.assertTrue(result["local_only"])
                self.assertTrue(next(row["ready"] for row in result["suggestions"] if row["capability"] == "github"))
                self.assertFalse(bridge.execution.status()["enabled"])
                self.assertEqual(store.db.execute("SELECT count(*) FROM chats").fetchone()[0], 0)
                self.assertIn("error", bridge.composer_guidance("Hello", []))
                self.assertIn("error", bridge.composer_guidance("Hello", {"providers":["github"]}))
            finally: store.db.close()


if __name__ == "__main__":
    unittest.main()
