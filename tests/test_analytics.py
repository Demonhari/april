"""Offline Python-analysis policy, protocol and native authorization tests.

The entry tests execute only fixed test fixtures to verify kernel behavior;
they do not claim Docker isolation. Real isolation has a separate opt-in suite.
"""
import asyncio
import base64
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import container_analytics as analytics
from analytics_capabilities import AnalyticsCapabilitiesMixin
from chat import ChatError
from dataset_analysis import DatasetSession, load_dataset


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("april_test_analytics_entry", ROOT / "scripts" / "analytics_container_entry.py")
ENTRY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ENTRY)


def options(args, name):
    return [item.split("=", 1)[1] if item.startswith(name + "=") else args[index + 1]
            for index, item in enumerate(args) if item == name or item.startswith(name + "=")]


def runtime():
    return {"docker": "/installed/docker", "endpoint": "unix:///protected/docker.sock", "image_id": "sha256:" + "a" * 64}


def receipt(**changes):
    value = {"id": "a" * 32, "kind": "result", "status": "complete", "stdout": "4\n", "stderr": "",
             "stdout_truncated": False, "stderr_truncated": False, "error": "", "artifacts": [], "artifacts_truncated": False}
    return {**value, **changes}


def bare_session():
    session = analytics.AnalyticsSession.__new__(analytics.AnalyticsSession)
    session.owner = "owner"; session.chat_id = "chat1"; session.id = "a" * 48
    session.started = time.monotonic(); session.cells = []; session.artifacts = {}; session.datasets = []; session.versions = {}
    session._closed = threading.Event(); session._cell_lock = threading.Lock(); session._rpc_lock = threading.Lock()
    session._replies = queue.Queue(maxsize=2)
    session.close = Mock(side_effect=session._closed.set)
    return session


