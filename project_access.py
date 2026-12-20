"""Separate, explicit Responses credentials for foreground desktop turns only."""
import hashlib
import json
import re
import threading
import uuid

import httpx

from chat import ChatError, ProjectKeyRejected
from intelligence_budget import FULL, MINI, NANO, reserve, settle

PROJECTS = {"private": "APRIL", "free": "APRIL-FREE"}
MODELS = {"nano": NANO, "mini": MINI, "advanced": FULL}
MAX_OUTPUT = {NANO: 1024, MINI: 2048, FULL: 4096}


def text_request_bound(payload):
    return len(payload.encode("utf-8")) + 1024


def shared_estimate(model, text):
    # Same serialized envelope and safety padding as the actual send.
    from intelligence_budget import dollars, _cost
    request = {"model": model, "store": False, "stream": True, "input": [{"role": "user", "content": text}],
               "max_output_tokens": MAX_OUTPUT[model], "service_tier": "default"}
    incoming = text_request_bound(json.dumps(request, ensure_ascii=False, separators=(",", ":")))
    return {"pool": "advanced" if model == FULL else "light",
            "tokens": incoming + MAX_OUTPUT[model], "hold": dollars(_cost(model, incoming, MAX_OUTPUT[model]))}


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


class ProjectKeys:
    """Native, per-Bridge cache. Only foreground actions may open Keychain.

    The bridge serializes foreground lookups and edits. Workers only redeem an opaque
    ticket for the same account, project and key generation. A late 401 cannot
    invalidate a replacement, and a locked turn cannot silently unlock again.
    """
    def __init__(self, backend):
        self._backend = backend
        self._lock = threading.Lock()
        self._entries = {}
        self._generation = 0

    @property
    def generation(self):
        with self._lock:
            return self._generation

    def clear(self):
        with self._lock:
            self._generation += 1
            self._entries.clear()

    def status(self, owner):
        with self._lock:
            # Unknown until first use. Refreshing the panel never reads a secret.
            result = {}
            for route in PROJECTS:
                slot = _slot(owner, route)
                result[route] = bool(self._entries[slot]) if slot in self._entries else None
            return result

    def save(self, owner, route, secret):
        slot = _slot(owner, route)
        with self._lock:
            generation = self._generation
            self._entries.pop(slot, None)
        save_key(self._backend, owner, route, secret)
        with self._lock:
            if generation == self._generation:
                self._entries[slot] = (object(), secret) if secret else None

    def unlock(self, owner, route):
        slot = _slot(owner, route)
        with self._lock:
            generation = self._generation
            if self._entries.get(slot):
                return self._entries[slot][0]
        # A native dialog may be open when the Mac locks. Never hold the
        # cache lock across that dialog or restore a revoked session.
        secret = read_key(self._backend, owner, route)
        with self._lock:
            if generation != self._generation:
                raise ChatError("Session locked. Review the message again.")
            if not secret:
                self._entries[slot] = None
                raise ChatError("Connect " + PROJECTS[route] + " in Intelligence & Usage.")
            ticket = object()
            self._entries[slot] = (ticket, secret)
            return ticket

    def current(self, owner, route, ticket):
        with self._lock:
            entry = self._entries.get(_slot(owner, route))
            if not entry or entry[0] is not ticket:
                raise ChatError("Project key changed or locked. Review the message again.")
            return entry[1]

    def reject(self, owner, route, ticket):
        slot = _slot(owner, route)
        with self._lock:
            entry = self._entries.get(slot)
            if entry and entry[0] is ticket:
                del self._entries[slot]


class ProjectSession:
    """A per-turn permission. Never put a secret in task options or a callback."""
    def __init__(self, store, keys, owner, route, model, current_owner, reviewed=None):
        if route not in PROJECTS or model not in MAX_OUTPUT or (route == "free") != bool(reviewed):
            raise ChatError("Invalid project selection.")
        self.store, self._keys, self.owner = store, keys, owner
        self._ticket = keys.unlock(owner, route)
        if current_owner() != owner:
            keys.clear()
            raise ChatError("Account changed. Review again.")
        self.route, self.model, self.current_owner = route, model, current_owner
        self.turn = uuid.uuid4().hex
        self.focused = False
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
            bound = text_request_bound(payload)
            if bound > 240_000:
                raise ChatError("This request exceeds APRIL’s API text budget. Reduce the context.")
        key = self._keys.current(self.owner, self.route, self._ticket)
        ticket = reserve(self.store, self.owner, self.turn, self.route, self.model,
                         bound, request["max_output_tokens"])

        def usage(data):
            if not settle(self.store, self.owner, ticket, data):
                raise ChatError("No reliable usage data. APRIL kept the estimated reservation.")
        # Keep plan-specific usage callbacks and rate windows out of API calls.
        try:
            return await send(key, request, on_delta, transport,
                              {"_on_usage": usage, "_project_request": True}, on_activity)
        except ProjectKeyRejected:
            self._keys.reject(self.owner, self.route, self._ticket)
            raise
        except httpx.HTTPError:
            raise ChatError("API connection interrupted. Check usage before trying again.") from None
