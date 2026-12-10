"""Session read authorization is bounded, opt-in and immediately revocable."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

from chat import ChatError
from realtime_context import checked_scope, MAX_SESSION_READS
from tests import test_realtime_context as context
SCOPE = context.SCOPE


class SessionReadGrantTests(context.StoreFixture, unittest.TestCase):
    host = context.VoiceScopeBoundaryTests.host
    start = context.VoiceScopeBoundaryTests.start

    def test_default_and_invalid_scopes_cannot_acquire_session_permission(self):
        self.assertEqual(checked_scope(SCOPE)["read_policy"], "each_read")
        for policy in (True, {}, "all", "forever"):
            with self.assertRaises(ChatError): checked_scope({**SCOPE, "read_policy": policy})
        with self.assertRaises(ChatError): checked_scope({**SCOPE, "read_policy": "session"})
        with self.assertRaises(ChatError): checked_scope({**SCOPE, "read_policy": "session", "execute": True})

    def test_native_session_review_names_exact_tools_and_skips_only_later_read_dialogs(self):
        host = self.host()
        host._confirm_native = Mock(return_value=True)
        session = self.start(host, {**SCOPE, "connector": "github", "read_policy": "session"})
        self.assertEqual(host._confirm_native.call_count, 1)
        disclosure = host._confirm_native.call_args.args[1]
        self.assertIn("up to " + str(MAX_SESSION_READS), disclosure)
        self.assertIn("github__list_repositories", disclosure)
        self.assertNotIn("send_mail", disclosure)
        host._confirm_native = Mock(side_effect=AssertionError("The selected session grant already covers this read"))
        async def dispatch(call, providers, supplier):
            self.assertEqual(providers, ("github",))
            self.assertEqual(await supplier("github"), "native-provider-token")
            return {"repositories": ["owner/repo"]}
        with patch("connections.dispatch_many", side_effect=dispatch):
            value = asyncio.run(session._handler(session._mapping["github__list_repositories"], {}, lambda: None))
        self.assertEqual(value["repositories"], ["owner/repo"])
        self.assertEqual(session.status()["context"]["read_policy"], "session")
        self.assertEqual(session.status()["context"]["read_limit"], MAX_SESSION_READS)
        self.assertNotIn("native-provider-token", json.dumps(session.status()))

    def test_end_account_change_and_connection_replacement_revoke_session_reads(self):
        for changed in ("end", "account", "connection"):
            with self.subTest(changed=changed):
                host = self.host()
                session = self.start(host, {**SCOPE, "connector": "github", "read_policy": "session"})
                if changed == "end": host.end_realtime_voice()
                elif changed == "account": host.owner = "other"
                else: host.record = {"connection_id": "replacement"}
                with patch("connections.dispatch_many", new_callable=AsyncMock) as dispatch:
                    with self.assertRaises(ChatError):
                        asyncio.run(session._handler(session._mapping["github__list_repositories"], {}, lambda: None))
                    dispatch.assert_not_awaited()

    def test_revocation_during_a_read_discards_the_result(self):
        host = self.host()
        session = self.start(host, {**SCOPE, "connector": "github", "read_policy": "session"})
        async def dispatch(*_):
            host.record = {"connection_id": "replacement"}
            return {"private_result": "must not reach the audio model"}
        with patch("connections.dispatch_many", side_effect=dispatch), self.assertRaises(ChatError):
            asyncio.run(session._handler(session._mapping["github__list_repositories"], {}, lambda: None))

    def test_declining_initial_grant_does_not_start_session(self):
        host = self.host()
        host._confirm_native = Mock(return_value=False)
        self.assertIsNone(self.start(host, {**SCOPE, "connector": "github", "read_policy": "session"}))
