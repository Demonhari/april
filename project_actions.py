"""Fixed Linear/ClickUp writes behind APRIL's one-use native action review.

These operations are never model tools. Provider tokens and GraphQL documents
remain native; a model can only propose the exact bounded action schema.
"""
import copy
import json
from datetime import datetime, timezone

import httpx

SCHEMAS = {
    ("linear", "create_issue"): ("team_id", "title", "description", "state_id", "priority"),
    ("linear", "update_issue"): ("issue_id", "expected_updated_at", "changes"),
    ("linear", "add_comment"): ("issue_id", "expected_updated_at", "body"),
    ("clickup", "create_task"): ("list_id", "name", "description", "status", "priority", "notify_all"),
    ("clickup", "update_task"): ("task_id", "expected_updated_at_ms", "changes"),
    ("clickup", "add_comment"): ("task_id", "expected_updated_at_ms", "body", "notify_all"),
}
LABELS = {
    ("linear", "create_issue"): "Create Linear issue",
    ("linear", "update_issue"): "Update Linear issue",
    ("linear", "add_comment"): "Post Linear comment",
    ("clickup", "create_task"): "Create ClickUp task",
    ("clickup", "update_task"): "Update ClickUp task",
    ("clickup", "add_comment"): "Post ClickUp comment",
}
CONCURRENCY_NOTICE = "The provider has no atomic version condition for this operation. APRIL checks the observed update time immediately before writing; a concurrent edit can still race that check."
NOTIFICATION_NOTICE = "Provider subscriptions, mentions and notifications may notify other people. ClickUp notify_all=false does not silence assignees or watchers."
ARGUMENT_HELP = {
    ("linear", "create_issue"): "Use an observed team_id. state_id is an observed team workflow-state ID or empty for the default. priority is 0 (none), 1 (urgent), 2 (high), 3 (normal), or 4 (low).",
    ("linear", "update_issue"): "Read the issue first; copy its exact updatedAt into expected_updated_at. changes is a nonempty object containing only title, description, state_id, priority. Omit fields to preserve them; state_id must be an observed workflow-state ID. Priority is an integer from 0 through 4.",
    ("linear", "add_comment"): "Read the issue first; copy its exact updatedAt into expected_updated_at. body is the exact Markdown comment to publish.",
    ("clickup", "create_task"): "Use an observed list_id and read_list for valid statuses. status is exact or empty for the default. priority is null (none) or 1 (urgent), 2 (high), 3 (normal), 4 (low). notify_all is an explicit boolean. Required custom fields are enforced; tasks requiring unsupported fields fail rather than bypass them.",
    ("clickup", "update_task"): "Read the task first; copy updated_at_ms into expected_updated_at_ms. changes is a nonempty object containing only name, description, status, priority. Omit fields to preserve them. Use a single space to clear description. Priority is null or an integer from 1 through 4.",
    ("clickup", "add_comment"): "Read the task first; copy updated_at_ms into expected_updated_at_ms. body is the exact plain-text comment. notify_all is an explicit boolean; watchers may still be notified when false.",
}

_ISSUE_FIELDS = "id identifier title description url updatedAt priority state { id name } team { id name }"
LINEAR_CREATE = "mutation AprilCreateIssue($input: IssueCreateInput!) { issueCreate(input: $input) { success issue { " + _ISSUE_FIELDS + " } } }"
LINEAR_UPDATE = "mutation AprilUpdateIssue($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) { success issue { " + _ISSUE_FIELDS + " } } }"
LINEAR_COMMENT = "mutation AprilAddComment($input: CommentCreateInput!) { commentCreate(input: $input) { success comment { id body issue { id } } } }"