class AnalyticsPolicyTests(unittest.TestCase):
    def test_source_is_utf8_bounded_and_never_evaluated_by_host(self):
        self.assertEqual(analytics.validate_code("print(2+2)"), "print(2+2)")
        for value in (None, [], "", " ", "x\0y", "a" * 16001, "é" * 8001, "\ud800"):
            with self.subTest(value=repr(value)[:30]), self.assertRaises(analytics.AnalyticsError):
                analytics.validate_code(value)
        self.assertNotIn("exec(", (ROOT / "container_analytics.py").read_text())
        self.assertNotIn("eval(", (ROOT / "analytics_capabilities.py").read_text())

    def test_runtime_arguments_pin_image_local_engine_and_every_isolation_limit(self):
        args = analytics._docker_args(runtime(), "april-analytics-" + "b" * 32, "/private/session")
        for name, expected in (("--network", "none"), ("--memory", "1g"), ("--memory-swap", "1g"),
                               ("--cpus", "2"), ("--pids-limit", "64"), ("--user", "1000:1000"),
                               ("--pull", "never"), ("--log-driver", "none"), ("--cgroupns", "private")):
            self.assertEqual(options(args, name), [expected])
        self.assertIn("--read-only", args); self.assertIn("--rm", args)
        self.assertNotIn("--init", args)
        self.assertEqual(options(args, "--cap-drop"), ["ALL"])
        self.assertIn("no-new-privileges", options(args, "--security-opt"))
        self.assertEqual(options(args, "--config"), ["/private/session/docker-empty-config"])
        self.assertEqual(args[-1], runtime()["image_id"])
        for forbidden in ("--mount", "--volume", "-v", "--publish", "--privileged", "--env-file"):
            self.assertNotIn(forbidden, args)
        self.assertTrue(all("SECRET" not in value and "TOKEN" not in value for value in options(args, "--env")))
        for field, value in (("endpoint", "tcp://localhost:2375"), ("image_id", "python:latest")):
            with self.subTest(field=field), self.assertRaises(analytics.AnalyticsError):
                analytics._docker_args({**runtime(), field: value}, "april-analytics-" + "b" * 32, "/private/session")

    def test_seccomp_denies_network_bypasses_namespace_escape_and_supervisor_signals(self):
        policy = json.loads((ROOT / "scripts/analytics_seccomp.json").read_text())
        self.assertEqual(policy["defaultAction"], "SCMP_ACT_ERRNO")
        allowed = {name for rule in policy["syscalls"] if rule["action"] == "SCMP_ACT_ALLOW" for name in rule["names"]}
        for name in ("socketcall", "io_uring_setup", "io_uring_enter", "io_uring_register", "ptrace", "process_vm_writev",
                     "mount", "setns", "unshare", "kill", "tgkill", "pidfd_send_signal", "rt_sigqueueinfo", "rt_tgsigqueueinfo"):
            self.assertNotIn(name, allowed)
        socket_rules = [rule for rule in policy["syscalls"] if "socket" in rule["names"]]
        self.assertEqual(len(socket_rules), 1)
        self.assertEqual(socket_rules[0]["args"], [{"index": 0, "value": 1, "op": "SCMP_CMP_EQ"}])
        clone_rules = [rule for rule in policy["syscalls"] if rule["names"] == ["clone"]]
        self.assertTrue(clone_rules)
        self.assertTrue(all(rule["args"] and rule["args"][0]["op"] == "SCMP_CMP_MASKED_EQ" for rule in clone_rules))
        self.assertIn("prctl(4, 0, 0, 0, 0)", (ROOT / "scripts/analytics_container_entry.py").read_text())

    def test_missing_runtime_is_unavailable_and_never_installs_or_downloads(self):
        with patch.object(analytics, "_support_cache", (0.0, None)), \
             patch.object(analytics, "_runtime", side_effect=analytics.AnalyticsError("Explicit setup required")), \
             patch.object(analytics, "_setup") as setup, patch.object(analytics.subprocess, "Popen") as popen:
            self.assertFalse(analytics.analytics_support()["available"])
            self.assertEqual(analytics.analytics_support()["reason"], "Explicit setup required")
            setup.assert_not_called(); popen.assert_not_called()

    def test_image_is_checked_for_protected_assets_nonroot_entry_and_no_mount_declarations(self):
        image = {"Id": runtime()["image_id"], "Os": "linux", "Config": {"User": "1000:1000",
            "Entrypoint": ["/usr/local/bin/python3", "-I", "/opt/april/analytics_container_entry.py"],
            "Labels": {analytics.IMAGE_LABEL: "1", "org.april.analytics.assets-sha256": "b" * 64}}}
        with patch.object(analytics, "_assets_hash", return_value="b" * 64), patch.object(analytics, "_run_json", return_value=[image]):
            self.assertEqual(analytics._inspect_image(runtime()), runtime()["image_id"])
        for key, value in (("User", "0:0"), ("Entrypoint", ["/bin/sh"]), ("Volumes", {"/host": {}}), ("ExposedPorts", {"80/tcp": {}}), ("Cmd", ["--worker"])):
            bad = copy.deepcopy(image); bad["Config"][key] = value
            with self.subTest(field=key), patch.object(analytics, "_assets_hash", return_value="b" * 64), \
                 patch.object(analytics, "_run_json", return_value=[bad]), self.assertRaises(analytics.AnalyticsError):
                analytics._inspect_image(runtime())

    def test_dataset_payload_is_complete_immutable_and_has_two_provenance_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data.csv"; path.write_text("id,value\n001,10\n002,20\n")
            dataset = load_dataset(path); path.write_text("changed")
            manifest, payload = analytics.prepare_datasets({dataset.id: dataset})
            self.assertEqual(payload[0]["rows"], [["001", "10"], ["002", "20"]])
            self.assertEqual(manifest[0]["source_sha256"], dataset.sha256)
            self.assertEqual(manifest[0]["snapshot_sha256"], hashlib.sha256(analytics._json_bytes(payload[0])).hexdigest())
            payload[0]["rows"][0][0] = "mutated"
            self.assertEqual(dataset.rows[0][0], "001")
            with patch.object(analytics, "MAX_INPUT_BYTES", 2), self.assertRaises(analytics.AnalyticsError):
                analytics.prepare_datasets({dataset.id: dataset})

    def test_no_dataset_or_code_is_sent_when_engine_policy_verification_fails(self):
        with patch.object(analytics, "_runtime", return_value=runtime()), \
             patch.object(analytics, "_verify_container", side_effect=analytics.AnalyticsError("Isolation unavailable")), \
             patch.object(analytics, "_remove_container"), patch.object(analytics.subprocess, "Popen"), \
             patch.object(analytics.AnalyticsSession, "_read"), \
             patch.object(analytics.AnalyticsSession, "_receive", return_value={"kind": "ready", "policy": analytics.POLICY}), \
             patch.object(analytics.AnalyticsSession, "_rpc") as rpc:
            with self.assertRaisesRegex(analytics.AnalyticsError, "Isolation unavailable"):
                analytics.AnalyticsSession("owner", "chat1", {})
            rpc.assert_not_called()

    def test_actual_container_settings_are_independently_verified(self):
        profile = json.loads((ROOT / "scripts/analytics_seccomp.json").read_text())
        host = {"NetworkMode": "none", "ReadonlyRootfs": True, "Privileged": False, "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges", "seccomp=" + json.dumps(profile)], "Memory": 1073741824, "MemorySwap": 1073741824,
                "NanoCpus": 2000000000, "PidsLimit": 64, "IpcMode": "private", "CgroupnsMode": "private",
                "LogConfig": {"Type": "none"}, "Tmpfs": {"/tmp": "rw,noexec,nosuid,nodev,size=128m,mode=700,uid=1000,gid=1000"},
                "Ulimits": [{"Name": name, "Soft": value, "Hard": value} for name, value in
                            (("nofile", 128), ("fsize", 16777216), ("core", 0), ("cpu", 120))]}
        row = {"Image": runtime()["image_id"], "Config": {"User": "1000:1000"}, "State": {"Running": True}, "HostConfig": host, "Mounts": []}
        with patch.object(analytics, "_run_json", return_value=[row]):
            analytics._verify_container(runtime(), "april-analytics-" + "a" * 32)
        for key, value in (("NetworkMode", "host"), ("Memory", 0), ("MemorySwap", -1), ("NanoCpus", 0),
                           ("Binds", ["/home:/host"]), ("CapAdd", ["SYS_ADMIN"]), ("ReadonlyRootfs", False),
                           ("SecurityOpt", ["no-new-privileges", "seccomp=unconfined"]),
                           ("SecurityOpt", ["no-new-privileges", "seccomp={}"]), ("Init", True),
                           ("Tmpfs", {"/tmp": "rw,exec,nosuid,nodev,size=128m,mode=700,uid=1000,gid=1000"}),
                           ("Ulimits", []), ("PidMode", "host"), ("CgroupnsMode", "host")):
            altered = copy.deepcopy(row); altered["HostConfig"][key] = value
            with self.subTest(field=key), patch.object(analytics, "_run_json", return_value=[altered]), self.assertRaises(analytics.AnalyticsError):
                analytics._verify_container(runtime(), "april-analytics-" + "a" * 32)


