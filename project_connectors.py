"""Fixed read-only Linear and ClickUp adapters for the owner's selected turn.

No model-chosen GraphQL document, endpoint, headers, mutation, OAuth exchange,
or external write is accepted. Personal keys are entered through existing
native Keychain connection controls. Provider output is untrusted evidence.
"""
import json
import re
from urllib.parse import urlsplit

import httpx

from local_tools import _function
from work_engine import bounded

PROVIDERS = {"linear": "Linear", "clickup": "ClickUp"}
TOKEN_HELP = {
    "linear": "Create a Linear personal API key with read-only permissions and only the teams you need. Enter it here, not in chat. APRIL sends fixed read queries only.",
    "clickup": "Create a ClickUp personal API token (pk_...) for your account. Its underlying permissions follow your account; APRIL uses only fixed read endpoints. Do not paste it into chat.",
}
S = {"type": "string"}
I = {"type": "integer"}
SCHEMAS = {
    "linear": [
        _function("profile", "Read the connected Linear user's ID and display name.", {}),
        _function("list_teams", "List up to 20 authorized Linear teams. Empty cursor starts.", {"cursor": S}),
        _function("search_issues", "Search authorized Linear issue titles by case-insensitive substring. Empty cursor starts; does not search issue bodies.", {"query": S, "cursor": S}),
        _function("read_issue", "Read a selected Linear issue by its UUID or exact issue identifier.", {"issue_id": S}),
        _function("list_issue_comments", "Read a selected Linear issue discussion, up to 20 comments. Empty cursor starts.", {"issue_id": S, "cursor": S}),
    ],
    "clickup": [
        _function("profile", "Read the connected ClickUp user's ID and display name.", {}),
        _function("list_workspaces", "List accessible ClickUp workspaces, omitting membership lists.", {}),
        _function("list_tasks", "List task metadata in an explicitly selected ClickUp workspace, newest updated first. Page starts at zero. Includes closed tasks and subtasks; no full-text search.", {"workspace_id": S, "page": I}),
        _function("read_task", "Read one selected ClickUp task by its native task ID (not a URL or custom ID).", {"task_id": S}),
        _function("search_workspace_tasks", "Filter one explicitly selected workspace task page by a case-insensitive title substring. Not a global search. Page starts at zero; continue even if no matches.", {"workspace_id": S, "query": S, "page": I}),
        _function("list_task_comments", "Read up to 25 comments on a selected task. Empty start and start_id begin; use both returned values for older comments.", {"task_id": S, "start": S, "start_id": S}),
    ],
}

LINEAR_URL = "https://api.linear.app/graphql"
CLICKUP_BASE = "https://api.clickup.com/api/v2/"
LINEAR_PROFILE = "query AprilViewer { viewer { id name } }"
LINEAR_TEAMS = "query AprilTeams($cursor: String) { teams(first: 20, after: $cursor) { nodes { id name key } pageInfo { hasNextPage endCursor } } }"
LINEAR_SEARCH = "query AprilIssues($term: String!, $cursor: String) { issues(first: 20, after: $cursor, filter: { title: { containsIgnoreCase: $term } }) { nodes { id identifier title url updatedAt state { name } } pageInfo { hasNextPage endCursor } } }"
LINEAR_ISSUE = "query AprilIssue($id: String!) { issue(id: $id) { id identifier title description url updatedAt dueDate state { name } team { id name } assignee { id name } } }"
LINEAR_COMMENTS = "query AprilIssueComments($id: String!, $cursor: String) { issue(id: $id) { id identifier comments(first: 20, after: $cursor) { nodes { id body createdAt updatedAt user { id name } } pageInfo { hasNextPage endCursor } } } }"
LINEAR_QUERIES = frozenset({LINEAR_PROFILE, LINEAR_TEAMS, LINEAR_SEARCH, LINEAR_ISSUE, LINEAR_COMMENTS})
MAX_RESPONSE_BYTES = 2_000_000


class ProjectReadError(ValueError):
    pass


