"""Assessment of captured responses and reproducible regression comparisons.

Mechanical checks detect specific regressions, not factual correctness or
ChatGPT parity. The app's optional live runner captures separately authorized
text-only Responses requests; this module makes no calls and reads no secrets.
"""
import hashlib
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAX_FILE_BYTES = 20_000_000
SETTINGS = ("model", "effort", "memory", "tools", "mode")


def cases(path=None):
    path = Path(path) if path is not None else ROOT / "evals" / "response_cases.json"
    if path.stat().st_size > 1_000_000:
        raise ValueError("Evaluation cases exceed the local size limit.")
    raw = path.read_text(encoding="utf-8")
    value = json.loads(raw)
    rows = value.get("cases") if isinstance(value, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError("Use a bounded evaluation case list.")
    identifiers = set()
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                or not re.fullmatch(r"[a-z0-9_]{1,80}", row["id"]) or row["id"] in identifiers):
            raise ValueError("Evaluation case identifiers must be unique ordinary names.")
        if not isinstance(row.get("prompt"), str) or not 1 <= len(row["prompt"]) <= 40_000 or not isinstance(row.get("history"), list) or len(row["history"]) > 100:
            raise ValueError("Evaluation cases need a bounded prompt and history.")
        for turn in row["history"]:
            if not isinstance(turn, dict) or set(turn) != {"role", "content"} or turn["role"] not in {"user", "assistant"} or not isinstance(turn["content"], str) or len(turn["content"]) > 40_000:
                raise ValueError("Case history must contain only bounded user and assistant text.")
        if sum(len(turn["content"]) for turn in row["history"]) > 150_000:
            raise ValueError("Evaluation case history is too large.")
        checks = row.get("checks", {})
        if not isinstance(checks, dict) or set(checks) - {"contains_all", "excludes_any", "max_words", "malayalam", "no_tamil", "exact_response", "bullet_count"}:
            raise ValueError("Unknown mechanical evaluation check.")
        for name in ("contains_all", "excludes_any"):
            values = checks.get(name, [])
            if not isinstance(values, list) or len(values) > 50 or any(not isinstance(item, str) or not 1 <= len(item) <= 1000 for item in values):
                raise ValueError("Use bounded mechanical text checks.")
        for name, maximum in (("max_words", 100_000), ("bullet_count", 100)):
            if name in checks and (type(checks[name]) is not int or not 0 <= checks[name] <= maximum):
                raise ValueError("Invalid evaluation count check.")
        for name in ("malayalam", "no_tamil"):
            if name in checks and type(checks[name]) is not bool:
                raise ValueError("Invalid language check.")
        if "exact_response" in checks and (not isinstance(checks["exact_response"], str) or len(checks["exact_response"]) > 50_000):
            raise ValueError("Invalid exact response check.")
        if not isinstance(row.get("review", []), list) or len(row.get("review", [])) > 20 or any(not isinstance(item, str) or len(item) > 1000 for item in row.get("review", [])):
            raise ValueError("Use bounded human review criteria.")
        if "live_text" in row and type(row["live_text"]) is not bool:
            raise ValueError("Invalid live text eligibility.")
        identifiers.add(row["id"])
    return rows


def input_fingerprint(case):
    payload = {"history": case["history"], "prompt": case["prompt"]}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def capture_template(rows):
    return [{"case_id": case["id"], "surface": surface, "input_sha256": input_fingerprint(case),
             "model": "", "effort": "auto", "memory": "off", "tools": [], "mode": "unrecorded",
             "status": "complete", "response": "", "evidence": [], "human_review": {}}
            for case in rows for surface in ("april", "chatgpt")]


def mechanical_checks(case, response):
    checks, result = case.get("checks", {}), []
    for text in checks.get("contains_all", []):
        result.append({"check": "contains " + repr(text), "passed": text.casefold() in response.casefold()})
    for text in checks.get("excludes_any", []):
        result.append({"check": "excludes " + repr(text), "passed": text.casefold() not in response.casefold()})
    if "max_words" in checks:
        result.append({"check": "word limit", "passed": len(response.split()) <= checks["max_words"]})
    if checks.get("malayalam"):
        result.append({"check": "contains Malayalam script", "passed": bool(re.search(r"[\u0d00-\u0d7f]", response))})
    if checks.get("no_tamil"):
        result.append({"check": "no Tamil script", "passed": not bool(re.search(r"[\u0b80-\u0bff]", response))})
    if "exact_response" in checks:
        result.append({"check": "exact response", "passed": response.strip() == checks["exact_response"].strip()})
    if "bullet_count" in checks:
        count = sum(bool(re.match(r"^\s*(?:[-*+] |\d+[.)] )", line)) for line in response.splitlines())
        result.append({"check": "bullet count", "passed": count == checks["bullet_count"]})
    return result


