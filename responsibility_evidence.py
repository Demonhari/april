"""Stable, bounded comparisons of saved responsibility evidence.

These observations never establish urgency, success or permission. The same
normalization is used by attention reviews and scheduled read-only monitors.
"""
import json


def comparison_evidence(value, key=""):
    """Exclude clocks and repeated delivery identifiers, retaining outcomes."""
    if isinstance(value, dict):
        if key == "latest_event":
            return {"evidence_digest": value.get("evidence_digest", "")}
        return {name: comparison_evidence(item, name) for name, item in value.items()
                if name not in {"created", "updated", "next_due", "last_run", "chat_id", "run_id"}}
    if isinstance(value, list):
        return [comparison_evidence(item, key) for item in value]
    if key == "monitor_state" and value in {"baseline", "changed", "unchanged"}:
        return "evidence_present"
    if key == "state" and value in {"queued", "running"}:
        return "scheduled"
    return value


def evidence_changes(previous, current, limit=40):
    """Report changed saved fields, without inferring what the owner should do."""
    if isinstance(previous, dict) and previous.get("truncated"):
        return {"available": False, "items": [], "truncated": True,
                "note": "The saved evidence exceeded the comparison budget. Inspect linked results before reviewing."}
    if not isinstance(previous, dict) or previous.get("version") != 1:
        return {"available": False, "items": [], "truncated": False,
                "note": "Record a review to establish a comparison baseline for these sources."}
    before = previous.get("sources")
    if not isinstance(before, dict) or before.get("truncated") or current.get("truncated"):
        return {"available": False, "items": [], "truncated": True,
                "note": "The saved evidence exceeded the comparison budget. Inspect linked results before reviewing."}
    changes = []

    def display(value):
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
        return text[:600] + ("…" if len(text) > 600 else "")

    def fields(old, new, prefix=""):
        if isinstance(old, dict) and isinstance(new, dict):
            for name in sorted(set(old) | set(new)):
                yield from fields(old.get(name), new.get(name), prefix + ("." if prefix else "") + name)
        elif old != new:
            yield prefix, display(old), display(new)

    def entities(source, kind):
        if kind == "latest_started_action":
            value = source.get(kind)
            return {str(value.get("work_id", "latest")): value} if isinstance(value, dict) else {}
        return {str(row.get("id", "")): row for row in source.get(kind, []) if isinstance(row, dict)}

    count = 0
    for kind in ("work", "schedules", "latest_started_action"):
        old, new = entities(before, kind), entities(current, kind)
        for ident in sorted(set(old) | set(new)):
            for field, prior, after in fields(old.get(ident), new.get(ident)):
                count += 1
                if len(changes) < limit:
                    row = new.get(ident) or old.get(ident) or {}
                    changes.append({"kind": kind, "source_id": ident,
                                    "title": str(row.get("title", ident))[:160],
                                    "field": field or "source", "before": prior, "after": after})
    return {"available": True, "items": changes, "total": count, "truncated": count > limit,
            "note": "Changes compare saved outcomes with your last review; new run identifiers and clock ticks are ignored."}


def attention_brief(records):
    """Explain attention from real saved states, with no invented deadlines."""
    counts = {"blocked": 0, "awaiting_review": 0, "changed": 0, "ready": 0, "due": 0, "paused": 0}
    for row in records:
        if row["state"] != "active":
            counts["paused"] += 1
            row["attention_reason"], row["attention_priority"] = "Paused", 6
            continue
        kinds = {item["kind"] for item in row["suggestions"]}
        checks = [("blocked", 0, {"work_attention", "schedule_attention"}, "Linked work or a schedule needs attention"),
                  ("awaiting_review", 1, {"work_review"}, "Saved work is waiting for review"),
                  ("changed", 2, {"evidence_changed"}, "Saved evidence changed since your review"),
                  ("ready", 3, {"work_ready"}, "Linked work is ready to start"),
                  ("due", 4, {"review_due"}, "The review interval is due")]
        row["attention_reason"], row["attention_priority"] = "No new saved evidence since review", 5
        for name, priority, matches, reason in checks:
            if kinds & matches:
                counts[name] += 1
                if priority < row["attention_priority"]:
                    row["attention_reason"], row["attention_priority"] = reason, priority
    return {"counts": counts, "needs_attention": sum(bool(row["suggestions"]) for row in records),
            "note": "Counts can overlap. Attention comes from linked saved records, not inferred urgency. Review and start actions explicitly."}
