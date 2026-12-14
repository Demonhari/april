"""Exercise real in-memory stores and a passphrase vault with mock native review."""
import json
import unittest
from unittest.mock import patch

from chat import ChatError
from tests import test_private_chat_integration as fixture
from tests.test_ui_workspace import BrowserHarness


class ConversationMoves(unittest.TestCase):
    setUp = fixture.PrivateBridgeTests.setUp
    tearDown = fixture.PrivateBridgeTests.tearDown

    def turn(self, store, chat, text="first draft", status="complete"):
        files = [{"name":"evidence.txt", "size":7, "part":{"type":"input_text","text":"example"}}]
        mid, _, _ = store.begin_turn("owner", chat, text, files)
        store.save("owner", chat, mid, "assistant reply", status)
        return store.messages("owner", chat)[-2]["id"]

    def test_edited_versions_navigate_repeated_edits_and_filter_archived_or_moved(self):
        store = self.bridge.store
        chat = store.create("owner")
        mid = self.turn(store, chat)
        first = store.fork("owner", chat, mid, "second draft")
        other = store.fork("owner", chat, mid)  # unchanged prefix
        second = store.fork("owner", first, store.messages("owner", first)[0]["id"], "third draft")

        def view(ident):
            return store.display_messages("owner", ident)[0]

        self.assertEqual(view(first)["versions"], {"index":2, "total":3, "previous":chat, "next":second})
        self.assertEqual(view(other)["versions"]["next"], first)
        self.assertEqual(view(second)["versions"]["previous"], first)
        self.assertEqual(view(second)["attachments"][0]["name"], "evidence.txt")
        self.assertEqual(view(chat)["body"], "first draft")
        store.archive("owner", second, True)
        self.assertEqual(view(first)["versions"]["total"], 2)
        store.save_project("owner", "Other", "")
        store.set_project("owner", first, "Other")
        self.assertNotIn("versions", view(first))
        self.assertNotIn("versions", view(chat))
        with self.assertRaises(ChatError):
            store.display_messages("other", other)

    def test_save_temporary_chat_rechecks_review_scope_and_keeps_incomplete_history(self):
        temp = self.bridge.temporary
        chat = temp.create("owner")
        self.turn(temp, chat, "temporary source", "failed")
        self.assertIn("error", self.api.move_conversation(chat, "lock"))
        confirm = self.bridge._window.create_confirmation_dialog
        confirm.return_value = False
        self.assertFalse(self.api.move_conversation(chat, "save")["value"])
        confirm.return_value = True
        confirm.side_effect = lambda *_: temp.rename("owner", chat, "changed") or True
        self.assertIn("error", self.api.move_conversation(chat, "save"))
        self.assertFalse(self.bridge.store.list("owner"))
        confirm.side_effect = None
        destination = self.api.move_conversation(chat, "save")["value"]["chat"]
        self.assertFalse(temp.list("owner"))
        rows = self.bridge.store.display_messages("owner", destination)
        self.assertEqual(rows[-1]["status"], "failed")
        self.assertEqual(rows[0]["attachments"][0]["name"], "evidence.txt")
        self.assertIn("regular, searchable history", confirm.call_args.args[1])
        self.assertIn("error", self.api.move_conversation(chat, "save"))

    def test_encrypted_move_restart_and_explicit_restore_with_documents_and_activity(self):
        normal = self.bridge.store
        chat = normal.create("owner")
        self.turn(normal, chat, fixture.SECRET)
        draft = normal.draft_save("owner", chat, "Plan", "first")
        normal.draft_save("owner", chat, "Plan", "second", draft["id"], 1)
        run = self.bridge.ledger.begin("owner", chat)
        self.bridge.ledger.step("owner", run, "Result", {"text":fixture.SECRET})
        self.bridge.ledger.finish("owner", run, "complete")
        with normal.db:
            normal.db.execute("INSERT INTO generated_images VALUES(?,?,?,?,?,?,?,?)",
                              ("sample-image","owner",chat,"image prompt","model","image/png",b"img",0))
        with patch("private_chat_capabilities.secret_prompt", return_value=fixture.PASSWORD):
            self.assertEqual(self.api.move_conversation(chat, "lock"), {"value":{"locked":True}})
            self.assertFalse(normal.list("owner"))
            self.assertNotIn(fixture.SECRET, json.dumps(self.api.state(chat)))
            self.assertFalse(normal.db.execute("SELECT 1 FROM generated_images").fetchone())
            self.assertFalse(normal.db.execute("SELECT 1 FROM work_steps").fetchone())
            path = self.bridge._private_chats._path("owner") / "conversations.vault"
            self.assertNotIn(fixture.SECRET.encode(), path.read_bytes())
            self.assertTrue(self.api.unlock_private_chats()["value"])
        ident = self.api.state()["private_chats"][0]["id"]
        self.assertIn("error", self.api.move_conversation(ident, "restore"))
        self.assertTrue(self.api.state(ident)["private_chat"])
        self.assertEqual(self.api.get_document(ident, draft["id"])["value"]["body"], "second")
        self.bridge._window.create_confirmation_dialog.return_value = False
        self.assertFalse(self.api.move_conversation(ident, "restore")["value"])
        self.assertFalse(normal.list("owner"))
        self.bridge._window.create_confirmation_dialog.return_value = True
        restored = self.api.move_conversation(ident, "restore")["value"]["chat"]
        self.assertFalse(self.api.state(restored)["private_chats"])
        self.assertEqual(normal.messages("owner", restored)[0]["body"], fixture.SECRET)
        self.assertEqual(normal.draft_revision("owner", draft["id"], 1)["body"], "first")
        self.assertEqual(normal.db.execute("SELECT data FROM generated_images WHERE chat_id=?", (restored,)).fetchone()[0], b"img")
        self.assertIn(fixture.SECRET, json.dumps(self.bridge.ledger.detail("owner", restored)))

    def test_saved_plan_links_to_its_transferred_evidence_only(self):
        saved = self.bridge.store.create("owner")
        other = self.bridge.ledger.begin("owner", saved)
        old = self.bridge.ledger.step("owner", other, "Unrelated", {})
        self.bridge.ledger.finish("owner", other, "complete")
        temp = self.bridge.temporary.create("owner")
        self.turn(self.bridge.temporary, temp)
        ledger = self.bridge._ledger_for(self.bridge.temporary)
        run = ledger.begin("owner", temp)
        evidence = ledger.step("owner", run, "Verified", {"files":1})
        self.assertEqual(old, evidence)
        item = dict(id="one", title="Count files", acceptance="Exactly one",
                    evidence_required=True, depends_on=[])
        ledger.plans.save("owner", run, "Count files", [item], 0)
        ledger.plans.update("owner", run, "one", 1, "ready_for_review", "Found one", [evidence])
        ledger.plans.save("owner", run, "Count files", [item], 2)
        ledger.finish("owner", run, "complete")
        self.api.move_conversation(temp, "save")["value"]
        plan = self.bridge.ledger.plans.get("owner", run)
        current = plan["evidence"][0]
        self.assertNotEqual(current["id"], old)
        self.assertEqual(current["label"], "Verified")
        self.assertEqual(plan["items"][0]["evidence_ids"], [current["id"]])
        self.assertEqual(plan["history"][0]["items"][0]["evidence_ids"], [current["id"]])

    def test_old_snapshots_cannot_return_locked_content_to_regular_history(self):
        from project_sync import _export_payload, _import_payload

        store = self.bridge.store
        store.save_project("owner", "Work", "")
        hidden = store.create("owner", "Work")
        self.turn(store, hidden, fixture.SECRET)
        store.draft_save("owner", hidden, "Confidential", fixture.SECRET)
        ordinary = store.create("owner", "Work")
        self.turn(store, ordinary, "visible")
        payload = _export_payload(store, "owner", "Work")
        with patch("private_chat_capabilities.secret_prompt", return_value=fixture.PASSWORD):
            self.assertEqual(self.api.move_conversation(hidden, "lock"), {"value":{"locked":True}})
        payload["chats"].append({**payload["chats"][0], "id":"new-chat", "title":"From another Mac",
                                  "messages":[]})
        result = _import_payload(store, "owner", payload)
        self.assertEqual(result["chats_added"], 1)
        self.assertEqual(len(store.list("owner")), 2)
        self.assertEqual(store.list("owner", fixture.SECRET), [])
        self.assertFalse(store.draft_list("owner"))

    def test_unhandled_cascade_keeps_linked_data(self):
        store = self.bridge.temporary
        chat = store.create("owner")
        self.turn(store, chat)
        with store.db:
            store.db.execute("CREATE TABLE other_data(chat_id TEXT REFERENCES chats(id) ON DELETE CASCADE)")
            store.db.execute("INSERT INTO other_data VALUES(?)", (chat,))
        self.assertIn("linked records", self.api.move_conversation(chat, "save")["error"])
        self.assertTrue(store.list("owner"))
        self.assertEqual(store.db.execute("SELECT * FROM other_data").fetchone()[0], chat)
        self.bridge._window.create_confirmation_dialog.assert_not_called()

    def test_vault_revocation_during_review_never_exposes_private_history(self):
        chat = fixture.PrivateBridgeTests.create(self)
        self.turn(self.bridge._private_chats.store, chat)
        self.bridge._window.create_confirmation_dialog.side_effect = lambda *_: self.bridge._private_chats.invalidate() or True
        self.assertIn("error", self.api.move_conversation(chat, "restore"))
        self.assertFalse(self.bridge.store.list("owner"))

    def test_destination_and_finalization_failures_preserve_at_least_one_complete_copy(self):
        store = self.bridge.temporary
        chat = store.create("owner")
        self.turn(store, chat)
        normal = self.bridge.store
        with normal.db:
            normal.db.execute("""CREATE TRIGGER fail_copy BEFORE INSERT ON messages
                BEGIN SELECT RAISE(ABORT,'test'); END""")
        self.assertIn("error", self.api.move_conversation(chat, "save"))
        self.assertFalse(normal.list("owner"))
        self.assertEqual(len(store.messages("owner",chat)), 2)
        with normal.db:
            normal.db.execute("DROP TRIGGER fail_copy")
        with store.db:
            store.db.execute("""CREATE TRIGGER fail_finalize BEFORE DELETE ON chats
                BEGIN SELECT RAISE(ABORT,'test'); END""")
        self.assertIn("original may remain", self.api.move_conversation(chat,"save")["error"])
        new = normal.list("owner")[0]["id"]
        self.assertEqual(len(normal.messages("owner",new)), 2)
        self.assertEqual(len(store.messages("owner",chat)), 2)