def validate_project_action(spec):
    from reviewed_actions import ActionError, instant, match, text
    provider, action, args = spec["provider"], spec["action"], copy.deepcopy(spec["arguments"])
    if not isinstance(args, dict) or set(args) != set(SCHEMAS[provider, action]):
        raise ActionError("Invalid project action arguments.")
    for key in ("team_id", "issue_id", "task_id"):
        if key in args:
            match(r"[A-Za-z0-9_-]{1,100}", args[key])
    if "list_id" in args:
        match(r"[0-9]{1,20}", args["list_id"])
    if "expected_updated_at" in args:
        instant(args["expected_updated_at"])
    if "expected_updated_at_ms" in args:
        match(r"[0-9]{1,20}", args["expected_updated_at_ms"])
    if "notify_all" in args and type(args["notify_all"]) is not bool:
        raise ActionError("Choose an explicit notification setting.")
    if "body" in args:
        text(args["body"], 12000)

    def fields(values, *, create=False):
        title = "title" if provider == "linear" else "name"
        if title in values:
            text(values[title], 250, single=True)
        if "description" in values:
            text(values["description"], 12000, blank=True)
            if provider == "clickup" and not create and values["description"] == "":
                raise ActionError("ClickUp requires a single space to clear a description. Use that exact value in the review.")
        if "state_id" in values:
            if not create or values["state_id"] != "":
                match(r"[A-Za-z0-9_-]{1,100}", values["state_id"])
        if "status" in values:
            text(values["status"], 100, blank=create, single=True)
        if "priority" in values:
            priority = values["priority"]
            allowed = (priority is None or type(priority) is int and 1 <= priority <= 4) if provider == "clickup" else type(priority) is int and 0 <= priority <= 4
            if not allowed:
                raise ActionError("Use the documented provider priority values.")

    if action in {"create_issue", "create_task"}:
        fields(args, create=True)
    elif action in {"update_issue", "update_task"}:
        changes = args["changes"]
        allowed = {"title", "description", "state_id", "priority"} if provider == "linear" else {"name", "description", "status", "priority"}
        if not isinstance(changes, dict) or not changes or set(changes) - allowed:
            raise ActionError("Choose only the documented fields to update; omitted fields are preserved.")
        fields(changes)
    return {"provider": provider, "action": action, "arguments": args}


