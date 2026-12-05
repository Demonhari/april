"""Bounded transcript assembly with coherent turns and attributed old decisions."""
from model_capabilities import estimate_tokens


def attachment_tokens(files):
    """Conservative allocation for multimodal items; not a provider tokenizer.

    Raw documents may be expanded by the provider. Prefer the local index and
    page count when present, and reserve a fixed minimum for unknown documents.
    This estimate supplements, never replaces, attachment byte limits.
    """
    total = 0
    for row in files:
        part = row.get("part", {})
        kind = part.get("type")
        if kind == "input_text":
            total += estimate_tokens(part.get("text", ""))
        elif kind == "input_image":
            total += 16000
        elif kind == "input_file":
            index = row.get("index", {})
            text = index.get("text", "") if isinstance(index, dict) else ""
            pages = index.get("pages", 0) if isinstance(index, dict) else 0
            pages = pages if type(pages) is int and 0 <= pages <= 10000 else 0
            total += max(16000, estimate_tokens(text) + pages * 4096)
        else:
            total += 16000
    return total


def complete_turns(rows):
    """Keep a retained answer with its user request; ignore partial assistants."""
    groups = []
    for row in rows:
        if row.get("status") != "complete" or row.get("role") not in {"user", "assistant"}:
            continue
        if row["role"] == "user":
            groups.append([row])
        elif groups and row.get("body"):
            groups[-1].append(row)
    return groups


def digest_char_budget(rows, token_budget):
    """Find an extractive digest that also fits the Unicode-safe byte bound."""
    from memory import compact_messages
    size = min(40000, max(0, token_budget - 128))
    for _ in range(5):
        digest = compact_messages(rows, size)
        cost = estimate_tokens(digest["text"])
        if cost <= token_budget:
            return size, digest
        size = max(0, int(size * token_budget / max(1, cost)) - 64)
    return 0, compact_messages(rows, 0)
