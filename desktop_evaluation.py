"""Assemble non-voice comparisons from explicit, account-local captures."""
import json

from chat import ChatError
from response_evaluation import (MAX_FILE_BYTES, capture_template, checklist_row,
                                 desktop_cases, evaluate, matches_case)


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
                        or not matches_case(catalog[cid], record)):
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
    missing_evidence = {surface: {r["case_id"]: r["evidence_coverage"]["missing"]
                                  for r in report["results"] if r["surface"] == surface
                                  and r["evidence_coverage"]["missing"]}
                        for surface in ("april", "chatgpt")}
    coverage = {"total": len(rows), "captured": len(records), "missing": missing,
                "missing_evidence": missing_evidence,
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
        gaps = coverage["missing_evidence"][entry["surface"]].get(cid, [])
        if not gaps and cid not in coverage["missing"][entry["surface"]] and cid not in coverage["mismatched"]:
            continue
        entry = checklist_row(catalog[cid], entry)
        if gaps:
            entry["missing_evidence"] = gaps
        lines.append(json.dumps(entry, ensure_ascii=False))
    if not lines:
        raise ChatError("All non-voice pairs have matching settings and the required observations. Check human reviews separately.")
    return ("\n".join(lines) + "\n").encode()
