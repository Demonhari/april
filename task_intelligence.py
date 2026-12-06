"""Bounded local task interpretation, with optional installed sentence embeddings.

The result describes a request; it never selects credentials or grants a tool.
Native semantic matching uses only the submitted text and fixed local examples.
The actual model remains responsible for interpreting the full user request.
"""
import re

from memory_language import words
from semantic_recall import score_candidates


PATTERNS = {
    "code": r"\b(debug|repository|repo|refactor|bug|unit tests?|pull request|coding|code|commit|codebase|git)\b|\b(?:implement|fix|patch)\b.{0,45}\b(?:app|feature|function|test|component|module)\b",
    "research": r"\b(research|sources?|compare|latest|current|today|verify|fact.check|evidence|investigate)\b",
    "data": r"\b(csv|xlsx|spreadsheet|dataset|histogram|correlation|statistics|analy[sz]e|chart|calculate|forecast|totals?|averages?)\b",
    "learn": r"\b(teach|quiz|learn|study|flashcards?|explain)\b",
    "write": r"\b(draft|rewrite|revise|write|presentation|document|email|report|slides|summari[sz]e)\b",
}

# Unicode-aware tokens preserve Malayalam/Tamil combining marks. These explicit
# concepts do not pretend that an installed English embedding translates text.
CONCEPTS = {
    "code": {"കോഡ്", "കോഡിലെ", "ബഗ്", "പിശക്", "റിപ്പോസിറ്ററി", "செயலி", "குறியீடு", "பிழை", "कोड", "बग", "रिपॉजिटरी"},
    "research": {"താരതമ്യം", "അന്വേഷിക്കുക", "തെളിവ്", "തെളിവുകൾ", "സ്രോതസ്സുകൾ", "ഇന്നത്തെ", "ஒப்பிடு", "ஒப்பிட்டு", "ஆதாரங்கள்", "ஆராய்ச்சி", "तुलना", "शोध", "स्रोत", "ताज़ा", "जाँच"},
    "data": {"കണക്കാക്കുക", "കണക്കാക്കൂ", "കണക്ക്", "ശരാശരി", "മൊത്തം", "ഡാറ്റ", "വിശകലനം", "கணக்கிடு", "கணக்கிட்டு", "தரவு", "சராசரி", "கணக்கு", "गणना", "आँकड़े", "औसत", "डेटा"},
    "learn": {"പഠിപ്പിക്കുക", "പഠിപ്പിക്കൂ", "വിശദീകരിക്കുക", "വിശദീകരിക്കൂ", "പഠിക്കണം", "പഠനം", "கற்பி", "விளக்கு", "விளக்கவும்", "படிக்க", "समझाओ", "समझाइए", "सिखाओ", "पढ़ाई"},
    "write": {"എഴുതുക", "എഴുതൂ", "റിപ്പോർട്ട്", "റിപ്പോർട്ടും", "ചുരുക്കുക", "തിരുത്തുക", "സ്ലൈഡുകൾ", "எழுது", "எழுதவும்", "அறிக்கை", "சுருக்கம்", "திருத்து", "लिखो", "लिखिए", "रिपोर्ट", "सारांश", "संपादन"},
}

