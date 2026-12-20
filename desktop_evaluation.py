"""Assemble non-voice comparisons from explicit, account-local captures."""
import json

from chat import ChatError
from response_evaluation import MAX_FILE_BYTES, cases, capture_template, evaluate, input_fingerprint


def desktop_cases():
    return [case for case in cases() if not case["id"].startswith(("real_time_audio_", "realtime_"))]


def combine(runs, owner, identifiers):
    if (not isinstance(identifiers, list) or len(identifiers) > 50
            or any(not isinstance(k, str) or not k or len(k) > 80 for k in identifiers)
            or len(set(identifiers)) != len(identifiers)):
        raise ChatError("Choose up to 50 distinct saved runs.")
    rows = desktop_cases()
    catalog = {row["id"]: row for row in rows}
    accepted, sources = {}, {}
    skipped = 0
    size = 0
    # Use the latest complete matching prompt per surface. Never select a
    # result based on a passing check, a favourable score or the model label.
    with runs.store.lock:
        for ident in identifiers:
            run = runs.get(owner, ident)
            if run["status"] == "running":
                raise ChatError("Wait for the selected evaluation to stop before combining it.")
            originals = {r["id"]: r for r in run["cases"]}
            for record in run["captures"]:
                cid, surface = record["case_id"], record["surface"]
                key = cid, surface
                if (cid not in catalog or originals.get(cid) != catalog[cid]
                        or record.get("status", "complete") != "complete"
                        or not record.get("response", "").strip()
                        or record.get("input_sha256") != input_fingerprint(catalog[cid])):
                    skipped += 1
                    continue
                stamp = (run["created"], ident)
                if key in sources:
                    skipped += 1
                    if sources[key] >= stamp:
                        continue
                    size -= len(json.dumps(accepted[key], ensure_ascii=False).encode())
                size += len(json.dumps(record, ensure_ascii=False).encode())
                if size > MAX_FILE_BYTES - 1000:
                    raise ChatError("Selected captures exceed 20 MB. Compare smaller groups of runs.")
                accepted[key] = record
                sources[key] = stamp
    records = [accepted[(cid, surface)] for cid in catalog for surface in ("april", "chatgpt")
               if (cid, surface) in accepted]
    report = evaluate(rows, records)
    missing = {s: [c for c in catalog if (c, s) not in accepted] for s in ("april", "chatgpt")}
    missing_text = [c for c in missing["april"] if catalog[c].get("live_text")]
    pairs = report["comparisons"]
    matched = [p["case_id"] for p in pairs if p["matched_setup"]]
    mismatched = [cid for cid in catalog if cid not in matched and all(cid not in ids for ids in missing.values())]
    coverage = {"total": len(rows), "captured": len(records), "missing": missing,
                "next_batch": missing_text[:10], "missing_text": len(missing_text),
                "matched": len(matched), "mismatched": mismatched, "excluded": skipped,
                "reviewed": report["summary"]["reviewed_case_pairs"],
                "failed_checks": report["summary"]["failed_checks"],
                "needs_changes": [p["case_id"] for p in pairs if p["review_status"] == "needs_changes"]}
    return rows, records, coverage, [{"case_id": r["case_id"], "surface": r["surface"],
            "run_id": sources[r["case_id"], r["surface"]][1]} for r in records]


def missing_template(rows, coverage):
    catalog = {row["id"]: row for row in rows}
    lines = []
    for entry in capture_template(rows):
        cid = entry["case_id"]
        if cid not in coverage["missing"][entry["surface"]] and cid not in coverage["mismatched"]:
            continue
        case = catalog[cid]
        entry["mode"] = "text_only" if case.get("live_text") else "unrecorded"
        entry["case_prompt"] = case["prompt"]
        entry["prior_messages"] = case["history"]
        entry["setup"] = case.get("setup", [])
        entry["required_evidence"] = case.get("required_evidence", [])
        lines.append(json.dumps(entry, ensure_ascii=False))
    if not lines:
        raise ChatError("Every non-voice case has a pair with matching settings.")
    return ("\n".join(lines) + "\n").encode()
