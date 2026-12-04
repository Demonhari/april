import unittest

from chat import ChatError
from generation import generation_options


class GenerationTests(unittest.TestCase):
    def test_ui_cannot_inject_internal_tools_credentials_or_callbacks(self):
        for key in ("providers", "write_providers", "workspace_snapshot", "personalization", "work_id",
                    "_run_id", "_turn_files", "_extra_tools", "_on_tool_result", "_voice_generation",
                    "_delegation_child", "access_token", "owner"):
            with self.subTest(key=key), self.assertRaises(ChatError):
                generation_options({key: "injected"})

    def test_wrong_types_fail_with_validation_error_not_type_error(self):
        for key in ("effort", "mode", "connector"):
            for value in ({}, [], 1, True, None):
                with self.subTest(key=key, value=value), self.assertRaises(ChatError):
                    generation_options({key: value})
        for key in ("web", "speak", "execute", "browser", "images", "parallel"):
            for value in (1, "true", {}, None):
                with self.subTest(key=key, value=value), self.assertRaises(ChatError):
                    generation_options({key: value})
        for value in ([], "{}", False):
            with self.subTest(value=value), self.assertRaises(ChatError):
                generation_options(value)

    def test_domains_are_hostnames_not_urls_wildcards_or_invalid_labels(self):
        for domain in ("https://example.com", "example.com/path", "*.example.com", "example..com",
                       "-bad.example.com", "bad-.example.com", "x"*64+".com", "example.com:443",
                       "example.com\n", "user@example.com", "127.0.0.1", {}):
            with self.subTest(domain=domain), self.assertRaises(ChatError):
                generation_options({"research_domains": [domain]})

    def test_valid_options_are_detached_and_normalized(self):
        value = {"connector": "all", "effort": "high", "mode": "research", "parallel": True,
                 "extensions": ["server-one", "server-one"],
                 "research_domains": ["OpenAI.com", "openai.com", "docs.example.org"],
                 "research_plan": "Check evidence, including the contrary case."}
        checked = generation_options(value)
        self.assertEqual(checked["extensions"], ["server-one"])
        self.assertEqual(checked["research_domains"], ["openai.com", "docs.example.org"])
        self.assertEqual(value["extensions"], ["server-one", "server-one"])
        self.assertIsNot(checked["extensions"], value["extensions"])
        self.assertEqual(checked["research_plan"], value["research_plan"])
        self.assertEqual(generation_options(None)["research_domains"], [])

    def test_limits_and_extension_identifiers(self):
        for value in ([""], ["../server"], [{}], ["x"*81], ["server"]*13):
            with self.subTest(value=value), self.assertRaises(ChatError):
                generation_options({"extensions": value})
        with self.assertRaises(ChatError):
            generation_options({"research_domains": ["example.com"]*21})
        with self.assertRaises(ChatError):
            generation_options({"research_plan": "x"*8001})
        with self.assertRaises(ChatError):
            generation_options({"connector": "unknown"})
