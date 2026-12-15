"""Offline tests for owner approvals, detached checks, capture, sharing and handoff."""
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import tempfile
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from PIL import Image

from chat import ChatError
from capture_capabilities import Capture
from dataset_analysis import Dataset
from desktop_workflows import profile, route_skills, set_rule
from isolated_checks import CHECKS, run_copy, patch_text
from memory import memory_candidates
from site_host import configuration
from space_collaboration import invitation, exchange
from tests import test_capability_integration as integration
from tests import test_remote_worker as remote
from tests import test_shared_text as sharing
from tests.test_ui_workspace import BrowserHarness


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (30, 20), "red").save(buffer, format="PNG")
    return buffer.getvalue()


class DesktopTests(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown

    def test_pin_sort_and_account_isolation(self):
        store = self.bridge.store
        another = store.create("owner")
        self.assertTrue(self.bridge.pin_chat(self.chat, True)["value"])
        self.assertEqual([r["id"] for r in store.list("owner")], [self.chat, another])
        with self.assertRaises(ChatError):
            store.pin("other", self.chat, False)
        self.assertIn("error", self.bridge.pin_chat(self.chat, 1))
        self.assertTrue(self.bridge.pin_chat(self.chat, False)["value"])
        self.assertEqual(store.list("owner")[0]["id"], another)

    def test_one_use_followup_does_not_take_composer_inputs(self):
        b = self.bridge
        agent = b._personal_agent_store()
        task = b.store.work_add("owner", "Review", "Read evidence", "work")
        item = agent.save("owner", {"title": "Track release", "objective": "Report blockers",
            "cadence_seconds": 3600, "work_ids": [task], "schedule_ids": []})
        ident = item["id"]
        row = agent.detail("owner", ident)
        agent.configure_auto_queue("owner", ident, row["revision"], row["review_digest"], True)
        row = agent.detail("owner", ident)
        args = (ident, row["revision"], row["review_digest"], "model", True)
        with patch.object(b, "_confirm_native", return_value=False):
            self.assertFalse(b.authorize_followup(*args)["value"])
        self.assertTrue(b.authorize_followup(*args)["value"])
        b.store.work_begin("owner", task, self.chat)
        b.store.work_finish("owner", task, "complete")
        with b.store.db:
            b.store.db.execute("UPDATE responsibility_auto_queue SET next_check=0")
        ready = agent.auto_queue_due("owner")
        self.assertEqual(len(ready), 1)
        with patch.object(b, "_start", return_value={"value": True}) as start:
            self.assertTrue(b._start_authorized_followup(ready))
            self.assertFalse(b._start_authorized_followup(ready))
            self.assertEqual(start.call_count, 1)
            self.assertEqual(start.call_args.kwargs["_turn_materials"], ([], None))
            opts = start.call_args.args[3]
            self.assertEqual(opts, {"mode":"work","auto_continue":True,"max_segments":3,"max_minutes":15})
            self.assertFalse(b._follow_permissions)

    def test_format_autosave_is_exact_and_only_for_explicit_preferences(self):
        from memory_autosave import eligible_preference
        for line in ("I prefer comparisons in tables.", "I prefer code examples in Python.",
                     "I prefer 24-hour time.", "I prefer dates in DD/MM/YYYY format."):
            value = memory_candidates(line)[0]
            self.assertTrue(eligible_preference(value, line))
            self.assertFalse(eligible_preference(value, "An example: "+line))
            self.assertFalse(eligible_preference(value, line+" Also start a task."))

    def test_gesture_import_requires_approval_and_never_submits(self):
        data = base64.b64encode(png()).decode()
        b = self.bridge
        with patch.object(b, "_confirm_native", return_value=False):
            self.assertFalse(b.import_gesture_image(self.chat, data)["value"])
        self.assertEqual(b.pending_files, [])
        self.assertIn("error", b.import_gesture_image(self.chat, "unexpected"))
        self.assertIn("error", b.import_gesture_image(b.new_chat(True)["value"], data))
        self.assertIn("value", b.import_gesture_image(self.chat, data))
        self.assertEqual(len(b.pending_files), 1)
        self.assertEqual(b.store.messages("owner", self.chat), [])

    def test_explicit_skill_rules_invalidate_on_edit(self):
        skills = self.bridge.skills
        saved = skills.save("owner", "Review", "Provide review notes.")
        args = (skills, "owner", saved["id"], saved["revision"], "Code review")
        self.assertFalse(set_rule(*args, lambda *_: False))
        self.assertEqual(route_skills(skills, "owner", "Code review", []), [])
        self.assertTrue(set_rule(*args, lambda *_: True))
        selected = route_skills(skills, "owner", "Please do a CODE-review.", [])
        self.assertEqual([r["id"] for r in selected], [saved["id"]])
        for owner, text, manual in (("owner", "code reviews", []), ("other", "code review", []),
                                     ("owner", "code review", [saved["id"]])):
            self.assertFalse(route_skills(skills, owner, text, manual))
        skills.save("owner", "Review", "Updated instructions.", ident=saved["id"], expected_revision=1)
        self.assertEqual(route_skills(skills, "owner", "code review", []), [])

    def test_local_profile_and_project_facts(self):
        rows = ((1,), (1,), (1,), (1,), (100,), ("",), ("NaN",))
        data = Dataset("a", "Selected", "sha", 50, ("Value",), rows)
        column = profile(data)["columns"][0]
        self.assertEqual((column["numeric"], column["mean"], column["median"], column["outliers"],
                          column["missing"], column["other"]), (5, 20.8, 1, 1, 1, 1))
        self.assertEqual(memory_candidates("Our project deadline is Friday.")[0]["category"], "project")
        self.assertEqual(memory_candidates("Don't save this. Our goal is shipping."), [])

    def test_build_review_cancel_and_owner_scoped_history(self):
        b = self.bridge
        grant = SimpleNamespace(workspace="project", executable="/usr/bin/example")
        source = {"bytes": 4, "scope_note": "selected", "digest": "f"*64}
        with patch.object(b.execution, "_require", return_value=grant), \
                patch.object(b.code_workspace, "_require", return_value=grant.workspace), \
                patch("build_capabilities.capture_source", return_value=source), \
                patch("build_capabilities.read_snapshot", return_value={"test.py": (b"pass", "100644")}):
            args = ("Check it", "model", CHECKS[0], 10, 15, 2)
            with patch.object(b, "_confirm_native", return_value=False):
                self.assertFalse(b.schedule_build(*args)["value"])
                self.assertEqual(b.build_receipts()["value"], [])
            self.assertTrue(b.schedule_build(*args)["value"])
            row = b.build_receipts()["value"][0]
            self.assertEqual(row["state"], "waiting")
            self.assertTrue(b.cancel_build()["value"])
            self.assertEqual(b.build_receipts(row["id"])["value"]["state"], "stopped")
            with patch.object(b, "_require", return_value="other"):
                self.assertEqual(b.build_receipts()["value"], [])
                self.assertIn("error", b.build_receipts(row["id"]))

    def test_closing_revokes_capture_and_followup(self):
        b = self.bridge
        session = Capture("owner", self.chat, "meeting", "")
        session.source = Mock()
        b._live_capture = session
        b._follow_permissions[("owner","goal",1)] = "model"
        b.close_capabilities()
        self.assertTrue(session.closed)
        self.assertFalse(b._follow_permissions)
        self.assertIsNone(b._live_capture)

    def test_meeting_replaces_partial_text_and_expires_on_lost_heartbeat(self):
        now = [0]
        session = Capture("owner", "chat", "meeting", "", clock=lambda: now[0])
        session.source = Mock()
        session.phrase("System", 1, "Hello")
        session.phrase("System", 1, "Hello everyone")
        session.phrase("Microphone", 1, "Yes")
        self.assertEqual(session.poll()["transcript"].count("Hello"), 1)
        now[0] = 9
        self.assertFalse(session.poll()["active"])
        session.phrase("System", 2, "Late")
        self.assertNotIn("Late", session.poll()["transcript"])
        session.source.close.assert_called_once()

    def test_visuals_only_during_listening_and_limited_to_twelve(self):
        now = [0]
        voice = Mock()
        voice.status.return_value = {"state": "listening", "muted": True}
        session = Capture("owner", "chat", "camera", "What changed?", voice, lambda: now[0])
        session.sample(png())
        self.assertEqual(session.poll()["sent"], 0)
        voice.status.return_value["muted"] = False
        for n in range(121):
            now[0] = n
            session.sample(png())
            session.poll()
        self.assertEqual(voice.submit_visual.call_count, 12)
        self.assertFalse(session.poll()["active"])

    def test_restricted_site_and_invalid_host(self):
        private = configuration("Site.example.org", "restricted")
        self.assertIn("basic_auth", private["Caddyfile"])
        self.assertIn("SITE_PASSWORD_HASH:?", private["compose.yaml"])
        self.assertIn("./site:/srv:ro", private["compose.yaml"])
        self.assertNotIn("basic_auth", configuration("site.example.org", "public")["Caddyfile"])
        for host in ["x.example.com {", "site.example.org/abc", "example.local", "*.test.io", "a.b\nx.com"]:
            with self.assertRaises(ChatError):
                configuration(host, "public")


class CheckTests(unittest.IsolatedAsyncioTestCase):
    async def invoke(self, outcomes):
        case = self
        class Runtime:
            def __init__(self, path):
                case.base = path.parent
                case.revoked = False

            def enable(self, owner, root, authorize):
                case.assertTrue(authorize("copy"))
                self.root = root

            def revoke(self):
                case.revoked = True

            async def run(self, owner, model, prompt, token, delta, on_event, ephemeral):
                case.assertTrue(ephemeral)
                code = outcomes.pop(0)
                if code == "cancel":
                    raise asyncio.CancelledError()
                if code != "silent":
                    path = self.root / "src.py"
                    path.write_text("n=1\n")
                    item = {"type": "commandExecution", "id": "item", "command": CHECKS[0],
                            "cwd": str(self.root), "exitCode": code if type(code) is int else 0}
                    if code == "wrong":
                        item["command"] += " || true"
                    if code == "failed":
                        item["status"] = "failed"
                    for phase in ("started", "completed"):
                        on_event({"kind": "tool", "phase": phase, "thread_id": "thread", "item": item})
                    if code == "stale":
                        path.write_text("n=2\n")
                return {"status": "completed", "text": "All tests passed"}

        self.inputs = {"src.py": (b"n=0\n", "100644")}
        return await run_copy("owner", "model", "Check code", CHECKS[0], self.inputs,
                              AsyncMock(return_value="example-token"), lambda _: True, factory=Runtime)

    async def test_repairs_once_and_removes_copy(self):
        response = await self.invoke([1, 0])
        self.assertTrue(response["observed_zero_exit"])
        self.assertEqual([r["exit"] for r in response["receipts"]], [1, 0])
        self.assertIn("+n=1", patch_text(self.inputs, response["files"]))
        self.assertEqual(self.inputs["src.py"][0], b"n=0\n")
        self.assertFalse(self.base.exists())
        self.assertTrue(self.revoked)

    async def test_no_inferred_test_success(self):
        for outcome in ["silent", "wrong", "failed", "stale", 1]:
            with self.subTest(outcome=outcome):
                result = await self.invoke([outcome, "silent"])
                self.assertFalse(result["observed_zero_exit"])
                self.assertEqual(result["attempts"], 2)

    async def test_cancel_cleanup(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.invoke(["cancel"])
        self.assertFalse(self.base.exists())
        self.assertTrue(self.revoked)

    async def test_sharing_revision_conflict_never_retried(self):
        origin, key = invitation("https://share.example.org/#" + "x"*43)
        requests = []
        def handle(request):
            requests.append(request)
            return httpx.Response(409, json={})
        with self.assertRaisesRegex(ChatError, "collaborator"):
            await exchange(origin, key, "update", {"version": 1, "body": "Draft"}, httpx.MockTransport(handle))
        self.assertEqual(len(requests), 1)
        self.assertNotIn(key, str(requests[0].url))


class MemberTests(unittest.TestCase):
    key = sharing.SharingServiceTests.key
    payload = sharing.SharingServiceTests.payload
    setUp = sharing.SharingServiceTests.setUp
    call = sharing.SharingServiceTests.call

    def test_invites_versions_and_revocation(self):
        doc = self.call("create", self.payload, expected=201)
        ident = {"id": doc["id"]}
        roles = {role: self.call("invite", ident | {"name": role, "role": role}, expected=201)["token"]
                 for role in ("view", "comment", "edit")}
        comment = {"version": 1, "note": "Check this"}
        self.call("comment", comment, roles["view"], 403)
        self.call("comment", comment, roles["comment"], 201)
        self.assertEqual(self.call("read", key=roles["edit"])["comments"][0]["note"], "Check this")
        edit = {"version": 1, "body": "Updated"}
        self.call("update", edit, roles["comment"], 403)
        self.call("update", edit, roles["edit"])
        self.call("comment", comment, roles["comment"], 409)
        invites = self.call("members", ident)["items"]
        member = next(item["id"] for item in invites if item["role"] == "edit")
        self.call("remove", ident | {"member": member})
        self.call("read", key=roles["edit"], expected=404)
        self.assertEqual(self.call("read", key=roles["view"])["body"], "Updated")


class DeviceTests(unittest.TestCase):
    setUp = remote.WorkerTests.setUp
    tearDown = remote.WorkerTests.tearDown

    def test_phone_scope_and_revocation(self):
        device = "D"*43
        headers = {"Authorization": "Device "+device}
        def api(method, path, payload=None):
            return self.worker.route(method, "/phone/api/"+path, headers, payload)
        with self.assertRaises(remote.RemoteError):
            api("GET", "jobs")
        account = self.worker.accounts[self.owner]
        account["device_key_sha256"] = hashlib.sha256(device.encode()).hexdigest()
        data = {"model": remote.SPEC["model"], "prompt": "Test", "request_key": "phone-run-test"}
        for path, body in (("schedules", data), ("jobs", data | {"providers": ["github"]})):
            with self.assertRaises(remote.RemoteError):
                api("POST", path, body)
        job = api("POST", "jobs", data)
        self.assertTrue(self.worker.run_once())
        reply = api("GET", "jobs/"+job["id"])
        self.assertNotIn("spec", reply)
        self.assertIn("read-only findings", reply["result"])
        self.assertNotIn(remote.TOKEN, json.dumps(reply))
        del account["device_key_sha256"]
        with self.assertRaises(remote.RemoteError):
            api("GET", "jobs")

    def test_independent_device_key(self):
        config = remote.configuration()
        config["accounts"][0]["device_key_sha256"] = hashlib.sha256(remote.KEY.encode()).hexdigest()
        with self.assertRaises(remote.RemoteError):
            remote.validate_accounts(config)

    def test_pinned_scheduled_checks_end_when_review_needed(self):
        self.worker.accounts[self.owner]["allow_isolated_checks"] = True
        code = {"repository":"org/project", "branch":"main", "base_sha":"a"*40,
                "paths":["src.py"], "check": CHECKS[0]}
        watch = {"limit": 3, "stop":"limit", "carry":False, "match":""}
        spec = remote.SPEC | {"code":code, "providers":["github"], "watch":watch}
        for invalid in ({"limit":9}, {"carry":True}, {"stop":"change"}):
            with self.assertRaises(remote.RemoteError):
                self.worker.add_schedule(self.owner, spec | {"watch":watch | invalid}, "reject-invalid", 1000, 900)
        with self.assertRaises(remote.RemoteError):
            self.worker.add_schedule(self.owner, spec, "bad-interval", 1000, 300)
        item = self.worker.add_schedule(self.owner, spec, "approved-check", 1000, 900)
        async def build(*args, **kwargs):
            changes = [] if self.now == 1000 else [{"path":"src.py", "operation":"replace", "body":"x=2"}]
            return {"files":changes, "observed_zero_exit":True, "attempts":1, "final":"c"*64, "receipts":[]}
        with patch("remote_coding.read_sources", AsyncMock(return_value=({"src.py":"x=0"}, [{"path":"src.py"}]))), \
                patch("isolated_checks.run_copy", build):
            self.assertTrue(self.worker.run_once())
            self.assertTrue(self.worker.schedules(self.owner)[0]["enabled"])
            self.now += 900
            self.assertTrue(self.worker.run_once())
        row = self.worker.schedules(self.owner)[0]
        self.assertFalse(row["enabled"])
        self.assertEqual(row["watch"]["decision"], "review build")
        self.assertEqual(row["watch"]["attempts"], 2)
        with self.assertRaises(remote.RemoteError):
            self.worker.change_schedule(self.owner, item["id"], True)

    def test_worker_requires_separate_runtime_permission(self):
        code = {"repository": "org/project", "branch": "main", "base_sha": "a"*40,
                "paths": ["src.py"], "check": CHECKS[0]}
        spec = remote.SPEC | {"code": code, "providers": ["github"]}
        with self.assertRaises(remote.RemoteError):
            self.worker.submit(self.owner, spec, "check-disabled")
        self.worker.accounts[self.owner]["allow_isolated_checks"] = True
        job = self.worker.submit(self.owner, spec, "check-enabled")
        with patch("remote_coding.read_sources", AsyncMock(return_value=({"src.py": "x=0"}, [{"path":"src.py"}]))), \
                patch("isolated_checks.run_copy", AsyncMock(return_value={"files": [], "observed_zero_exit": False,
                     "attempts": 2, "final": "1"*64, "receipts": []})):
            self.assertTrue(self.worker.run_once())
        self.assertIn("No confirmed passing check", self.worker.detail(self.owner, job["id"])["result"])


class ExpansionBrowserTests(BrowserHarness):
    def test_phone_ui_runs_and_reads_a_job_without_exposing_worker_key(self):
        device = "z"*43
        config = remote.configuration()
        config["accounts"][0]["device_key_sha256"] = hashlib.sha256(device.encode()).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            worker = remote.Worker(Path(tmp)/"worker.db", config, inference=remote.fake_inference)
            server = ThreadingHTTPServer(("127.0.0.1", 0), remote.handler_for(worker))
            loop = threading.Thread(target=server.serve_forever, daemon=True)
            loop.start()
            page = self.context.new_page()
            page.set_default_timeout(5000)
            page.on("dialog", lambda dialog: dialog.accept())
            page.on("pageerror", lambda error:self.errors.append(str(error)))
            try:
                page.goto("http://127.0.0.1:"+str(server.server_port)+"/phone/")
                page.fill("#device", device)
                page.click("#connect")
                page.fill("#prompt", "Write a checklist")
                page.click("#start")
                page.locator("#phase", has_text="queued").wait_for()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    self.assertTrue(pool.submit(worker.run_once).result(timeout=5))
                page.click("#refresh")
                page.locator("#phase", has_text="completed").wait_for()
                page.click("#continue")
                self.assertIn("read-only findings", page.input_value("#prompt"))
                self.assertEqual(page.input_value("#device"), "")
                for value in (device, remote.KEY, remote.TOKEN, remote.PROVIDER_TOKEN):
                    self.assertNotIn(value, page.content())
                self.assertEqual(page.evaluate("localStorage.length+sessionStorage.length"), 0)
            finally:
                page.close()
                server.shutdown()
                loop.join()
                server.server_close()
                worker.db.close()

    def test_extension_recommendation_needs_a_click(self):
        p = self.page
        p.evaluate("""() => {
            uiState.capabilities.extensions = [{id:"ext1",name:"Example Finder",tools:1}];
            state.capabilities.extensions = uiState.capabilities.extensions;
            paintTurnOptions();
        }""")
        p.fill("#input", "Ask Example Finder for a report")
        self.assertEqual(p.evaluate("genOptions().extensions"), [])
        p.get_by_role("button", name="Use Example Finder for this message").click(timeout=4000)
        self.assertEqual(p.evaluate("genOptions().extensions"), ["ext1"])

    def test_chat_sort_and_pins_and_build_selectors(self):
        p = self.page
        p.evaluate("""() => {
            state.chats = [{id:"1",title:"Z",pinned:true,updated:1},{id:"2",title:"B",updated:3},{id:"3",title:"A",updated:2}];
            paintHistory();
        }""")
        rows = p.locator("#history .chat-row > button:first-child")
        self.assertEqual(rows.all_text_contents(), ["Z", "B", "A"])
        p.select_option("#sort-chats", "title")
        self.assertEqual(rows.all_text_contents(), ["Z", "A", "B"])
        self.assertEqual(p.locator("#build-check option").all_text_contents(), list(CHECKS))
        self.assertEqual(p.locator("#remote-check option").all_text_contents()[1:], list(CHECKS))
