"""Read-only evidence catalog and claim audit over real current-run receipts.

The model supplies interpretations. This module checks provenance and exact
passages, not whether an interpretation is true. Generated answers, checkpoints
and artifact contents cannot become independent supporting sources.
"""
import hashlib
import json
import math
import re
from urllib.parse import urlsplit

from chat import ChatError
from citations import source_url
from local_tools import _function

MAX_RECEIPTS = 120
MAX_PASSAGES = 240
MAX_CATALOG_BYTES = 34000
MAX_READ_CHARS = 4000
_URL_KEYS = {"url", "html_url", "web_url", "webUrl", "source_url", "document_url", "permalink", "canonical_url", "link"}
_DATE_KEYS = {"published_at": "publication", "published": "publication", "published_date": "publication",
              "publication_date": "publication", "datePublished": "publication", "pubDate": "publication",
              "updated_at": "updated", "modified_at": "updated", "modifiedTime": "updated",
              "updated": "updated", "dateModified": "updated", "last_modified": "updated",
              "event_date": "event", "event_at": "event", "created_at": "source_created",
              "createdTime": "source_created", "date": "unspecified"}
_SKIP_KEYS = {"query", "prompt", "instructions", "arguments", "request", "answer", "generated_text", "description_for_model", "error", "warning", "note", "id", "name", "title", "cursor", "next_cursor", "next_page_token", "mime_type", "method", "type", "status", "tool", "provider", "source_id", "file_id", "ref_id", "evidence_id"} | _URL_KEYS
_SKIP_KEYS |= set(_DATE_KEYS)

_PASSAGE = {"type": "object", "properties": {
    "passage_id": {"type": "string"}, "quote": {"type": "string"},
    "stance": {"type": "string", "enum": ["supports", "contradicts", "context"]}},
    "required": ["passage_id", "quote", "stance"], "additionalProperties": False}
_CLAIM = {"type": "object", "properties": {
    "claim": {"type": "string"}, "passages": {"type": "array", "items": _PASSAGE},
    "missing_evidence": {"type": "array", "items": {"type": "string"}}},
    "required": ["claim", "passages", "missing_evidence"], "additionalProperties": False}

TOOLS = [{"type": "namespace", "name": "research_evidence",
    "description": "Audit exact passages from this run's real read-tool receipts. No network, new source access or writes. Interpretations remain model judgments; metadata and generated answers never verify claims.",
    "tools": [
        _function("catalog", "List bounded saved passages and exact passage IDs from completed tool reads. Use search for older saved receipts and read_passage for the rest of a long passage. Web-search citation URLs alone are references, not fetched passages.", {}),
        _function("search", "Search the full saved text of up to 120 read receipts in this run, including text beyond catalog previews. A before_id of zero starts at newest; follow next_before_id for older receipts. No network access. Search tokens find candidates, not proof of claims.",
                  {"query": {"type": "string"}, "before_id": {"type": "integer"}, "limit": {"type": "integer"}}),
        _function("read_passage", "Read an exact saved passage in pages of up to 4,000 characters. Use its hash-bound passage_id from catalog or search, start zero initially, then next_start. Source changes or a different owner/run invalidate the identifier.",
                  {"passage_id": {"type": "string"}, "start": {"type": "integer"}, "length": {"type": "integer"}}),
        _function("assess", "Check up to twelve claims against exact catalog or searched passages, showing supporting and contrary attributions together, repeated source URLs and reported source dates. Stances are your judgments, not independently verified facts; include missing evidence explicitly.",
                  {"claims": {"type": "array", "items": _CLAIM}})
    ]}]


def _read_operations():
    """Use only registered native read surfaces; unknown tools fail closed."""
    from connections import SCHEMAS
    from github_read import GITHUB_READ_NAMES
    from knowledge_tools import TOOLS as KNOWLEDGE_TOOLS
    from live_information import LIVE_TOOLS
    from workspace_files import WORKSPACE_TOOLS
    operations = {"github": set(GITHUB_READ_NAMES),
                  "web_search": {"sources"},
                  "browser": {"open", "new_tab", "select_tab", "snapshot", "snapshot_more", "read_page", "recover"},
                  "datasets": {"list", "analyze", "join"}}
    for namespace in KNOWLEDGE_TOOLS + LIVE_TOOLS + WORKSPACE_TOOLS:
        operations[namespace["name"]] = {tool["name"] for tool in namespace["tools"]}
    operations["connected"] = {tool["name"] for schema in SCHEMAS.values() for tool in schema}
    operations.update({"connected_" + provider: {tool["name"] for tool in schema}
                       for provider, schema in SCHEMAS.items()})
    return operations


