"""Bounded exact-key joins of immutable, explicitly authorized snapshots."""
from collections import Counter, defaultdict
import hashlib
import json

from data_analysis import DataError
from dataset_analysis import Dataset, MAX_CELLS, MAX_COLUMNS, MAX_ROWS, analyze

MAX_JOIN_BYTES = 64 * 1024 * 1024


def _keys(dataset, columns):
    if (not isinstance(columns, list) or not 1 <= len(columns) <= 3
            or any(not isinstance(value, str) or value not in dataset.columns for value in columns)
            or len(set(columns)) != len(columns)):
        raise DataError("Choose one to three distinct existing join keys on each side.")
    indices = [dataset.columns.index(column) for column in columns]
    keys = [tuple(row[index] for index in indices) for row in dataset.rows]
    # Preserve literal IDs, case and whitespace. Blank keys never match, even
    # another blank: missing identifiers must not silently multiply rows.
    return [key if all(value.strip() for value in key) else None for key in keys]


def analyze_join(left, right, spec):
    if not isinstance(spec, dict) or set(spec) - {"left_on", "right_on", "how", "relationship", "query"}:
        raise DataError("Invalid join query.")
    how, relationship = spec.get("how", "left"), spec.get("relationship", "many_to_one")
    if how not in ("inner", "left", "full") or relationship not in ("one_to_one", "many_to_one", "one_to_many", "many_to_many"):
        raise DataError("Choose inner, left or full and an explicit supported relationship.")
    left_keys, right_keys = _keys(left, spec.get("left_on")), _keys(right, spec.get("right_on"))
    if len(spec["left_on"]) != len(spec["right_on"]):
        raise DataError("Use the same number of join keys on each side.")
    width = len(left.columns) + len(right.columns)
    if width > MAX_COLUMNS:
        raise DataError("The combined datasets must have at most 100 columns.")
    left_counts, right_counts = Counter(key for key in left_keys if key is not None), Counter(key for key in right_keys if key is not None)
    if relationship in ("one_to_one", "one_to_many") and any(count > 1 for count in left_counts.values()):
        raise DataError("The left keys are not unique for this relationship. Review duplicate keys with a quality query or explicitly choose a many-side relationship.")
    if relationship in ("one_to_one", "many_to_one") and any(count > 1 for count in right_counts.values()):
        raise DataError("The right keys are not unique for this relationship. Review duplicate keys with a quality query or explicitly choose a many-side relationship.")
    pairs = sum(count * right_counts.get(key, 0) for key, count in left_counts.items())
    unmatched_left = sum(key is None or key not in right_counts for key in left_keys)
    unmatched_right = sum(key is None or key not in left_counts for key in right_keys)
    expected = pairs + (unmatched_left if how in ("left", "full") else 0) + (unmatched_right if how == "full" else 0)
    if expected > MAX_ROWS or expected * width > MAX_CELLS:
        raise DataError("This join would exceed 100,000 rows or 1,000,000 cells. Review duplicate keys or choose smaller snapshots before joining.")
    by_right_key = defaultdict(list)
    for key, row in zip(right_keys, right.rows):
        if key is not None:
            by_right_key[key].append(row)
    joined, byte_count = [], 0
    def append(row):
        nonlocal byte_count
        byte_count += sum(len(value.encode("utf-8")) + 1 for value in row)
        if byte_count > MAX_JOIN_BYTES:
            raise DataError("The joined snapshot exceeds the 64 MiB expanded text limit. Choose smaller inputs.")
        joined.append(row)
    for key, row in zip(left_keys, left.rows):
        matches = by_right_key.get(key, ())
        for other in matches:
            append(row + other)
        if not matches and how in ("left", "full"):
            append(row + ("",) * len(right.columns))
    if how == "full":
        for key, row in zip(right_keys, right.rows):
            if key is None or key not in left_counts:
                append(("",) * len(left.columns) + row)
    recipe = {"left": {"sha256": left.sha256, "sheet": left.sheet, "columns": list(left.columns)},
              "right": {"sha256": right.sha256, "sheet": right.sheet, "columns": list(right.columns)},
              "left_on": spec["left_on"], "right_on": spec["right_on"], "how": how,
              "relationship": relationship, "version": 1}
    digest = hashlib.sha256(json.dumps(recipe, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    dataset = Dataset("join-" + digest[:32], (left.name + " + " + right.name)[:250], digest, byte_count,
        tuple("left." + name for name in left.columns) + tuple("right." + name for name in right.columns), tuple(joined),
        note="Derived in memory from exact immutable snapshots. SHA-256 identifies the join recipe and source hashes; it is not an exported file hash.")
    result = analyze(dataset, spec.get("query", {"operation": "rows"}))
    result["join"] = {**recipe, "left": left.metadata(), "right": right.metadata(), "output_rows": expected,
        "matched_pairs": pairs, "matched_left_rows": len(left.rows)-unmatched_left,
        "matched_right_rows": len(right.rows)-unmatched_right,
        "unmatched_left_rows": unmatched_left, "unmatched_right_rows": unmatched_right,
        "missing_left_keys": left_keys.count(None), "missing_right_keys": right_keys.count(None),
        "left_duplicate_key_rows": sum(count-1 for count in left_counts.values()),
        "right_duplicate_key_rows": sum(count-1 for count in right_counts.values()),
        "note": "Keys match exact text, including case and whitespace. Blank key components never match. Unmatched cells are empty strings. Input order is preserved unless the nested rows query requests sorting. Counts describe the entire join before nested query filters."}
    return result
