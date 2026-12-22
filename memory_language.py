"""Unicode-aware local memory signals; no translation service or inferred facts.

The recognizers deliberately retain the original sentence. Suggestions still
require review, and model-assisted suggestions use the same source validation.
"""
import re
import unicodedata


def words(value):
    r"""Keep combining marks attached to letters (Python \w splits Tamil words)."""
    output, current = [], []
    for char in unicodedata.normalize("NFC", str(value)).casefold():
        if unicodedata.category(char)[0] in {"L", "M", "N"} or char == "_":
            current.append(char)
        elif current:
            output.append("".join(current)); current = []
    if current:
        output.append("".join(current))
    return output


CONCEPTS = {
    "repository": {"repo", "repos", "repository", "repositories", "റിപ്പോസിറ്ററി"},
    "release": {"deploy", "deployed", "deployment", "releases", "release", "വിന്യാസം"},
    "blocker": {"blocker", "blockers", "obstacle", "obstacles", "blocked", "തടസ്സം"},
    "priority": {"priorities", "priority", "മുൻഗണന"},
    "decision": {"decide", "decided", "decision", "decisions", "തീരുമാനം", "തീരുമാനങ്ങൾ"},
    "response": {"answer", "answers", "response", "responses", "reply", "replies", "பதில்", "பதில்கள்", "பதில்களை", "pathil", "pathilgal", "മറുപടി", "മറുപടികൾ", "മറുപടികള്", "ഉത്തരം", "ഉത്തരങ്ങൾ", "പറയണം", "marupadi", "जवाब", "उत्तर"},
    "language": {"language", "மொழி", "மொழியில்", "mozhi", "ഭാഷ", "ഭാഷയിൽ", "bhasha", "भाषा"},
    "tamil": {"tamil", "தமிழ்", "தமிழில்", "tamizh", "തമിഴ്", "തമിഴിൽ", "തമിഴിലല്ല", "तमिल"},
    "english": {"english", "ஆங்கிலம்", "ஆங்கிலத்தில்", "angilam", "ഇംഗ്ലീഷ്", "ഇംഗ്ലീഷിൽ", "अंग्रेजी", "अंग्रेज़ी"},
    "malayalam": {"malayalam", "malayalathil", "malayalathile", "മലയാളം", "മലയാളത്തിൽ", "മലയാളത്തില്", "മലയാളത്തിലേ", "മലയാളത്തിലുള്ള", "മലയാളത്തിലേക്ക്", "मलयालम"},
    "hindi": {"hindi", "हिंदी", "हिन्दी", "ഹിന്ദി", "ഹിന്ദിയിൽ", "இந்தி"},
    "brief": {"brief", "concise", "short", "சுருக்கமாக", "சுருக்கமான", "surukkama", "surukkamaga", "ചുരുക്കത്തിൽ", "ചുരുക്കത്തില്", "ചുരുക്കമായ", "ചുരുക്കമായുള്ള", "ചുരുക്കം", "cheriya", "churukkathil", "संक्षिप्त", "संक्षेप"},
    "detail": {"detailed", "detail", "விரிவாக", "விரிவான", "viriva", "virivaga", "വിശദമായി", "വിശദമായ", "വിശദമായുള്ള", "വിശദീകരണം", "vishadamayi", "विस्तृत", "विस्तार"},
    "project": {"project", "திட்டம்", "திட்டத்தின்", "திட்டத்தில்", "thittam", "പദ്ധതി", "പ്രോജക്റ്റ്", "പ്രോജക്ട്", "परियोजना"},
    "deadline": {"deadline", "due", "காலக்கெடு", "கெடு", "അവസാനതീയതി", "കാലാവധി", "समयसीमा"},
    "budget": {"budget", "spend", "spending", "பட்ஜெட்", "செலவு", "ബജറ്റ്", "ചെലവ്",
               "ചെലവഴിക്കാം", "ചെലവാക്കാം", "ചെലവഴിക്കാൻ", "बजट"},
    "mac": {"mac", "macs", "macbook", "macbooks", "macos", "മാക്", "മാക്ക്", "മാക്കിൽ",
            "മാക്കിലാണ്", "മാക്ബുക്ക്", "മാക്ബുക്കിൽ"},
}


def terms(value):
    result = set(words(value))
    for canonical, aliases in CONCEPTS.items():
        if result & aliases:
            result.add(canonical)
    return result


def sentences(text):
    # Code, quoted examples and blockquotes are data, not owner preferences.
    body = re.sub(r"```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)", "", text)
    for line in re.split(r"[\r\n]+|(?<=[.!?।])\s+", body):
        line = line.strip()
        if line and not line.startswith((">", '"', "'", "“", "‘")):
            yield line


