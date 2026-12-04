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
    "response": {"answer", "answers", "response", "responses", "reply", "replies", "பதில்", "பதில்கள்", "பதில்களை", "pathil", "pathilgal"},
    "language": {"language", "மொழி", "மொழியில்", "mozhi"},
    "tamil": {"tamil", "தமிழ்", "தமிழில்", "tamizh"},
    "english": {"english", "ஆங்கிலம்", "ஆங்கிலத்தில்", "angilam"},
    "brief": {"brief", "concise", "short", "சுருக்கமாக", "சுருக்கமான", "surukkama", "surukkamaga"},
    "detail": {"detailed", "detail", "விரிவாக", "விரிவான", "viriva", "virivaga"},
    "project": {"project", "திட்டம்", "திட்டத்தின்", "திட்டத்தில்", "thittam"},
    "deadline": {"deadline", "due", "காலக்கெடு", "கெடு"},
    "budget": {"budget", "பட்ஜெட்", "செலவு"},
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
        r"(?:en|enoda|ennoda|enakku|ennaku|naan|naanu|enga|engal|namma)\s)", text, re.I))


def classify_sentence(text):
    value = text.casefold()
    if re.search(r"\b(?:decided?|decision|choose|chose|chosen|instead|correction|actually|changed? my mind|illai|mathu|maathu)\b|முடிவு|பதிலாக|திருத்தம்|மாற்று|வேண்டாம்", value):
        return "decisions"
    if re.search(r"\b(?:next|todo|pending|outstanding|remaining|blocked|unresolved|still need|follow.up|aduthu|innum)\b|அடுத்து|மீதமுள்ள|நிலுவை|இன்னும்|\?$", value):
        return "outstanding"
    if re.search(r"\b(?:goal|need|must|want|prefer|require\w*|constraint|only|never|do not|don't|keep|preserve|venum|vendum|mattum)\b|வேண்டும்|மட்டும்|கூடாது|இலக்கு|தேவை|விரும்பு", value):
        return "requirements"
    return "context"
