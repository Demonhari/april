"""Offline regression checks for the unregistered developer-mode primitives."""

# Keep the documented test entry point standard-library-only.
# ruff: noqa: PT009, PT027
from __future__ import annotations

import json
import math
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from services.developer.common import (
    MAX_FILE_BYTES,
    DeveloperError,
    digest,
    private_dir,
    read_text,
    redact,
    safe_relative,
    write_new,
)
from services.developer.process import Outcome, run_process
from services.developer.store import Store


class TemporaryCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="april-developer-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()


class FilesystemTests(TemporaryCase):
    def test_digest_is_stable_for_key_order(self) -> None:
        self.assertEqual(digest({"b": 2, "a": 1}), digest({"a": 1, "b": 2}))
        self.assertNotEqual(digest({"a": 1}), digest({"a": 2}))

    def test_private_directory_permissions(self) -> None:
        root = private_dir(self.root / "state")
        self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)

    def test_private_directory_rejects_final_symlink(self) -> None:
        link = self.root / "link"
        link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(DeveloperError):
            private_dir(link)

    def test_private_directory_rejects_home_and_root(self) -> None:
        # Even a regression must never change permissions on real system directories.
        with patch("os.fchmod"), patch.object(Path, "chmod"):
            with self.assertRaises(DeveloperError):
                private_dir(Path("/"))
            with self.assertRaises(DeveloperError):
                private_dir(Path.home())

    def test_valid_relative_path(self) -> None:
        self.assertEqual(safe_relative("frontend/src/App.tsx"), "frontend/src/App.tsx")

    def test_traversal_and_invalid_paths(self) -> None:
        for path in (
            "",
            ".",
            "..",
            "../escape",
            "a/../b",
            "/etc/passwd",
            "a//b",
            "a/./b",
            "a\\b",
            "a\nb",
            "a/",
            "a\x7fb",
            "x" * 513,
        ):
            with self.subTest(path=repr(path)), self.assertRaises(DeveloperError):
                safe_relative(path)

    def test_sensitive_categories(self) -> None:
        for path in (
            ".env",
            ".env.example",
            "x/.env.local",
            ".git/config",
            ".SSH/config",
            "key.pem",
            "database.sqlite3",
            "a/token.json",
            "credentials.json",
            "dist/output.js",
            "node_modules/pkg/index.js",
        ):
            with self.subTest(path=path), self.assertRaises(DeveloperError):
                safe_relative(path)

    def test_text_round_trip_and_private_file(self) -> None:
        write_new(self.root, "frontend/index.txt", "Hello\nவணக்கம்\n")
        self.assertEqual(read_text(self.root, "frontend/index.txt"), "Hello\nவணக்கம்\n")
        self.assertEqual(stat.S_IMODE((self.root / "frontend/index.txt").stat().st_mode), 0o600)

    def test_write_does_not_overwrite(self) -> None:
        write_new(self.root, "hello.txt", "original")
        with self.assertRaises(FileExistsError):
            write_new(self.root, "hello.txt", "replacement")
        self.assertEqual((self.root / "hello.txt").read_text(), "original")

    def test_read_rejects_file_symlink(self) -> None:
        (self.root / "original.txt").write_text("private")
        (self.root / "link.txt").symlink_to(self.root / "original.txt")
        with self.assertRaises(OSError):
            read_text(self.root, "link.txt")

    def test_read_rejects_directory_symlink(self) -> None:
        directory = self.root / "source"
        directory.mkdir()
        (directory / "file.txt").write_text("private")
        (self.root / "link").symlink_to(directory, target_is_directory=True)
        with self.assertRaises(OSError):
            read_text(self.root, "link/file.txt")

    def test_read_rejects_hardlink(self) -> None:
        (self.root / "source.txt").write_text("private")
        os.link(self.root / "source.txt", self.root / "hard.txt")
        with self.assertRaises(DeveloperError):
            read_text(self.root, "hard.txt")

    def test_write_rejects_symlink_parent(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (self.root / "link").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(OSError):
            write_new(self.root, "link/new.txt", "not written")
        self.assertFalse((outside / "new.txt").exists())

    def test_read_size_limit(self) -> None:
        (self.root / "large.txt").write_bytes(b"x" * (MAX_FILE_BYTES + 1))
        with self.assertRaises(DeveloperError):
            read_text(self.root, "large.txt")

    def test_write_size_limit(self) -> None:
        with self.assertRaises(DeveloperError):
            write_new(self.root, "large.txt", "x" * (MAX_FILE_BYTES + 1))
        self.assertFalse((self.root / "large.txt").exists())

    def test_read_rejects_binary_and_invalid_utf8(self) -> None:
        (self.root / "binary.txt").write_bytes(b"bad\x00text")
        with self.assertRaises(DeveloperError):
            read_text(self.root, "binary.txt")
        (self.root / "invalid.txt").write_bytes(b"\xff")
        with self.assertRaises(UnicodeError):
            read_text(self.root, "invalid.txt")

    def test_possible_secrets_are_rejected(self) -> None:
        value = "-----BEGIN PRIVATE KEY-----\nSAMPLE ONLY\n"
        (self.root / "source.txt").write_text(value)
        with self.assertRaises(DeveloperError):
            read_text(self.root, "source.txt")
        with self.assertRaises(DeveloperError):
            write_new(self.root, "output.txt", value)

    def test_redaction(self) -> None:
        value = f"token=example password:sample *** path={Path.home()}"
        clean = redact(value)
        self.assertNotIn("sample-auth", clean)
        self.assertNotIn("example", clean)
        self.assertNotIn(str(Path.home()), clean)

    def test_fifo_cannot_block_a_source_read(self) -> None:
        # Run in a bounded subprocess: a regression must fail, not hang the test suite.
        fifo = self.root / "pipe.txt"
        os.mkfifo(fifo)
        command = (
            "from pathlib import Path; "
            "from services.developer.common import read_text, DeveloperError; "
            f"root=Path({str(self.root)!r}); "
            "\ntry: read_text(root, 'pipe.txt')\nexcept DeveloperError: raise SystemExit(0)"
            "\nraise SystemExit(4)"
        )
        result = run_process(
            [sys.executable, "-c", command], cwd=Path.cwd(), env=dict(os.environ), timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class ApprovalStoreTests(TemporaryCase):
    def setUp(self) -> None:
        super().setUp()
        self.store = Store(self.root / "state")
        self.payload = {"brief": "offline test", "provider_calls": 0}

    def test_create_does_not_approve(self) -> None:
        task = self.store.create(self.payload)
        self.assertEqual(task["state"], "pending_approval")
        self.assertEqual(task["digest"], digest(self.payload))
        self.assertEqual(task["events"][0]["event"], "created")

    def test_database_permissions(self) -> None:
        self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode), 0o600)

    def test_missing_task(self) -> None:
        with self.assertRaises(DeveloperError):
            self.store.get("missing")

    def test_correct_approval_is_one_time(self) -> None:
        task = self.store.create(self.payload)
        approved = self.store.approve(task["id"], task["digest"])
        self.assertEqual(approved["state"], "running")
        with self.assertRaises(DeveloperError):
            self.store.approve(task["id"], task["digest"])

    def test_wrong_digest_does_not_consume_approval(self) -> None:
        task = self.store.create(self.payload)
        with self.assertRaises(DeveloperError):
            self.store.approve(task["id"], "incorrect")
        self.assertEqual(self.store.get(task["id"])["state"], "pending_approval")

    def test_expired_approval(self) -> None:
        task = self.store.create(self.payload)
        with (
            patch("services.developer.store.time.time", return_value=task["created"] + 901),
            self.assertRaises(DeveloperError),
        ):
            self.store.approve(task["id"], task["digest"])

    def test_changed_payload_rejected(self) -> None:
        task = self.store.create(self.payload)
        with self.store.connection() as db:
            db.execute(
                "UPDATE tasks SET payload=? WHERE id=?",
                (json.dumps({"brief": "changed"}), task["id"]),
            )
        with self.assertRaises(DeveloperError):
            self.store.approve(task["id"], task["digest"])

    def test_only_one_task_runs(self) -> None:
        first, second = self.store.create(self.payload), self.store.create(self.payload)
        self.store.approve(first["id"], first["digest"])
        with self.assertRaises(DeveloperError):
            self.store.approve(second["id"], second["digest"])

    def test_competing_approval_consumed_once(self) -> None:
        task = self.store.create(self.payload)
        barrier = threading.Barrier(2)
        outcomes: list[str] = []

        def approve() -> None:
            barrier.wait(timeout=3)
            try:
                self.store.approve(task["id"], task["digest"])
            except DeveloperError:
                outcomes.append("rejected")
            else:
                outcomes.append("approved")

        threads = [threading.Thread(target=approve) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
            self.assertFalse(thread.is_alive())
        self.assertCountEqual(outcomes, ["approved", "rejected"])

    def test_terminal_state_cannot_be_overwritten(self) -> None:
        task = self.store.create(self.payload)
        self.store.approve(task["id"], task["digest"])
        self.store.finish(task["id"], "failed", error="test")
        self.store.finish(task["id"], "review", result={"tests": "not_run"})
        self.assertEqual(self.store.get(task["id"])["state"], "failed")

    def test_pending_task_can_be_cancelled_but_not_completed(self) -> None:
        task = self.store.create(self.payload)
        with self.assertRaises(DeveloperError):
            self.store.finish(task["id"], "review")
        self.store.finish(task["id"], "cancelled")
        self.assertEqual(self.store.get(task["id"])["state"], "cancelled")

    def test_unknown_terminal_state_rejected(self) -> None:
        task = self.store.create(self.payload)
        with self.assertRaises(DeveloperError):
            self.store.finish(task["id"], "deployed")

    def test_explicit_recovery_marks_interrupted_not_success(self) -> None:
        running, pending = self.store.create(self.payload), self.store.create(self.payload)
        self.store.approve(running["id"], running["digest"])
        self.assertEqual(self.store.recover(), 1)
        self.assertEqual(self.store.recover(), 0)
        self.assertEqual(self.store.get(running["id"])["state"], "interrupted")
        self.assertEqual(self.store.get(pending["id"])["state"], "pending_approval")

    def test_reopening_does_not_automatically_retry_or_recover(self) -> None:
        task = self.store.create(self.payload)
        self.store.approve(task["id"], task["digest"])
        reopened = Store(self.store.home)
        self.assertEqual(reopened.get(task["id"])["state"], "running")

    def test_database_symlink_rejected(self) -> None:
        directory = self.root / "linked"
        directory.mkdir()
        (directory / "developer.sqlite3").symlink_to(self.store.path)
        with self.assertRaises(DeveloperError):
            Store(directory)

    def test_database_hardlink_rejected(self) -> None:
        directory = self.root / "linked"
        directory.mkdir()
        os.link(self.store.path, directory / "developer.sqlite3")
        with self.assertRaises(DeveloperError):
            Store(directory)

    def test_durable_events_and_results(self) -> None:
        task = self.store.create(self.payload)
        self.store.approve(task["id"], task["digest"])
        self.store.event(task["id"], "stage", "offline fixture")
        self.store.finish(task["id"], "review", result={"tests": "not_run"})
        reopened = Store(self.store.home)
        read = reopened.get(task["id"])
        self.assertEqual(read["result"]["tests"], "not_run")
        self.assertEqual(
            [e["event"] for e in read["events"]], ["created", "approved", "stage", "review"]
        )
        self.assertEqual(len(reopened.list()), 1)


class ProcessTests(TemporaryCase):
    def execute(self, code: str, **kwargs: object) -> Outcome:
        kwargs.setdefault("timeout", 15)
        return run_process(
            [sys.executable, "-c", code], cwd=self.root, env=dict(os.environ), **kwargs
        )

    def test_output_and_nonzero_exit(self) -> None:
        result = self.execute(
            "import sys; print('out'); print('err', file=sys.stderr); sys.exit(7)"
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (7, "out\n", "err\n"))

    def test_large_stdin_does_not_deadlock(self) -> None:
        text = "hello" * 50000
        result = self.execute(
            "import sys; print(len(sys.stdin.read()))", input_text=text, timeout=5
        )
        self.assertEqual(result.stdout.strip(), str(len(text)))

    def test_early_stdin_close_does_not_deadlock(self) -> None:
        result = self.execute("print('done')", input_text="x" * 500000, timeout=15)
        self.assertEqual(result.stdout.strip(), "done")

    def test_output_limit(self) -> None:
        with self.assertRaisesRegex(DeveloperError, "output"):
            self.execute("print('x'*20000)", output_limit=1000)

    def test_timeout(self) -> None:
        started = time.monotonic()
        with self.assertRaises(DeveloperError):
            self.execute("import time; time.sleep(30)", timeout=0.2)
        self.assertLess(time.monotonic() - started, 3)

    def test_cancel_before_start(self) -> None:
        event = threading.Event()
        event.set()
        with self.assertRaisesRegex(DeveloperError, "cancelled"):
            self.execute("print('not executed')", cancel=event)

    def test_cancel_while_running(self) -> None:
        event = threading.Event()
        timer = threading.Timer(0.2, event.set)
        timer.start()
        try:
            with self.assertRaisesRegex(DeveloperError, "cancelled"):
                self.execute("import time; time.sleep(30)", cancel=event)
        finally:
            timer.join()

    def test_relative_executable_rejected(self) -> None:
        with self.assertRaises(DeveloperError):
            run_process(["python", "-V"], cwd=self.root, env={})

    def test_invalid_limits(self) -> None:
        for timeout in (0, -1, math.inf, math.nan):
            with self.subTest(timeout=timeout), self.assertRaises(DeveloperError):
                self.execute("pass", timeout=timeout)
        with self.assertRaises(DeveloperError):
            self.execute("pass", output_limit=0)

    def test_shell_metacharacters_are_literal_arguments(self) -> None:
        marker = self.root / "must-not-exist"
        text = f"; touch {marker}"
        result = run_process(
            [sys.executable, "-c", "import sys; print(sys.argv[1])", text],
            cwd=self.root,
            env=dict(os.environ),
        )
        self.assertEqual(result.stdout.strip(), text)
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