def explicit_self_statement(text):
    """An anchored self-statement/remember request, in supported local patterns."""
    return bool(re.match(
        r"(?:I\s+(?:am|use|work|prefer|like|want|need|usually|always|would|have)|I'm\b|My\s|Call me\s|"
        r"(?:Please\s+)?remember\s+(?:that\s+)?(?:I\s|my\s|our\s)|Our\s+(?:project|team|goal|deadline)|"
        r"என்\s|எனது\s|எனக்கு\s|நான்\s|நாங்கள்\s|எங்கள்\s|நம்ம\s|"
        r"(?:en|enoda|ennoda|enakku|ennaku|naan|naanu|enga|engal|namma)\s|"
        r"എന്റെ\s|എൻ്റെ\s|എനിക്കു?\s|എനിക്ക്\s|ഞാൻ\s|ഞാന്\s|ഞങ്ങൾ\s|നമ്മുടെ\s|"
        r"(?:ente|enikku|enikk|njan|nammude)\s|मेरा\s|मेरी\s|मुझे\s|मैं\s|हमारी\s)", text, re.I)) or language_preference(text)


def language_preference(text):
    """Recognize direct preference/correction requests, never translations/quotes.

    Preserve exact original wording: detecting a preference does not pick a
    language from a mixed sentence or silently approve the saved memory.
    """
    if not isinstance(text, str):
        return False
    concepts = terms(text)
    languages = {"tamil", "english", "malayalam", "hindi"}
    if not concepts & languages:
        return False
    intent = (concepts & {"response", "language"} or re.search(
        r"\b(?:default|speak|speaking|talk|communicate)\b|സംസാരിക്ക|പറയണം|പറയൂ|പറയുക|"
        r"பேச|பேசு|बोल|बात|\b(?:parayanam|samsarik|samsaarik)\w*", text, re.I))
    if not intent and not re.fullmatch(r"I (?:would )?prefer (?:Tamil|English|Malayalam|Hindi)[.!]?", text.strip(), re.I):
        return False
    return bool(re.match(
        r"(?:(?:Actually|Correction|From now on|Going forward|Instead)[,:]?\s+)?"
        r"(?:(?:I\s+(?:would\s+)?prefer|My\s+(?:default\s+)?language\s+is|"
        r"(?:Please\s+)?(?:always\s+)?(?:reply|respond|answer)\s+(?:to me\s+)?in|"
        r"(?:Please\s+)?(?:set|make)\s+(?:my\s+)?(?:default\s+)?language|Default\s+language)\b|"
        r"(?:എനിക്ക്|എനിക്കു|എന്റെ|എൻ്റെ|ഞാൻ|ഞാന്|ഇനി|ദയവായി|തിരുത്തൽ)[\s,:]|"
        r"(?:എപ്പോഴും\s+)?മലയാളത്തിൽ(?:\s+തന്നെ)?\s+(?:മറുപടി|പറയ)|"
        r"(?:enikku|ente|njan|ini|dayavayi)\s|"
        r"(?:எனக்கு|என்|எனது|இனிமேல்|தயவுசெய்து)\s|"
        r"(?:enakku|ennaku|enoda|ennoda)\s|(?:मुझे|मेरी|कृपया|अब\s+से)\s)", text, re.I))


def canonical_memory_key(key, content=""):
    """Keep reviewed language corrections in one explicit conflict group."""
    value = " ".join(str(key).casefold().split())
    if value in {"language", "preferred language", "reply language", "answer language", "default language", "response language", "ഭാഷ", "മറുപടി ഭാഷ"}:
        return "response language"
    return value


def classify_sentence(text):
    value = text.casefold()
    if re.search(r"\b(?:decided?|decision|choose|chose|chosen|instead|correction|actually|changed? my mind|illai|mathu|maathu|ini)\b|முடிவு|பதிலாக|திருத்தம்|மாற்று|வேண்டாம்|തിരുത്ത|പകരം|തീരുമാന|ഇനി|വേണ്ട|അല്ല,|सुधार|बजाय|फैसला", value):
        return "decisions"
    if re.search(r"\b(?:next|todo|pending|outstanding|remaining|blocked|unresolved|still need|follow.up|aduthu|innum)\b|அடுத்து|மீதமுள்ள|நிலுவை|இன்னும்|അടുത്ത|ബാക്കി|ശേഷിക്കുന്ന|ഇനിയും|अगला|बाकी|\?$", value):
        return "outstanding"
    if re.search(r"\b(?:goal|need|must|want|prefer|require\w*|constraint|only|never|do not|don't|keep|preserve|venum|vendum|mattum|venam|mathi)\b|வேண்டும்|மட்டும்|கூடாது|இலக்கு|தேவை|விரும்பு|വേണം|മാത്രം|പാടില്ല|ലക്ഷ്യം|ആവശ്യം|സൂക്ഷിക്ക|നിലനിർത്ത|പറയണം|चाहिए|ज़रूरी|केवल", value):
        return "requirements"
    return "context"
