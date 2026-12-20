"""Cross-feature tests with temporary local stores and offline adapters."""
import datetime as dt
import json
import unittest
from unittest.mock import Mock, patch

from desktop_workspace import DesktopWorkspace
from intelligence_budget import MINI, FULL, reserve
import local_agenda
from native_duplex import VoiceTextGate
from tests import test_project_intelligence as project
from tests import test_capability_integration as base
from tests.test_desktop_upgrade import FakeAX
from tests.test_ui_workspace import BrowserHarness


class AssistantTests(unittest.TestCase):
    setUp = project.ProjectRouting.setUp
    tearDown = project.ProjectRouting.tearDown
    send = project.ProjectRouting.send

    def test_unknown_and_contextual_text_never_auto_shared(self):
        for text in ["What is Project Phoenix?", "Explain this.", "Compare them", "Explain neural networks.\nAlice",
                     "What is 10.0.0.1?", "What is gravity? Call Sam", "Explain my project", "Who is Smith?"]:
            result = self.bridge.intelligence_preview(self.chat, "", text, {"auto_route": True, "intelligence": "auto"})
            self.assertEqual(result["value"]["route"], "private", text)
        self.assertFalse(self.requests)

    def test_private_retrieval_matches_only_complete_pairs_and_owner_memory(self):
        store = self.bridge.store
        for message, reply, status in [("I play chess", "A knight", "complete"),
                                       ("My bicycle", "Sensitive wheels", "complete"),
                                       ("Chess games", "Incomplete draft", "failed")]:
            mid, _ = store.start("owner", self.chat, message)
            store.save("owner", self.chat, mid, reply, status)
        store.memory_save("owner", "chess board", "Rosewood board")
        store.memory_save("owner", "shopping", "Orange squash")
        store.memory_save("someone", "chess board", "Other account")
        self.send("How do I get better at chess?", "auto")
        self.assertFalse(self.bridge.error, self.bridge.error)
        data = json.loads(self.requests[-1].content)
        self.assertNotIn("tools", data)
        self.assertEqual(data["model"], MINI)
        self.assertIn("A knight", str(data))
        self.assertIn("Rosewood board", str(data))
        for value in ("wheels", "Incomplete draft", "Orange squash", "Other account"):
            self.assertNotIn(value, str(data))
        self.send("Explain neural networks.", "auto")
        wire = json.loads(self.requests[-1].content)
        self.assertEqual(wire["input"], [{"role": "user", "content": "Explain neural networks."}])
        self.assertEqual(self.requests[-1].headers["Authorization"], "Bearer " + project.SHARED)
        self.assertEqual(len(store.messages("owner", self.chat)), 10)

    def test_accounting_excludes_holds_and_keeps_explicit_model(self):
        self.send("Explain gravity.", "free", api_model="advanced")
        self.assertEqual(json.loads(self.requests[0].content)["model"], FULL)
        self.send("How is my day?", "private")
        for route in ("free", "private"):
            reserve(self.bridge.store, "owner", "held", route, MINI, 1500, 300)
        info = self.bridge.intelligence_usage()["value"]
        self.assertAlmostEqual(info["eligible_value"], .000225)
        self.assertGreater(info["pending_private"], 0)
        self.assertGreater(info["settled_private"], 0)
        self.assertAlmostEqual(info["settled_private"] + info["pending_private"], info["spent"], places=5)

    def test_local_memory_across_chats_conflicts_and_confirmed_forget(self):
        self.assertIn("Saved", self.send("Remember that my time zone is Europe/London", "auto")["local_result"])
        self.assertFalse(self.bridge.store.messages("owner", self.chat))
        self.chat = self.bridge.new_chat()["value"]
        self.assertIn("London", self.send("What do you remember about my timezone?", "local")["local_result"])
        self.assertIn("error", self.send("Remember that my time zone is Europe/Paris", "auto"))
        self.assertIn("error", self.send("Remember my password is incredibly unsafe", "auto"))
        self.bridge._window.create_confirmation_dialog.return_value = False
        self.assertIn("unchanged", self.send("Forget my time zone", "auto")["local_result"])
        self.bridge._window.create_confirmation_dialog.return_value = True
        self.assertIn("Removed", self.send("Forget my time zone", "auto")["local_result"])
        self.assertEqual(self.bridge.store.memory_list("owner"), [])
        self.assertFalse(self.requests)

    def test_local_memory_scopes_and_temporary_denial(self):
        self.bridge.store.save_project("owner", "Team", "")
        self.chat = self.bridge.new_chat(False, "Team")["value"]
        self.assertIn("project Team", self.send("Remember my favourite colour is blue", "local")["local_result"])
        self.chat = self.bridge.new_chat()["value"]
        self.assertNotIn("blue", self.send("What do you remember about colour?", "auto")["local_result"])
        self.chat = self.bridge.new_chat(True)["value"]
        self.assertIn("error", self.send("Remember my favourite colour is red", "local"))
        self.assertFalse(self.requests)

    def test_wake_phrase_alone_expires_before_ambient_speech(self):
        clock = Mock(return_value=20)
        gate = VoiceTextGate(wake=True, clock=clock)
        self.assertEqual(gate.filter("OK April"), "")
        clock.return_value = 26
        self.assertEqual(gate.filter("Background conversation"), "")
        self.assertEqual(gate.filter("Hey April"), "")
        clock.return_value = 28
        self.assertEqual(gate.filter("What's on my agenda?"), "What's on my agenda?")

    def test_voice_keeps_local_intents_off_provider_and_ends_session(self):
        bridge = self.bridge
        voice = bridge._voice
        context = bridge._voice_context = {"owner": "owner", "chat_id": self.chat, "generation": 44,
                                            "mode": "turn", "wake": True}
        with patch.object(bridge, "_start") as network, patch.object(bridge, "_resume_voice") as resume, \
                patch("capabilities.threading.Thread", base.ImmediateThread):
            for prefix in ("Okay, April", "Hi April", "Hey April", "Hello April"):
                gate = VoiceTextGate(wake=True)
                self.assertFalse(gate.filter("ambient conversation"))
                bridge._voice_final(gate.filter(prefix + ", what's on my agenda?"), 44, voice)
                self.assertIsNone(context["wake_gate"])
            self.assertEqual(bridge._speaker.speak.call_count, 4)
            self.assertEqual(resume.call_count, 4)
            bridge._voice_final("End voice.", 44, voice)
            self.assertIsNone(bridge._voice_context)
            bridge._voice_final("What time is it?", 44, voice)
            self.assertEqual(bridge._speaker.speak.call_count, 4)
            network.assert_not_called()

    def test_proactive_opt_in_quiet_hours_snooze_dismiss_and_scope(self):
        store = self.bridge.store
        now = dt.datetime(2026, 1, 15, 10, 5).timestamp()
        # Use the same local morning during creation, validation and snoozing.
        with patch("workspace.time.time", return_value=now):
            store.add_reminder("owner", "Check supplies", dt.datetime.fromtimestamp(now + 1200).astimezone().isoformat())
            store.add_reminder("owner", "Tomorrow", dt.datetime.fromtimestamp(now + 86400).astimezone().isoformat())
            store.work_add("owner", "Organise", "Plan my day", "work")
        def item(at):
            return local_agenda.next_step(store, "owner", store.reminders("owner"), store.work_list("owner"), at)["item"]
        self.assertIsNone(item(now))
        self.assertIn("error", self.bridge.configure_next_steps(True, 11, 9))
        self.assertTrue(self.bridge.configure_next_steps(True, 8, 21)["value"])
        self.assertIsNone(item(now + 12 * 3600))
        reminder = item(now)
        self.assertEqual(reminder["title"], "Check supplies")
        with patch("local_agenda.time.time", return_value=now):
            self.assertTrue(self.bridge.hide_next_step(reminder["key"], "later")["value"])
            self.assertIn("error", self.bridge.hide_next_step(reminder["key"], "today"))
            self.assertEqual(item(now)["title"], "Organise")
            self.assertNotIn("Tomorrow", local_agenda.agenda(store, "owner"))
        self.assertEqual(item(now + 901), reminder)
        with patch("local_agenda.time.time", return_value=now + 901):
            self.assertTrue(self.bridge.hide_next_step(reminder["key"], "today")["value"])
        self.assertEqual(item(now + 902)["title"], "Organise")
        self.assertFalse(local_agenda.next_step(store, "other", [], [])["enabled"])
        self.assertNotIn("next_step", self.bridge.state(self.bridge.new_chat(True)["value"]))

    def workspace(self, approval):
        adapter = FakeAX()
        self.bridge.desktop = DesktopWorkspace("owner", [{"name": "A", "pid": 1}, {"name": "B", "pid": 2}],
                                                approval, adapter)
        return adapter, list(self.bridge.desktop.sessions)

    def test_session_workflow_only_switches_after_exact_approvals(self):
        approve = Mock(side_effect=[True, False])
        adapter, grants = self.workspace(approve)
        run = self.bridge.desktop_window_workflow
        self.assertIn("error", run(grants[::-1], "", False))
        self.assertIn("error", run(grants, "", True))
        scan = run(grants, "Doc", False)["value"]
        self.assertEqual([row["matches"] for row in scan], [["Document"], ["Document"]])
        approve.assert_not_called()
        rows = run(grants, "Doc", True)["value"]
        self.assertEqual(rows[0]["status"], "Brought forward")
        self.assertIn("declined", rows[1]["status"])
        self.assertEqual(adapter.actions, [(1, "raise")])
        self.assertIn("B\nDocument", approve.call_args.args)
        self.bridge.disable_desktop()
        self.assertIn("error", run(grants, "Doc", True))

    def test_workflow_never_replays_ambiguous_stale_or_uncertain_actions(self):
        approve = Mock(return_value=True)
        adapter, grants = self.workspace(approve)
        run = self.bridge.desktop_window_workflow
        adapter.windows = lambda app: [1, 4, 1] if app["pid"] == 2 else [1]
        self.assertEqual(run(grants, "Doc", True)["value"][1]["status"], "Ambiguous")
        self.assertNotIn("Password", str(run(grants, "", False)))
        approve.assert_not_called()
        adapter.windows = lambda app: [1]
        approve.side_effect = lambda *args: adapter.nodes[1].update(label="Changed") or True
        self.assertIn("changed", run(grants, "Doc", True)["value"][0]["status"])
        self.assertFalse(adapter.actions)
        approve.side_effect = None
        adapter.raise_window = Mock(side_effect=RuntimeError)
        rows = run(grants, "Changed", True)["value"]
        self.assertIn("Uncertain", rows[0]["status"])
        self.assertEqual(rows[1]["status"], "Skipped")
        adapter.raise_window.assert_called_once()