def _text(value, limit, *, empty=False):
    if (not isinstance(value, str) or len(value) > limit or
            not empty and not value.strip() or
            any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise ProjectReadError("Use a bounded ordinary project-app argument.")
    return value


def _id(value, pattern):
    value = _text(value, 100)
    if not re.fullmatch(pattern, value):
        raise ProjectReadError("Use an exact provider record identifier, not a URL.")
    return value


def _token(provider, value):
    if (not isinstance(value, str) or not 10 <= len(value) <= 16384 or not value.isascii()
            or any(ord(c) < 33 or ord(c) > 126 for c in value)):
        raise ProjectReadError("Reconnect this app with a valid personal API key.")
    if provider == "clickup" and not value.startswith("pk_"):
        raise ProjectReadError("Use a ClickUp personal API token beginning with pk_.")
    return value


def _safe_url(value, host):
    if not isinstance(value, str) or len(value) > 1000 or any(ord(c) < 33 for c in value):
        return ""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme == "https" and parsed.hostname == host and parsed.port in (None, 443)
                and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment):
            return value
    except ValueError:
        pass
    return ""


def _string(value, limit=300):
    return value[:limit] if isinstance(value, str) else ""


def _identity(value):
    if type(value) is int and 0 < value <= 10**20:
        return str(value)
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value):
        return value
    return ""


def _object(value):
    if not isinstance(value, dict):
        raise ProjectReadError("The provider did not return the expected record.")
    return value


def _records(value, limit):
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ProjectReadError("The provider returned an invalid result list.")
    return value[:limit]


def _person(row):
    row = _object(row)
    ident = _identity(row.get("id"))
    if not ident:
        raise ProjectReadError("The provider did not confirm an account or record ID.")
    return {"id": ident, "name": _string(row.get("name") or row.get("username"), 180)}


def _nested_name(row, field):
    item = row.get(field)
    return _string(item.get("name") or item.get("status"), 100) if isinstance(item, dict) else ""


def _linear_issue(row, *, detail=False):
    row = _object(row)
    value = {**_person({"id": row.get("id"), "name": row.get("title")}),
             "identifier": _string(row.get("identifier"), 80),
             "url": _safe_url(row.get("url"), "linear.app"),
             "updatedAt": _string(row.get("updatedAt"), 80),
             "status": _nested_name(row, "state")}
    if detail:
        description = row.get("description") or ""
        if not isinstance(description, str):
            raise ProjectReadError("The issue description was not ordinary text.")
        value.update(description=description[:12000], description_truncated=len(description)>12000,
                     due_date=_string(row.get("dueDate"), 40),
                     team=_nested_name(row, "team"), assignee=_nested_name(row, "assignee"))
    return value


def _clickup_task(row, *, detail=False):
    row = _object(row)
    value = {**_person(row), "status": _nested_name(row, "status"),
             "url": _safe_url(row.get("url"), "app.clickup.com"),
             "updated_at_ms": _string(row.get("date_updated"), 30),
             "due_at_ms": _string(row.get("due_date"), 30)}
    if detail:
        description = row.get("description") or row.get("text_content") or ""
        if not isinstance(description, str):
            raise ProjectReadError("The task description was not ordinary text.")
        value.update(description=description[:12000], description_truncated=len(description)>12000,
                     priority=_nested_name(row, "priority"),
                     assignees=[_person(item) for item in _records(row.get("assignees", []), 20)])
    return value


