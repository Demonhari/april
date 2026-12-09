"""Read a bounded, account-scoped outcome checklist from actual saved receipts."""
import json

from chat import ChatError


def review_run(ledger, owner, run_id):
    with ledger.store.lock:
        run = ledger._run(owner, run_id)
        ledger.store._require(owner, run["chat_id"])
        plan_unavailable = False
        try:
            plan = ledger.plans.get(owner, run_id)
        except ChatError:
            plan = {"revision": 0, "items": []}
            plan_unavailable = True
        rows = ledger.store.db.execute("""SELECT id,kind,label,status,evidence FROM work_steps
            WHERE owner=? AND run_id=? ORDER BY id DESC LIMIT 301""", (owner, run_id)).fetchall()
        truncated = len(rows) > 300
        rows = list(reversed(rows[:300]))
        counts = dict(ledger.store.db.execute("""SELECT status,COUNT(*) FROM work_steps
            WHERE owner=? AND run_id=? AND kind IN ('tool','execution','code_projects')
            AND label NOT LIKE 'work.%' GROUP BY status""", (owner, run_id)).fetchall())
        issues = []
        items = plan.get("items", [])
        for item in items:
            missing = []
            for ident in item.get("evidence_ids", []):
                source = ledger.store.db.execute("""SELECT kind,status,label FROM work_steps
                    WHERE owner=? AND run_id=? AND id=?""", (owner, run_id, ident)).fetchone()
                if not source or source["kind"] not in {"tool", "execution"} or source["status"] != "complete" or source["label"].startswith("work."):
                    missing.append(ident)
            if item["status"] != "ready_for_review" or missing or item["evidence_required"] and not item.get("evidence_ids"):
                issues.append({"id": item["id"], "title": item["title"], "status": item["status"],
                               "acceptance": item["acceptance"], "missing_evidence_ids": missing,
                               "evidence_required": item["evidence_required"]})
        failures = [dict(row) for row in ledger.store.db.execute("""SELECT id,label,status FROM work_steps
            WHERE owner=? AND run_id=? AND kind IN ('tool','execution','code_projects')
            AND label NOT LIKE 'work.%' AND status IN ('failed','blocked') ORDER BY id DESC LIMIT 20""",
            (owner, run_id)).fetchall()]
        failures.reverse()
        metrics = next((json.loads(row["evidence"]) for row in reversed(rows) if row["kind"] == "performance"), None)
        unresolved = ledger.unresolved_receipts(owner, run["chat_id"], 10)
        needs_attention = bool(issues or plan_unavailable or unresolved["count"] or counts.get("failed") or counts.get("blocked"))
        return {"run_id": run_id, "status": "needs_review" if needs_attention else "awaiting_review" if items else "not_assessed",
                "plan_revision": plan.get("revision", 0), "plan_unavailable": plan_unavailable,
                "plan_steps": len(items), "ready_for_review": len(items) - len(issues),
                "unfinished_steps": issues, "receipt_counts": counts,
                "failed_attempts": failures[-20:], "evidence_window_truncated": truncated,
                "unresolved_actions": unresolved, "measurements": metrics,
                "verified_complete": False,
                "note": "Compare each requested outcome with its acceptance condition and actual evidence. Failed attempts may have been recovered; inspect later receipts. A successful tool call or a model's ready status cannot certify the whole task. Uncertain actions require checking their provider before retrying."}
