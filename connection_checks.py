"""Small fixed provider probes. Return health, never account data or response bodies."""
import asyncio
import json
import time

import httpx

from extra_connectors import NOTION_VERSION
from project_connectors import LINEAR_URL, LINEAR_PROFILE, CLICKUP_BASE, PROVIDERS as PROJECT_PROVIDERS


# These endpoints only read identity or a single metadata page. POST is the
# provider's read-only RPC transport for Slack and Dropbox, not a write grant.
PROBES = {
    "github": ("GET", "https://api.github.com/user", None, None),
    "render": ("GET", "https://api.render.com/v1/services", {"limit": 1}, None),
    "gmail": ("GET", "https://gmail.googleapis.com/gmail/v1/users/me/profile", {"fields": "messagesTotal"}, None),
    "drive": ("GET", "https://www.googleapis.com/drive/v3/about", {"fields": "storageQuota(usage)"}, None),
    "calendar": ("GET", "https://www.googleapis.com/calendar/v3/users/me/calendarList", {"maxResults": 1, "fields": "items(id)"}, None),
    "slack": ("POST", "https://slack.com/api/auth.test", None, {}),
    "notion": ("GET", "https://api.notion.com/v1/users/me", None, None),
    "dropbox": ("POST", "https://api.dropboxapi.com/2/users/get_current_account", None, None),
    "microsoft": ("GET", "https://graph.microsoft.com/v1.0/me", {"$select": "id"}, None),
    "linear": ("POST", LINEAR_URL, None, {"query": LINEAR_PROFILE, "variables": {}}),
    "clickup": ("GET", CLICKUP_BASE + "user", None, None),
}
MESSAGES = {
    "ready": "The provider accepted a live read. This does not verify every resource or write permission.",
    "expired": "Authorization expired or was revoked. Reconnect this app.",
    "denied": "The provider denied the probe. Review granted scopes, enabled APIs and organization policy.",
    "rate_limited": "The provider rate limit was reached. Try again later; no retry was made.",
    "unavailable": "The provider could not be reached. Check the connection and try again.",
    "invalid_response": "The provider did not return a valid read result. No connection was certified.",
}


def _valid(provider, value):
    if provider == "render":
        return isinstance(value, list)
    if not isinstance(value, dict):
        return False
    if provider == "github":
        return isinstance(value.get("id"), int) and not isinstance(value.get("id"), bool)
    if provider == "gmail":
        return type(value.get("messagesTotal")) is int
    if provider == "drive":
        return isinstance(value.get("storageQuota"), dict)
    if provider == "calendar":
        return "items" not in value or isinstance(value["items"], list)
    if provider == "linear":
        if value.get("errors") or not isinstance(value.get("data"), dict):return False
        viewer = value["data"].get("viewer")
        return isinstance(viewer, dict) and isinstance(viewer.get("id"), str) and bool(viewer["id"])
    if provider == "clickup":
        user = value.get("user")
        return isinstance(user, dict) and (type(user.get("id")) is int and user["id"] > 0 or isinstance(user.get("id"), str) and bool(user["id"]))
    key = "user_id" if provider == "slack" else "account_id" if provider == "dropbox" else "id"
    return isinstance(value.get(key), str) and bool(value[key]) and (provider != "slack" or value.get("ok") is True)


async def probe_provider(provider, token, *, transport=None):
    if provider not in PROBES:
        raise ValueError("Choose a supported provider.")
    if not isinstance(token, str) or not 1 <= len(token) <= 32000 or any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise ValueError("Reconnect this app before checking it.")
    started = time.monotonic()
    state, code = "unavailable", None
    method, url, params, body = PROBES[provider]
    headers = {"Authorization": token if provider in PROJECT_PROVIDERS else "Bearer " + token, "Accept": "application/json", "User-Agent": "APRIL-connection-check"}
    if provider == "notion":
        headers["Notion-Version"] = NOTION_VERSION
    kwargs = {"params": params, "headers": headers}
    if method == "POST":
        kwargs["content"] = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    try:
        async with asyncio.timeout(20):
            async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(15, connect=5),
                                         follow_redirects=False, trust_env=False) as client:
                async with client.stream(method, url, **kwargs) as response:
                    code = response.status_code
                    state = {401: "expired", 403: "denied", 429: "rate_limited"}.get(code, "invalid_response")
                    if code == 200:
                        raw = bytearray()
                        async for chunk in response.aiter_bytes():
                            raw.extend(chunk)
                            if len(raw) > 65536:
                                raise ValueError("oversized response")
                        value = json.loads(raw)
                        if provider == "slack" and isinstance(value, dict) and value.get("ok") is not True:
                            state = "expired" if value.get("error") in {"invalid_auth", "token_revoked", "token_expired", "not_authed"} else "denied"
                        else:
                            state = "ready" if _valid(provider, value) else "invalid_response"
    except (httpx.HTTPError, TimeoutError):
        state = "unavailable"
    except (ValueError, UnicodeError, RecursionError):
        state = "invalid_response"
    return {"provider": provider, "state": state, "live_verified": state == "ready", "checked_at": time.time(),
            "latency_ms": round((time.monotonic() - started) * 1000), "http_status": code,
            "note": MESSAGES[state], "write_permissions_verified": False}
