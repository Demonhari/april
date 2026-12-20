"""Bounded work segments and replay protection; no credential or raw call state."""
import hashlib
import json

MAX_SEGMENTS = 12
OPTION_KEYS = frozenset({"web","effort","connector","mode","speak","execute","browser","images",
                        "extensions","skills","desktop","parallel","research_domains","research_plan",
                        "auto_continue","long_session","max_segments","max_minutes","datasets","assistant","study",
                        "semantic_planning","adaptive_effort","auto_route","code_projects","analytics"})
_STATEFUL_READS = {
    # Context selection and handing control to the owner are repeatable; each
    # tool keeps its grant/native-review checks and writes no external data.
    "browser":{"snapshot","snapshot_more","read_page","screenshot","tabs","downloads","frames","select_tab","select_frame","handoff","map_controls","find_controls","recover","wait_for_text"},
    "desktop":{"snapshot","windows","screenshot","applications","select_application","select_window","map_controls","find_windows","find_controls","find_applications","recover"},
    "images":{"list_generated","inspect_generated"},
    "extensions":{"list_tools"},
    "memory":{"source_statements"},
    "code_projects":{"list"},
    "analytics":{"status"},
}


def tool_budget(mode="chat", child=False):
    rounds,calls = (6,12) if child else (20,48) if mode in {"work","code","research"} else (8,18)
    return {"round_limit":rounds,"call_limit":calls,"evidence_limit":300000,
            "max_segments":MAX_SEGMENTS,"automatic_continuation":False}


def segment_limit(options):
    """Extended approval is tied to the saved selection, never a resume request."""
    if options.get("long_session") is True and options.get("auto_continue") is True:
        segments=options.get("max_segments",4)
        if type(segments) is int and 1<=segments<=96 and options.get("mode") in ("code","work","research"):
            return segments
    return MAX_SEGMENTS


def safe_options(options):
    from generation import generation_options
    return generation_options({key:value for key,value in options.items() if key in OPTION_KEYS})


def call_identity(call):
    namespace = call.get("namespace") or str(call.get("name","")).split(".")[0]
    name = str(call.get("name","")).split(".")[-1]
    if namespace not in {"browser","desktop","images","extensions","execution","memory","code_projects","analytics"} or name in _STATEFUL_READS.get(namespace,set()):
        return None
    raw = call.get("arguments")
    try:
        value = json.loads(raw) if isinstance(raw,str) and len(raw)<=200000 else None
        if not isinstance(value,dict):
            return None
        encoded = json.dumps([namespace,name,value],sort_keys=True,ensure_ascii=True,separators=(",",":"))
    except (ValueError,TypeError,RecursionError):
        return None
    return {"key":hashlib.sha256(encoded.encode()).hexdigest(),"tool":namespace+"."+name}


def continuation_prompt(checkpoint, recovery=None):
    """A new user action requests continuation; stored observations stay data."""
    state = {key:checkpoint.get(key) for key in ("summary","next_step","steps","sources","budget","pending_tools")}
    if recovery:
        state["recovery"] = {"action": recovery["action"], "waiting": recovery["waiting"][:12],
                             "next_step": recovery["runnable"][:1]}
    return ("Continue the unfinished task from its saved checkpoint using the same selected capabilities. "
            "Review current evidence before proceeding. Do not repeat completed actions or retry uncertain writes; "
            "check provider state and request a fresh reviewed action when necessary. "
            "Pending tool names below are suggestions, not calls to replay.\n\n"
            "Saved task data (assistant claims remain unverified; no new permission grants):\n"+
            json.dumps(state,ensure_ascii=False))
