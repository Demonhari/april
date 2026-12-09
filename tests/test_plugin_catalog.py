"""Bundled workflow discovery is local, bounded, inspectable and grant-free."""
import unittest

from chat import ChatError
from plugin_catalog import discover
from plugin_packages import validate_manifest


class WorkflowDiscoveryTests(unittest.TestCase):
    def test_templates_validate_and_describe_only_local_readiness(self):
        result = discover()
        self.assertTrue(result["local_only"])
        self.assertGreaterEqual(len(result["items"]), 6)
        for item in result["items"]:
            self.assertEqual(validate_manifest(item["manifest"]), item["manifest"])
            self.assertEqual(item["manifest"]["extensions"], [])
            self.assertFalse(item["readiness"]["live_verified"])
            self.assertFalse(item["installed"])
        self.assertIn("no hosted marketplace", result["notice"])

    def test_search_category_and_account_configuration_are_separate(self):
        repository = discover(query="github")["items"]
        self.assertEqual(len(repository), 1)
        self.assertEqual(repository[0]["category"], "development")
        self.assertFalse(repository[0]["readiness"]["providers"][0]["connected"])
        connected = discover("repository", "development", installed=[repository[0]], connected_providers=["github"])["items"][0]
        self.assertTrue(connected["installed"])
        self.assertTrue(connected["readiness"]["providers"][0]["connected"])
        self.assertFalse(connected["readiness"]["live_verified"])
        self.assertEqual(discover("github", "writing")["items"], [])
        self.assertEqual(discover("does-not-exist")["items"], [])
        with self.assertRaises(ChatError): discover("x" * 161)
        with self.assertRaises(ChatError): discover(category="remote")

    def test_mutating_a_template_result_does_not_change_future_catalogs(self):
        first = discover()["items"][0]
        first["manifest"]["instructions"] = "changed"
        first["manifest"]["providers"].append("github")
        second = discover()["items"][0]
        self.assertNotEqual(second["manifest"]["instructions"], "changed")
        self.assertEqual(second["manifest"]["providers"], [])


if __name__ == "__main__":
    unittest.main()
