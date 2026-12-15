"""Separate, explicit Responses credentials for foreground desktop turns only."""
import hashlib
import json
import re
import uuid

import httpx

from chat import ChatError
from intelligence_budget import FULL, MINI, NANO, reserve, settle

PROJECTS = {"private": "APRIL", "free": "APRIL-FREE"}
MODELS = {"nano": NANO, "mini": MINI, "advanced": FULL}
MAX_OUTPUT = {NANO: 1024, MINI: 2048, FULL: 4096}


def _slot(owner, route):
    if route not in PROJECTS or not owner:
        raise ChatError("Select a valid APRIL project.")
    return "local.april.responses." + route, hashlib.sha256(owner.encode()).hexdigest()


def read_key(backend, owner, route):
    slot = _slot(owner, route)
    try:
        return backend.get_password(*slot)
    except Exception:
        raise ChatError("Could not read the project key in macOS Keychain.") from None


def save_key(backend, owner, route, secret):
    slot = _slot(owner, route)
    if secret is not None:
        if not isinstance(secret, str) or not re.fullmatch(r"sk-proj-[A-Za-z0-9_-]{20,512}", secret):
            raise ChatError("Enter a project secret key from the API dashboard.")
        other = "free" if route == "private" else "private"
        if secret == read_key(backend, owner, other):
            raise ChatError("The two projects must use different keys.")
    try:
        if secret is None:
            if backend.get_password(*slot):
                backend.delete_password(*slot)
        else:
            backend.set_password(*slot, secret)
    except Exception:
        raise ChatError("Could not update the project key in macOS Keychain.") from None


class ProjectSession:
    """A per-turn permission. Never put a secret in task options or a callback."""
    def __init__(self, store, backend, owner, route, model, current_owner, reviewed=None):
        if route not in PROJECTS or model not in MAX_OUTPUT or (route == "free") != bool(reviewed):
            raise ChatError("Invalid project selection.")
        self.store, self.backend, self.owner = store, backend, owner
        self.route, self.model, self.current_owner = route, model, current_owner
        self.turn = uuid.uuid4().hex
        self.reviewed = reviewed
        self.calls = 0

    async def access_token(self):
        # chat_with_tools asks for authorization again on every round.
        return self

    async def transmit(self, request, on_delta, transport, on_activity, send):
        if (self.current_owner() != self.owner or request.get("model") != self.model
                or request.get("store") is not False or not request.get("stream")):
            raise ChatError("Project or account changed. Start a new turn.")
        if self.route == "free":
            if self.calls or request != {"model": self.model, "store": False, "stream": True,
                                        "input": [{"role": "user", "content": self.reviewed}]}:
                raise ChatError("Only the approved text can use Free.")
        elif any(tool.get("type") not in ("function", "namespace") for tool in request.get("tools", [])):
            raise ChatError("This project supports local function tools only.")
        if self.calls >= 12:
            raise ChatError("The Private API turn stopped at 12 requests. Review before continuing.")
        self.calls += 1
        request["max_output_tokens"] = MAX_OUTPUT[self.model]
        request["service_tier"] = "default"
        # A document can expand during provider extraction. In that case hold
        # the whole context window at the applicable long-context rate.
        payload = json.dumps(request, ensure_ascii=False, separators=(",", ":"))
        if re.search(r'"type":"input_(?:file|image)"', payload):
            bound = 1_050_000 if self.model == FULL else 400_000
        else:
            bound = len(payload.encode("utf-8")) + 1024
            if bound > 240_000:
                raise ChatError("This request exceeds APRIL’s API text budget. Reduce the context.")
        key = read_key(self.backend, self.owner, self.route)
        if not key or self.current_owner() != self.owner:
            raise ChatError("Connect the correct project key in Intelligence & Usage.")
        ticket = reserve(self.store, self.owner, self.turn, self.route, self.model,
                         bound, request["max_output_tokens"])

        def usage(data):
            if not settle(self.store, self.owner, ticket, data):
                raise ChatError("No reliable usage data. APRIL kept the estimated reservation.")
        # Keep plan-specific usage callbacks and rate windows out of API calls.
        try:
            return await send(key, request, on_delta, transport,
                              {"_on_usage": usage, "_project_request": True}, on_activity)
        except httpx.HTTPError:
            raise ChatError("API connection interrupted. Check usage before trying again.") from None
