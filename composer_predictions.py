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
    for text in _TEMPLATES:
        if text.startswith("Continue") and not any(isinstance(row, dict) and row.get("role") == "user" and row.get("status") == "complete" for row in recent):
            continue
        add(text, "local writing suggestion")
        if len(result["suggestions"]) >= limit:
            break
    result["suggestions"] = result["suggestions"][:limit]
    return result
