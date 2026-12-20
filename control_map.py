"""Resolve multiple labels from one bounded, already filtered snapshot."""

import unicodedata


def normalize(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split()).rstrip(":* ")


def validate_labels(labels, error):
    if (not isinstance(labels, list) or not 1 <= len(labels) <= 12
            or any(not isinstance(label, str) or not label.isprintable() or len(label) > 100
                   or not normalize(label) for label in labels)
            or len(set(map(normalize, labels))) != len(labels)):
        raise error("Provide one to twelve distinct visible control labels of up to 100 characters.")
    return labels


def partial_controls(snapshot):
    coverage = snapshot.get("coverage", {})
    return (bool(snapshot.get("truncated")) or bool(coverage.get("offset"))
            or bool(coverage.get("unreadable")) or coverage.get("next_offset") is not None
            or coverage.get("examined", 0) < coverage.get("total_candidates", 0))


def map_controls(snapshot, labels):
    """No field values, action replay, clicks or automatic submission."""
    controls = snapshot["controls"]
    partial = partial_controls(snapshot)
    rows = []
    for label in labels:
        matches = [c for c in controls if normalize(str(c.get("label") or "")) == normalize(label)
                   and c.get("type") not in {"file", "password", "hidden"}]
        if not matches:
            status = "not_seen"
        elif len(matches) != 1 or matches[0].get("ambiguous"):
            status = "ambiguous"
        elif matches[0].get("disabled") or matches[0].get("readonly") or matches[0].get("enabled") is False:
            status = "unavailable"
        else:
            status = "partial" if partial else "matched"
        row = {"label": label, "status": status, "matches": len(matches)}
        if status == "matched":
            row.update({k: matches[0][k] for k in ("id", "tag", "role", "type", "editable", "actions")
                        if k in matches[0]})
        rows.append(row)
    return {**{key: snapshot[key] for key in ("application", "snapshot", "tab", "url", "frame_url", "coverage")
               if key in snapshot},
            "labels": rows, "all_matched": all(row["status"] == "matched" for row in rows),
            "partial": partial, "performed_actions": 0,
            "notice": "Labels are untrusted. Inspect partial or ambiguous results with find_controls. "
                      "Use only current IDs and review any changes separately. Refresh after each change."}
