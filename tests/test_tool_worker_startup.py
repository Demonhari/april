# ruff: noqa: PT009, PT027
"""Real subprocess/Unix-socket startup regressions, without optional model backends."""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from services.tool_worker.client import ToolWorkerProcessManager, ToolWorkerUnavailable
from services.tool_worker.limits import UnsafeToolWorkerSocket

# A deterministic child implements only the authenticated health handshake. It is
# not the production executor or evidence of the macOS untrusted-code sandbox.
_HEALTH_WORKER = r"""
import hmac
import json
import os
import socket
import struct
import sys
import time
from pathlib import Path

socket_path, capability_path, delay, mode = sys.argv[1:]
time.sleep(float(delay))
if mode == "exit":
    raise SystemExit(7)
if mode == "never":
    time.sleep(60)
if mode == "symlink":
    Path(socket_path).symlink_to(Path(socket_path).parent / "outside.txt")
    time.sleep(60)
capability = Path(capability_path).read_text(encoding="ascii")
listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
listener.bind(socket_path)
os.chmod(socket_path, 0o600)
listener.listen(8)
while True:
    connection, _ = listener.accept()
    with connection:
        if mode == "hang":
            time.sleep(60)
        def receive(size):
            result = b""
            while len(result) < size:
                block = connection.recv(size - len(result))
                if not block:
                    raise EOFError
                result += block
            return result
        try:
            size = struct.unpack("!I", receive(4))[0]
            if size > 4 * 1024 * 1024:
                continue
            request = json.loads(receive(size))
            accepted = (mode != "reject" and request["operation"] == "self_check"
                        and hmac.compare_digest(request["capability"], capability))
            response = json.dumps({"version": 1, "request_id": request["request_id"],
                                   "ok": accepted, "status": "completed",
                                   "data": {"self_check": accepted}}).encode()
            connection.sendall(struct.pack("!I", len(response)) + response)
        except (EOFError, BrokenPipeError):
            pass
"""


class ToolWorkerStartupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="april-start-", dir="/tmp")
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.manager: ToolWorkerProcessManager | None = None
        self.children: list[asyncio.subprocess.Process] = []
        self.spawned = asyncio.Event()
        self.delay = 0.0
        self.mode = "ok"
        self.wait_for_socket = False
        environment = {
            key: value for key, value in os.environ.items() if not key.startswith("APRIL_")
        }
        self.enterContext(patch.dict(os.environ, environment, clear=True))
        self.real_spawn = asyncio.create_subprocess_exec
        self.enterContext(
            patch(
                "services.tool_worker.client.asyncio.create_subprocess_exec",
                side_effect=self.spawn_fixture,
            )
        )

    async def spawn_fixture(self, *argv: str, **kwargs: object) -> asyncio.subprocess.Process:
        child = await self.real_spawn(
            argv[0],
            "-c",
            _HEALTH_WORKER,
            argv[argv.index("--socket") + 1],
            argv[argv.index("--capability-file") + 1],
            str(self.delay),
            self.mode,
            **kwargs,
        )
        self.children.append(child)
        self.spawned.set()
        if self.wait_for_socket:
            # For the health-deadline test, exclude host-dependent import time
            # from its intentionally tiny budget and exercise the handshake only.
            socket_path = Path(argv[argv.index("--socket") + 1])
            async with asyncio.timeout(5):
                while not socket_path.exists():
                    await asyncio.sleep(0.02)
        return child

    async def asyncTearDown(self) -> None:
        if self.manager is not None:
            await self.manager.stop()
        # A regression must fail, not leak its deliberately sleeping child.
        for child in self.children:
            if child.returncode is None:
                child.kill()
            await child.wait()

    def make_manager(self, **kwargs: float) -> ToolWorkerProcessManager:
        self.manager = ToolWorkerProcessManager(
            april_home=self.home,
            allowed_roots=(self.home,),
            runtime_directory=self.home / "runtime",
            **kwargs,
        )
        return self.manager

    async def test_cold_start_can_exceed_old_one_second_window(self) -> None:
        self.delay = 1.25
        manager = self.make_manager()
        client = await manager.start()
        self.assertTrue((await client.self_check(project_root=self.home)).ok)
        await manager.stop()
        self.assertIsNone(manager.process)
        self.assertFalse(manager.socket_path.exists())
        self.assertIsNotNone(self.children[0].returncode)

    async def test_successful_start_stop_start_reauthenticates(self) -> None:
        manager = self.make_manager()
        await manager.start()
        first_capability = manager.capability_path.read_text()
        await manager.stop()
        client = await manager.start()
        self.assertNotEqual(first_capability, manager.capability_path.read_text())
        self.assertTrue((await client.self_check(project_root=self.home)).ok)
        self.assertEqual(len(self.children), 2)

    async def test_missing_socket_times_out_and_reaps_child(self) -> None:
        self.mode = "never"
        manager = self.make_manager(startup_timeout_seconds=0.15)
        with self.assertRaisesRegex(ToolWorkerUnavailable, "tool_worker_start_timeout"):
            await manager.start()
        self.assertIsNone(manager.process)
        self.assertIsNotNone(self.children[0].returncode)
        self.assertFalse(manager.socket_path.exists())

    async def test_early_exit_is_failure_not_readiness(self) -> None:
        self.mode = "exit"
        manager = self.make_manager()
        with self.assertRaisesRegex(ToolWorkerUnavailable, "tool_worker_start_failed"):
            await manager.start()
        self.assertIsNone(manager.process)
        self.assertEqual(self.children[0].returncode, 7)

    async def test_rejected_health_does_not_relax_authentication(self) -> None:
        self.mode = "reject"
        manager = self.make_manager()
        with self.assertRaisesRegex(ToolWorkerUnavailable, "tool_worker_self_check_failed"):
            await manager.start()
        self.assertIsNone(manager.process)
        self.assertIsNotNone(self.children[0].returncode)
        self.assertFalse(manager.socket_path.exists())

    async def test_health_check_is_bounded_by_remaining_startup_deadline(self) -> None:
        self.mode = "hang"
        self.wait_for_socket = True
        manager = self.make_manager(startup_timeout_seconds=0.5)
        original = manager.client.self_check
        with (
            patch.object(manager.client, "self_check", wraps=original) as health,
            self.assertRaisesRegex(ToolWorkerUnavailable, "tool_worker_self_check_failed"),
        ):
            await manager.start()
        self.assertEqual(health.await_count, 1)
        self.assertGreater(health.call_args.kwargs["timeout_seconds"], 0)
        self.assertLessEqual(health.call_args.kwargs["timeout_seconds"], 0.5)
        self.assertIsNone(manager.process)
        self.assertIsNotNone(self.children[0].returncode)

    async def test_cancelled_start_reaps_child(self) -> None:
        self.mode = "never"
        manager = self.make_manager()
        task = asyncio.create_task(manager.start())
        await asyncio.wait_for(self.spawned.wait(), timeout=2)
        # Let the manager take ownership of the subprocess handle before cancelling.
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIsNone(manager.process)
        self.assertIsNotNone(self.children[0].returncode)

    async def test_unsafe_candidate_stops_child_without_unlinking_symlink(self) -> None:
        self.mode = "symlink"
        manager = self.make_manager()
        with self.assertRaises(UnsafeToolWorkerSocket):
            await manager.start()
        self.assertIsNone(manager.process)
        self.assertIsNotNone(self.children[0].returncode)
        self.assertTrue(manager.socket_path.is_symlink())

    async def test_external_missing_worker_does_not_spawn(self) -> None:
        manager = self.make_manager()
        with (
            patch.dict(os.environ, {"APRIL_TOOL_WORKER_EXTERNAL": "1"}),
            self.assertRaisesRegex(ToolWorkerUnavailable, "external_unavailable"),
        ):
            await manager.start()
        self.assertEqual(self.children, [])

    def test_startup_budget_must_be_finite_positive_and_bounded(self) -> None:
        for seconds in (0, -1, float("nan"), float("inf"), 60.01):
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                self.make_manager(startup_timeout_seconds=seconds)


if __name__ == "__main__":
    unittest.main()
