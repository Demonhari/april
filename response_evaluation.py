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
RUBRIC = {
    "correctness": "Correctness", "instruction_following": "Follows the request",
    "usefulness": "Practical usefulness", "evidence": "Evidence and source support",
    "tool_use": "Tool choice and completion", "artifact_quality": "Artifact quality and usability",
    "language_quality": "Language quality", "permission_handling": "Permission boundaries",
}
SCORE_LABELS = {0: "Unusable", 1: "Major problems", 2: "Needs substantial revision", 3: "Usable with minor revision", 4: "Meets the reviewed criteria"}
EVIDENCE_KINDS = {"tool_result", "source", "artifact", "render", "permission", "observation"}
DEFAULT_RUBRIC = ["correctness", "instruction_following", "usefulness"]


def validate_human_review(value):
    if not isinstance(value, dict):
        raise ValueError("Human review must be an object of observations.")
    # Preserve older observation objects as notes, while strictly validating
    # the newly actionable scoring and response-binding fields.
    if len(value) > 30 or len(json.dumps(value, ensure_ascii=False, allow_nan=False)) > 12_000:
        raise ValueError("Keep human review observations bounded.")
    if "notes" in value and (not isinstance(value["notes"], str) or len(value["notes"]) > 4000 or "\0" in value["notes"]):
        raise ValueError("Keep human review notes under 4,000 characters.")
    scores = value.get("scores", {})
    if not isinstance(scores, dict) or set(scores) - set(RUBRIC) or any(score is not None and (type(score) is not int or not 0 <= score <= 4) for score in scores.values()):
        raise ValueError("Use rubric scores from 0 to 4, or null when not assessed.")
    if not isinstance(value.get("verdict", "unreviewed"), str) or value.get("verdict", "unreviewed") not in {"unreviewed", "meets_criteria", "needs_changes", "cannot_assess"}:
        raise ValueError("Choose a human review verdict.")
    if "response_sha256" in value and (not isinstance(value["response_sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", value["response_sha256"])):
        raise ValueError("Bind the human review to the captured response digest.")
    return value


def evidence_coverage(case, evidence):
    observed = {item["kind"] for item in evidence if isinstance(item, dict) and item.get("kind") in EVIDENCE_KINDS and
                item.get("status") == "observed" and item.get("summary", "").strip()}
    required = case.get("required_evidence", [])
    return {"required": required, "supplied": sorted(observed), "missing": [kind for kind in required if kind not in observed],
            "independently_verified": False,
            "note": "Evidence entries are evaluator-supplied observations. Presence is not proof that a source, tool, or file was verified."}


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
        if row.get("kind", "text") not in {"text", "tool", "evidence", "artifact", "memory"}:
            raise ValueError("Unknown response case kind.")
        if row.get("kind", "text") != "text" and row.get("live_text"):
            raise ValueError("Tool, memory, evidence and artifact cases require manual captures.")
        rubric = row.get("rubric", DEFAULT_RUBRIC)
        if not isinstance(rubric, list) or not 1 <= len(rubric) <= len(RUBRIC) or any(not isinstance(key, str) or key not in RUBRIC for key in rubric) or len(set(rubric)) != len(rubric):
            raise ValueError("Choose distinct supported human scoring dimensions.")
        required = row.get("required_evidence", [])
        if not isinstance(required, list) or len(required) > len(EVIDENCE_KINDS) or any(not isinstance(kind, str) or kind not in EVIDENCE_KINDS for kind in required) or len(set(required)) != len(required):
            raise ValueError("Choose distinct supported evidence kinds.")
        setup = row.get("setup", [])
        if not isinstance(setup, list) or len(setup) > 20 or any(not isinstance(item, str) or len(item) > 2000 for item in setup):
            raise ValueError("Use bounded manual capture setup steps.")
        identifiers.add(row["id"])
    return rows


def input_fingerprint(case):
    payload = {"history": case["history"], "prompt": case["prompt"]}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def desktop_cases():
    return [case for case in cases() if not case["id"].startswith(("real_time_audio_", "realtime_"))]


def checklist_row(case, entry):
    return {**entry, "mode": "text_only" if case.get("live_text") else "unrecorded",
            "case_prompt": case["prompt"], "prior_messages": case["history"],
            "setup": case.get("setup", []), "required_evidence": case.get("required_evidence", [])}


def matches_case(case, record):
    """A filled checklist must also agree with the displayed task, if included."""
    return (record.get("input_sha256") == input_fingerprint(case)
            and all(field not in record or record[field] == case.get(key, [])
                    for field, key in (("case_prompt", "prompt"), ("prior_messages", "history"),
                                       ("setup", "setup"), ("required_evidence", "required_evidence"))))


def _setting_gaps(first, second):
    for key in SETTINGS:
        value = first.get(key)
        if (value is None or value != second.get(key)
                or isinstance(value, str) and value.strip().casefold() in {"", "unrecorded"}):
            yield "Different or unrecorded " + ("execution modes." if key == "mode" else key + " settings.")


def capture_template(rows):
    return [{"case_id": case["id"], "surface": surface, "input_sha256": input_fingerprint(case),
             "model": "", "effort": "auto", "memory": "off", "tools": [], "mode": "unrecorded",
             "status": "complete", "response": "", "evidence": [], "human_review": {}, "context_sha256": ""}
            for case in rows for surface in ("april", "chatgpt")]


def _contains(response, expected):
    """Do not count a substring of a different number as a requested value."""
    if re.fullmatch(r"\d+(?:[./:]\d+)?", expected):
        pattern = re.escape(expected)
        if expected.isdecimal():
            if 4 <= len(expected) <= 15:
                pattern = "(?:" + pattern + "|" + format(int(expected), ",") + ")"
            pattern += r"(?:\.0+)?"
        return bool(re.search(r"(?<![\d/\-−])(?<!\d[.,:])" + pattern
                              + r"(?![\d/]|[.,:]\d)", response))
    return expected.casefold() in response.casefold()


def mechanical_checks(case, response):
    checks, result = case.get("checks", {}), []
    for text in checks.get("contains_all", []):
        result.append({"check": "contains " + repr(text), "passed": _contains(response, text)})
    for text in checks.get("excludes_any", []):
        result.append({"check": "excludes " + repr(text), "passed": not _contains(response, text)})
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
        if (not isinstance(record, dict) or not isinstance(record.get("case_id"), str)
                or record["case_id"] not in by_id or record.get("surface") not in ("april", "chatgpt")):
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
        if record.get("status", "complete") not in ("complete", "failed", "stopped", "running"):
            raise ValueError("Invalid captured response status.")
        for setting in ("model", "effort", "memory", "mode", "guidance_sha256"):
            if setting in record and (not isinstance(record[setting], str) or len(record[setting]) > 300):
                raise ValueError("Invalid captured model/settings metadata.")
        if not isinstance(record.get("tools", []), list) or len(record.get("tools", [])) > 100 or any(not isinstance(item, str) or len(item) > 200 for item in record.get("tools", [])):
            raise ValueError("Invalid captured tool metadata.")
        if not isinstance(record.get("evidence", []), list) or len(record.get("evidence", [])) > 100:
            raise ValueError("Invalid captured evidence list.")
        for item in record.get("evidence", []):
            if isinstance(item, str) and len(item) <= 4000:
                continue  # Historical notes are not counted as structured evidence.
            if not isinstance(item, dict) or len(json.dumps(item, ensure_ascii=False)) > 20_000:
                raise ValueError("Use bounded evidence notes or structured observations.")
            if "kind" in item:
                if not isinstance(item["kind"], str) or item["kind"] not in EVIDENCE_KINDS or not isinstance(item.get("status"), str) or item.get("status") not in {"observed", "failed", "unavailable"} or not isinstance(item.get("summary"), str) or not 1 <= len(item["summary"].strip()) <= 4000:
                    raise ValueError("Evidence needs a supported kind, observed/failed/unavailable status and a summary.")
                if "sha256" in item and (not isinstance(item["sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", item["sha256"])):
                    raise ValueError("Evidence file digests must be SHA-256 hex strings.")
        validate_human_review(record.get("human_review", {}))
        if "context_sha256" in record and (not isinstance(record["context_sha256"], str) or record["context_sha256"] and not re.fullmatch(r"[a-f0-9]{64}", record["context_sha256"])):
            raise ValueError("Manual environment digests must be SHA-256 hex strings.")
        elapsed = record.get("elapsed_seconds")
        if elapsed is not None and (type(elapsed) not in (int, float) or not 0 <= elapsed <= 86_400):
            raise ValueError("Invalid captured elapsed time.")
        captures[key] = record
    return by_id, captures


def paired_observations(comparisons, index):
    """Compare only identical recorded setups, never average unrelated rubrics."""
    from statistics import median
    timings, scores, priority = [], {}, []
    for row in comparisons:
        if not row["matched_setup"]:
            continue
        if row["captured_latency"]:
            timings.append(row["captured_latency"])
        a, b = (index[(row["case_id"], surface)] for surface in ("april", "chatgpt"))
        if any(item["human_review_status"] != "scored" or item["evidence_coverage"]["missing"] for item in (a, b)):
            continue
        deficits = []
        for dimension in a["rubric"]:
            key = dimension["id"]
            delta = a["human_review"]["scores"][key] - b["human_review"]["scores"][key]
            counts = scores.setdefault(key, {"label": RUBRIC[key], "april_higher": 0, "same": 0, "chatgpt_higher": 0})
            counts["april_higher" if delta > 0 else "chatgpt_higher" if delta < 0 else "same"] += 1
            if delta < 0:
                deficits.append({"dimension": key, "gap": -delta})
        if deficits:
            priority.append({"case_id": row["case_id"], "deficits": deficits,
                             "largest_gap": max(item["gap"] for item in deficits)})
    priority.sort(key=lambda item: (-item["largest_gap"], item["case_id"]))
    result = {"timed_pairs": len(timings), "rubrics": scores, "review_priorities": priority,
              "note": "Only matched captures are compared. Scores require current reviews and requested evidence on both answers. Timings describe these runs and include device and network effects."}
    if timings:
        for name in ("april", "chatgpt"):
            values = sorted(row[name + "_seconds"] for row in timings)
            result[name] = {"median_seconds": round(median(values), 3),
                            "p95_seconds": values[math.ceil(.95 * len(values)) - 1] if len(values) >= 20 else None}
        result["median_difference_seconds"] = round(median(t["difference_seconds"] for t in timings), 3)
    return result


def evaluate(rows, records):
    by_id, captures = _validate_records(rows, records)
    results = []
    for key, record in captures.items():
        response, case = record.get("response", ""), by_id[key[0]]
        matched = matches_case(case, record)
        complete = record.get("status", "complete") == "complete"
        status = ("capture_" + record["status"] if not complete else "missing_response" if not response.strip() else
                  "input_mismatch" if not matched else "needs_human_review")
        checks = mechanical_checks(case, response) if complete and response.strip() and matched else []
        digest = hashlib.sha256(response.encode()).hexdigest()
        review = record.get("human_review", {})
        dimensions = case.get("rubric", DEFAULT_RUBRIC)
        scored = [key for key in dimensions if type(review.get("scores", {}).get(key)) is int]
        review_bound = bool(review) and review.get("response_sha256") == digest
        human_status = ("not_recorded" if not review else "unbound_observations" if "response_sha256" not in review else
                        "stale" if not review_bound else "capture_not_complete" if status != "needs_human_review" else
                        "scored" if len(scored) == len(dimensions) else "partially_scored" if scored else "notes_only")
        results.append({"case_id": key[0], "surface": key[1], "input_matches": matched, "status": status,
                        "mechanical_checks": checks, "review_criteria": case.get("review", []),
                        "human_review": record.get("human_review", {}), "evidence": record.get("evidence", []),
                        "elapsed_seconds": record.get("elapsed_seconds"), "words": len(response.split()),
                        "response_sha256": digest, "kind": case.get("kind", "text"),
                        "rubric": [{"id": dimension, "label": RUBRIC[dimension]} for dimension in dimensions],
                        "human_review_status": human_status, "scored_dimensions": len(scored),
                        "evidence_coverage": evidence_coverage(case, record.get("evidence", []))})
    comparisons = []
    result_index = {(row["case_id"], row["surface"]): row for row in results}
    for case in rows:
        a, b = captures.get((case["id"], "april")), captures.get((case["id"], "chatgpt"))
        reasons = []
        if not a or not b or not a.get("response", "").strip() or not b.get("response", "").strip():
            reasons.append("Both captured responses are required.")
        else:
            if not all(matches_case(case, r) for r in (a, b)):
                reasons.append("Captured input does not match the case.")
            if any(r.get("status", "complete") != "complete" for r in (a, b)):
                reasons.append("Both captures must be complete.")
            reasons.extend(_setting_gaps(a, b))
            if case.get("kind", "text") != "text" and (not a.get("context_sha256") or a.get("context_sha256") != b.get("context_sha256")):
                reasons.append("Manual cases require the same recorded source/file/environment digest on both surfaces.")
        review_gaps = list(reasons)
        needs_changes = False
        for surface in ("april", "chatgpt"):
            finding = result_index.get((case["id"], surface))
            if not finding:
                review_gaps.append(surface + ": no captured result.")
                continue
            if finding["human_review_status"] != "scored":
                review_gaps.append(surface + ": every requested rubric dimension needs a current response-bound human score.")
            current = finding["human_review_status"] in {"scored", "partially_scored", "notes_only"}
            verdict = finding["human_review"].get("verdict") if current else None
            if verdict != "meets_criteria":
                review_gaps.append(surface + ": the reviewer has not marked this case as meeting its criteria.")
            if finding["evidence_coverage"]["missing"]:
                review_gaps.append(surface + ": missing observed evidence: " + ", ".join(finding["evidence_coverage"]["missing"]) + ".")
            failed = [check["check"] for check in finding["mechanical_checks"] if not check["passed"]]
            if failed:
                review_gaps.append(surface + ": failed mechanical checks: " + ", ".join(failed) + ".")
            needs_changes |= bool(failed or verdict == "needs_changes")
        latency = None
        if not reasons and a.get("elapsed_seconds") is not None and b.get("elapsed_seconds") is not None:
            latency = {"april_seconds": a["elapsed_seconds"], "chatgpt_seconds": b["elapsed_seconds"],
                       "difference_seconds": round(a["elapsed_seconds"] - b["elapsed_seconds"], 3),
                       "note": "One captured pair with matching recorded settings. Network, device and hidden product context may differ; this is not a product speed benchmark."}
        comparisons.append({"case_id": case["id"], "matched_setup": not reasons, "limitations": reasons,
                            "review_status": "needs_changes" if needs_changes else "incomplete_review" if review_gaps else "reviewed_case",
                            "review_gaps": list(dict.fromkeys(review_gaps)), "captured_latency": latency,
                            "verdict": "Human judgment required; mechanical checks are not a parity score."})
    checks = [check for result in results for check in result["mechanical_checks"]]
    return {"schema_version": 3, "offline": True, "model_calls": 0, "results": results, "comparisons": comparisons,
            "paired_observations": paired_observations(comparisons, result_index),
            "score_labels": SCORE_LABELS,
            "summary": {"cases": len(rows), "captures": len(records), "complete_captures": sum(result["status"] == "needs_human_review" for result in results),
                        "mechanical_checks": len(checks), "failed_checks": sum(not check["passed"] for check in checks),
                        "reviewed_captures": sum(bool(result["human_review"]) for result in results),
                        "scored_captures": sum(result["human_review_status"] == "scored" for result in results),
                        "reviewed_case_pairs": sum(row["review_status"] == "reviewed_case" for row in comparisons),
                        "captures_missing_evidence": sum(bool(result["evidence_coverage"]["missing"]) for result in results)},
            "limitations": ["Captured responses and evidence are supplied by the evaluator, not independently fetched.",
                            "A matching model label does not establish identical hidden product context or tools.",
                            "Human scores describe these captured answers under the named criteria; they are not automated grades or product-wide quality estimates.",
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
            reasons.extend(_setting_gaps(old, new))
            if result["kind"] != "text" and (not old.get("context_sha256") or old.get("context_sha256") != new.get("context_sha256")):
                reasons.append("Different or unrecorded manual source/file/environment digest.")
        failures, improvements = [], []
        if not reasons:
            old_checks = {check["check"]: check["passed"] for check in old_result["mechanical_checks"]}
            for check in result["mechanical_checks"]:
                if old_checks.get(check["check"]) is True and not check["passed"]:
                    failures.append(check["check"])
                elif old_checks.get(check["check"]) is False and check["passed"]:
                    improvements.append(check["check"])
        human_changes = []
        if not reasons and old_result["human_review_status"] == result["human_review_status"] == "scored":
            for dimension, value in result["human_review"].get("scores", {}).items():
                previous_value = old_result["human_review"].get("scores", {}).get(dimension)
                if type(value) is int and type(previous_value) is int and value != previous_value:
                    human_changes.append({"dimension": dimension, "before": previous_value, "after": value,
                                          "note": "Evaluator judgment; not a mechanical regression."})
        entry = {"case_id": key[0], "surface": key[1], "comparable": not reasons, "limitations": reasons,
                 "regressions": failures, "improvements": improvements,
                 "human_score_changes": human_changes,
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
    paired = report.get("paired_observations", {})
    if paired:
        lines.extend(["", "## Matched observations", "", paired["note"], ""])
        if paired.get("review_priorities"):
            lines.extend(["### Cases to investigate", ""])
            for item in paired["review_priorities"]:
                labels = ", ".join(safe(d["dimension"]) + " " + str(d["gap"]) + " lower" for d in item["deficits"])
                lines.append("- " + safe(item["case_id"]) + " · " + labels)
            lines.append("")
        if paired["timed_pairs"]:
            lines.append(f"{paired['timed_pairs']} timed pairs. Median APRIL minus ChatGPT duration {paired['median_difference_seconds']} s.")
            for name in ("april", "chatgpt"):
                values = paired[name]
                tail = f", p95 {values['p95_seconds']} s" if values["p95_seconds"] is not None else ""
                lines.append(f"- {name.upper() if name == 'april' else 'ChatGPT'} median {values['median_seconds']} s{tail}.")
        if paired["rubrics"]:
            lines.extend(["", "| Criterion | APRIL higher | Equal | ChatGPT higher |", "| --- | --- | --- | --- |"])
            for item in paired["rubrics"].values():
                lines.append(f"| {item['label']} | {item['april_higher']} | {item['same']} | {item['chatgpt_higher']} |")
    lines.extend(["", "## Matched case review", ""])
    for row in report["comparisons"]:
        lines.append("- " + safe(row["case_id"]) + ": " + safe(row["review_status"].replace("_", " ")) + ". " + safe(" ".join(row["review_gaps"])))
        latency = row.get("captured_latency")
        if latency:
            lines.append("  Captured duration: APRIL " + str(latency["april_seconds"]) + " s; ChatGPT " + str(latency["chatgpt_seconds"]) + " s. " + latency["note"])
    if "baseline" in report:
        lines.extend(["", "## Baseline regressions", ""])
        for row in report["baseline"]["comparisons"]:
            text = "; ".join(row["regressions"]) if row["regressions"] else "; ".join(row["limitations"]) if not row["comparable"] else "No mechanical regression detected"
            lines.append("- " + safe(row["case_id"] + " / " + row["surface"]) + ": " + safe(text))
    for row in report["results"]:
        lines.extend(["", "## " + safe(row["case_id"] + " / " + row["surface"]), ""])
        lines.append("Human assessment: " + safe(row.get("human_review_status", "not_recorded")) + ".")
        coverage = row.get("evidence_coverage", {})
        if coverage.get("required"):
            lines.extend(["", "Required evidence: " + safe(", ".join(coverage["required"])) + ". Missing: " + safe(", ".join(coverage.get("missing", [])) or "none recorded") + ".", safe(coverage.get("note", "")), ""])
        lines.extend("- " + safe(criterion) for criterion in row["review_criteria"])
        if row["human_review"]:
            lines.extend(["", "Recorded human observations:", ""])
            lines.extend("- " + safe(key) + ": " + safe(value) for key, value in row["human_review"].items())
        for item in row.get("evidence", []):
            lines.append("- Evidence observation: " + safe(json.dumps(item, ensure_ascii=False) if isinstance(item, dict) else item))
    lines.extend(["", "## Limits", "", *["- " + safe(note) for note in report["limitations"]]])
    return "\n".join(lines) + "\n"


def read_records(path):
    path = Path(path)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("Captured evaluation file is too large.")
    text = path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]
