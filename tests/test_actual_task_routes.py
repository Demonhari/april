"""Task execution routes derive only from actual selected schemas."""
import copy
import unittest

from task_guidance import execution_plan, execution_guidance


def namespace(name, *tools):
    return {"type": "namespace", "name": name, "tools": [{"type": "function", "name": tool} for tool in tools]}


class ActualTaskRouteTests(unittest.TestCase):
    def test_analysis_and_multi_project_execution_only_route_when_registered(self):
        schemas = [namespace("analytics", "status", "run"), namespace("code_projects", "list", "run")]
        options = {"analytics": "session", "code_projects": ["one", "two"]}
        before = copy.deepcopy(options)
        plan = execution_plan("Fix the code and analyze the dataset", options, schemas)
        self.assertEqual(set(plan["steps"][0]["tools"]), {"code_projects.list", "analytics.status"})
        self.assertEqual(plan["steps"][1]["tools"], ["analytics.run"])
        self.assertEqual(plan["steps"][2]["tools"], ["code_projects.run"])
        self.assertEqual(options, before)
        self.assertFalse(plan["grants_changed"])
        absent = execution_plan("Fix the code and analyze the dataset", options, [])
        self.assertEqual(absent["steps"][2]["status"], "blocked")
        self.assertNotIn("analytics.run", str(absent))
        self.assertNotIn("code_projects.run", str(absent))

    def test_preview_tools_cannot_be_presented_as_code_edit_routes(self):
        schemas = [namespace("artifacts", "inspect_export", "review_export", "propose_layout_repair")]
        plan = execution_plan("Implement the repository fix", {}, schemas)
        change = next(step for step in plan["steps"] if step["phase"] == "change")
        self.assertEqual(change["tools"], [])
        self.assertEqual(change["status"], "blocked")
        self.assertIn("cannot edit source files", change["blocker"])

    def test_discovery_excludes_registered_connector_mutations(self):
        schemas = [namespace("connected_github", "search", "fetch_file", "propose_changes", "delete_repository"),
                   namespace("github", "read_repository", "publish")]
        plan = execution_plan("Review the repository and compare the code; do not commit.", {}, schemas)
        self.assertEqual([step["phase"] for step in plan["steps"]], ["gather"])
        self.assertEqual(plan["steps"][0]["tools"], ["github.read_repository", "connected_github.search", "connected_github.fetch_file"])
        self.assertNotIn("propose_changes", str(plan["steps"]))

    def test_actual_routes_explain_dependencies_and_receipts(self):
        schemas = [namespace("analytics", "status", "run"), namespace("code_projects", "list", "run")]
        guidance = execution_guidance("Implement the code and analyze the dataset", {}, schemas)
        self.assertIn("explicit dependencies", guidance)
        self.assertIn("returned outputs and row coverage", guidance)


if __name__ == "__main__":
    unittest.main()