def _validate_records(rows, records):
    if not isinstance(records, list) or len(records) > 200:
        raise ValueError("Use at most 200 captured response records.")
    by_id, captures = {case["id"]: case for case in rows}, {}
    for record in records:
        if not isinstance(record, dict) or record.get("case_id") not in by_id or record.get("surface") not in {"april", "chatgpt"}:
            raise ValueError("Unknown evaluation case or surface.")
        try:
            encoded = json.dumps(record, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError, RecursionError):
            raise ValueError("Captured response metadata must be bounded ordinary JSON.") from None
        if len(encoded) > 2_000_000:
            raise ValueError("One captured response record exceeds the size limit.")
        key = record["case_id"], record["surface"]
        if key in captures:
            raise ValueError("Duplicate captured response for one case and surface.")
        if not isinstance(record.get("response", ""), str) or len(record.get("response", "")) > 300_000:
            raise ValueError("A captured response must be text under 300,000 characters.")
        if record.get("status", "complete") not in {"complete", "failed", "stopped", "running"}:
            raise ValueError("Invalid captured response status.")
        for setting in ("model", "effort", "memory", "mode", "guidance_sha256"):
            if setting in record and (not isinstance(record[setting], str) or len(record[setting]) > 300):
                raise ValueError("Invalid captured model/settings metadata.")
        if not isinstance(record.get("tools", []), list) or len(record.get("tools", [])) > 100 or any(not isinstance(item, str) or len(item) > 200 for item in record.get("tools", [])):
            raise ValueError("Invalid captured tool metadata.")
        if not isinstance(record.get("evidence", []), list) or len(record.get("evidence", [])) > 100:
            raise ValueError("Invalid captured evidence list.")
        if not isinstance(record.get("human_review", {}), dict):
            raise ValueError("Human review must be an object of observations.")
        elapsed = record.get("elapsed_seconds")
        if elapsed is not None and (type(elapsed) not in (int, float) or not math.isfinite(elapsed) or not 0 <= elapsed <= 86_400):
            raise ValueError("Invalid captured elapsed time.")
        captures[key] = record
    return by_id, captures


def evaluate(rows, records):
    by_id, captures = _validate_records(rows, records)
    results = []
    for key, record in captures.items():
        response, case = record.get("response", ""), by_id[key[0]]
        matched = record.get("input_sha256") == input_fingerprint(case)
        complete = record.get("status", "complete") == "complete"
        status = ("capture_" + record["status"] if not complete else "missing_response" if not response.strip() else
                  "input_mismatch" if not matched else "needs_human_review")
        checks = mechanical_checks(case, response) if complete and response.strip() and matched else []
        results.append({"case_id": key[0], "surface": key[1], "input_matches": matched, "status": status,
                        "mechanical_checks": checks, "review_criteria": case.get("review", []),
                        "human_review": record.get("human_review", {}), "evidence": record.get("evidence", []),
                        "elapsed_seconds": record.get("elapsed_seconds"), "words": len(response.split()),
                        "response_sha256": hashlib.sha256(response.encode()).hexdigest()})
    comparisons = []
    for case in rows:
        a, b = captures.get((case["id"], "april")), captures.get((case["id"], "chatgpt"))
        reasons = []
        if not a or not b or not a.get("response", "").strip() or not b.get("response", "").strip():
            reasons.append("Both captured responses are required.")
        else:
            if any(r.get("input_sha256") != input_fingerprint(case) for r in (a, b)):
                reasons.append("Captured input does not match the case.")
            if any(r.get("status", "complete") != "complete" for r in (a, b)):
                reasons.append("Both captures must be complete.")
            for setting in ("model", "effort", "memory", "tools"):
                if setting not in a or setting not in b or a.get(setting) != b.get(setting) or (setting == "model" and not a.get(setting)):
                    reasons.append("Different or unrecorded " + setting + " settings.")
            if a.get("mode") != b.get("mode") or a.get("mode") in {None, "", "unrecorded"}:
                reasons.append("Different or unrecorded execution modes.")
        comparisons.append({"case_id": case["id"], "matched_setup": not reasons, "limitations": reasons,
                            "verdict": "Human judgment required; mechanical checks are not a parity score."})
    checks = [check for result in results for check in result["mechanical_checks"]]
    return {"schema_version": 2, "offline": True, "model_calls": 0, "results": results, "comparisons": comparisons,
            "summary": {"cases": len(rows), "captures": len(records), "complete_captures": sum(result["status"] == "needs_human_review" for result in results),
                        "mechanical_checks": len(checks), "failed_checks": sum(not check["passed"] for check in checks),
                        "reviewed_captures": sum(bool(result["human_review"]) for result in results)},
            "limitations": ["Captured responses and evidence are supplied by the evaluator, not independently fetched.",
                            "A matching model label does not establish identical hidden product context or tools.",
                            "No aggregate ChatGPT parity percentage is inferred from these checks."]}


