"""Read-only, account-filtered overview of explicitly reviewed memory records."""
from collections import defaultdict
from memory_selection import provenance


def memory_overview(records):
    active = [r for r in records if r.get("state") == "active" and not r.get("expired")]
    active.sort(key=lambda r: (bool(r.get("pinned")), r.get("updated") or 0), reverse=True)
    groups = defaultdict(list)
    for row in active[:60]:
        groups[row.get("scope_project") or ""].append({
            "id": row["id"], "key": row["memory_key"], "content": row["content"],
            "category": row["category"], "pinned": bool(row.get("pinned")),
            "source": provenance(row)["label"],
            "source_kind": provenance(row)["kind"],
            "expires_at": row.get("expires_at"),
        })
    return {
        "active": len(active), "shown": min(len(active), 60),
        "pending": sum(r.get("state") == "suggested" and not r.get("expired") for r in records),
        "expired": sum(bool(r.get("expired")) for r in records),
        "groups": [{"project": key, "entries": rows} for key, rows in groups.items()],
        "note": "This is a local overview of approved records, not a model-generated profile. Only relevant, in-scope records are used for a request.",
    }
