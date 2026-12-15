"""Retained response actions follow task state without replacing completed turns."""
import json

from rich import render_block
from tests.test_ui_workspace import BrowserHarness


class RetainedActionControlTests(BrowserHarness):
    EXPANDED_SHELL = False
    LABELS = ["Save to workspace", "Preview exported layout", "Suggest layout fixes", "Review full file"]

    def show_turns(self, older_status="complete"):
        html = render_block("april-draft", json.dumps({"title": "Plan", "body": "Editable draft"}))
        html += render_block("april-artifact", json.dumps({"format": "docx", "title": "Report", "body": "Exported report"}))
        self.page.evaluate("""({html, status, labels}) => {
            uiState.messages = [
                {id:301,role:'assistant',body:'Draft and report',html,status,attachments:[]},
                {id:302,role:'assistant',body:'Working',html:'<p>Working</p>',status:'streaming',attachments:[]}];
            uiState.busy = true;
            window.actionLabels = labels;
            return refreshState();
        }""", {"html": html, "status": older_status, "labels": self.LABELS})
        self.page.evaluate("""() => {
            window.savedTurn = document.querySelector('#messages .turn');
            window.savedActions = actionLabels.map(label => [...savedTurn.querySelectorAll('button')].find(button => button.textContent === label));
        }""")
        self.assertEqual(self.page.evaluate("savedActions.filter(Boolean).length"), 4)
        self.assert_actions_disabled(True)

    def assert_actions_disabled(self, expected):
        self.assertEqual(self.page.evaluate("savedActions.map(button => button.disabled)"), [expected] * 4)

    def assert_retained(self):
        self.assertTrue(self.page.evaluate("""() => savedTurn === document.querySelector('#messages .turn') &&
            savedActions.every((button,index) => button.isConnected &&
                button === [...savedTurn.querySelectorAll('button')].find(node => node.textContent === actionLabels[index]))"""))

    def finish_latest(self, status):
        self.page.evaluate("""status => {
            uiState.busy = false;
            uiState.messages[1].status = status;
            uiState.messages[1].body = 'Latest task ended';
            uiState.messages[1].html = '<p>Latest task ended</p>';
            return refreshState();
        }""", status)

    def assert_transition(self, status):
        self.show_turns()
        self.page.locator(".draft-text").fill("Keep my unsaved draft")
        self.finish_latest(status)
        self.assert_actions_disabled(False)
        self.assert_retained()
        self.assertEqual(self.page.locator(".draft-text").input_value(), "Keep my unsaved draft")
        self.assertEqual(self.page.evaluate("current"), "chat1")
        self.page.evaluate("""() => {
            uiState.busy = true;
            uiState.messages[1].status = 'streaming';
            return refreshState();
        }""")
        self.assert_actions_disabled(True)
        self.assert_retained()

    def test_latest_completion_unlocks_all_retained_actions(self):
        self.assert_transition("complete")

    def test_latest_stop_unlocks_all_retained_actions(self):
        self.assert_transition("stopped")

    def test_latest_failure_unlocks_all_retained_actions(self):
        self.assert_transition("failed")

    def test_incomplete_older_turn_never_gains_complete_actions(self):
        for status in ("streaming", "paused", "stopped", "failed"):
            with self.subTest(status=status):
                self.show_turns(status)
                self.finish_latest("complete")
                self.assert_actions_disabled(True)
                self.assert_retained()

    def test_review_connection_gate_and_local_busy_are_rechecked(self):
        self.show_turns()
        self.finish_latest("complete")
        self.assertTrue(self.page.evaluate("savedActions.every(button => typeof button.aprilEligible === 'function')"))
        self.assert_actions_disabled(False)
        # Exercise the retained-control eligibility boundary directly. Real
        # account switches separately clear account-scoped turns in refreshState.
        self.page.evaluate("state.connected=false;state.activity='Disconnected';paintMessages()")
        self.assertEqual(self.page.evaluate("savedActions.map(button => button.disabled)"), [False, False, False, True])
        self.assert_retained()
        self.page.evaluate("state.connected=true;state.activity='Reconnected';localBusy=true;paintMessages()")
        self.assert_actions_disabled(True)
        self.assert_retained()
        self.page.evaluate("localBusy=false;paintMessages()")
        self.assert_actions_disabled(False)
        self.assert_retained()
