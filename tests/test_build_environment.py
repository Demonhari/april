import unittest
from types import SimpleNamespace
from unittest.mock import patch

from build_identity import source_identity, compare_source
from environment_readiness import inspect_environment


class BuildIdentityTests(unittest.TestCase):
    def test_records_only_commit_and_cleanliness_and_does_not_claim_ancestry(self):
        sha = "a"*40
        with patch("build_identity.subprocess.run", side_effect=[SimpleNamespace(stdout=sha+"\n"),SimpleNamespace(stdout=" M private.py\n")]):
            identity = source_identity()
        self.assertEqual(identity["commit"],sha)
        self.assertTrue(identity["dirty"])
        self.assertNotIn("private.py",str(identity))
        comparison=compare_source(identity,"b"*40)
        self.assertTrue(comparison["source_differs"])
        self.assertIn("cleanliness",comparison["note"])
        self.assertIsNone(compare_source(identity,"not-a-commit")["source_differs"])


class EnvironmentReadinessTests(unittest.TestCase):
    def test_reports_manifest_conflicts_and_path_presence_without_running_tools(self):
        result=inspect_environment(["package.json","pnpm-lock.yaml","yarn.lock","Cargo.toml","uv.lock","poetry.lock"],
                                   which=lambda name: "/usr/bin/"+name if name in {"node","python3","cargo"} else None)
        tools={row["command"]:row["available"] for row in result["tools"]}
        self.assertTrue(tools["node"]);self.assertFalse(tools["pnpm"]);self.assertFalse(tools["uv"])
        self.assertTrue(any("Multiple JavaScript" in warning for warning in result["warnings"]))
        self.assertTrue(any("Cargo.lock" in warning for warning in result["warnings"]))
        self.assertNotIn("/usr/bin",str(result))


if __name__ == "__main__":
    unittest.main()
