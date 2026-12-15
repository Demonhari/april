import asyncio
import errno
import fcntl
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs,urlsplit
from unittest.mock import AsyncMock, Mock, patch

import httpx

from services.tri_triag import chatgpt_signin
from services.tri_triag.chatgpt_signin import ChatGPTAccount, ChatGPTConnectionError

class OAuthTests(unittest.IsolatedAsyncioTestCase):
    async def test_state_mismatch(self):
        with tempfile.TemporaryDirectory() as folder:
            account=ChatGPTAccount(Path(folder))
            url=account.begin(port=12345)
            query=parse_qs(urlsplit(url).query)
            self.assertEqual(query["code_challenge_method"],["S256"])
            self.assertIn("chatgpt.tokens.use.direct",query["scope"][0].split())
            self.assertEqual(urlsplit(url).netloc,"auth.openai.com")
            with self.assertRaises(ChatGPTConnectionError) as ctx:
                await account.finish(state="wrong",code="code",returned_client_id="oaiapp_test")
            self.assertEqual(ctx.exception.reason,"state_mismatch")
            self.assertIsNone(account.pending)

    async def test_declined_consent(self):
        with tempfile.TemporaryDirectory() as folder:
            account=ChatGPTAccount(Path(folder))
            account.begin(port=12345)
            with self.assertRaises(ChatGPTConnectionError) as ctx:
                await account.finish(state=account.pending.state,code=None,error="access_denied")
            self.assertEqual(ctx.exception.reason,"provider_declined")
            self.assertFalse(account.status()["connected"])


class RefreshLockTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        tempdir = patch("services.tri_triag.chatgpt_signin.tempfile.gettempdir", return_value=str(self.folder))
        tempdir.start()
        self.addCleanup(tempdir.stop)
        self.lock_path = self.folder / f"april-chatgpt-refresh-{os.getuid()}.lock"
        self.record = {"subject": "offline-owner", "client_id": "offline-client", "access_token": "expired-fake-token",
                       "refresh_token": "offline-refresh-one", "expires_at": 0,
                       "scopes": sorted(chatgpt_signin.SCOPE_REQUIRED)}
        self.response = httpx.Response(200, json={"access_token": "offline-access-two", "refresh_token": "offline-refresh-two",
                                               "expires_in": 3600, "scope": " ".join(self.record["scopes"])})
        self.http = SimpleNamespace(post=AsyncMock(return_value=self.response))
        self.account = ChatGPTAccount(self.folder, http=self.http)
        self.account.read = Mock(side_effect=lambda: dict(self.record))
        self.account._save_record = Mock()
        self.descriptors = []
        self.addCleanup(self.close_leaked_descriptors)

    def close_leaked_descriptors(self):
        # Also clean up a deliberately failing regression run of the old code.
        for descriptor in self.descriptors:
            try:
                actual, expected = os.fstat(descriptor), self.lock_path.stat()
                if (actual.st_dev, actual.st_ino) == (expected.st_dev, expected.st_ino):
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
                    os.close(descriptor)
            except OSError:
                pass

    async def assert_lock_available(self, deadline=None):
        deadline = deadline or time.monotonic() + 2
        descriptor = os.open(self.lock_path, os.O_RDWR)
        try:
            while True:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    self.assertLess(time.monotonic(), deadline, "The cancelled refresh leaked its flock for over two seconds")
                    await asyncio.sleep(0.01)
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)
        for acquired in self.descriptors:
            with self.assertRaises(OSError) as closed:
                os.fstat(acquired)
            self.assertEqual(closed.exception.errno, errno.EBADF)

    async def test_cancelled_waiter_releases_a_later_real_flock_acquisition(self):
        acquire = chatgpt_signin._acquire_shared_refresh_lock
        holder = acquire()
        started, acquired = asyncio.Event(), asyncio.Event()
        loop = asyncio.get_running_loop()

        def observed_acquire():
            loop.call_soon_threadsafe(started.set)
            descriptor = acquire()
            self.descriptors.append(descriptor)
            loop.call_soon_threadsafe(acquired.set)
            return descriptor

        with patch("services.tri_triag.chatgpt_signin._acquire_shared_refresh_lock", observed_acquire):
            task = asyncio.create_task(self.account.access_token())
            try:
                await asyncio.wait_for(started.wait(), 2)
                self.assertFalse(acquired.is_set())
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            finally:
                task.cancel()
                deadline = time.monotonic() + 2
                fcntl.flock(holder, fcntl.LOCK_UN)
                os.close(holder)
                await asyncio.gather(task, return_exceptions=True)
            # Wait for the blocked thread before probing, so the probe cannot
            # win the lock first and hide a descriptor leaked a moment later.
            await asyncio.wait_for(acquired.wait(), max(0.01, deadline - time.monotonic()))
            await self.assert_lock_available(deadline)
        self.http.post.assert_not_awaited()
        self.account._save_record.assert_not_called()

    async def test_cancellation_at_acquisition_handoff_releases_the_descriptor(self):
        acquire = chatgpt_signin._acquire_shared_refresh_lock
        acquired, cancelled = threading.Event(), threading.Event()

        def acquire_then_wait_for_cancel():
            descriptor = acquire()
            self.descriptors.append(descriptor)
            acquired.set()
            cancelled.wait(2)  # hand the descriptor back only after the waiter is cancelled
            return descriptor

        with patch("services.tri_triag.chatgpt_signin._acquire_shared_refresh_lock", acquire_then_wait_for_cancel):
            task = asyncio.create_task(self.account.access_token())
            self.assertTrue(await asyncio.to_thread(acquired.wait, 2))
            task.cancel()
            cancelled.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await self.assert_lock_available()
        self.http.post.assert_not_awaited()
        self.account._save_record.assert_not_called()

    async def test_cancellation_during_refresh_releases_an_acquired_lock(self):
        acquire = chatgpt_signin._acquire_shared_refresh_lock
        refreshing = asyncio.Event()

        def observed_acquire():
            descriptor = acquire()
            self.descriptors.append(descriptor)
            return descriptor

        async def blocked_post(*args, **kwargs):
            refreshing.set()
            await asyncio.Event().wait()

        self.http.post.side_effect = blocked_post
        with patch("services.tri_triag.chatgpt_signin._acquire_shared_refresh_lock", observed_acquire):
            task = asyncio.create_task(self.account.access_token())
            try:
                await asyncio.wait_for(refreshing.wait(), 2)
                probe = os.open(self.lock_path, os.O_RDWR)
                try:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    os.close(probe)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await self.assert_lock_available()
        self.account._save_record.assert_not_called()

    async def test_normal_refresh_rotates_tokens_and_releases_the_lock(self):
        acquire = chatgpt_signin._acquire_shared_refresh_lock

        def observed_acquire():
            descriptor = acquire()
            self.descriptors.append(descriptor)
            return descriptor

        with patch("services.tri_triag.chatgpt_signin._acquire_shared_refresh_lock", observed_acquire):
            self.assertEqual(await self.account.access_token(), "offline-access-two")
            await self.assert_lock_available()
        self.assertEqual(self.account.read.call_count, 2)
        self.http.post.assert_awaited_once_with(chatgpt_signin.AUTH_ORIGIN + "/api/accounts/oauth/token", data={
            "grant_type": "refresh_token", "refresh_token": "offline-refresh-one", "client_id": "offline-client",
            "resource": chatgpt_signin.RESOURCE})
        self.account._save_record.assert_called_once()
        saved = self.account._save_record.call_args.args[0]
        self.assertEqual(saved["access_token"], "offline-access-two")
        self.assertEqual(saved["refresh_token"], "offline-refresh-two")
        self.assertGreater(saved["expires_at"], time.time() + 60)