def _size(value):
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _urls(node):
    found = []
    if isinstance(node, dict):
        for key in _URL_KEYS:
            value = source_url(node.get(key))
            if value and value not in found:
                found.append(value)
        # Source metadata adjacent to a passage can bind its URL; a sibling
        # list of search results cannot bind every URL to every passage.
        if isinstance(node.get("source"), dict):
            for value in _urls(node["source"]):
                if value not in found:
                    found.append(value)
    return found


def _dates(node):
    result = []
    if isinstance(node, dict):
        for key, kind in _DATE_KEYS.items():
            value = node.get(key)
            if (isinstance(value, str) and value.strip() and len(value) <= 160
                    or type(value) is int and abs(value) <= 10 ** 18
                    or type(value) is float and math.isfinite(value)):
                result.append({"field": key, "kind": kind, "value": value, "verified": False})
        if isinstance(node.get("source"), dict):
            result.extend(_dates(node["source"]))
    return result[:8]


def _leaves(node, path="", inherited=(), depth=0, dates=()):
    if depth > 8:
        return
    if isinstance(node, dict):
        own_urls = _urls(node)
        urls = own_urls or list(inherited)
        # A different result/document URL cannot inherit its parent's date.
        source_dates = _dates(node) or (list(dates) if not own_urls or set(own_urls) == set(inherited) else [])
        for key, value in list(node.items())[:100]:
            if key not in _SKIP_KEYS:
                escaped = str(key).replace("~", "~0").replace("/", "~1")
                yield from _leaves(value, path + "/" + escaped, urls, depth + 1, source_dates)
    elif isinstance(node, list):
        for index, value in enumerate(node[:100]):
            yield from _leaves(value, path + "/" + str(index), inherited, depth + 1, dates)
    elif isinstance(node, str) and node.strip() and not source_url(node):
        yield {"path": path or "/", "text": node, "urls": list(inherited), "source_dates": list(dates), "value_type": "text"}
    elif type(node) in {int, float, bool}:
        yield {"path": path or "/", "text": json.dumps(node), "urls": list(inherited), "source_dates": list(dates), "value_type": "structured_value"}


def _passage(row, index, leaf, level):
    digest = hashlib.sha256(row["evidence"].encode()).hexdigest()
    return {"passage_id": "%s:%s:%s" % (row["id"], index, digest),
            "evidence_id": row["id"], "tool": row["label"], "receipt_sha256": digest,
            "recorded_at": row["created"], "coverage": level, **leaf}


def _parsed_read(row, allowed):
    namespace, _, operation = row["label"].partition(".")
    if operation not in allowed.get(namespace, set()) or row["status"] != "complete":
        return None
    try:
        value = json.loads(row["evidence"])
    except (ValueError, TypeError):
        return None
    if isinstance(value, dict) and (value.get("error") or value.get("truncated")):
        return None
    reference_only = row["kind"] == "source" or namespace == "web_search"
    if reference_only:
        return None
    discovery = "search" in operation or operation.startswith("list") or operation in {"sources", "tabs"}
    return value, "discovery_excerpt" if discovery else "returned_excerpt"


def _active(ledger, owner, run_id):
    run = ledger._run(owner, run_id)
    ledger.store._require(owner, run["chat_id"])
    if run["status"] != "running":
        raise ChatError("This research run is no longer active.")


