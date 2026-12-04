"""A cancelled native approval cannot commit an abandoned desktop action."""
import asyncio
import json
import threading
import unittest

from desktop_tools import DesktopSession
from desktop_workspace import DesktopWorkspace
from tests.test_desktop_upgrade import FakeAX


class DesktopCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def wait_event(self, event):
        self.assertTrue(await asyncio.wait_for(asyncio.to_thread(event.wait, 2), 3))

    async def cancelled_action(self, name, workspace=False):
        adapter = FakeAX()
        shown, release, finished = threading.Event(), threading.Event(), threading.Event()

        def approve(*_):
            shown.set()
            release.wait(3)
            return True

        if workspace:
            target = DesktopWorkspace("owner", [{"name": "Editor", "pid": 100},
                {"name": "Browser", "pid": 200}], approve, adapter)
            sessions = list(target.sessions.values())
            selected = target.sessions[target.active]
        else:
            target = selected = DesktopSession("owner", {"name": "Editor", "pid": 100}, approve, adapter=adapter)
            sessions = [selected]

        snapshots = {}
        for session in sessions:
            snapshots[id(session)] = await session.run("owner", {"name": "snapshot", "arguments": "{}"})
        perform = selected._perform

        def observed(*args):
            try:
                return perform(*args)
            finally:
                finished.set()

        selected._perform = observed
        arguments = {"snapshot": snapshots[id(selected)]["snapshot"]}
        arguments.update({"element": 2, "action": "press"} if name == "act" else
                         {"element": 3, "text": "Must not be written"})
        task = asyncio.create_task(target.run("owner", {"name": name, "arguments": json.dumps(arguments)}))
        try:
            await self.wait_event(shown)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
            # Revocation must happen while the native dialog remains open.
            self.assertFalse(finished.is_set())
            self.assertFalse(target.status()["enabled"])
            for session in sessions:
                self.assertTrue(session._closed)
                self.assertEqual(session._elements, {})
                self.assertEqual(session._snapshot_id, "")
            self.assertIn("error", await target.run("owner", {"name": "snapshot", "arguments": "{}"}))
        finally:
            release.set()
            await self.wait_event(finished)
            target.close()
        self.assertEqual(adapter.actions, [])

    async def test_cancelled_action_revokes_before_late_native_approval(self):
        await self.cancelled_action("act")

    async def test_cancelled_text_replacement_revokes_before_late_native_approval(self):
        await self.cancelled_action("set_text")

    async def test_cancelled_workspace_action_revokes_all_selected_apps(self):
        await self.cancelled_action("act", workspace=True)

    async def test_cancelled_application_selection_revokes_all_grants(self):
        adapter = FakeAX()
        shown, release, finished = threading.Event(), threading.Event(), threading.Event()

        def approve(*_):
            shown.set()
            release.wait(3)
            return True

        workspace = DesktopWorkspace("owner", [{"name": "Editor", "pid": 100},
            {"name": "Browser", "pid": 200}], approve, adapter)
        original = workspace.active
        other = next(ident for ident in workspace.sessions if ident != original)
        selected = workspace.sessions[other]
        confirm = selected._confirm

        def observed(*args):
            try:
                return confirm(*args)
            finally:
                finished.set()

        selected._confirm = observed
        task = asyncio.create_task(workspace.run("owner", {"name": "select_application",
            "arguments": json.dumps({"application": other})}))
        try:
            await self.wait_event(shown)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
            self.assertFalse(finished.is_set())
            self.assertFalse(workspace.status()["enabled"])
            self.assertTrue(all(session._closed for session in workspace.sessions.values()))
        finally:
            release.set()
            await self.wait_event(finished)
            workspace.close()
        self.assertEqual(workspace.active, original)
        self.assertEqual(adapter.actions, [])


if __name__ == "__main__":
    unittest.main()