class ConversationControls(BrowserHarness):
    EXTRA_MOCK = r"""
    const originalAPI = window.pywebview.api;
    window.pywebview.api = new Proxy({}, {get:(_,name)=>async (...args)=>{
      if(name==="state"){
        const value=await originalAPI.state(...args);
        const id=args[0], earlier=id==="chat1";
        value.temporary=id==="temp";
        if(id) value.messages=[{role:"user",id:1,status:"complete",body:earlier?"First prompt":"Last prompt",
            versions:{index:earlier?1:2,total:2,previous:earlier?null:"chat1",next:earlier?"chat2":null}}];
        return value;
      }
      if(name==="move_conversation"){
        uiCalls.push({name,args});
        return {value:args[1]==="save"?{chat:"saved"}:{locked:true}};
      }
      return await originalAPI[name](...args);
    }});
    """

    def test_message_versions_draft_guard_and_move(self):
        page = self.page
        page.get_by_role("button", name="Next message version").click()
        page.wait_for_function("current==='chat2' && state.messages[0].body==='Last prompt'")
        page.get_by_role("button", name="Previous message version").click()
        page.wait_for_function("current==='chat1' && state.messages[0].body==='First prompt'")
        page.locator("#input").fill("unsent")
        page.locator("#move-conversation").click()
        self.assertIn("draft", page.locator("#error").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(x=>x.name==='move_conversation')"))
        page.locator("#input").fill("")
        page.locator("#move-conversation").click()
        page.wait_for_function("!current && !localBusy")
        page.evaluate("select('temp')")
        page.wait_for_function("state.temporary && !localBusy")
        page.get_by_role("button", name="Save chat", exact=True).click()
        page.wait_for_function("current==='saved' && !state.temporary && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.filter(x=>x.name==='move_conversation').map(x=>x.args)"),
                         [["chat1","lock"],["temp","save"]])