class AnalyticsProtocolTests(unittest.TestCase):
    def test_validated_receipts_bind_exact_source_and_preserve_state_across_calls(self):
        session = bare_session(); session._rpc = Mock(return_value=receipt())
        first = session.run("x=2\nprint(x+x)"); second = session.run("print(x+x)")
        self.assertEqual((first["cell"], second["cell"]), (1, 2))
        self.assertEqual(first["code_sha256"], hashlib.sha256(b"x=2\nprint(x+x)").hexdigest())
        self.assertEqual(session.cells[0]["code"], "x=2\nprint(x+x)")
        self.assertEqual(session._rpc.call_args.args[0], {"kind": "run", "code": "print(x+x)"})

    def test_malformed_or_excessive_worker_receipts_stop_kernel(self):
        for change in ({"stdout": "x" * 32769}, {"stderr": []}, {"stdout_truncated": 1}, {"status": "guessed"},
                       {"artifacts": [{"name": "../../secret.txt", "bytes": 1, "sha256": "a" * 64}]},
                       {"artifacts": [{"name": "evil.html", "bytes": 1, "sha256": "a" * 64}]},
                       {"error": "\ud800"}):
            session = bare_session(); session._rpc = Mock(return_value=receipt(**change))
            with self.subTest(change=str(change)[:80]), self.assertRaises(analytics.AnalyticsError):
                session.run("print(4)")
            self.assertTrue(session._closed.is_set()); self.assertFalse(session.cells)

    def test_artifacts_have_opaque_ids_and_retrieval_checks_size_and_digest(self):
        session = bare_session(); data = b"x,y\n1,2\n"
        metadata = {"name": "result.csv", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        session._rpc = Mock(return_value=receipt(artifacts=[metadata]))
        result = session.run("print(4)"); ident = result["artifacts"][0]["artifact_id"]
        self.assertRegex(ident, r"^[a-f0-9]{32}$")
        session._rpc.return_value = {"id": "a" * 32, "kind": "artifact", "data": base64.b64encode(data).decode()}
        self.assertEqual(session.artifact(ident), (metadata, data))
        session._rpc.return_value["data"] = base64.b64encode(b"changed").decode()
        with self.assertRaisesRegex(analytics.AnalyticsError, "did not match"):
            session.artifact(ident)
        self.assertTrue(session._closed.is_set())

    def test_timeout_and_cancellation_close_kernel_without_retry(self):
        session = bare_session()
        with self.assertRaisesRegex(analytics.AnalyticsError, "time limit"):
            session._receive(0.01)
        self.assertTrue(session._closed.is_set())
        session = bare_session()
        def cancelled():
            raise asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            session._receive(1, cancelled)
        self.assertTrue(session._closed.is_set())

    def test_wrong_request_identity_and_direct_protocol_output_stop_kernel(self):
        session = bare_session(); session._process = SimpleNamespace(stdin=io.BytesIO())
        session._replies.put({"id": "foreign", "kind": "result"})
        with self.assertRaisesRegex(analytics.AnalyticsError, "request binding"):
            session._rpc({"kind": "run", "code": "print(4)"})
        session = bare_session(); session._process = SimpleNamespace(stdout=io.BytesIO(b"ordinary unframed output\n"))
        session._read(); self.assertTrue(session._closed.is_set())


class AnalyticsEntryTests(unittest.TestCase):
    def test_supervisor_reaps_orphans_and_cannot_wait_beyond_namespace_deadline(self):
        process = SimpleNamespace(pid=10, returncode=None)
        with patch.object(ENTRY.os, "waitpid", side_effect=[(11, 0), (10, 0)]):
            self.assertEqual(ENTRY.supervise(process), 0)
        with patch.object(ENTRY.os, "waitpid", return_value=(0, 0)), \
             patch.object(ENTRY.time, "monotonic", side_effect=[0, 901]):
            self.assertEqual(ENTRY.supervise(process), 124)

    def test_direct_entry_cannot_bypass_kernel_policy(self):
        for args in ([], ["--worker"], ["--probe"]):
            with self.subTest(args=args), patch.object(ENTRY, "verify_runtime", side_effect=RuntimeError("Isolation missing")), \
                 patch.object(ENTRY, "worker") as worker, patch.object(ENTRY.subprocess, "Popen") as process:
                with self.assertRaisesRegex(RuntimeError, "Isolation missing"):
                    ENTRY.main(args)
                worker.assert_not_called(); process.assert_not_called()

    def test_bounded_unicode_output_does_not_split_characters_or_grow(self):
        stream = ENTRY.BoundedText(); stream.write("é" * 40000); stream.write("ignored")
        self.assertLessEqual(len(stream.value().encode("utf-8")), 32768)
        self.assertTrue(stream.truncated)
        self.assertEqual(stream.byte_count, len(stream.value().encode()))

    def test_regular_artifacts_only_no_symlinks_hardlinks_fifo_or_executable_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root / "ok.csv").write_bytes(b"a,b\n1,2\n")
            (root / "alias.txt").symlink_to(root / "ok.csv")
            os.mkfifo(root / "pipe.txt")
            (root / "evil.html").write_text("<script>bad()</script>")
            self.assertEqual(ENTRY._read_artifact("ok.csv", root), b"a,b\n1,2\n")
            for name in ("alias.txt", "pipe.txt", "evil.html", "../ok.csv", "/etc/passwd"):
                with self.subTest(name=name), self.assertRaises((OSError, ValueError)):
                    ENTRY._read_artifact(name, root)
            rows, truncated = ENTRY.inventory(root)
            self.assertEqual([item["name"] for item in rows], ["ok.csv"]); self.assertTrue(truncated)
            os.link(root / "ok.csv", root / "hard.csv")
            with self.assertRaises(ValueError):
                ENTRY._read_artifact("hard.csv", root)

    @unittest.skipUnless(all(importlib.util.find_spec(name) for name in ("pandas", "numpy", "matplotlib", "scipy")), "Scientific libraries are optional on the host")
    def test_real_python_state_pandas_error_output_and_matplotlib_artifacts(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(ENTRY, "OUTPUT_DIR", Path(directory)):
            original_inventory = ENTRY.inventory
            with patch.object(ENTRY, "inventory", side_effect=lambda: original_inventory(Path(directory))):
                scope, versions = ENTRY.initialize([{"id": "selected", "columns": ["id", "amount"], "rows": [["001", "10"], ["002", "20"]]}])
                self.assertIn("numpy", versions); self.assertEqual(scope["df"]["id"].tolist(), ["001", "002"])
                result = ENTRY.execute_cell("total=pd.to_numeric(df['amount']).sum(); print(int(total))", scope, 1)
                self.assertEqual(result["stdout"], "30\n"); self.assertEqual(result["status"], "complete")
                result = ENTRY.execute_cell("print(int(total*2)); partially_set=42; raise ValueError('fixture failure')", scope, 2)
                self.assertEqual(result["stdout"], "60\n"); self.assertEqual(result["status"], "failed")
                self.assertIn("fixture failure", result["error"]); self.assertEqual(scope["partially_set"], 42)
                result = ENTRY.execute_cell("plt.plot([1,2],[3,5]); df.to_csv(OUTPUT_DIR+'/table.csv',index=False)", scope, 3)
                self.assertEqual(result["status"], "complete")
                self.assertEqual({row["name"] for row in result["artifacts"]}, {"plot-03-01.png", "table.csv"})
                from PIL import Image
                with Image.open(Path(directory) / "plot-03-01.png") as image:
                    image.verify()


class FakeApp(AnalyticsCapabilitiesMixin):
    def __init__(self):
        self._init_analytics(); self.owner = "owner"; self._datasets = DatasetSession()
        self._confirm_native = Mock(return_value=True); self._save_bytes = Mock(return_value=True)
        self._pick = Mock(return_value=None); self.store = Mock()

    def _require(self):
        if not self.owner:
            raise ChatError("Sign in first")
        return self.owner

    def _chat_store(self, owner, chat_id):
        if owner != self.owner or chat_id != "chat1":
            raise ChatError("Wrong conversation")
        return self.store

    def _action(self, function):
        try:
            return {"value": function()}
        except ChatError as exc:
            return {"error": str(exc)}


class AnalyticsAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.app = FakeApp(); self.session = bare_session(); self.session.run = Mock(return_value={"status": "complete"})
        self.app._analytics = self.session

    def test_turn_selection_requires_exact_current_account_chat_and_session(self):
        self.assertIsNone(self.app._analytics_for_turn("owner", "chat1", ""))
        self.assertEqual(self.app._analytics_for_turn("owner", "chat1", self.session.id), self.session.id)
        for owner, chat, ident in (("other", "chat1", self.session.id), ("owner", "chat2", self.session.id), ("owner", "chat1", "b" * 48)):
            with self.subTest(owner=owner, chat=chat), self.assertRaises(ChatError):
                self.app._analytics_for_turn(owner, chat, ident)

    def test_every_cell_has_exact_native_review_and_declining_runs_nothing(self):
        code = "value = 1 + 2\nprint(value)"
        self.app._confirm_native.return_value = False
        denied = self.app.run_analytics("chat1", self.session.id, code)
        self.assertIn("did not approve", denied["value"]["error"]); self.session.run.assert_not_called()
        self.app._confirm_native.return_value = True
        accepted = self.app.run_analytics("chat1", self.session.id, code)
        self.assertEqual(accepted["value"]["status"], "complete")
        self.assertIn(code, self.app._confirm_native.call_args.args[1])
        self.assertIn(hashlib.sha256(code.encode()).hexdigest(), self.app._confirm_native.call_args.args[1])
        self.assertEqual(self.session.run.call_args.args[0], code)

    def test_account_switch_during_native_review_discards_approval(self):
        def change(*args):
            self.app.owner = "other"; return True
        self.app._confirm_native.side_effect = change
        self.assertIn("error", self.app.run_analytics("chat1", self.session.id, "print(1)"))
        self.session.run.assert_not_called()

    def test_model_dispatch_is_selected_reviewed_and_has_no_path_or_export_tool(self):
        call = {"name": "analytics.run", "arguments": json.dumps({"code": "print(4)"})}
        result = self.app._dispatch_analytics_tool("owner", "chat1", self.session.id, call, lambda: None)
        self.assertEqual(result, {"status": "complete"}); self.app._confirm_native.assert_called_once()
        self.session.run.reset_mock()
        self.assertIn("error", self.app._dispatch_analytics_tool("owner", "chat1", None, call))
        self.assertIn("error", self.app._dispatch_analytics_tool("owner", "chat1", self.session.id,
            {"name": "run", "arguments": json.dumps({"code": "print(1)", "path": "/private/data"})}))
        self.assertIn("error", self.app._dispatch_analytics_tool("owner", "chat1", self.session.id,
            {"name": "export", "arguments": "{}"}))
        self.session.run.assert_not_called()

    def test_export_requires_native_chosen_path_and_rechecks_account(self):
        self.session.artifact = Mock(return_value=({"name": "result.csv", "sha256": "a" * 64}, b"result"))
        self.assertFalse(self.app.export_analytics_artifact("chat1", self.session.id, "artifact")["value"])
        self.app._save_bytes.assert_not_called()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chosen.csv"; self.app._pick.return_value = path
            result = self.app.export_analytics_artifact("chat1", self.session.id, "artifact")
            self.assertTrue(result["value"]["saved"]); self.app._save_bytes.assert_called_once_with(path, b"result")
            self.app._save_bytes.reset_mock()
            def change(*args, **kwargs):
                self.app.owner = "other"; return path
            self.app._pick.side_effect = change
            self.assertIn("error", self.app.export_analytics_artifact("chat1", self.session.id, "artifact"))
            self.app._save_bytes.assert_not_called()

    def test_stop_needs_no_action_lock_and_cannot_close_another_session(self):
        self.app._action = Mock(side_effect=AssertionError("Stop cannot acquire the action lock"))
        self.assertIn("error", self.app.close_analytics("chat2", self.session.id))
        self.session.close.assert_not_called()
        self.assertEqual(self.app.close_analytics("chat1", self.session.id), {"value": True})
        self.session.close.assert_called_once(); self.assertIsNone(self.app._analytics)


if __name__ == "__main__":
    unittest.main()