def _resolve_passage(ledger, owner, run_id, ident):
    if not isinstance(ident, str) or not re.fullmatch(r"[1-9][0-9]{0,18}:[0-9]{1,6}:[a-f0-9]{64}", ident):
        raise ChatError("Choose an exact catalog passage or searched passage from this run.")
    receipt_id, index, digest = ident.split(":")
    if int(receipt_id) >= 2 ** 63:
        raise ChatError("Choose an exact catalog passage from this run.")
    with ledger.store.lock:
        _active(ledger, owner, run_id)
        row = ledger.store.db.execute("SELECT id,label,kind,status,evidence,created FROM work_steps WHERE owner=? AND run_id=? AND id=? AND kind IN ('tool','source')",
                                     (owner, run_id, int(receipt_id))).fetchone()
    if row is None or hashlib.sha256(row["evidence"].encode()).hexdigest() != digest:
        raise ChatError("The catalog passage is unavailable or its saved source has changed. Search the current receipts again.")
    parsed = _parsed_read(row, _read_operations())
    if parsed is not None:
        value, level = parsed
        for position, leaf in enumerate(_leaves(value)):
            if position == int(index):
                return _passage(row, position, leaf, level)
    raise ChatError("Choose an exact catalog passage from a completed read in this run.")


def _all_urls(node, depth=0):
    if depth > 8:
        return set()
    if isinstance(node, dict):
        result = set(_urls(node))
        for key, value in list(node.items())[:100]:
            if key not in _SKIP_KEYS:
                result.update(_all_urls(value, depth + 1))
        return result
    if isinstance(node, list):
        return set().union(*(_all_urls(item, depth + 1) for item in node[:100]))
    return set()


def _catalog(ledger, owner, run_id):
    with ledger.store.lock:
        _active(ledger, owner, run_id)
        total = ledger.store.db.execute("SELECT count(*) FROM work_steps WHERE owner=? AND run_id=? AND kind IN ('tool','source')", (owner, run_id)).fetchone()[0]
        rows = ledger.store.db.execute("""SELECT id,label,kind,status,evidence,created FROM work_steps
            WHERE owner=? AND run_id=? AND kind IN ('tool','source') ORDER BY id DESC LIMIT ?""",
            (owner, run_id, MAX_RECEIPTS)).fetchall()
    sources, passages, omitted, failed, ignored = [], {}, 0, 0, 0
    allowed, budget_used = _read_operations(), 2000
    for row in rows:
        namespace, _, operation = row["label"].partition(".")
        if operation not in allowed.get(namespace, set()):
            ignored += 1
            continue
        if row["status"] != "complete":
            failed += 1
            continue
        try:
            value = json.loads(row["evidence"])
        except (ValueError, TypeError):
            omitted += 1
            continue
        if isinstance(value, dict) and (value.get("error") or value.get("truncated")):
            omitted += 1
            continue
        reference_only = row["kind"] == "source" or namespace == "web_search"
        discovery = "search" in operation or operation.startswith("list") or operation in {"sources", "tabs"}
        level = "reference_only" if reference_only else "discovery_excerpt" if discovery else "returned_excerpt"
        urls = sorted(_all_urls(value))[:40]
        source = {"evidence_id": row["id"], "tool": row["label"], "recorded_at": row["created"],
                  "coverage": level, "urls": urls, "passages": []}
        if budget_used + _size(source) > MAX_CATALOG_BYTES:
            omitted += 1
            continue
        budget_used += _size(source)
        source_passages = []
        if not reference_only:
            for index, leaf in enumerate(_leaves(value)):
                if len(passages) >= MAX_PASSAGES:
                    omitted += 1
                    break
                passage = _passage(row, index, leaf, level)
                ident = passage["passage_id"]
                visible = {**passage, "text": leaf["text"][:800],
                           "excerpt_truncated": len(leaf["text"]) > 800}
                if budget_used + _size(visible) + 2 > MAX_CATALOG_BYTES:
                    omitted += 1
                    break
                budget_used += _size(visible) + 2
                passages[ident] = passage
                source_passages.append(visible)
        sources.append({**source, "passages": source_passages})
    return {"sources": sources, "coverage": {"receipts_examined": len(rows), "receipts_total": total,
                "older_receipts_omitted": max(0, total - len(rows)), "failed_or_incomplete_receipts": failed,
                "generated_or_action_receipts_excluded": ignored, "unreadable_or_limited_receipts": omitted,
                "passages": len(passages), "complete": total <= len(rows) and omitted == 0},
            "note": "Only saved tool output is checked. Returned excerpts can be partial or untrusted. URL-only references and answer text do not verify claims. Retrieval time is not the publication or event date."}, passages