def compare_baseline(rows, records, baseline):
    """Compare only complete same-case captures with identical recorded settings."""
    report, before = evaluate(rows, records), evaluate(rows, baseline)
    _, current = _validate_records(rows, records)
    _, previous = _validate_records(rows, baseline)
    old_results = {(row["case_id"], row["surface"]): row for row in before["results"]}
    comparisons, regressions = [], []
    for result in report["results"]:
        key = result["case_id"], result["surface"]
        old, new = previous.get(key), current[key]
        old_result = old_results.get(key)
        reasons = []
        if not old_result:
            reasons.append("No baseline capture for this case and surface.")
        elif old_result["status"] != "needs_human_review" or result["status"] != "needs_human_review":
            reasons.append("Both current and baseline captures must have complete matched inputs.")
        if old:
            for setting in SETTINGS:
                if old.get(setting) != new.get(setting) or (setting in {"model", "effort", "memory", "tools", "mode"} and (setting not in old or setting not in new or (setting == "model" and not old[setting] or setting == "mode" and old.get(setting) in {"", "unrecorded"}))):
                    reasons.append("Different or unrecorded " + setting + " settings.")
        failures, improvements = [], []
        if not reasons:
            old_checks = {check["check"]: check["passed"] for check in old_result["mechanical_checks"]}
            for check in result["mechanical_checks"]:
                if old_checks.get(check["check"]) is True and not check["passed"]:
                    failures.append(check["check"])
                elif old_checks.get(check["check"]) is False and check["passed"]:
                    improvements.append(check["check"])
        entry = {"case_id": key[0], "surface": key[1], "comparable": not reasons, "limitations": reasons,
                 "regressions": failures, "improvements": improvements,
                 "response_changed": bool(old_result and old_result["response_sha256"] != result["response_sha256"]),
                 "app_guidance_changed": bool(old and old.get("guidance_sha256") != new.get("guidance_sha256"))}
        comparisons.append(entry)
        regressions.extend({"case_id": key[0], "surface": key[1], "check": check} for check in failures)
    report["baseline"] = {"comparisons": comparisons, "regressions": regressions,
        "note": "A changed answer or latency is not automatically a regression. Only previously passing mechanical checks that now fail under matching recorded settings are flagged."}
    return report


def markdown_report(report):
    def safe(value):
        return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("<", "&lt;").replace(">", "&gt;")
    summary = report["summary"]
    lines = ["# Response evaluation", "", f"{summary['complete_captures']} complete captures · {summary['mechanical_checks']} mechanical checks · {summary['failed_checks']} failed checks.", "",
             "Mechanical checks do not establish factual correctness or product parity. Human review remains necessary.", "",
             "| Case | Surface | Capture status | Failed checks | Human review |", "| --- | --- | --- | --- | --- |"]
    for row in report["results"]:
        failed = "; ".join(check["check"] for check in row["mechanical_checks"] if not check["passed"]) or "None recorded"
        lines.append("| " + " | ".join(map(safe, (row["case_id"], row["surface"], row["status"], failed, "Recorded" if row["human_review"] else "Needed"))) + " |")
    if "baseline" in report:
        lines.extend(["", "## Baseline regressions", ""])
        for row in report["baseline"]["comparisons"]:
            text = "; ".join(row["regressions"]) if row["regressions"] else "; ".join(row["limitations"]) if not row["comparable"] else "No mechanical regression detected"
            lines.append("- " + safe(row["case_id"] + " / " + row["surface"]) + ": " + safe(text))
    for row in report["results"]:
        lines.extend(["", "## " + safe(row["case_id"] + " / " + row["surface"]), ""])
        lines.extend("- " + safe(criterion) for criterion in row["review_criteria"])
        if row["human_review"]:
            lines.extend(["", "Recorded human observations:", ""])
            lines.extend("- " + safe(key) + ": " + safe(value) for key, value in row["human_review"].items())
    lines.extend(["", "## Limits", "", *["- " + safe(note) for note in report["limitations"]]])
    return "\n".join(lines) + "\n"


def read_records(path):
    path = Path(path)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("Captured evaluation file is too large.")
    text = path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]
