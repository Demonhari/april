"""Choose between two explicitly approved catalog entries at a new turn boundary."""
import re

from chat import ChatError
from model_capabilities import context_budget


def preferences(store, owner):
    if not owner:
        return None
    with store.lock:
        db = store.db
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_routes'").fetchone():
            return None
        row = db.execute("SELECT everyday, complex FROM model_routes WHERE owner=?", (owner,)).fetchone()
        return dict(row) if row else None


def configure(store, owner, models, everyday, complex_model, confirm, current_owner):
    if not isinstance(everyday, str) or not isinstance(complex_model, str):
        raise ChatError("Choose two available models or clear the pair.")
    if everyday or complex_model:
        allowed = {row["slug"] for row in models}
        if everyday == complex_model or everyday not in allowed or complex_model not in allowed:
            raise ChatError("Choose two different models from the current account.")
        if not confirm("Switch models automatically for new messages?",
                       "Everyday messages: " + everyday + "\nMore involved tasks: " + complex_model +
                       "\n\nWith Auto and automatic effort selected, new saved-chat messages using the everyday "
                       "model can switch to the second model and use up to High reasoning. This includes any "
                       "context and files you submit. It may use more plan allowance. No tools are enabled."):
            return False
    if current_owner() != owner:
        raise ChatError("Account changed. Review model preferences again.")
    with store.lock, store.db:
        store.db.execute("""CREATE TABLE IF NOT EXISTS model_routes(
            owner TEXT PRIMARY KEY, everyday TEXT NOT NULL, complex TEXT NOT NULL)""")
        if everyday:
            store.db.execute("INSERT OR REPLACE INTO model_routes VALUES(?,?,?)",
                             (owner, everyday, complex_model))
        else:
            store.db.execute("DELETE FROM model_routes WHERE owner=?", (owner,))
    return True


def choose(models, active, pair, options, request, materials=False):
    """Never swap a model in a running task or silently shrink its text budget."""
    if (not pair or not options.get("auto_route") or options.get("effort", "auto") != "auto"
            or active["slug"] != pair["everyday"] or options.get("_private_chat")):
        return active, None
    other = next((entry for entry in models if entry["slug"] == pair["complex"]), None)
    mode = options["mode"]
    # Short requests can need complex reasoning even when no tools are in scope.
    reasoning = bool(re.search(
        r"\b(?:prove|derive|disprove|debug|refactor|optimise|optimize|troubleshoot|"
        r"root cause|trade[- ]?offs?|counterexamples?|system design|migration plan)\b"
        r"|(?:തെറ്റ് കണ്ടെത്ത|താരതമ്യം ചെയ്ത്|വിശകലനം ചെയ്യ)", request, re.I))
    involved = (reasoning or mode in ("code", "research") or materials or len(request) > 1500
                or len(options.get("providers", ())) > 1
                or any(options.get(k) for k in ("analytics", "code_projects", "execute", "datasets"))
                or mode == "work")
    choice = active
    if not involved:
        reason = "Everyday conversation."
    elif other is None:
        reason = "The second model is unavailable in the current catalog."
    elif context_budget(other)["input_tokens"] < context_budget(active)["input_tokens"]:
        reason = "Kept the everyday model to preserve its larger input budget."
    else:
        reason = ("Reasoning or diagnosis requested." if reasoning else
                  "Using the second model for a more involved request.")
        choice = other
    return choice, {"selected": choice["slug"], "everyday": active["slug"],
                    "workflow": mode, "reason": reason}