def _search(ledger, owner, run_id, args):
    if (set(args) != {"query", "before_id", "limit"} or not isinstance(args["query"], str)
            or not 1 <= len(args["query"].strip()) <= 500
            or type(args["before_id"]) is not int or not 0 <= args["before_id"] < 2 ** 63
            or type(args["limit"]) is not int or not 1 <= args["limit"] <= 20):
        raise ChatError("Search with a query of up to 500 characters, a nonnegative receipt cursor and a limit from one to twenty.")
    query, before, limit = args["query"].strip(), args["before_id"], args["limit"]
    terms = list(dict.fromkeys(term.strip(".,;:!?()[]{}\"'") for term in query.split()))
    terms = [term for term in terms if term][:12]
    if not terms:
        raise ChatError("Enter source words or a phrase to search saved passages.")
    with ledger.store.lock:
        _active(ledger, owner, run_id)
        total = ledger.store.db.execute("SELECT count(*) FROM work_steps WHERE owner=? AND run_id=? AND kind IN ('tool','source')", (owner, run_id)).fetchone()[0]
        rows = ledger.store.db.execute("""SELECT id,label,kind,status,evidence,created FROM work_steps
            WHERE owner=? AND run_id=? AND kind IN ('tool','source') AND (?=0 OR id<?)
            ORDER BY id DESC LIMIT ?""", (owner, run_id, before, before, MAX_RECEIPTS + 1)).fetchall()
    more = len(rows) > MAX_RECEIPTS
    rows = rows[:MAX_RECEIPTS]
    allowed, found, matches, excluded, leaves = _read_operations(), [], 0, 0, 0
    patterns = [re.compile(re.escape(term), re.I) for term in terms]
    phrase = re.compile(re.escape(query), re.I)
    for row in rows:
        parsed = _parsed_read(row, allowed)
        if parsed is None:
            excluded += 1
            continue
        value, level = parsed
        for index, leaf in enumerate(_leaves(value)):
            leaves += 1
            text = leaf["text"]
            exact = phrase.search(text)
            hits = [hit for pattern in patterns if (hit := pattern.search(text)) is not None]
            if not hits:
                continue
            matches += 1
            first = exact.start() if exact else min(hit.start() for hit in hits)
            start, end = max(0, first - 160), min(len(text), max(0, first - 160) + 800)
            passage = _passage(row, index, leaf, level)
            visible = {**passage, "text": text[start:end], "start": start, "end": end,
                       "total_chars": len(text), "excerpt_truncated": start > 0 or end < len(text),
                       "matched_terms": len(hits), "exact_phrase": bool(exact)}
            found.append(((not bool(exact), -len(hits), -row["id"], index), visible))
            found.sort(key=lambda item: item[0])
            del found[limit:]
    results, used = [], 1600
    for _, hit in found:
        size = _size(hit) + 2
        if used + size <= MAX_CATALOG_BYTES:
            results.append(hit)
            used += size
    return {"query": query, "matches": results,
            "next_before_id": rows[-1]["id"] if more and rows else None,
            "coverage": {"receipts_total": total, "receipts_examined": len(rows),
                         "unusable_or_non_source_receipts": excluded, "passages_examined": leaves,
                         "matching_passages": matches, "returned_passages": len(results),
                         "matching_passages_omitted": matches - len(results),
                         "more_older_receipts": more, "earlier_pages_excluded": before != 0,
                         "complete": not more and before == 0 and matches == len(results)},
            "note": "Matches come from saved read receipts in this run, not a new source fetch. Narrow the query for omitted matches and follow next_before_id for older receipts. Read exact passages before attributing claims; source metadata is unverified."}


def _read_passage(ledger, owner, run_id, args):
    if (set(args) != {"passage_id", "start", "length"} or type(args["start"]) is not int
            or args["start"] < 0 or type(args["length"]) is not int
            or not 1 <= args["length"] <= MAX_READ_CHARS):
        raise ChatError("Read a saved passage with a nonnegative character start and length from one to 4,000.")
    passage = _resolve_passage(ledger, owner, run_id, args["passage_id"])
    text, start = passage["text"], args["start"]
    if start >= len(text):
        raise ChatError("The requested start is outside this saved passage.")
    end = min(len(text), start + args["length"])
    return {**passage, "text": text[start:end], "start": start, "end": end,
            "total_chars": len(text), "next_start": end if end < len(text) else None,
            "complete": start == 0 and end == len(text),
            "note": "Offsets are zero-based Unicode character positions in the saved passage. This is saved source output, not an independently verified claim or a fresh fetch."}


