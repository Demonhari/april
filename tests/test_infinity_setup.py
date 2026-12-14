"""Offline only. No host, credentials, or working Git checkout required."""
import contextlib
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from chat import ChatError
from infinity_capabilities import InfinityCapabilitiesMixin, setup_program
from remote_worker import namespace
from scripts import infinity_worker as setup


ENDPOINT = "ssh://apr@infinity.example"
OWNER = namespace("local-subject")
MODEL = "example-chat"
REVISION = "a"*40
LISTING = b"".join(b"100644 blob 0\t"+name+b"\0" for name in (
    b"requirements.txt", b"scripts/setup_worker.py", b"remote_worker.py", b"infinity_capabilities.py",
    b".env", b"secrets.json", b"../sample.py", b"docs/notes.md", b"arbitrary.sh"))


class InfinitySetup(unittest.TestCase):
    def test_export_is_data_only_and_bound_to_owner(self):
        app = InfinityCapabilitiesMixin()
        app.owner = "local-subject"
        app.models = [{"slug": MODEL}]
        app._action = lambda fn: fn()
        app._require = lambda: app.owner
        app._pick = Mock(return_value=Path("test.py"))
        app._save_bytes = Mock(return_value=True)
        app._confirm_native = Mock(return_value=False)
        self.assertFalse(app.export_infinity_setup(ENDPOINT, MODEL))
        app._pick.assert_not_called()
        app._confirm_native.return_value = True
        self.assertTrue(app.export_infinity_setup(ENDPOINT, MODEL))
        program = app._save_bytes.call_args.args[1]
        self.assertNotIn(b"local-subject", program)
        loaded = {"__name__": "standalone"}
        exec(compile(program, "<installer>", "exec"), loaded)
        self.assertEqual(loaded["DEFAULTS"], (ENDPOINT, OWNER, MODEL))
        app._pick.side_effect = lambda *a, **k: setattr(app, "owner", "other") or Path("test.py")
        self.assertFalse(app.export_infinity_setup(ENDPOINT, MODEL))
        app._save_bytes.assert_called_once()
        with self.assertRaises(ChatError):
            app.export_infinity_setup(ENDPOINT, "unavailable")

    def test_rejects_shell_input_and_root(self):
        for host, model in [(ENDPOINT+";x", MODEL), ("ssh://root@infinity", MODEL), (ENDPOINT, "m\n$HOME")]:
            with self.assertRaises(ChatError):
                setup_program(host, "account", model)
            with self.assertRaises(ValueError):
                setup.run(host, OWNER, model, "plan")
        with self.assertRaises(ValueError):
            setup.run(ENDPOINT, OWNER+";x", MODEL, "install")

    def test_rejects_symlinked_source(self):
        with patch.object(setup.subprocess, "check_output", return_value=LISTING+b"120000 blob 0\tkey.py\0"):
            with self.assertRaises(ValueError):
                setup.files_at(REVISION)

    def invoke(self, mode, approvals=()):
        with patch.object(setup.subprocess, "check_output", side_effect=[REVISION, LISTING, b"archive"]) as git, \
             patch.object(setup.subprocess, "run") as remote, patch("builtins.input", side_effect=approvals), \
             patch.object(setup, "sys", SimpleNamespace(**{name: Mock(isatty=lambda: True) for name in ("stdin","stdout","stderr")})), \
             contextlib.redirect_stdout(io.StringIO()):
            setup.run(ENDPOINT, OWNER, MODEL, mode)
            return git, remote

    def test_plan_and_cancel_never_contact_host(self):
        for git, remote in [self.invoke("plan"), self.invoke("install", ["INSTALL someone-else"])]:
            self.assertEqual(git.call_count, 2)
            remote.assert_not_called()

    def test_pin_and_explicit_linger(self):
        git, remote = self.invoke("install", ["INSTALL apr@infinity.example", "LINGER"])
        archive = git.call_args.args[0]
        self.assertEqual(archive[:5], ["git","archive","--format=tar",REVISION,"--"])
        self.assertEqual(set(archive[5:]), {"remote_worker.py","scripts/setup_worker.py","requirements.txt","infinity_capabilities.py"})
        self.assertEqual(remote.call_count, 5)
        calls = remote.call_args_list
        for call in calls:
            self.assertIn("StrictHostKeyChecking=yes", call.args[0])
            self.assertIn("-a", call.args[0])
            self.assertEqual(call.args[0][-2], "apr@infinity.example")
            self.assertTrue(call.kwargs["check"])
        self.assertEqual(calls[0].kwargs["input"], setup.PREFLIGHT)
        self.assertEqual(calls[1].kwargs["input"], b"archive")
        self.assertIn("--owner="+OWNER, calls[2].args[0][-1])
        self.assertIn("enable-linger", calls[-1].args[0][-1])
        _, remote = self.invoke("install", ["INSTALL apr@infinity.example", ""])
        self.assertEqual(remote.call_count, 4)

    def test_status_does_not_require_git_or_install(self):
        git, remote = self.invoke("status")
        git.assert_not_called()
        remote.assert_called_once()
        self.assertEqual(remote.call_args.args[0][-1], setup.STATUS)