class AssistantUI(BrowserHarness):
    EXPANDED_SHELL = False

    def test_contextual_suggestions_are_separately_enabled(self):
        p = self.page
        p.evaluate("uiState.next_step={enabled:true,start:9,end:20};refreshState()")
        p.wait_for_function("state.next_step?.start===9")
        p.locator("#intel-open").click()
        p.locator("#agenda-followups").check()
        p.locator("#agenda-save").click()
        p.wait_for_function("uiCalls.some(c=>c.name==='configure_next_steps')")
        self.assertEqual(p.evaluate("uiCalls.find(c=>c.name==='configure_next_steps').args"), [True, 9, 20, False, True])

    def test_local_suggestion_and_settings(self):
        p = self.page
        p.set_default_timeout(4000)
        p.evaluate("""uiState.next_step={enabled:true,start:9,end:20,item:{key:'one',label:'Due',title:'Bring milk'}};refreshState()""")
        p.locator(".agenda-hint").get_by_text("Bring milk", exact=False).wait_for()
        p.locator("#input").fill("Typing")
        self.assertTrue(p.locator(".agenda-hint").is_hidden())
        p.locator("#input").fill("")
        p.locator(".agenda-hint").get_by_text("In 15 min").click()
        p.wait_for_function("uiCalls.some(c=>c.name==='hide_next_step')")
        self.assertEqual(p.evaluate("uiCalls.find(c=>c.name==='hide_next_step').args"), ["one", "later"])
        p.locator("#intel-open").click()
        self.assertEqual(p.locator("#agenda-from").input_value(), "9")
        p.locator("#agenda-until").fill("19")
        p.locator("#agenda-save").click()
        p.wait_for_function("uiCalls.some(c=>c.name==='configure_next_steps')")
        self.assertEqual(p.evaluate("uiCalls.find(c=>c.name==='configure_next_steps').args"), [True, 9, 19])

    def test_session_shortcuts_disappear_on_reconnect(self):
        p = self.page
        p.set_default_timeout(4000)
        p.evaluate("""uiState.capabilities.desktop={enabled:true,application:'Notes',applications:[{id:'1',name:'Notes'}]};
                    refreshState().then(()=>showDialog('capabilities-dialog'))""")
        p.locator("#window-workflow summary").click()
        p.locator("#window-query").fill("Roadmap")
        p.locator("#window-workflow").get_by_text("Keep for this session").click()
        p.locator("#window-workflow").get_by_text("Find · Roadmap").click()
        p.wait_for_function("uiCalls.some(c=>c.name==='desktop_window_workflow')")
        self.assertEqual(p.evaluate("uiCalls.find(c=>c.name==='desktop_window_workflow').args"), [["1"], "Roadmap", False])
        p.evaluate("uiState.capabilities.desktop.applications[0].id='2';refreshState()")
        self.assertEqual(p.locator("#window-query").input_value(), "")
        self.assertEqual(p.get_by_text("Find · Roadmap").count(), 0)