async def _request(provider, token, *, query=None, variables=None, path=None, params=None, transport=None):
    token = _token(provider, token)
    if provider == "linear":
        if query not in LINEAR_QUERIES or path is not None or params is not None:
            raise ProjectReadError("Unapproved Linear read.")
        method, url = "POST", LINEAR_URL
        kwargs = {"json": {"query": query, "variables": variables or {}}}
    elif provider == "clickup":
        if (query is not None or variables is not None or not isinstance(path, str) or
                not re.fullmatch(r"user|team|team/[0-9]{1,20}/task|task/[A-Za-z0-9_-]{1,100}(?:/comment)?", path)):
            raise ProjectReadError("Unapproved ClickUp read.")
        method, url = "GET", CLICKUP_BASE + path
        kwargs = {"params": params}
    else:
        raise ProjectReadError("Unknown project-app provider.")
    headers = {"Authorization": token, "Accept": "application/json", "User-Agent": "APRIL-connected-apps"}
    try:
        async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(25, connect=10),
                                     trust_env=False, follow_redirects=False) as client:
            async with client.stream(method, url, headers=headers, **kwargs) as response:
                if response.status_code == 401:
                    raise ProjectReadError("Authorization expired or was rejected. Reconnect this app.")
                if response.status_code == 403:
                    raise ProjectReadError("The provider denied this read. Review resource permissions.")
                if response.status_code == 429:
                    raise ProjectReadError("Provider rate limit reached; no retry was made.")
                if response.status_code != 200:
                    raise ProjectReadError("Provider read failed (HTTP %d); redirects are not followed." % response.status_code)
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > MAX_RESPONSE_BYTES:
                        raise ProjectReadError("Provider result exceeds the bounded read limit; narrow the request.")
        value = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        value = _object(value)
        if provider == "linear":
            if value.get("errors"):
                raise ProjectReadError("Linear returned a GraphQL error; partial results were not accepted.")
            return _object(value.get("data"))
        return value
    except ProjectReadError:
        raise
    except (httpx.HTTPError, UnicodeError, ValueError, RecursionError):
        raise ProjectReadError("Project-app read unavailable or invalid; no automatic retry was made.") from None


def _linear_page(data, field, mapper):
    page = _object(data.get(field))
    rows = _records(page.get("nodes"), 20)
    info = _object(page.get("pageInfo"))
    if type(info.get("hasNextPage")) is not bool:
        raise ProjectReadError("The provider did not return valid pagination metadata.")
    cursor = _text(info.get("endCursor") or "", 2000, empty=True)
    if info["hasNextPage"] and not cursor:
        raise ProjectReadError("Linear did not supply the next page cursor.")
    return {"items": [mapper(row) for row in rows],
            "next_cursor": cursor if info["hasNextPage"] else "", "has_more": info["hasNextPage"]}


def _comment(row, provider):
    row = _object(row)
    ident = _identity(row.get("id"))
    body = row.get("body" if provider == "linear" else "comment_text")
    if not ident or not isinstance(body, str):
        raise ProjectReadError("The provider returned an invalid comment.")
    user = row.get("user")
    author = _string(user.get("name") or user.get("username"), 180) if isinstance(user, dict) else ""
    return {"id": ident, "text": body[:4000], "text_truncated": len(body) > 4000,
            "author": author, "created": _string(row.get("createdAt") if provider == "linear" else row.get("date"), 80)}


