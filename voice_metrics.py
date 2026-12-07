"""Bounded content-free measurements; no fabricated or cross-session timings."""
import math
import statistics

FIELDS = ("first_transcript_ms", "finalization_ms", "utterance_ms", "review_wait_ms")


def collect_turn(context, status):
    ident = status.get("utterance_id")
    if (not ident or status.get("state") != "idle" or not status.get("text")
            or status.get("completion_reason") not in ("recognizer_final", "finalization_timeout", "manual_send")):
        return
    rows = context.setdefault("measurements", [])
    if any(row["id"] == ident for row in rows):
        return
    rows.append({"id": ident, "endpointing": status.get("endpointing", "fixed"),
        "endpoint_reason": status.get("endpoint_reason"), "completion_reason": status["completion_reason"],
        **{key: status.get(key) for key in FIELDS}})
    del rows[:-60]


def _metric_summaries(rows):
    summaries = {}
    for key in FIELDS:
        values = sorted(row[key] for row in rows if type(row.get(key)) in (int, float)
            and math.isfinite(row[key]) and 0 <= row[key] <= 3_600_000)
        summaries[key] = {"count": len(values), "median": round(statistics.median(values)) if values else None,
            "p95": round(values[math.ceil(len(values)*.95)-1]) if values else None}
    return summaries


def summarize_turns(rows):
    summaries = _metric_summaries(rows)
    by_mode = {}
    for row in rows:
        mode = row.get("endpointing")
        mode = mode if mode in ("fixed", "fast", "adaptive", "manual") else "other"
        by_mode.setdefault(mode, []).append(row)
    modes = {mode: {"sample_count": len(group),
                    "timeout_count": sum(row.get("completion_reason")=="finalization_timeout" for row in group),
                    "metrics": _metric_summaries(group)}
             for mode,group in by_mode.items()}
    reasons = {reason: sum(row.get("completion_reason") == reason for row in rows)
               for reason in ("recognizer_final", "finalization_timeout", "manual_send")}
    return {"sample_count":len(rows),"window":60,"metrics":summaries,"completion_counts":reasons,"endpointing_modes":modes,
        "last_turn":{key:value for key,value in rows[-1].items() if key!="id"} if rows else None,
        "note":"Measured locally in this voice session. First transcript includes time spent speaking; finalization begins after endpoint detection. Manual review wait is separate from recognition timing. These are not model-response latency or a comparison with ChatGPT."}
