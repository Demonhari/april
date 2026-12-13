"""CI evidence is pinned, read-only and never inferred from missing permissions."""
import json
import unittest

import httpx

from publication_checks import publication_checks


class PublicationChecksTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.receipt = {"id":"publication", "repository":"owner/repo", "commit":"a" * 40,
                        "branch":"april/review-example", "base_branch":"main"}

    def transport(self, *, conclusions=(), statuses=(), denied=False):
        def handler(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.host, "api.github.com")
            self.assertEqual(request.headers["Authorization"], "Bearer scoped-token")
            if request.url.path.endswith("/check-runs"):
                self.assertIn("a" * 40, request.url.path)
                return httpx.Response(403, json={"secret":"not-for-ui"}) if denied else httpx.Response(200, json={
                    "total_count":len(conclusions), "check_runs":[{"name":"Suite", "status":"completed" if c else "in_progress", "conclusion":c} for c in conclusions]})
            if request.url.path.endswith("/status"):
                self.assertIn("a" * 40, request.url.path)
                return httpx.Response(200, json={"total_count":len(statuses), "statuses":[{"context":"Legacy CI", "state":s} for s in statuses]})
            self.assertEqual(request.url.params["head"], "owner:april/review-example")
            return httpx.Response(200, json=[{"number":7,"title":"Actual PR", "state":"open", "base":{"ref":"main"},
                "head":{"ref":"april/review-example", "sha":"a" * 40, "repo":{"full_name":"owner/repo"}}}])
        return httpx.MockTransport(handler)

    async def test_success_failure_pending_and_absent_checks_are_distinct(self):
        for conclusions, expected in [(("success",), "passed"), (("failure",), "failed"), ((None,), "pending"), ((), "not_reported")]:
            result = await publication_checks(self.receipt, "scoped-token", transport=self.transport(conclusions=conclusions))
            self.assertEqual(result["ci_state"], expected)
            self.assertTrue(result["pull_requests"][0]["matches_published_commit"])

    async def test_skipped_only_checks_cannot_certify_the_commit(self):
        result = await publication_checks(self.receipt,"scoped-token",transport=self.transport(conclusions=("neutral","skipped")))
        self.assertEqual(result["ci_state"],"incomplete")

    async def test_permission_failure_cannot_turn_successful_partial_statuses_green(self):
        result = await publication_checks(self.receipt, "scoped-token", transport=self.transport(statuses=("success",), denied=True))
        self.assertEqual(result["ci_state"], "incomplete")
        self.assertTrue(result["partial"]); self.assertIn("checks", result["errors"])
        self.assertNotIn("not-for-ui", json.dumps(result)); self.assertNotIn("scoped-token", json.dumps(result))

    async def test_incomplete_first_page_is_not_full_ci_success(self):
        def response(request):
            if request.url.path.endswith("/check-runs"):
                return httpx.Response(200,json={"total_count":101,"check_runs":[{"name":"one","conclusion":"success"}]})
            if request.url.path.endswith("/status"):
                return httpx.Response(200,json={"total_count":0,"statuses":[]})
            return httpx.Response(200,json=[])
        result = await publication_checks(self.receipt, "scoped-token", transport=httpx.MockTransport(response))
        self.assertEqual(result["ci_state"], "incomplete")
