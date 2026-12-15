"""Explicit owner commands, never run on assistant output or retrieved text."""
import re

from chat import ChatError
from memory import _SENSITIVE, memory_candidates
from memory_autosave import memory_opted_out
from memory_language import canonical_memory_key, terms


_SAVE = re.compile(r"(?:please )?remember (?:that )?((?:my |i |call me ).+)", re.I | re.S)
_READ = re.compile(r"(?:what do you remember about |show (?:my )?memor(?:y|ies) (?:about |for )?)(.+)", re.I)
_FORGET = re.compile(r"forget (?:my |the memory (?:about )?)(.+)", re.I)


def command(text):
    for pattern, action in ((_SAVE, "save"), (_READ, "read"), (_FORGET, "forget")):
        match = pattern.fullmatch(text)
        if match:
            return action, match[1].rstrip("?.! ").strip()
    return None


def _entry(value):
    if (len(value) > 300 or _SENSITIVE.search(value) or memory_opted_out(value)
            or re.search(r"[\x00-\x1f<>@{};=\x7f\u202a-\u202e\u2066-\u2069]|[.!?]\s|https?://|"
                         r"\d(?:[ .()+-]*\d){6,}|\b(?:account|address|salary|phone|medical)\b", value, re.I)):
        raise ChatError("Use one short, non-sensitive fact or preference. Nothing was saved or sent.")
    candidates = memory_candidates(value)
    if len(candidates) == 1 and candidates[0]["content"] == value:
        return candidates[0]
    fact = re.fullmatch(r"my ([\w -]{1,50}?) is (.{1,180})", value, re.I)
    if fact and not candidates:
        return {"key": canonical_memory_key(fact[1]), "content": value, "category": "fact"}
    raise ChatError("Try ‘Remember that my time zone is Europe/London’ or save it in Memory.")


def run(bridge, owner, chat_id, text):
    action, value = command(text)
    store = bridge.store
    with store.lock:
        scope = store._require(owner, chat_id)["project"] or ""
    label = "project " + scope if scope else "all standard chats"
    if action == "save":
        record = _entry(value)
        if record["category"] == "project" and not scope:
            raise ChatError("Choose the project before saving a project fact.")
        store.memory_save(owner, **record, policy={"scope_project": scope, "expires_at": None, "pinned": False})
        return "Saved for " + label + " · " + record["key"] + "\n" + value
    rows = [r for r in store.memory_list(owner, "active") if not r["expired"] and r["scope_project"] == scope]
    key = canonical_memory_key(re.sub(r"^my ", "", value, flags=re.I))
    key = {"timezone": "time zone", "name": "preferred name"}.get(key, key)
    exact = [r for r in rows if canonical_memory_key(r["memory_key"]) == key]
    if action == "read":
        words = terms(key) - {"my", "me"}
        matches = exact or [r for r in rows if words and words <= terms(r["memory_key"] + " " + r["content"])]
        return "\n".join(r["memory_key"] + " · " + r["content"] for r in matches[:6]) or "No matching active memory here."
    if len(exact) != 1:
        raise ChatError("Use the exact name of one active memory in this scope, or open Memory.")
    item = exact[0]
    if not bridge._confirm_native("Delete this saved memory?", label + "\n" + item["memory_key"] + "\n" +
                                  item["content"] + "\nExisting chats will stay on this Mac."):
        return "Memory unchanged."
    with store.lock:
        if owner != bridge.owner or (store._require(owner, chat_id)["project"] or "") != scope:
            raise ChatError("Account or project changed. Review the memory again.")
        store.memory_review(owner, item["id"], "delete", item["revision"])
    return "Removed the saved memory · " + item["memory_key"]