_EXAMPLES = {
    "en": {
        "code": ("Find why this program crashes and repair the implementation.", "Change the application and run its tests."),
        "research": ("Find reliable information and compare the supporting evidence.", "Investigate this question using current sources."),
        "data": ("Work out the numbers and examine patterns in these records.", "Join these tables and calculate totals and a chart."),
        "learn": ("Help me understand this subject and check what I learned.", "Teach this concept with examples and practice questions."),
        "write": ("Turn these notes into a clear piece of writing.", "Prepare a presentation and improve the wording of this document."),
    },
    "ml": {
        "code": ("ഈ പ്രോഗ്രാമിലെ പിശക് കണ്ടെത്തി കോഡ് ശരിയാക്കുക.",),
        "research": ("വിശ്വസനീയമായ വിവരങ്ങളും തെളിവുകളും കണ്ടെത്തി താരതമ്യം ചെയ്യുക.",),
        "data": ("ഈ പട്ടികയിലെ സംഖ്യകൾ വിശകലനം ചെയ്ത് മൊത്തം കണക്കാക്കുക.",),
        "learn": ("ഈ വിഷയം ഉദാഹരണങ്ങൾ ഉപയോഗിച്ച് പഠിപ്പിക്കുക.",),
        "write": ("ഈ കുറിപ്പുകൾ ഉപയോഗിച്ച് വ്യക്തമായ റിപ്പോർട്ട് എഴുതുക.",),
    },
    "ta": {
        "code": ("இந்த நிரலின் பிழையைக் கண்டுபிடித்து குறியீட்டைத் திருத்தவும்.",),
        "research": ("நம்பகமான தகவல்களையும் ஆதாரங்களையும் தேடி ஒப்பிடவும்.",),
        "data": ("இந்த அட்டவணையின் தரவுகளைப் பகுப்பாய்வு செய்து மொத்தத்தைக் கணக்கிடவும்.",),
        "learn": ("இந்தப் பாடத்தை எடுத்துக்காட்டுகளுடன் கற்பிக்கவும்.",),
        "write": ("இந்தக் குறிப்புகளைப் பயன்படுத்தித் தெளிவான அறிக்கை எழுதவும்.",),
    },
    "hi": {
        "code": ("इस प्रोग्राम की त्रुटि खोजकर कोड ठीक करें।",),
        "research": ("भरोसेमंद जानकारी और स्रोत ढूँढकर प्रमाण की तुलना करें।",),
        "data": ("इन आँकड़ों का विश्लेषण करके कुल और औसत निकालें।",),
        "learn": ("इस विषय को उदाहरण और अभ्यास के साथ समझाएँ।",),
        "write": ("इन नोट्स से स्पष्ट रिपोर्ट और प्रस्तुति लिखें।",),
    },
}


def _example_language(text):
    counts = {"ml": 0, "ta": 0, "hi": 0, "en": 0}
    for character in text:
        code = ord(character)
        if 0x0D00 <= code <= 0x0D7F:
            counts["ml"] += 1
        elif 0x0B80 <= code <= 0x0BFF:
            counts["ta"] += 1
        elif 0x0900 <= code <= 0x097F:
            counts["hi"] += 1
        elif character.isascii() and character.isalpha():
            counts["en"] += 1
    return max(counts, key=counts.get) if any(counts.values()) else "en"


def classify_task(query, *, semantic=False, embedder=None):
    """Return all detected facets, plus honest local matching diagnostics.

    Similarities rank fixed examples, not the probability that an intent is
    correct. English/ML/TA/HI lexical concepts work without native frameworks.
    Ambiguous semantic-only matches require a strong score and a narrow margin.
    """
    text = query[:16000] if isinstance(query, str) else ""
    tokens = set(words(text))
    lexical = [kind for kind, pattern in PATTERNS.items()
               if re.search(pattern, text, re.I) or tokens & CONCEPTS[kind]]
    language = _example_language(text)
    examples = [(kind, phrase) for kind, phrases in _EXAMPLES[language].items() for phrase in phrases]
    # The local model need not interpret greetings or empty drafts.
    enabled = bool(semantic or embedder) and len(tokens) >= 3
    similarity = score_candidates(text, [phrase for _, phrase in examples], enabled=enabled,
                                  embedder=embedder if enabled else None, threshold=.68, limit=10)
    scored = {}
    for index, score in similarity["scores"].items():
        kind = examples[index][0]
        scored[kind] = max(score, scored.get(kind, 0))
    best = max(scored.values(), default=0)
    additions = [kind for kind, score in sorted(scored.items(), key=lambda item: -item[1])
                 if score >= max(.68, best - .08) and kind not in lexical][:2]
    kinds = [kind for kind in PATTERNS if kind in lexical or kind in additions]
    return {"intents": kinds or ["general"], "lexical_intents": lexical, "semantic_intents": additions,
            "method": "lexical + on-device semantic" if additions else "multilingual lexical",
            "semantic": {key: value for key, value in similarity.items() if key != "scores"},
            "example_language": language, "local_only": True, "grants_changed": False,
            "note": "Local task hints; the actual request and registered tools determine the work."}
