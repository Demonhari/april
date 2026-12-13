"""Read live GitHub checks for an exact recorded APRIL publication."""
import asyncio
import re
import time

from connections import ConnectionError, _request


async def publication_checks(receipt, token, *, transport=None):
    repository, commit = receipt.get("repository"), receipt.get("commit")
    if not isinstance(repository, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ConnectionError("This publication has no valid repository receipt.")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise ConnectionError("This publication has no valid commit receipt.")
    base = "https://api.github.com/repos/" + repository
    # Independent failures remain visible: an unavailable Checks permission must
    # never convert an empty list into a successful CI claim.
    queries = {
        "statuses": (base + "/commits/" + commit + "/status", {"per_page": 100}),
        "checks": (base + "/commits/" + commit + "/check-runs", {"per_page": 100}),
        "pull_requests": (base + "/pulls", {"state": "all", "head": repository.split("/")[0] + ":" + receipt["branch"],
                                                 "base": receipt["base_branch"], "per_page": 20}),
    }
    async def one(name, query):
        try:
            return name, await _request(query[0], token, query[1], transport=transport), None
        except ConnectionError:
            return name, None, "This GitHub read is unavailable. Check token permissions and try again."
    results = await asyncio.gather(*(one(name, query) for name, query in queries.items()))
    data, errors = {}, {}
    for name, value, error in results:
        if error:
            errors[name] = error
        else:
            data[name] = value
    statuses = data.get("statuses", {})
    checks = data.get("checks", {})
    if not isinstance(statuses, dict) or not isinstance(statuses.get("statuses", []), list):
        errors["statuses"] = "GitHub returned an invalid status result."; statuses = {}
    if not isinstance(checks, dict) or not isinstance(checks.get("check_runs", []), list):
        errors["checks"] = "GitHub returned an invalid checks result."; checks = {}
    rows = []
    for value in statuses.get("statuses", [])[:100]:
        if isinstance(value, dict):
            rows.append({"name": str(value.get("context", "Status"))[:200], "state": str(value.get("state", "unknown"))[:40], "kind": "status"})
    for value in checks.get("check_runs", [])[:100]:
        if isinstance(value, dict):
            rows.append({"name": str(value.get("name", "Check"))[:200], "state": str(value.get("conclusion") or value.get("status", "unknown"))[:40], "kind": "check"})
    states = {row["state"] for row in rows}
    def limited(value, key, length):
        count = value.get(key)
        return type(count) is not int or count != length or length > 100
    if (len(rows) != len(statuses.get("statuses", [])) + len(checks.get("check_runs", []))
            or statuses.get("sha", commit) != commit
            or any(isinstance(r,dict) and r.get("head_sha", commit) != commit for r in checks.get("check_runs", []))):
        errors["checks"] = "Check evidence is incomplete or belongs to another commit."
    partial = bool(errors.get("checks") or errors.get("statuses") or
                   limited(checks, "total_count", len(checks.get("check_runs", []))) or
                   limited(statuses, "total_count", len(statuses.get("statuses", []))))
    if states & {"failure", "error", "cancelled", "timed_out", "action_required", "startup_failure", "stale"}:
        state = "failed"
    elif partial:
        state = "incomplete"
    elif not rows:
        state = "not_reported"
    elif states <= {"neutral","skipped"}:
        state = "incomplete"
    elif states - {"success", "neutral", "skipped"}:
        state = "pending"
    else:
        state = "passed"
    prs = data.get("pull_requests", [])
    if not isinstance(prs, list):
        errors["pull_requests"] = "GitHub returned an invalid pull request result."; prs = []
    pull_requests = []
    for pr in prs[:20]:
        if not isinstance(pr, dict) or type(pr.get("number")) is not int:
            continue
        head = pr.get("head", {}) if isinstance(pr.get("head"), dict) else {}
        base_ref = pr.get("base", {}) if isinstance(pr.get("base"), dict) else {}
        if base_ref.get("ref") != receipt["base_branch"] or head.get("ref") != receipt["branch"]:
            continue
        head_repo = head.get("repo") or {}
        if not isinstance(head_repo, dict) or head_repo.get("full_name", "").lower() != repository.lower():
            continue
        pull_requests.append({"number": pr["number"], "title": str(pr.get("title", ""))[:200],
            "state": str(pr.get("state", "unknown"))[:40], "draft": pr.get("draft") is True,
            "matches_published_commit": head.get("sha") == commit,
            "url": "https://github.com/" + repository + "/pull/" + str(pr["number"])})
    return {"publication_id": receipt["id"], "repository": repository, "commit": commit,
            "branch": receipt["branch"], "checked_at": time.time(), "ci_state": state,
            "checks": rows, "partial": partial, "errors": errors, "pull_requests": pull_requests,
            "note": "These are the currently reported checks for this exact commit. They do not establish required branch rules, complete test coverage or approval to merge."}
