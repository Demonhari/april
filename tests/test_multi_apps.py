import unittest
from connections import selected_providers, connection_tools_many, dispatch_many, ConnectionError

class MultiAppTests(unittest.IsolatedAsyncioTestCase):
    def test_explicit_selection(self):
        state={"github":True,"gmail":True,"render":False}
        self.assertEqual(selected_providers("",state),())
        self.assertEqual(selected_providers("github",state),("github",))
        providers=selected_providers("all",state)
        self.assertEqual(set(providers),{"github","gmail"})
        self.assertEqual({row["name"] for row in connection_tools_many(providers)},{"connected_github","connected_gmail"})
        with self.assertRaises(ConnectionError):selected_providers("render",state)
    async def test_no_cross_provider_credentials(self):
        async def forbidden(provider):self.fail("Unauthorized credential access")
        for call in [
            {"namespace":"connected_gmail","name":"read_mail","arguments":"{}"},
            {"name":"connected_calendar.list_events","arguments":"{}"},
            {"namespace":"connected","name":"read_mail","arguments":"{}"},
        ]:
            self.assertIn("error",await dispatch_many(call,("github","render"),forbidden))
