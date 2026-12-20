"""Narrow whole-message rules for opt-in saving, separate from suggestions.

Suggestion extraction may find a quote inside a larger message. It cannot
establish that the quote belongs to the owner. Automatic activation therefore
requires the entire user message to be one recognized preference statement.
"""
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_OPT_OUT = re.compile(
    r"\b(?:do not|don't|dont|never)\s+(?:save|remember|store|keep|memorize)\b|"
    r"\b(?:not for|exclude (?:this|it) from)\s+(?:your )?memor(?:y|ies)\b|"
    r"ഓർക്കേണ്ട|ഓർമ്മിക്കേണ്ട|സൂക്ഷിക്കേണ്ട|சேமிக்காத|நினைவில்\s*வைக்காத|याद\s*मत\s*रख", re.I,
)
_LANGUAGE = r"(?:English|Malayalam|Tamil|Hindi)"
_LANGUAGE_PATTERNS = (
    rf"I (?:prefer|would prefer) (?:replies|responses|answers) in {_LANGUAGE}[.!]?",
    rf"I (?:prefer|would prefer) {_LANGUAGE} (?:replies|responses|answers)[.!]?",
    r"എനിക്ക് (?:മലയാളത്തിൽ|ഇംഗ്ലീഷിൽ|തമിഴിൽ|ഹിന്ദിയിൽ) മറുപടി വേണം[.!]?",
    r"எனக்கு (?:தமிழில்|ஆங்கிலத்தில்|மலையாளத்தில்|இந்தியில்) பதில் வேண்டும்[.!]?",
    r"मुझे (?:हिंदी|अंग्रेज़ी|अंग्रेजी|मलयालम|तमिल) में जवाब चाहिए[।.!]?",
)
_STYLE = re.compile(
    r"I (?:prefer|like|would prefer) (?:concise|brief|short|detailed|step[- ]by[- ]step|bullet[- ]point) "
    r"(?:answers|responses|replies|explanations)(?: with (?:examples|bullets|bullet points))?[.!]?|"
    r"I (?:prefer|like|would prefer) (?:answers|responses|replies|explanations) "
    r"(?:in (?:bullet points|paragraphs)|with examples)[.!]?", re.I,
)
_UNITS = re.compile(
    r"I (?:prefer|like|would prefer) (?:the )?(?:metric|imperial)(?: units| measurements| system)?[.!]?|"
    r"I (?:prefer|like|would prefer) (?:Celsius|Fahrenheit)(?: for temperatures)?[.!]?", re.I,
)


_DIRECT_PREFERENCES = {
    "response language": re.compile(
        r"(?:please )?(?:always )?(?:reply|respond|answer) in (?:the )?same language (?:as (?:my (?:message|question)|me)|I (?:write in|use|speak))"
        r"|(?:please )?(?:always )?match (?:my language|the language of my (?:question|message))"
        r"|ഞാൻ ഉപയോഗിക്കുന്ന ഭാഷയിൽ (?:തന്നെ )?മറുപടി (?:തരണം|വേണം)", re.I),
    "response style": re.compile(
        r"(?:please )?(?:always )?keep (?:your |the )?(?:replies|answers|responses|explanations) "
        r"(?:short|concise|brief|detailed|step[- ]by[- ]step)", re.I),
    "comparison format": re.compile(
        r"(?:please )?(?:always )?use (?:a table|tables) (?:when comparing|for comparisons)", re.I),
}


def direct_preference(text):
    value = text.strip().rstrip(".!")
    return next((key for key, pattern in _DIRECT_PREFERENCES.items() if pattern.fullmatch(value)), None)


def memory_opted_out(text):
    return isinstance(text, str) and bool(_OPT_OUT.search(text))


def eligible_preference(candidate, source):
    """No inferred fact, contextual quote, extra sentence or trailing command."""
    if (not isinstance(source, str) or memory_opted_out(source)
            or candidate.get("category") != "preference"
            or source.strip() != candidate.get("content") or len(source.strip()) > 400):
        return False
    text, key = source.strip(), candidate.get("key")
    if direct_preference(text) == key and key:
        return True
    formats = {"comparison format": r"comparisons in tables",
               "date format": r"dates in (?:DD/MM/YYYY|MM/DD/YYYY|YYYY-MM-DD) format",
               "time format": r"(?:12|24)[ -]hour time",
               "code example language": r"code examples in (?:Python|JavaScript|TypeScript|Swift|Go|Rust|Java|Kotlin)"}
    if key in formats:
        return bool(re.fullmatch(r"I (?:prefer|like|would prefer) " + formats[key] + r"[.!]?", text, re.I))
    if key == "response style":
        return bool(_STYLE.fullmatch(text))
    if key == "measurement units":
        return bool(_UNITS.fullmatch(text))
    if key == "response language":
        return any(re.fullmatch(pattern, text, re.I) for pattern in _LANGUAGE_PATTERNS)
    if key == "time zone":
        match = re.fullmatch(r"My time ?zone is ([A-Za-z][A-Za-z0-9_/+.-]{1,79})[.!]?", text, re.I)
        if not match:
            return False
        name = match[1].rstrip(".")
        try:
            ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError):
            return False
        return True
    return False
