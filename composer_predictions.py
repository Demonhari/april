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


# Only these fixed drafts can follow an answer. Never re-issue a command,
# URL, contact, suggested action or other wording supplied by the model.
_FOLLOW_UPS = {
    "failure": (
        "Which check failed first, and how can I verify the fix?",
        "ആദ്യം പരാജയപ്പെട്ട പരിശോധന ഏതാണ്? പരിഹാരം എങ്ങനെ ഉറപ്പാക്കാം?",
        "முதலில் தோல்வியடைந்த சோதனை எது? திருத்தத்தை எப்படி உறுதிப்படுத்தலாம்?",
        "सबसे पहले कौन सी जाँच विफल हुई और सुधार की पुष्टि कैसे करूँ?",
    ),
    "choice": (
        "Which option best fits my requirements, and why?",
        "എന്റെ ആവശ്യങ്ങൾക്ക് ഏറ്റവും യോജിക്കുന്ന മാർഗം ഏതാണ്? എന്തുകൊണ്ട്?",
        "எனது தேவைகளுக்கு எந்தத் தேர்வு பொருத்தமானது? ஏன்?",
        "मेरी ज़रूरतों के हिसाब से कौन सा विकल्प बेहतर है और क्यों?",
    ),
    "calculation": (
        "Show the calculation and explain which assumptions affect it most.",
        "കണക്ക് കാണിക്കൂ. ഏതെല്ലാം അനുമാനങ്ങളാണ് ഫലത്തെ ഏറ്റവും കൂടുതൽ ബാധിക്കുന്നത്?",
        "கணக்கைக் காட்டி, எந்த அனுமானங்கள் முடிவை அதிகம் பாதிக்கின்றன என்பதை விளக்கவும்.",
        "गणना दिखाइए और बताइए कि किन मान्यताओं से नतीजे पर सबसे ज़्यादा असर पड़ता है।",
    ),
    "code": (
        "What edge cases should I test for this change?",
        "ഈ മാറ്റം പരിശോധിക്കുമ്പോൾ ഏതെല്ലാം പ്രത്യേക സാഹചര്യങ്ങൾ ശ്രദ്ധിക്കണം?",
        "இந்த மாற்றத்திற்கு எந்தச் சிறப்பு நிலைகளைச் சோதிக்க வேண்டும்?",
        "इस बदलाव के लिए किन असामान्य स्थितियों की जाँच करनी चाहिए?",
    ),
    "evidence": (
        "Which conclusions have the strongest evidence, and what remains uncertain?",
        "ഏത് നിഗമനങ്ങൾക്കാണ് ഉറച്ച തെളിവുള്ളത്? ഇനി എന്താണ് ഉറപ്പാക്കേണ്ടത്?",
        "எந்த முடிவுகளுக்கு வலுவான ஆதாரம் உள்ளது? எது இன்னும் தெளிவாகவில்லை?",
        "किन निष्कर्षों के पक्ष में ठोस सबूत हैं और क्या अभी अनिश्चित है?",
    ),
    "draft": (
        "Make the draft more concise while keeping the main points.",
        "പ്രധാന കാര്യങ്ങൾ നിലനിർത്തി കരട് ചുരുക്കൂ.",
        "முக்கியக் கருத்துகளைத் தக்கவைத்துக் கொண்டு வரைவைக் சுருக்கவும்.",
        "मुख्य बातें बनाए रखते हुए मसौदा छोटा कीजिए।",
    ),
    "example": (
        "Walk me through a practical example.",
        "ഒരു പ്രായോഗിക ഉദാഹരണത്തിലൂടെ വിശദീകരിക്കൂ.",
        "நடைமுறை உதாரணத்துடன் விளக்கவும்.",
        "एक व्यावहारिक उदाहरण से समझाइए।",
    ),
}


def predict_after_reply(question, response):
    """Locally select one editable question from the last complete exchange."""
    from context_sources import eligible_exchange
    from task_intelligence import classify_task

    if not eligible_exchange(question) or not eligible_exchange(response):
        return ""
    request = classify_task(question)
    language = ("en", "ml", "ta", "hi").index(request["example_language"])
    kinds = set(request["intents"])
    if re.search(r"\b(?:failure|failed|failing|traceback|exception|regression|error)\b|പരാജയ|தோல்வி|विफल", response, re.I):
        topic = "failure"
    elif re.search(r"\b(?:options|alternatives|trade[- ]?offs|pros and cons|option [12ab])\b|വികല്പ|தேர்வுகள்|विकल्प", response, re.I):
        topic = "choice"
    elif "code" in kinds or re.search(r"```|\b(?:implementation|codebase|unit tests?)\b", response, re.I):
        topic = "code"
    elif "data" in kinds or re.search(r"\d[\d,.]*\s*(?:%|percent\b)|[₹$£€]\s*[0-9]", response, re.I):
        topic = "calculation"
    elif "research" in kinds or "https://" in response:
        topic = "evidence"
    elif "write" in kinds:
        topic = "draft"
    elif "learn" in kinds or len(response) > 350:
        topic = "example"
    else:
        return ""
    prompt = _FOLLOW_UPS[topic][language]
    return "" if question.strip().casefold() == prompt.casefold() else prompt
