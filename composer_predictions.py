"""Private, deterministic draft completions. No model, network, or tool grants."""
import hashlib
import re

from chat import ChatError

_SENSITIVE = re.compile(r"\b(?:password|passwd|secret|token|api.?key|credential|private.?key|"
                        r"ssn|account number|routing number|diagnosis|medical record|home address)\b"
                        r"|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|\d{9,}|\b[A-Za-z0-9_+/=-]{32,}\b", re.I)
_ACTION = re.compile(r"\b(?:send|publish|push|delete|remove|transfer|buy|purchase|book|cancel|approve|authorize|sign in)\b", re.I)
_TEMPLATES = (
    "Compare the options, explain the tradeoffs, and recommend a next step.",
    "Explain this step by step with a concrete example.",
    "Summarize the key findings and open questions.",
    "Review this for accuracy, clarity, and missing requirements.",
    "Draft a clear, concise reply using the details above.",
    "Write a clear explanation for the intended audience.",
    "Help me break this task into practical steps.",
    "Continue the current task, keeping the earlier constraints.",
    "Turn this into a structured plan with clear next steps.",
    "Translate this while preserving its meaning and tone.",
    "ഇത് ഒരു ഉദാഹരണത്തോടെ ഘട്ടം ഘട്ടമായി വിശദീകരിക്കൂ.",
    "ഇതിലെ പ്രധാന കാര്യങ്ങളും ശേഷിക്കുന്ന ചോദ്യങ്ങളും ചുരുക്കൂ.",
    "இதை ஒரு உதாரணத்துடன் படிப்படியாக விளக்கவும்.",
    "இதன் முக்கிய கருத்துகளையும் மீதமுள்ள கேள்விகளையும் சுருக்கவும்.",
    "इसे एक उदाहरण के साथ चरण दर चरण समझाइए।",
    "इसके मुख्य निष्कर्षों और बाकी प्रश्नों का सारांश दीजिए।",
)


_CONTEXT_COMPLETIONS = {
    "code": (
        "Compare the implementation with the requested behavior.",
        "Explain the source evidence and the smallest complete fix.",
        "Review the relevant code and the remaining verification gaps.",
    ),
    "research": (
        "Compare the sources and distinguish confirmed facts from assumptions.",
        "Explain the strongest evidence and what remains uncertain.",
    ),
    "data": (
        "Compare the results using the same units and row coverage.",
        "Explain the calculation and the meaning of the result.",
    ),
    "write": (
        "Review the wording for clarity while keeping the original meaning.",
        "Explain the changes in the revised version.",
    ),
    "learn": (
        "Explain the concept using a worked example.",
        "Compare the examples and check my understanding.",
    ),
}


def predict_completions(draft, messages=(), *, enabled=False, limit=3):
    if not isinstance(draft, str) or len(draft) > 16000:
        raise ChatError("Use a draft of at most 16,000 characters for local predictions.")
    if type(enabled) is not bool or type(limit) is not int or not 1 <= limit <= 3:
        raise ChatError("Choose a valid local prediction preference.")
    result = {"enabled": enabled, "draft_sha256": hashlib.sha256(draft.encode()).hexdigest(),
              "suggestions": [], "local_only": True, "grants_changed": False,
              "scope": "current conversation; completed user messages only"}
    if not enabled or not 3 <= len(draft.strip()) <= 400 or "\n" in draft or _SENSITIVE.search(draft):
        return result
    prefix = draft.lstrip()
    if not prefix or prefix.isspace():
        return result
    recent = list(messages)[-40:]
    seen = set()

    def add(text, method, source=None):
        # Casefold can change string length (e.g. ß); use lower() and verify the
        # literal prefix length so accepting only appends the shown suffix.
        if len(text) <= len(prefix) or text[:len(prefix)].lower() != prefix.lower():
            return
        suffix = text[len(prefix):]
        if not suffix.strip() or suffix in seen or len(suffix) > 500:
            return
        seen.add(suffix)
        result["suggestions"].append({"suffix": suffix, "text": draft + suffix, "method": method,
                                      "source_message_id": source})

    if len(prefix) >= 8:
        for row in reversed(recent):
            if not isinstance(row, dict) or row.get("role") != "user" or row.get("status") != "complete":
                continue
            text = row.get("body", row.get("content", ""))
            if not isinstance(text, str) or not 8 <= len(text) <= 600 or "\n" in text or _SENSITIVE.search(text) or _ACTION.search(text):
                continue
            ident = row.get("id")
            if not isinstance(ident, (int, str)) or isinstance(ident, bool):
                continue
            add(text, "earlier user wording in this chat", ident)
            if len(result["suggestions"]) >= limit:
                break
    # Contextual completions contain only fixed safe wording. Never splice
    # prior private text into a new suggestion or reuse an action request.
    # Use a single-word prefix so explicit multiword drafts are not crowded
    # out by heuristic suggestions; exact prior user wording still wins.
    if len(result["suggestions"]) < limit and prefix.strip().isalpha():
        from task_intelligence import classify_task
        for row in reversed(recent):
            if not isinstance(row, dict) or row.get("role") != "user" or row.get("status") != "complete":
                continue
            value = row.get("body", row.get("content", ""))
            if not isinstance(value, str) or not 3 <= len(value) <= 600 or _SENSITIVE.search(value) or _ACTION.search(value):
                continue
            kind = classify_task(value)["intents"][0]
            for text in _CONTEXT_COMPLETIONS.get(kind, ()):
                add(text, "local context-aware writing suggestion")
                if len(result["suggestions"]) >= limit:
                    break
            break
    for text in _TEMPLATES:
        if text.startswith("Continue") and not any(isinstance(row, dict) and row.get("role") == "user" and row.get("status") == "complete" for row in recent):
            continue
        add(text, "local writing suggestion")
        if len(result["suggestions"]) >= limit:
            break
    result["suggestions"] = result["suggestions"][:limit]
    return result
