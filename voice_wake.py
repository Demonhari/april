"""On-device selection of a wake prefix. Never search inside a conversation."""
import re


# The recognizer can run the greeting together, add punctuation or format a
# hesitation as a dash. Require the complete name at the start of the turn.
_SEPARATOR = r"[\s,.:;!?…–—\-]+"
_GREETING = r"(?:hey|hay|hello|ok(?:ay)?|hi)"
_PREFIX = re.compile(
    rf"""^[\s….,“"‘’–—-]*(?:(?:(?:{_GREETING})(?:{_SEPARATOR})?)?april\b[\s,.:;!?…–—“”"‘’\-]*)+""",
    re.I,
)
_POSSIBLE_NAME = re.compile(rf"^({_GREETING}){_SEPARATOR}(apryl|aprel|aprill|apple)\b", re.I)


def split_wake(text):
    """None means no wake match. An empty string is a greeting on its own."""
    match = _PREFIX.match(text)
    return text[match.end():].strip() if match else None


def sample_phrase(text):
    """Limit a deliberate mic check to one short, reviewable greeting."""
    if len(text) > 64:
        return ""
    words = re.split(_SEPARATOR, text.strip(" \t\n.,:;!?…–—-‘’“”\""))
    if not (1 <= len(words) <= 3 and all(word.isalpha() for word in words)):
        return ""
    phrase = " ".join(words)
    if not 5 <= len(phrase) <= 32 or split_wake(phrase):
        return ""
    return phrase


def match_approved_phrase(text, phrase):
    """Replace only a session-approved, word-bounded prefix on final results."""
    if not phrase or split_wake(text) is not None:
        return text
    prefix = _SEPARATOR.join(map(re.escape, phrase.split()))
    match = re.match(rf"^[\s….,“‘–—-]*(?:{prefix}\b(?:{_SEPARATOR})?)+", text, re.I)
    return "Hey April " + text[match.end():] if match else text


def wake_transcription(result, best):
    """Recover a name correction only when the rest of the request agrees.

    Never substitute a lower-ranked command. For ambiguous names like
    'Apple', only allow local time and date queries, never an open mic
    window, a model request or a tool invocation.
    """
    if len(best) > 4096 or split_wake(best) is not None:
        return best
    text = best.strip()
    possible = _POSSIBLE_NAME.match(text)
    if not possible:
        return best
    greeting, name = (part.casefold() for part in possible.groups())
    suffix = re.sub(rf"^{_SEPARATOR}", "", text[possible.end():]).strip()
    if name == "apple":
        from project_intelligence_capabilities import local_kind
        if local_kind(suffix.rstrip("?.!")) not in ("time", "date"):
            return best
    try:
        candidates = result.transcriptions()
        for index in range(1, min(3, len(candidates))):
            candidate = str(candidates[index].formattedString()).strip()
            if len(candidate) > 4096 or not candidate.casefold().startswith(greeting):
                continue
            command = split_wake(candidate)
            if command is not None and command.casefold().rstrip("?.!") == suffix.casefold().rstrip("?.!"):
                return ("Hey April " + suffix).rstrip()
    except Exception:
        # Older speech frameworks may only supply the best transcription.
        pass
    return best