async def execute_project_action(spec, token, transport=None):
    from reviewed_actions import ActionError
    from project_connectors import (CLICKUP_BASE, LINEAR_ISSUE, LINEAR_URL,
                                    ProjectReadError, _identity, _request, _safe_url, _token)
    from work_engine import bounded
    spec = validate_project_action(spec)
    provider, action, v = spec["provider"], spec["action"], spec["arguments"]
    try:
        token = _token(provider, token)
    except ProjectReadError:
        raise ActionError("Reconnect this project app with a valid personal key.") from None
    receipt = {"provider": provider, "operation": action,
               "observed_at": datetime.now(timezone.utc).isoformat(),
               "notification_notice": NOTIFICATION_NOTICE}

    # Only constant documents/routes below can reach the request function.
    async with httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False,
                                timeout=httpx.Timeout(30, connect=10),
                                headers={"Authorization": token, "Accept": "application/json"}) as client:
        async def request(method, url, payload):
            try:
                async with client.stream(method, url, json=payload) as response:
                    if not 200 <= response.status_code < 300:
                        raise ActionError("Provider rejected the reviewed operation (HTTP %d). Inspect its current state before another review; no retry was made." % response.status_code)
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 2_000_000:
                            raise ActionError("Provider result exceeds the response limit. The outcome is uncertain; inspect it before another review.")
                result = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
                if not isinstance(result, dict) or result.get("errors") or result.get("err"):
                    raise ActionError("The provider did not confirm this operation. Inspect its outcome before another review; partial results were not accepted.")
                if provider == "linear":
                    result = result.get("data")
                    if not isinstance(result, dict):
                        raise ActionError("Linear did not confirm the operation. Inspect its outcome before another review.")
                return result
            except (httpx.HTTPError, ValueError, UnicodeError, RecursionError):
                raise ActionError("The provider outcome is uncertain. No automatic retry was made; inspect it before another review.") from None

        current = None
        if action in {"update_issue", "update_task", "add_comment"}:
            try:
                if provider == "linear":
                    current = (await _request(provider, token, query=LINEAR_ISSUE,
                        variables={"id": v["issue_id"]}, transport=transport)).get("issue")
                    if (not isinstance(current, dict) or not _identity(current.get("id")) or
                        v["issue_id"].casefold() not in {_identity(current.get("id")).casefold(), str(current.get("identifier", "")).casefold()}):
                        raise ActionError("Linear did not return the exact reviewed issue.")
                    observed, expected = current.get("updatedAt"), v["expected_updated_at"]
                else:
                    current = await _request(provider, token, path="task/" + v["task_id"], transport=transport)
                    if _identity(current.get("id")) != v["task_id"]:
                        raise ActionError("ClickUp did not return the exact reviewed task.")
                    observed, expected = str(current.get("date_updated", "")), v["expected_updated_at_ms"]
            except ProjectReadError:
                raise ActionError("The current project record could not be checked. No write was attempted; read it again before reviewing.") from None
            if observed != expected:
                raise ActionError("This project record changed after it was read. No write was attempted; read it and prepare another review.")
            receipt.update(preflight_updated_at=expected, concurrency_notice=CONCURRENCY_NOTICE,
                           atomic_version_condition=False)

        if provider == "linear":
            if action == "create_issue":
                payload = {"teamId": v["team_id"], "title": v["title"], "description": v["description"], "priority": v["priority"]}
                if v["state_id"]:
                    payload["stateId"] = v["state_id"]
                query, variables, field, entity = LINEAR_CREATE, {"input": payload}, "issueCreate", "issue"
            elif action == "update_issue":
                payload = {("stateId" if key == "state_id" else key): value for key, value in v["changes"].items()}
                query, variables, field, entity = LINEAR_UPDATE, {"id": current["id"], "input": payload}, "issueUpdate", "issue"
            else:
                query, variables, field, entity = LINEAR_COMMENT, {"input": {"issueId": current["id"], "body": v["body"]}}, "commentCreate", "comment"
            result = (await request("POST", LINEAR_URL, {"query": query, "variables": variables})).get(field)
            if not isinstance(result, dict) or result.get("success") is not True:
                raise ActionError("Linear did not confirm success. Inspect the record before another review.")
            row = result.get(entity)
            if not isinstance(row, dict) or not _identity(row.get("id")):
                raise ActionError("Linear did not confirm a result ID. Inspect the outcome before another review.")
            if action == "update_issue" and row["id"] != current["id"]:
                raise ActionError("Linear returned a different issue. Inspect the outcome; no retry was made.")
            if action == "update_issue":
                for key, expected in v["changes"].items():
                    if key == "state_id":
                        actual = row.get("state", {}).get("id") if isinstance(row.get("state"), dict) else None
                    else:
                        actual = row.get(key)
                        if key == "description" and actual is None:
                            actual = ""
                    if actual != expected:
                        raise ActionError("Linear did not confirm every reviewed field value. Inspect the current issue before another review; no retry was made.")
            if action == "add_comment" and (row.get("body") != v["body"] or not isinstance(row.get("issue"), dict) or row["issue"].get("id") != current["id"]):
                raise ActionError("Linear did not confirm the exact comment and issue. Inspect the discussion before another review.")
            if action == "create_issue" and (row.get("title") != v["title"] or not isinstance(row.get("team"), dict) or row["team"].get("id") != v["team_id"]):
                raise ActionError("Linear did not confirm the requested issue and team. Inspect its outcome before another review.")
            receipt.update(id=row["id"], url=_safe_url(row.get("url"), "linear.app"))
        else:
            if action == "create_task":
                payload = {key: v[key] for key in ("name", "description", "priority", "notify_all")}
                payload["check_required_custom_fields"] = True
                if v["status"]:
                    payload["status"] = v["status"]
                method, path = "POST", "list/" + v["list_id"] + "/task"
            elif action == "update_task":
                payload = v["changes"]
                method, path = "PUT", "task/" + v["task_id"]
            else:
                payload = {"comment_text": v["body"], "notify_all": v["notify_all"]}
                method, path = "POST", "task/" + v["task_id"] + "/comment"
            row = await request(method, CLICKUP_BASE + path, payload)
            ident = _identity(row.get("id"))
            if not ident or action == "update_task" and ident != v["task_id"]:
                raise ActionError("ClickUp did not confirm the expected result ID. Inspect its outcome before another review.")
            if action == "update_task":
                for key, expected in v["changes"].items():
                    actual = row.get(key)
                    if key == "status":
                        actual = actual.get("status") if isinstance(actual, dict) else None
                    elif key == "priority":
                        actual = _identity(actual.get("id")) if isinstance(actual, dict) else None
                        expected = str(expected) if expected is not None else None
                    elif key == "description" and expected == " " and actual == "":
                        actual = " "
                    if actual != expected:
                        raise ActionError("ClickUp did not confirm every reviewed field value. Inspect the current task before another review; no retry was made.")
            if action == "create_task" and (row.get("name") != v["name"] or not isinstance(row.get("list"), dict) or _identity(row["list"].get("id")) != v["list_id"]):
                raise ActionError("ClickUp did not confirm the requested task and list. Inspect its outcome before another review.")
            receipt.update(id=ident, url=_safe_url(row.get("url"), "app.clickup.com"))
        receipt["verified"] = True
        receipt["verification"] = "Provider success response and identified result; later persistence was not independently re-read."
        return json.loads(bounded(receipt, 10000, secrets=(token,)))