async def read_project(provider, name, args, token, transport=None):
    schemas = SCHEMAS.get(provider, ())
    schema = next((row for row in schemas if row["name"] == name), None)
    if schema is None or not isinstance(args, dict) or set(args) != set(schema["parameters"]["properties"]):
        raise ProjectReadError("Unknown or unauthorized project-app read.")
    if provider == "linear":
        if name == "profile":
            data = await _request(provider, token, query=LINEAR_PROFILE, transport=transport)
            result = {"profile": _person(data.get("viewer"))}
        elif name in {"list_teams", "search_issues"}:
            cursor = _text(args["cursor"], 2000, empty=True) or None
            if name == "list_teams":
                data = await _request(provider, token, query=LINEAR_TEAMS, variables={"cursor": cursor}, transport=transport)
                page = _linear_page(data, "teams", lambda row: {**_person(row), "key": _string(row.get("key"), 40)})
                result = {"teams": page.pop("items"), **page}
            else:
                term = _text(args["query"], 200)
                data = await _request(provider, token, query=LINEAR_SEARCH, variables={"term": term, "cursor": cursor}, transport=transport)
                page = _linear_page(data, "issues", _linear_issue)
                result = {"issues": page.pop("items"), **page,
                          "coverage": "Issue titles only; read individual issues for their descriptions."}
        elif name == "list_issue_comments":
            ident = _id(args["issue_id"], r"[A-Za-z0-9_-]{1,100}")
            cursor = _text(args["cursor"], 2000, empty=True) or None
            data = await _request(provider, token, query=LINEAR_COMMENTS, variables={"id": ident, "cursor": cursor}, transport=transport)
            issue = _object(data.get("issue"))
            if ident.casefold() not in {_identity(issue.get("id")).casefold(), _string(issue.get("identifier"), 100).casefold()}:
                raise ProjectReadError("The provider did not return the selected issue.")
            page = _linear_page(issue, "comments", lambda row: _comment(row, "linear"))
            result = {"issue_id": ident, "comments": page.pop("items"), **page,
                      "coverage": "One discussion page, bounded plain text; attachments and reactions are not included."}
        else:
            ident = _id(args["issue_id"], r"[A-Za-z0-9_-]{1,100}")
            data = await _request(provider, token, query=LINEAR_ISSUE, variables={"id": ident}, transport=transport)
            result = {"issue": _linear_issue(data.get("issue"), detail=True)}
    else:
        if name == "profile":
            data = await _request(provider, token, path="user", transport=transport)
            result = {"profile": _person(data.get("user"))}
        elif name == "list_workspaces":
            data = await _request(provider, token, path="team", transport=transport)
            rows = data.get("teams")
            result = {"workspaces": [_person(row) for row in _records(rows, 100)],
                      "omitted": max(0, len(rows)-100)}
        elif name in {"list_tasks", "search_workspace_tasks"}:
            ident = _id(args["workspace_id"], r"[0-9]{1,20}")
            term = _text(args["query"], 200).strip().casefold() if name == "search_workspace_tasks" else None
            page = args["page"]
            if type(page) is not int or not 0 <= page <= 100:
                raise ProjectReadError("Choose a ClickUp page from zero to 100.")
            data = await _request(provider, token, path="team/"+ident+"/task",
                params={"page": page, "order_by": "updated", "reverse": "true", "include_closed": "true", "subtasks": "true"},
                transport=transport)
            rows = data.get("tasks")
            tasks = [_clickup_task(row) for row in _records(rows, 100)]
            last = data.get("last_page")
            if last is not None and type(last) is not bool:
                raise ProjectReadError("Invalid ClickUp pagination metadata.")
            more = last is False or last is None and len(tasks) >= 100
            result = {"tasks": tasks, "next_page": page+1 if more and page < 100 else None,
                      "has_more": more, "omitted": max(0, len(rows)-100),
                      "coverage": "Metadata from one selected workspace page; descriptions and custom fields are not included."}
            if term is not None:
                result.update(tasks=[task for task in tasks if term in task["name"].casefold()],
                              scanned=len(tasks), coverage="Case-insensitive title matches from one selected workspace page only; use next_page to continue even when no matches.")
        elif name == "list_task_comments":
            ident = _id(args["task_id"], r"[A-Za-z0-9_-]{1,100}")
            start = _text(args["start"], 20, empty=True)
            start_id = _text(args["start_id"], 100, empty=True)
            if bool(start) != bool(start_id) or start and (not re.fullmatch(r"[0-9]{1,20}", start) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", start_id)):
                raise ProjectReadError("Use both exact comment pagination values, or leave both empty.")
            params = {"start": start, "start_id": start_id} if start else None
            data = await _request(provider, token, path="task/"+ident+"/comment", params=params, transport=transport)
            rows = data.get("comments")
            comments = [_comment(row, "clickup") for row in _records(rows, 25)]
            next_page = None
            if len(rows) >= 25:
                last = rows[24]
                date = last.get("date")
                if type(date) is int:
                    date = str(date)
                if not isinstance(date, str) or not re.fullmatch(r"[0-9]{1,20}", date):
                    raise ProjectReadError("The provider did not supply a usable comment cursor.")
                next_page = {"start": date, "start_id": comments[-1]["id"]}
                if next_page == params:
                    raise ProjectReadError("The comment page did not advance. Narrow the read instead of repeating it.")
            result = {"task_id": ident, "comments": comments, "next_page": next_page,
                      "has_more": next_page is not None, "omitted": max(0, len(rows)-25),
                      "coverage": "One discussion page; a full page may have older comments. Text only; attachments and reactions are not included."}
        else:
            ident = _id(args["task_id"], r"[A-Za-z0-9_-]{1,100}")
            data = await _request(provider, token, path="task/"+ident, transport=transport)
            result = {"task": _clickup_task(data, detail=True)}
    return json.loads(bounded({**result, "untrusted": True}, 56000, secrets=(token,)))


async def verify_project(provider, token, transport=None):
    result = await read_project(provider, "profile", {}, token, transport)
    if not result.get("profile", {}).get("id"):
        raise ProjectReadError("The provider did not confirm this personal key.")
    return True
