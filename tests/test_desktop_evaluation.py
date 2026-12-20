"""Offline transport doubles exercise every non-voice case without claiming live parity."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chat import ChatError
from desktop_evaluation import combine, desktop_cases, missing_template
from response_evaluation import capture_template
from tests import test_response_eval_live as live


class DesktopComparisonTests(unittest.TestCase):
    setUp = live.LiveEvaluationTests.setUp
    tearDown = live.LiveEvaluationTests.tearDown
    run_case = live.LiveEvaluationTests.run_case

    def test_all_nonvoice_cases_combine_four_batches_and_manual_pairs_without_auto_sending(self):
        rows = desktop_cases()
        self.assertEqual(len(rows), 94)
        empty = self.bridge.desktop_comparison([])["value"]
        self.assertEqual((empty["matched"], empty["missing_text"]), (0, 40))
        self.assertEqual(len(missing_template(rows, empty).splitlines()), 188)
        seen = []
        async def fixture(account, model, prompt, delta, **kwargs):
            seen.append(prompt)
            delta("Offline transport fixture only")
        runs = []
        for _ in range(4):
            batch = self.bridge.desktop_comparison(runs)["value"]["next_batch"]
            self.assertEqual(len(batch), 10)
            runs.append(self.run_case(fixture, batch)["value"]["id"])
        self.assertEqual(len(seen), 40)
        partial = self.bridge.desktop_comparison(runs)["value"]
        self.assertEqual(partial["next_batch"], [])
        self.assertEqual(len(partial["missing"]["april"]), 54)
        manual = [json.loads(line) for line in missing_template(rows, partial).splitlines()]
        self.assertEqual(len(manual), 148)
        for record in manual:
            record.update(response="Offline capture fixture", model="model", effort="auto")
            if record["mode"] != "text_only":
                record.update(mode="manual", context_sha256="a"*64)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "fixtures.jsonl"
            path.write_text("\n".join(json.dumps(r) for r in manual))
            with patch.object(self.bridge, "_pick", return_value=path):
                runs.append(self.bridge.import_response_evaluation()["value"]["id"])
        combined = self.bridge.desktop_comparison(runs, "save")["value"]
        summary = combined["coverage"]
        self.assertEqual((summary["matched"], summary["captured"], summary["reviewed"]), (94, 188, 0))
        self.assertEqual(len(seen), 40)
        report = self.bridge.response_evaluation_report(combined["id"])["value"]
        self.assertEqual(len(report["report"]["comparisons"]), 94)
        self.assertEqual(len(report["run"]["settings"]["sources"]), 188)
        self.assertEqual(report["report"]["model_calls"], 0)

    def test_wrong_account_stale_prompt_incomplete_and_wrong_settings_cannot_pass(self):
        store = self.bridge.store
        runs = self.bridge._evaluation_store()
        rows = desktop_cases()[:2]
        captures = capture_template(rows)
        for capture in captures:
            capture.update(model="model", mode="text_only", response="Example")
        captures[1]["model"] = "other"
        captures[2]["status"] = "stopped"
        captures[3]["input_sha256"] = "a"*64
        ident = runs.begin("owner", store.create("owner"), rows, {}, records=captures, source="imported")
        with self.assertRaises(ChatError):
            combine(runs, "other", [ident])
        with self.assertRaises(ChatError):
            combine(runs, "owner", [ident, ident])
        report = self.bridge.desktop_comparison([ident])["value"]
        self.assertEqual(report["matched"], 0)
        self.assertEqual(report["excluded"], 2)
        self.assertEqual(report["mismatched"], [rows[0]["id"]])
        self.assertEqual(len(missing_template(desktop_cases(), report).splitlines()), 188)