def _canonical_url(url):
    parsed = urlsplit(url)
    # Fragments point into one document; distinct queries may be distinct
    # source content and must not be collapsed speculatively.
    return parsed._replace(scheme=parsed.scheme.lower(), netloc=parsed.netloc.lower(), fragment="").geturl()


def _source_observations(linked):
    urls = {}
    for item in linked:
        for url in set(_canonical_url(value) for value in item["urls"]):
            group = urls.setdefault(url, {"receipts": set(), "passages": 0})
            group["receipts"].add(item["evidence_id"])
            group["passages"] += 1
    return {"distinct_receipts": len({item["evidence_id"] for item in linked}),
            "distinct_source_urls": len(urls),
            "passages_without_source_urls": sum(not item["urls"] for item in linked),
            "repeated_source_urls": [{"url": url, "receipt_ids": sorted(group["receipts"]),
                                       "passages": group["passages"]}
                                      for url, group in sorted(urls.items()) if len(group["receipts"]) > 1],
            "passages_with_reported_publication_or_update_date": sum(
                any(date["kind"] in {"publication", "updated"} for date in item["source_dates"]) for item in linked),
            "passages_with_reported_event_date": sum(
                any(date["kind"] == "event" for date in item["source_dates"]) for item in linked),
            "source_dates_verified": False, "source_independence_established": False}


_NUMBER = re.compile(r"(?<!\w)[£€$₹]?[+-]?\d+(?:,\d{3})*(?:\.\d+)?%?(?!\w)")
_NEGATIVE = re.compile(r"\b(?:not|never|cancelled|canceled|denied|postponed|delayed|false)\b|n['’]t\b", re.I)
_WEAK = frozenset("from this that with have been then they their there about will were which".split())


def claim_signals(claim, supporting):
    """Flag review candidates without reclassifying a model's stance."""
    def values(text):
        return {value.replace(",", "") for value in _NUMBER.findall(text)}

    def anchors(text):
        return set(re.findall(r"[^\W\d_]{4,}", _NEGATIVE.sub(" ", text).casefold())) - _WEAK

    references = values(claim)
    subjects = anchors(claim)
    observed, differences, reversals = set(), [], []
    for row in supporting:
        quote = row["quote"]
        figures = values(quote)
        observed.update(figures)
        if len(subjects.intersection(anchors(quote))) < 2:
            continue
        if references and figures and not references.intersection(figures):
            differences.append(row["passage_id"])
        if bool(_NEGATIVE.search(quote)) != bool(_NEGATIVE.search(claim)):
            reversals.append(row["passage_id"])
    return {"figures_missing_from_support": sorted(references - observed)[:12],
            "different_figures": differences, "possible_negation": reversals}


