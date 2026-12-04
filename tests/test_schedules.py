import plistlib
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from chat import ChatError
from schedules import (LABEL, ScheduleError, Schedules, background_installed,
                       install_background, uninstall_background, validate_schedule)
from workspace import WorkspaceStore


NOW = 1_700_000_000
WHEN = datetime.fromtimestamp(NOW, timezone.utc).isoformat()


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.schedules = Schedules(self.store)
        self.addCleanup(self.store.db.close)
        self.clock = patch("schedules.time.time", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def add(self, owner="alice", interval=300):
        return self.schedules.add(owner, "Daily research", "Read the selected sources.",
                                  "model", ["gmail"], False, WHEN, interval)

    def test_preview_normalizes_exact_time_without_scheduling(self):
        value = validate_schedule("alice", "  Report  ", "  Read sources  ", "model", (), True,
                                  "2023-11-15T03:43:20+05:30", 3600)
        self.assertEqual(value["next_due"], NOW)
        self.assertEqual(value["when"], "2023-11-15T03:43:20+05:30")
        self.assertEqual(value["title"], "Report")
        self.assertEqual(value["prompt"], "Read sources")
        self.assertEqual(value["providers"], [])
        self.assertTrue(value["web"])
        self.assertEqual(self.schedules.list("alice"), [])

    def test_invalid_permissions_types_and_dates_fail_before_insert(self):
        base = dict(owner="alice", title="Title", prompt="Read", model="model", providers=[],
                    web=False, when=WHEN, interval_seconds=0)
        invalid = [
            ("providers", [{}]), ("providers", [["gmail"]]), ("providers", ["gmail", "gmail"]),
            ("providers", "all"), ("providers", ["execution"]), ("providers", [None]),
            ("web", 1), ("web", None), ("interval_seconds", True), ("interval_seconds", "300"),
            ("interval_seconds", 299), ("interval_seconds", -1), ("interval_seconds", 366*86400+1),
            ("when", {}), ("when", "2023-11-14T22:13:20"), ("when", "2000-01-01T00:00:00Z"),
            ("when", "9999-01-01T00:00:00Z"), ("title", []), ("model", {}), ("owner", ""),
        ]
        for key, value in invalid:
            with self.subTest(key=key, value=value), self.assertRaises(ScheduleError):
                self.schedules.add(**{**base, key: value})
        self.assertEqual(self.schedules.list("alice"), [])

    def test_claim_is_single_and_owner_scoped(self):
        ident = self.add()
        other = self.add("bob")
        self.assertIsNone(self.schedules.claim("alice", NOW-1))
        job = self.schedules.claim("alice", NOW)
        self.assertEqual((job["id"], job["state"], job["last_run"]), (ident, "running", NOW))
        self.assertIsNone(self.schedules.claim("alice", NOW+100))
        self.assertEqual(self.schedules.claim("bob", NOW)["id"], other)
        with self.assertRaises(ScheduleError):
            self.schedules.update("bob", ident, enabled=False)
        with self.assertRaises(ScheduleError):
            self.schedules.finish("bob", ident, None)
        with self.assertRaises(ScheduleError):
            self.schedules.update("alice", ident, delete=True)

    def test_recurrence_stays_aligned_and_skips_missed_intervals(self):
        ident = self.add()
        self.schedules.claim("alice", NOW)
        self.schedules.finish("alice", ident, None, now=NOW+910)
        row = self.schedules.list("alice")[0]
        self.assertEqual((row["state"], row["enabled"], row["next_due"]), ("queued", 1, NOW+1200))
        self.assertIsNone(self.schedules.claim("alice", NOW+1199))
        self.assertEqual(self.schedules.claim("alice", NOW+1200)["id"], ident)

    def test_one_time_and_failed_runs_do_not_retry(self):
        once = self.add(interval=0)
        self.schedules.claim("alice", NOW)
        self.schedules.finish("alice", once, None, now=NOW)
        self.assertEqual(self.schedules.list("alice")[0]["state"], "complete")
        self.assertIsNone(self.schedules.claim("alice", NOW+1000))
        repeated = self.add()
        self.schedules.claim("alice", NOW)
        self.schedules.finish("alice", repeated, None, "Usage limit", now=NOW)
        row = next(r for r in self.schedules.list("alice") if r["id"] == repeated)
        self.assertEqual((row["state"], row["enabled"], row["last_error"]), ("failed", 0, "Usage limit"))
        self.assertIsNone(self.schedules.claim("alice", NOW+10000))

    def test_interrupted_run_retains_partial_chat_and_requires_explicit_enable(self):
        ident = self.add()
        other = self.add("bob")
        self.schedules.claim("alice", NOW)
        self.schedules.claim("bob", NOW)
        chat_id = self.store.create("alice")
        wrong_chat = self.store.create("bob")
        with self.assertRaises(ChatError):
            self.schedules.attach_result("alice", ident, wrong_chat)
        self.schedules.attach_result("alice", ident, chat_id)
        self.schedules.recover("alice")
        row = self.schedules.list("alice")[0]
        self.assertEqual((row["state"], row["enabled"], row["chat_id"]), ("interrupted", 0, chat_id))
        self.assertEqual(self.schedules.list("bob")[0]["state"], "running")
        self.assertIsNone(self.schedules.claim("alice", NOW+300))
        self.schedules.update("alice", ident, enabled=True)
        self.assertEqual(self.schedules.claim("alice", NOW+300)["id"], ident)
        with self.assertRaises(ChatError):
            self.schedules.finish("alice", ident, wrong_chat, now=NOW+300)
        self.assertEqual(self.schedules.list("bob")[0]["id"], other)

    def test_schedule_changes_require_real_boolean_actions(self):
        ident = self.add()
        for enabled, delete in [(None, "false"), (1, False), (False, True), (None, False)]:
            with self.subTest(enabled=enabled, delete=delete), self.assertRaises(ScheduleError):
                self.schedules.update("alice", ident, enabled=enabled, delete=delete)
        for invalid in (float("nan"), float("inf"), True, "0"):
            with self.subTest(now=invalid), self.assertRaises(ScheduleError):
                self.schedules.claim("alice", now=invalid)


class LaunchAgentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / (LABEL+".plist")
        for item in (patch("schedules.sys.platform", "darwin"),
                     patch("schedules.launch_agent_path", return_value=self.path)):
            item.start()
            self.addCleanup(item.stop)

    def result(self, code=0):
        return subprocess.CompletedProcess([], code, b"", b"")

    def test_stale_temp_does_not_block_install_and_arguments_are_fixed(self):
        stale = self.path.with_suffix(".tmp")
        stale.write_text("old interrupted install")
        with patch("schedules._launchctl", side_effect=[self.result(1), self.result()]) as launch:
            self.assertTrue(install_background(self.root/"app.py"))
        document = plistlib.loads(self.path.read_bytes())
        self.assertEqual(document["Label"], LABEL)
        self.assertEqual(document["StartInterval"], 60)
        self.assertEqual(document["ProgramArguments"][-2:], [str(self.root/"app.py"), "--background-once"])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(stale.read_text(), "old interrupted install")
        self.assertEqual(list(self.root.glob(".april-agent-*.tmp")), [])
        self.assertEqual([c.args[0] for c in launch.call_args_list], ["print", "bootstrap"])
        self.assertTrue(background_installed())

    def test_failed_first_bootstrap_removes_installed_marker(self):
        with patch("schedules._launchctl", side_effect=[self.result(1), self.result(5), self.result(0)]):
            with self.assertRaises(ScheduleError):
                install_background(self.root/"app.py")
        self.assertFalse(self.path.exists())
        self.assertFalse(background_installed())
        self.assertEqual(list(self.root.glob(".april-agent-*.tmp")), [])

    def test_failed_replacement_restores_existing_agent(self):
        old = plistlib.dumps({"Label": LABEL, "ProgramArguments": ["/old/april", "--background-once"]})
        self.path.write_bytes(old)
        results = [self.result(0), self.result(0), self.result(5), self.result(0), self.result(0)]
        with patch("schedules._launchctl", side_effect=results) as launch:
            with self.assertRaises(ScheduleError):
                install_background(self.root/"app.py")
        self.assertEqual(self.path.read_bytes(), old)
        self.assertEqual([c.args[0] for c in launch.call_args_list], ["print", "bootout", "bootstrap", "bootout", "bootstrap"])

    def test_stop_failure_preserves_enabled_agent_and_reports_failure(self):
        self.path.write_bytes(plistlib.dumps({"Label": LABEL}))
        with patch("schedules._launchctl", side_effect=[self.result(5), self.result(0)]):
            with self.assertRaisesRegex(ScheduleError, "remains enabled"):
                uninstall_background()
        self.assertTrue(background_installed())

    def test_symlink_never_counts_as_installed_or_gets_overwritten(self):
        other = self.root/"other.plist"
        other.write_bytes(b"untouched")
        self.path.symlink_to(other)
        self.assertFalse(background_installed())
        with patch("schedules._launchctl") as launch:
            with self.assertRaises(ScheduleError):
                install_background(self.root/"app.py")
            with self.assertRaises(ScheduleError):
                uninstall_background()
            launch.assert_not_called()
        self.assertEqual(other.read_bytes(), b"untouched")
