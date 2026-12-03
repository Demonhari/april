import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs,urlsplit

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