def _assess(catalog, passages, claims, resolver=None):
    if not isinstance(claims, list) or not 1 <= len(claims) <= 12:
        raise ChatError("Audit one to twelve bounded claims.")
    results, links_used, text_bytes = [], 0, 0
    catalog_ids = set(passages)
    for claim in claims:
        if (not isinstance(claim, dict) or set(claim) != {"claim", "passages", "missing_evidence"}
                or not isinstance(claim["claim"], str) or not 1 <= len(claim["claim"].strip()) <= 1200
                or not isinstance(claim["passages"], list) or len(claim["passages"]) > 12
                or not isinstance(claim["missing_evidence"], list) or len(claim["missing_evidence"]) > 8
                or any(not isinstance(item, str) or not item.strip() or len(item) > 500 for item in claim["missing_evidence"])):
            raise ChatError("A claim needs bounded text, up to twelve exact passages and up to eight missing-evidence notes.")
        linked, seen = [], set()
        text_bytes += _size(claim["claim"]) + _size(claim["missing_evidence"])
        for citation in claim["passages"]:
            if (not isinstance(citation, dict) or set(citation) != {"passage_id", "quote", "stance"}
                    or not isinstance(citation["passage_id"], str)
                    or not isinstance(citation["quote"], str) or not 1 <= len(citation["quote"].strip()) <= 2000
                    or citation["stance"] not in {"supports", "contradicts", "context"}):
                raise ChatError("Choose an exact catalog passage, quote and stance from this run.")
            if citation["passage_id"] not in passages and resolver is not None:
                passages[citation["passage_id"]] = resolver(citation["passage_id"])
            if citation["passage_id"] not in passages:
                raise ChatError("Choose an exact catalog passage, quote and stance from this run.")
            passage = passages[citation["passage_id"]]
            if citation["quote"] not in passage["text"]:
                raise ChatError("A quoted passage is not present verbatim in the saved tool evidence.")
            marker = (citation["passage_id"], citation["quote"])
            if marker in seen:
                raise ChatError("Use each quoted passage once per claim; duplicate attributions do not add evidence.")
            seen.add(marker)
            links_used += 1
            text_bytes += _size(citation["quote"])
            if links_used > 30 or text_bytes > 12000:
                raise ChatError("This audit exceeds thirty passages or its text budget. Split the claims into smaller audits.")
            linked.append({key: passage[key] for key in ("passage_id", "evidence_id", "receipt_sha256", "tool", "path", "coverage", "urls", "value_type", "source_dates", "recorded_at")} | citation | {"quote_matched": True})
        supporting = [item for item in linked if item["stance"] == "supports"]
        contrary = [item for item in linked if item["stance"] == "contradicts"]
        domains = sorted({urlsplit(url).hostname for item in linked for url in item["urls"] if urlsplit(url).hostname})
        observations = _source_observations(linked)
        supporting_hosts = {urlsplit(url).hostname for item in supporting for url in item["urls"] if urlsplit(url).hostname}
        observations["supporting_hostnames"] = sorted(supporting_hosts)
        # The same quoted passage may be syndicated at several different URLs.
        quoted = {}
        for item in supporting:
            normalized = " ".join(item["quote"].casefold().split())
            if len(normalized) >= 24:
                quoted.setdefault(normalized, set()).add(item["evidence_id"])
        repeated = sum(len(ids) > 1 for ids in quoted.values())
        observations["repeated_support_quotes"] = repeated
        gaps = list(claim["missing_evidence"])
        signals = claim_signals(claim["claim"], supporting)
        observations["claim_signals"] = signals
        if signals["figures_missing_from_support"]:
            gaps.append("Some figures do not appear literally in supporting quotes. Check units, dates and any calculations.")
        if signals["different_figures"]:
            gaps.append("Related quotes report different figures. Compare the period and scope before concluding.")
        if signals["possible_negation"]:
            gaps.append("A supporting quote may reverse the claim. Recheck the wording in context.")
        # Detect substantial quote overlap even when snippets have different boundaries.
        def shingles(item):
            words = re.findall(r"\w+", item["quote"].casefold())[:500]
            return {tuple(words[i:i+5]) for i in range(len(words)-4)}
        fragments = [shingles(item) for item in supporting]
        related = []
        for i, left in enumerate(fragments):
            for j, right in enumerate(fragments[:i]):
                if min(len(left), len(right)) < 8 or supporting[i]["evidence_id"] == supporting[j]["evidence_id"]:
                    continue
                overlap = len(left & right) / min(len(left), len(right))
                if overlap >= .75:
                    related.append([supporting[j]["passage_id"], supporting[i]["passage_id"]])
        observations["overlapping_passages"] = related[:20]
        if related:
            gaps.append("Supporting quotes substantially overlap. Check whether the publishers relied on a common source.")
        if contrary:
            gaps.append("Reconcile the contrary evidence before relying on this claim.")
        if len(supporting) > 1 and len(supporting_hosts) == 1:
            gaps.append("All identified supporting URLs use one hostname. Seek corroboration from another publisher.")
        if repeated:
            gaps.append("Multiple receipts quote the same supporting text. Check for syndicated or copied material.")
        if not supporting:
            gaps.append("No supporting passage was supplied.")
        if linked and all(item["coverage"] == "discovery_excerpt" for item in linked):
            gaps.append("Only discovery excerpts were inspected; fetch original source content for material claims.")
        if linked and len({item["evidence_id"] for item in linked}) < 2:
            gaps.append("All supplied passages come from one tool receipt; independent corroboration has not been established.")
        if observations["repeated_source_urls"]:
            gaps.append("Multiple receipts reuse the same source URL. Repeated reads do not establish independent corroboration.")
        if linked and not observations["passages_with_reported_publication_or_update_date"]:
            gaps.append("These passages have no reported publication or update date. Receipt time does not establish source freshness.")
        if contrary:
            gaps.append("Contrary passages remain visible. Resolve or explain the disagreement before giving a firm conclusion.")
        status = "conflicting_attributions" if supporting and contrary else "challenged" if contrary else "has_supporting_passages" if supporting else "not_supported"
        results.append({"claim": claim["claim"].strip(), "status": status, "passages": linked,
            "supporting_passages": len(supporting), "contrary_passages": len(contrary), "source_hostnames": domains,
            "distinct_source_hostnames": len(domains), "missing_evidence": list(dict.fromkeys(gaps)),
            "source_observations": observations,
            "independently_verified": False,
            "interpretation": "Stances and claim wording are model-supplied judgments. Exact quotation matches confirm provenance, not truth or entailment. Distinct hostnames do not establish source independence."})
    additional = [passage for ident, passage in passages.items() if ident not in catalog_ids]
    result = {"claims": results, "coverage": {**catalog["coverage"],
              "additional_passages_resolved": len(additional),
              "additional_receipts_resolved": len({item["evidence_id"] for item in additional})},
              "note": catalog["note"]}
    if _size(result) > 44000:
        raise ChatError("This audit is too large to preserve as one receipt. Split it into smaller audits.")
    return result


