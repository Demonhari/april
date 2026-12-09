"""Read-only evidence catalog and claim audit over real current-run receipts.

The model supplies interpretations. This module checks provenance and exact
passages, not whether an interpretation is true. Generated answers, checkpoints
and artifact contents cannot become independent supporting sources.
"""
import hashlib
import json
from urllib.parse import urlsplit

from chat import ChatError
from citations import source_url
from local_tools import _function

MAX_RECEIPTS = 120
MAX_PASSAGES = 240
MAX_CATALOG_BYTES = 34000
_URL_KEYS = {"url", "html_url", "web_url", "webUrl", "source_url", "document_url", "permalink", "canonical_url", "link"}
_SKIP_KEYS = {"query", "prompt", "instructions", "arguments", "request", "answer", "generated_text", "description_for_model", "error", "warning", "note", "id", "name", "title", "cursor", "next_cursor", "next_page_token", "mime_type", "method", "type", "status", "tool", "provider", "source_id", "file_id", "ref_id", "evidence_id"} | _URL_KEYS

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
        _function("catalog", "List bounded saved passages and exact passage IDs from completed tool reads. Follow original read tools for missing or truncated sources. Web-search citation URLs alone are references, not fetched passages.", {}),
        _function("assess", "Check up to twelve claims against exact catalog passages, showing supporting and contrary attributions together. Stances are your judgments, not independently verified facts; include missing evidence explicitly.",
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


def _leaves(node, path="", inherited=(), depth=0):
    if depth > 8:
        return
    if isinstance(node, dict):
        urls = _urls(node) or list(inherited)
        for key, value in list(node.items())[:100]:
            if key not in _SKIP_KEYS:
                escaped = str(key).replace("~", "~0").replace("/", "~1")
                yield from _leaves(value, path + "/" + escaped, urls, depth + 1)
    elif isinstance(node, list):
        for index, value in enumerate(node[:100]):
            yield from _leaves(value, path + "/" + str(index), inherited, depth + 1)
    elif isinstance(node, str) and node.strip() and not source_url(node):
        yield {"path": path or "/", "text": node, "urls": list(inherited), "value_type": "text"}
    elif type(node) in {int, float, bool}:
        yield {"path": path or "/", "text": json.dumps(node), "urls": list(inherited), "value_type": "structured_value"}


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
        run = ledger._run(owner, run_id)
        ledger.store._require(owner, run["chat_id"])
        if run["status"] != "running":
            raise ChatError("This research run is no longer active.")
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
                ident = str(row["id"]) + ":" + str(index)
                passage = {"passage_id": ident, "evidence_id": row["id"], "tool": row["label"],
                           "receipt_sha256": hashlib.sha256(row["evidence"].encode()).hexdigest(),
                           "coverage": level, **leaf}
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


def _assess(catalog, passages, claims):
    if not isinstance(claims, list) or not 1 <= len(claims) <= 12:
        raise ChatError("Audit one to twelve bounded claims.")
    results, links_used, text_bytes = [], 0, 0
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
                    or not isinstance(citation["passage_id"], str) or citation["passage_id"] not in passages
                    or not isinstance(citation["quote"], str) or not 1 <= len(citation["quote"].strip()) <= 2000
                    or citation["stance"] not in {"supports", "contradicts", "context"}):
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
            linked.append({key: passage[key] for key in ("passage_id", "evidence_id", "receipt_sha256", "tool", "path", "coverage", "urls", "value_type")} | citation | {"quote_matched": True})
        supporting = [item for item in linked if item["stance"] == "supports"]
        contrary = [item for item in linked if item["stance"] == "contradicts"]
        domains = sorted({urlsplit(url).hostname for item in linked for url in item["urls"] if urlsplit(url).hostname})
        gaps = list(claim["missing_evidence"])
        if not supporting:
            gaps.append("No supporting passage was supplied.")
        if linked and all(item["coverage"] == "discovery_excerpt" for item in linked):
            gaps.append("Only discovery excerpts were inspected; fetch original source content for material claims.")
        if linked and len({item["evidence_id"] for item in linked}) < 2:
            gaps.append("All supplied passages come from one tool receipt; independent corroboration has not been established.")
        if contrary:
            gaps.append("Contrary passages remain visible. Resolve or explain the disagreement before giving a firm conclusion.")
        status = "conflicting_attributions" if supporting and contrary else "challenged" if contrary else "has_supporting_passages" if supporting else "not_supported"
        results.append({"claim": claim["claim"].strip(), "status": status, "passages": linked,
            "supporting_passages": len(supporting), "contrary_passages": len(contrary), "source_hostnames": domains,
            "distinct_source_hostnames": len(domains), "missing_evidence": list(dict.fromkeys(gaps)),
            "independently_verified": False,
            "interpretation": "Stances and claim wording are model-supplied judgments. Exact quotation matches confirm provenance, not truth or entailment. Distinct hostnames do not establish source independence."})
    result = {"claims": results, "coverage": catalog["coverage"], "note": catalog["note"]}
    if _size(result) > 44000:
        raise ChatError("This audit is too large to preserve as one receipt. Split it into smaller audits.")
    return result


def run_tool(ledger, owner, run_id, name, args):
    if not isinstance(args, dict) or name not in {"catalog", "assess"}:
        raise ChatError("Unsupported research evidence operation.")
    if name == "catalog" and args or name == "assess" and set(args) != {"claims"}:
        raise ChatError("Invalid research evidence arguments.")
    catalog, passages = _catalog(ledger, owner, run_id)
    return catalog if name == "catalog" else _assess(catalog, passages, args["claims"])


def saved_audits(store, owner, chat_id):
    """Read already-recorded audits, including stopped or finished runs."""
    with store.lock:
        store._require(owner, chat_id)
        if not store.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_steps'").fetchone():
            return {"audits": [], "note": "No saved research audit in this conversation."}
        rows = store.db.execute("""SELECT s.id,s.run_id,s.created,s.evidence,r.status AS run_status
            FROM work_steps s JOIN work_runs r ON r.id=s.run_id AND r.owner=s.owner
            WHERE s.owner=? AND r.chat_id=? AND s.kind='tool' AND s.status='complete'
            AND s.label='research_evidence.assess' ORDER BY s.id DESC LIMIT 5""", (owner, chat_id)).fetchall()
        audits = []
        for row in rows:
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
        return {"audits": audits, "limit": 5,
                "note": "Saved audits only. Opening this view does not fetch sources or start research. Exact quote matches verify source provenance; claim interpretation remains a model judgment."}
