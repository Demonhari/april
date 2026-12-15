import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_sync import (bundle_export, bundle_import, SyncFolder, SyncError, SyncConflict,
                          _open, _seal, _export_payload)
from workspace import WorkspaceStore


PASSWORD = "correct-project-password"


class ProjectSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.a = WorkspaceStore(self.folder / "a.db")
        self.b = WorkspaceStore(self.folder / "b.db")

    def tearDown(self):
        self.a.db.close()
        self.b.db.close()
        self.temp.cleanup()

    def project(self, store, owner="owner"):
        store.save_project(owner, "Swico", "Use this project's verified requirements.")
        chat = store.create(owner, "Swico")
        self.turn(store, owner, chat, "Initial requirement", "Initial response")
        return chat

    def turn(self, store, owner, chat, user, assistant):
        mid, _, _ = store.begin_turn(owner, chat, user)
        store.save(owner, chat, mid, assistant, "complete")

    def test_worker_roundtrip_is_encrypted_rechecks_credentials_and_reviews_memories(self):
        from cloud_sync import WorkerSync
        from worker_snapshots import snapshots
        from types import SimpleNamespace
        import sqlite3,threading
        server=SimpleNamespace(db=sqlite3.connect(":memory:"),lock=threading.Lock())
        self.addCleanup(server.db.close)
        class Client:
            generation=0
            def config(self,owner):
                return {"generation":self.generation}
            def _assert_connection(self,owner,config):
                if self.config(owner)!=config:
                    raise SyncError("Changed")
            def connection_identity(self,owner,config):
                return "service"
            async def request(self,owner,method,path,data,config):
                assert path=="/v1/snapshots"
                return snapshots(server,owner,method,data,RuntimeError)
        client=Client()
        first=WorkerSync(client,"owner",self.a,PASSWORD,True)
        second=WorkerSync(client,"owner",self.b,PASSWORD,True)
        self.project(self.a)
        self.a.memory_save("owner","favorite fruit","Watermelon")
        self.a.save_settings("owner",{**self.a.settings("owner"),"theme":"dark"})
        first.run_account(lambda:True)
        for raw, in server.db.execute("SELECT body FROM encrypted_snapshots"):
            self.assertNotIn(b"Watermelon",raw)
            self.assertNotIn(b"Swico",raw)
        self.assertEqual(snapshots(server,"different","POST",{"op":"list"},RuntimeError),{"files":{}})
        with self.assertRaises(SyncError):
            WorkerSync(client,"owner",self.b,PASSWORD+"wrong",False).run_account(lambda:True)
        second.run_account(lambda:True)
        self.assertEqual(self.b.list("owner")[0]["project"],"Swico")
        self.assertEqual(second.restore(lambda:True,lambda *_:False)["restored"],0)
        self.assertEqual(self.b.memory_list("owner"),[])
        self.assertEqual(second.restore(lambda:True,lambda *_:True)["restored"],2)
        self.assertEqual(self.b.memory_list("owner")[0]["content"],"Watermelon")
        self.assertEqual(self.b.settings("owner")["theme"],"dark")
        client.generation+=1
        with self.assertRaises(SyncError):
            second.run_account(lambda:True)

    def test_account_includes_unfiled_chats_and_new_projects_but_no_other_accounts(self):
        first=self.a.create("owner")
        other=self.a.create("other")
        self.turn(self.a,"owner",first,"General chat","Stored")
        self.turn(self.a,"other",other,"Secret","Private")
        publisher=SyncFolder(self.a,"owner",self.folder,PASSWORD)
        reader=SyncFolder(self.b,"owner",self.folder,PASSWORD)
        with self.assertRaises(SyncError):
            publisher.run("")
        with self.assertRaises(SyncError):
            publisher.run_account(lambda:False)
        publisher.run_account(lambda:True)
        reader.run_account(lambda:True)
        self.assertEqual([c["project"] for c in self.b.list("owner")],[""])
        self.assertFalse(self.b.list("other"))
        self.project(self.a)
        publisher.run_account(lambda:True)
        reader.run_account(lambda:True)
        self.assertEqual(sorted(c["project"] for c in self.b.list("owner")),["","Swico"])
        self.assertEqual(len(self.b.projects("owner")),1)
        self.assertTrue(all(b"General chat" not in file.read_bytes() for file in self.folder.glob("*.aprilproject")))

    def test_round_trip_preserves_documents_files_and_excludes_global_settings(self):
        chat = self.project(self.a)
        self.a.save_settings("owner", {"instructions": "GLOBAL-SECRET", "memory": "PRIVATE-MEMORY", "recall": True, "theme": "dark"})
        doc = self.a.draft_save("owner", chat, "Plan", "First")
        self.a.draft_save("owner", chat, "Plan", "Second", doc["id"], 1)
        row = {"name": "notes.txt", "size": 5, "part": {"type": "input_text", "text": "Notes"},
               "index": {"text": "Notes", "status": "ready", "truncated": False, "units": 1}}
        fid = self.a.library_add("owner", [row])[0]
        self.a.project_file_link("owner", "Swico", fid)
        bundle = bundle_export(self.a, "owner", "Swico", PASSWORD)
        self.assertNotIn(b"Initial requirement", bundle)
        decoded = _open(bundle, PASSWORD)
        self.assertNotIn("GLOBAL-SECRET", json.dumps(decoded))
        self.assertNotIn("PRIVATE-MEMORY", json.dumps(decoded))
        result = bundle_import(self.b, "owner", bundle, PASSWORD)
        self.assertEqual(result["chats_added"], 1)
        self.assertEqual(result["documents_added"], 1)
        self.assertEqual(result["files_added"], 1)
        imported = self.b.list("owner")[0]["id"]
        self.assertEqual(self.b.messages("owner", imported)[1]["body"], "Initial response")
        document = self.b.draft_list("owner")[0]
        self.assertEqual(document["revision"], 2)
        self.assertEqual(self.b.draft_get("owner", document["id"])["body"], "Second")
        self.assertEqual(len(self.b.project_files("owner", "Swico")), 1)
        self.assertEqual(self.b.settings("owner")["memory"], "")

    def test_paused_history_exports_as_stopped_without_resume_authority(self):
        from chat import ChatError
        from work_engine import WorkLedger

        chat = self.project(self.a)
        paused, _, _ = self.a.begin_turn("owner", chat, "Continue the investigation")
        partial = "Unfinished findings are retained exactly."
        self.a.save("owner", chat, paused, partial, "paused")
        source = WorkLedger(self.a)
        run = source.begin("owner", chat)
        source.pause("owner", run, {"reason": "call_limit", "pending_tools": [], "stateful_calls": []}, {"mode": "work"})
        self.turn(self.a, "owner", chat, "Separate request", "Later completed response")
        target = WorkLedger(self.b)

        bundle = bundle_export(self.a, "owner", "Swico", PASSWORD)
        payload = _open(bundle, PASSWORD)
        exported = [row for row in payload["chats"][0]["messages"] if row["role"] == "assistant"]
        self.assertEqual([row["status"] for row in exported], ["complete", "stopped", "complete"])
        self.assertEqual(exported[1]["body"], partial)
        self.assertEqual(self.a.messages("owner", chat)[3]["status"], "paused")
        self.assertTrue(source.resume_plan("owner", chat)["can_continue"])

        self.assertEqual(bundle_import(self.b, "owner", bundle, PASSWORD)["chats_added"], 1)
        imported = self.b.list("owner")[0]["id"]
        answers = [row for row in self.b.messages("owner", imported) if row["role"] == "assistant"]
        self.assertEqual([row["status"] for row in answers], ["complete", "stopped", "complete"])
        self.assertEqual(answers[1]["body"], partial)
        self.assertEqual(self.b.db.execute("SELECT count(*) FROM work_continuations").fetchone()[0], 0)
        self.assertEqual(self.b.db.execute("SELECT count(*) FROM work_runs").fetchone()[0], 0)
        self.assertFalse(target.resume_plan("owner", imported)["can_continue"])
        with self.assertRaisesRegex(ChatError, "no paused work"):
            target.continuation("owner", imported)

    def test_import_rejects_portable_paused_status_and_creates_no_work(self):
        from work_engine import WorkLedger

        self.project(self.a)
        WorkLedger(self.b)
        payload = _open(bundle_export(self.a, "owner", "Swico", PASSWORD), PASSWORD)
        payload["chats"][0]["messages"][1]["status"] = "paused"
        with self.assertRaisesRegex(SyncError, "execution authority"):
            bundle_import(self.b, "owner", _seal(payload, PASSWORD), PASSWORD)
        self.assertEqual(self.b.list("owner"), [])
        self.assertEqual(self.b.db.execute("SELECT count(*) FROM work_continuations").fetchone()[0], 0)
        self.assertEqual(self.b.db.execute("SELECT count(*) FROM work_runs").fetchone()[0], 0)

    def test_space_history_links_and_conflicts_are_preserved(self):
        from space_workspace import SpaceWorkspace
        chat = self.project(self.a)
        space = SpaceWorkspace(self.a)
        source = space.save("owner", chat, "page", "Source", {"body":"Evidence"})
        book = space.save("owner", chat, "workbook", "Budget", {"rows":[[2,{"formula":"=A1*2"}]]},
                          references=[{"kind":"item","id":source["id"]}])
        first = bundle_export(self.a, "owner", "Swico", PASSWORD)
        result = bundle_import(self.b, "owner", first, PASSWORD)
        self.assertEqual(result["space_added"], 2)
        other = SpaceWorkspace(self.b)
        self.assertEqual(other.get("owner", book["id"])["references"][0]["id"], source["id"])
        self.assertEqual(other.check_sources("owner", book["id"])["sources"][0]["status"], "unchanged")
        source = space.save("owner", chat, "page", "Source", {"body":"Second"}, source["id"], 1)
        second = bundle_export(self.a, "owner", "Swico", PASSWORD)
        self.assertEqual(bundle_import(self.b, "owner", second, PASSWORD)["space_updated"], 1)
        self.assertEqual(other.get("owner", source["id"])["revision"], 2)
        self.assertEqual(len(other.history("owner", source["id"])), 2)
        self.assertEqual(bundle_import(self.b, "owner", second, PASSWORD)["space_added"], 0)
        other.save("owner", chat, "page", "Source", {"body":"Local"}, source["id"], 2)
        space.save("owner", chat, "page", "Source", {"body":"Remote"}, source["id"], 2)
        result = bundle_import(self.b, "owner", bundle_export(self.a,"owner","Swico",PASSWORD),PASSWORD)
        conflict = next(c for c in result["conflicts"] if c["kind"]=="space")
        self.assertEqual(other.get("owner", source["id"])["content"]["body"], "Local")
        self.assertEqual(other.get("owner", conflict["copy_id"])["content"]["body"], "Remote")

    def test_image_backed_space_round_trip_preserves_validated_raster(self):
        import io,base64
        from PIL import Image
        from space_workspace import SpaceWorkspace,import_artifact
        chat=self.project(self.a)
        image=io.BytesIO();Image.new("RGB",(10,10)).save(image,format="PNG");raw=image.getvalue()
        asset={"name":"photo.png","size":len(raw),"part":{"type":"input_image","image_url":"data:image/png;base64,"+base64.b64encode(raw).decode()}}
        spec=import_artifact({"format":"pptx","title":"Photo","slides":[{"title":"Photo","layout":"image","attachment":0}]},[asset])
        saved=SpaceWorkspace(self.a).save("owner",chat,spec["kind"],spec["title"],spec["content"])
        bundle_import(self.b,"owner",bundle_export(self.a,"owner","Swico",PASSWORD),PASSWORD)
        self.assertEqual(SpaceWorkspace(self.b).get("owner",saved["id"])["content"],saved["content"])

    def test_space_shared_copy_remaps_only_portable_sources_and_rejects_injected_refs(self):
        from space_workspace import SpaceWorkspace
        chat = self.project(self.a)
        space = SpaceWorkspace(self.a)
        source = space.save("owner", chat, "page", "Source", {"body":"Original"})
        target = space.save("owner", chat, "page", "Target", {"body":"Derived"}, references=[{"kind":"item","id":source["id"]}])
        bundle = bundle_export(self.a,"owner","Swico",PASSWORD)
        result = bundle_import(self.b,"other",bundle,PASSWORD,as_shared=True)
        imported = self.b.list("other")[0]["id"]
        copied = SpaceWorkspace(self.b)
        ids = {r["title"]:r["id"] for r in copied.list("other",imported)["items"]}
        self.assertNotEqual(ids["Source"],source["id"])
        self.assertEqual(copied.get("other",ids["Target"])["references"][0]["id"],ids["Source"])
        self.assertEqual(result["space_added"],2)
        payload = _open(bundle,PASSWORD)
        item = next(i for i in payload["space"] if i["id"]==target["id"])
        item["history"][0]["references"][0]["id"]="outside-scope"
        with self.assertRaises(SyncError):
            bundle_import(self.b,"owner",_seal(payload,PASSWORD),PASSWORD)
        self.assertEqual(self.b.list("owner"),[])

    def test_wrong_password_tampering_and_remote_urls_never_import(self):
        self.project(self.a)
        bundle = bundle_export(self.a, "owner", "Swico", PASSWORD)
        for changed, password in ((bundle, "wrong-long-password"), (bundle[:-1] + bytes([bundle[-1] ^ 1]), PASSWORD)):
            with self.assertRaises(SyncError):
                bundle_import(self.b, "owner", changed, password)
        payload = _open(bundle, PASSWORD)
        payload["chats"][0]["messages"][0]["files"] = [{"name": "photo.png", "size": 4,
            "part": {"type": "input_image", "image_url": "https://external.example/private.png"}}]
        with self.assertRaisesRegex(SyncError, "media|External"):
            bundle_import(self.b, "owner", _seal(payload, PASSWORD), PASSWORD)
        self.assertEqual(self.b.list("owner"), [])

    def test_cross_account_import_requires_shared_copy_and_does_not_activate_instructions(self):
        self.project(self.a)
        self.a.set_project_retrieval("owner", "Swico", True)
        bundle = bundle_export(self.a, "owner", "Swico", PASSWORD)
        with self.assertRaisesRegex(SyncError, "another account"):
            bundle_import(self.b, "different", bundle, PASSWORD)
        result = bundle_import(self.b, "different", bundle, PASSWORD, as_shared=True)
        self.assertTrue(result["shared_copy"])
        self.assertEqual(self.b.list("owner"), [])
        project = self.b.projects("different")[0]
        self.assertEqual(project["instructions"], "")
        self.assertFalse(project["retrieval_enabled"])
        self.assertTrue(result["incoming_instructions"])

    def test_append_only_continuation_and_document_revision_sync(self):
        chat = self.project(self.a)
        doc = self.a.draft_save("owner", chat, "Plan", "Initial")
        bundle_import(self.b, "owner", bundle_export(self.a, "owner", "Swico", PASSWORD), PASSWORD)
        self.turn(self.a, "owner", chat, "More requirements", "Verified update")
        self.a.draft_save("owner", chat, "Plan", "Revised", doc["id"], 1)
        result = bundle_import(self.b, "owner", bundle_export(self.a, "owner", "Swico", PASSWORD), PASSWORD)
        self.assertEqual(result["chats_extended"], 1)
        self.assertEqual(result["documents_updated"], 1)
        self.assertEqual(len(self.b.list("owner")), 1)
        self.assertEqual(self.b.messages("owner", chat)[-1]["body"], "Verified update")
        self.assertEqual(self.b.draft_get("owner", doc["id"])["body"], "Revised")

    def test_divergence_preserves_both_branches_and_reimport_is_idempotent(self):
        chat = self.project(self.a)
        bundle_import(self.b, "owner", bundle_export(self.a, "owner", "Swico", PASSWORD), PASSWORD)
        self.turn(self.a, "owner", chat, "Remote direction", "Remote answer")
        self.turn(self.b, "owner", chat, "Local direction", "Local answer")
        bundle = bundle_export(self.a, "owner", "Swico", PASSWORD)
        result = bundle_import(self.b, "owner", bundle, PASSWORD)
        self.assertEqual(result["conflicts"][0]["kind"], "chat")
        self.assertEqual(self.b.messages("owner", chat)[-1]["body"], "Local answer")
        copy_id = result["conflicts"][0]["copy_id"]
        self.assertEqual(self.b.messages("owner", copy_id)[-1]["body"], "Remote answer")
        repeated = bundle_import(self.b, "owner", bundle, PASSWORD)
        self.assertEqual(repeated["chats_added"], 0)
        self.assertEqual(len(self.b.list("owner")), 2)

    def test_document_divergence_preserves_local_revision(self):
        chat = self.project(self.a)
        doc = self.a.draft_save("owner", chat, "Plan", "Original")
        bundle_import(self.b, "owner", bundle_export(self.a, "owner", "Swico", PASSWORD), PASSWORD)
        self.a.draft_save("owner", chat, "Plan", "Remote edit", doc["id"], 1)
        self.b.draft_save("owner", chat, "Plan", "Local edit", doc["id"], 1)
        result = bundle_import(self.b, "owner", bundle_export(self.a, "owner", "Swico", PASSWORD), PASSWORD)
        self.assertEqual(self.b.draft_get("owner", doc["id"])["body"], "Local edit")
        self.assertEqual(result["conflicts"][0]["kind"], "document")
        self.assertEqual(len(self.b.draft_list("owner")), 2)

    def test_project_instruction_updates_keep_divergent_local_instructions(self):
        self.project(self.a)
        first = bundle_export(self.a, "owner", "Swico", PASSWORD)
        bundle_import(self.b, "owner", first, PASSWORD)
        self.a.save_project("owner", "Swico", "New requirements")
        newer = bundle_export(self.a, "owner", "Swico", PASSWORD)
        result = bundle_import(self.b, "owner", newer, PASSWORD)
        self.assertTrue(result["instructions_updated"])
        bundle_import(self.b, "owner", first, PASSWORD)
        self.assertEqual(self.b.projects("owner")[0]["instructions"], "New requirements")
        self.a.save_project("owner", "Swico", "Remote next")
        self.b.save_project("owner", "Swico", "Local next")
        result = bundle_import(self.b, "owner", bundle_export(self.a, "owner", "Swico", PASSWORD), PASSWORD)
        self.assertTrue(result["instructions_preserved_locally"])
        self.assertEqual(self.b.projects("owner")[0]["instructions"], "Local next")

    def test_active_response_and_malformed_bundle_are_rejected_atomically(self):
        chat = self.project(self.a)
        self.a.begin_turn("owner", chat, "Still working")
        with self.assertRaisesRegex(SyncError, "active response"):
            bundle_export(self.a, "owner", "Swico", PASSWORD)
        self.a.db.execute("UPDATE messages SET status='stopped' WHERE status='streaming'")
        self.a.db.commit()
        payload = _export_payload(self.a, "owner", "Swico")
        payload["chats"][0]["messages"][0]["role"] = "system"
        with self.assertRaises(SyncError):
            bundle_import(self.b, "owner", _seal(payload, PASSWORD), PASSWORD)
        self.assertEqual(self.b.projects("owner"), [])

    def test_two_device_folder_sync_and_optimistic_publication(self):
        chat = self.project(self.a)
        shared = self.folder / "chosen"
        shared.mkdir()
        a = SyncFolder(self.a, "owner", shared, PASSWORD)
        b = SyncFolder(self.b, "owner", shared, PASSWORD)
        self.assertTrue(a.status("Swico")["local_changes"])
        first = a.run("Swico")
        self.assertTrue(first["encrypted"])
        self.assertFalse(a.status("Swico")["local_changes"])
        self.assertFalse(a.run("Swico")["published"])
        self.assertEqual(b.available_projects(), ["Swico"])
        self.assertEqual(b.status("Swico")["changed_snapshots"], 1)
        b.run("Swico")
        self.turn(self.b, "owner", chat, "From second Mac", "Continued")
        b.run("Swico")
        result = a.run("Swico")
        self.assertEqual(result["chats_extended"], 1)
        self.assertEqual(self.a.messages("owner", chat)[-1]["body"], "Continued")
        self.assertEqual(len(list(shared.glob("*.aprilproject"))), 2)
        original = a._read
        count = 0
        def change(fd, name):
            nonlocal count
            value = original(fd, name)
            if name.endswith(a.device + ".aprilproject"):
                count += 1
                if count == 2:
                    return b"changed concurrently"
            return value
        with patch.object(a, "_read", side_effect=change), self.assertRaises(SyncConflict):
            a.run("Swico")

    def test_symlink_folder_and_snapshot_are_not_followed(self):
        self.project(self.a)
        shared = self.folder / "chosen"
        shared.mkdir()
        link = self.folder / "link"
        link.symlink_to(shared, target_is_directory=True)
        with self.assertRaises(SyncError):
            SyncFolder(self.a, "owner", link, PASSWORD).run("Swico")
        sync = SyncFolder(self.a, "owner", shared, PASSWORD)
        target = self.folder / "outside"
        target.write_bytes(b"private file")
        (shared / (sync._prefix("Swico") + "other.aprilproject")).symlink_to(target)
        with self.assertRaises(SyncError):
            sync.run("Swico")
        self.assertEqual(target.read_bytes(), b"private file")