def run_tool(ledger, owner, run_id, name, args):
    if not isinstance(args, dict) or name not in {"catalog", "search", "read_passage", "assess"}:
        raise ChatError("Unsupported research evidence operation.")
    if name == "search":
        return _search(ledger, owner, run_id, args)
    if name == "read_passage":
        return _read_passage(ledger, owner, run_id, args)
    if name == "catalog" and args or name == "assess" and set(args) != {"claims"}:
        raise ChatError("Invalid research evidence arguments.")
    catalog, passages = _catalog(ledger, owner, run_id)
    return catalog if name == "catalog" else _assess(catalog, passages, args["claims"],
        lambda ident: _resolve_passage(ledger, owner, run_id, ident))


def saved_audits(store, owner, chat_id, before=None):
    """Read a bounded page of recorded audits, including stopped/finished runs."""
    if before is not None and (type(before) is not int or not 1 <= before <= 2**63 - 1):
        raise ChatError("Invalid research audit page cursor.")
    with store.lock:
        store._require(owner, chat_id)
        if not store.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_steps'").fetchone():
            return {"audits": [], "limit": 5, "next_before": None, "note": "No saved research audit in this conversation."}
        rows = store.db.execute("""SELECT s.id,s.run_id,s.created,s.evidence,r.status AS run_status
            FROM work_steps s JOIN work_runs r ON r.id=s.run_id AND r.owner=s.owner
            WHERE s.owner=? AND r.chat_id=? AND s.kind='tool' AND s.status='complete'
            AND s.label='research_evidence.assess' AND (? IS NULL OR s.id < ?)
            ORDER BY s.id DESC LIMIT 6""", (owner, chat_id, before, before)).fetchall()
        audits = []
        page = rows[:5]
        next_before = page[-1]["id"] if len(rows) > 5 else None
        for row in page:
            try:
                report = json.loads(row["evidence"])
            except (ValueError, TypeError):
                continue
            if not isinstance(report, dict) or not isinstance(report.get("claims"), list) or report.get("truncated"):
                continue
            originals = {source["id"]: source for source in store.db.execute(
                "SELECT id,evidence,status FROM work_steps WHERE owner=? AND run_id=? AND kind='tool'",
                (owner, row["run_id"]))}
            for claim in report["claims"]:
                for passage in claim.get("passages", []):
                    original = originals.get(passage.get("evidence_id"))
                    passage["source_receipt_current"] = bool(original and original["status"] == "complete"
                        and hashlib.sha256(original["evidence"].encode()).hexdigest() == passage.get("receipt_sha256"))
            audits.append({"id": row["id"], "run_id": row["run_id"], "recorded_at": row["created"],
                           "run_status": row["run_status"], "report": report})
        return {"audits": audits, "limit": 5, "next_before": next_before, "receipts_examined": len(page),
                "note": "Saved audits only. Opening this view does not fetch sources or start research. Exact quote matches verify source provenance; claim interpretation remains a model judgment."}
