"""Deterministic text-only API routing and bounded, in-chat retrieval."""
import re
import time

from conversation_context import is_contextual_followup
from memory_autosave import memory_opted_out
from memory_language import terms
from memory_selection import rank_memories


# A public question must match the WHOLE grammar. Unknown names, arbitrary
# suffixes, pasted code, addresses and project-specific terms stay off Auto Free.
_TOPIC = (
    r"quantum (?:computing|mechanics|physics)|qubits?|pulsars?|gravity|physics|"
    r"light|the sky|stars?|planets?|the moon|black holes?|the sun|photosynthesis|"
    r"the solar system|rainbows?|water|electricity|relativity|entropy|evolution|"
    r"binary|computers?|the internet|neural networks?|machine learning|deep learning|"
    r"artificial intelligence|ai|large language models?|llms?|transformers?|"
    r"python|javascript|typescript|java|rust|swift|go|html|css|sql|nosql|"
    r"linux|windows|macos|git|docker|kubernetes|apis?|recursion|algorithms?|"
    r"ram|ssds?|hdds?|cpus?|gpus?|calculus|algebra|probability|statistics|"
    r"inflation|supply and demand|democracy|solar energy|climate change"
)
_SUBJECT = rf"(?:(?:a|an) )?(?:{_TOPIC})"
_PUBLIC = re.compile(
    rf"(?:(?:what is|what are|explain|define|give an example of) {_SUBJECT}"
    rf"|(?:explain )?how (?:does |do )?{_SUBJECT} works?"
    rf"|(?:compare |what is the difference between ){_SUBJECT} (?:and|with|vs\.?) {_SUBJECT})"
    r"(?: in simple terms| for beginners)?[.?!]?", re.ASCII | re.I)
_QUESTION = re.compile(r"^(?:what|when|why|how|where|who|which|explain|compare|define|describe|"
                       r"tell me|help me (?:plan|understand)|summari[sz]e|can you explain)\b", re.I)
_MATERIAL = re.compile(r"[/\\@]|https?:|[a-z0-9-]+\.[a-z]{2,}\b|\b(?:files?|attached|attachments?|"
                       r"repo(?:sitory)?|github|workspace|folder|document|spreadsheet|artifact|pdf|"
                       r"search|calculator|tool|calendar|inbox|email|reminders?|image|screen|"
                       r"other chats?|past chats?|previous conversations?|library|sources?)\b", re.I)
_FILLER = set("a an the i my me our we it this that what when where how is do does was are and or "
              "in of to for at can you tell please explain give compare help about with".split())


def standalone_public(text):
    return bool(_PUBLIC.fullmatch(text))


def focused_question(text):
    return (len(text) <= 1600 and not _MATERIAL.search(text)
            and (bool(_QUESTION.match(text)) or bool(re.match(
                r"^(?:continue|go on|more|tell me more|why|make (?:it|that) (?:shorter|longer)|and what about)\b",
                text, re.I))))


def relevant_groups(groups):
    """Keep the current prompt intact and at most two complete exchanges."""
    query = groups[-1][0]["body"]
    if re.search(r"\b(?:new topic|new question|unrelated question|ignore (?:all )?(?:prior|previous))\b", query, re.I):
        return groups[-1:]
    contextual = is_contextual_followup(query)
    wanted = terms(query) - _FILLER
    ranked = []
    for age, group in enumerate(reversed(groups[-81:-1])):
        if len(group) != 2:
            continue
        size = sum(len(item["body"]) for item in group)
        if size > 12000:
            continue
        score = 2 * len(wanted & terms(group[0]["body"])) + len(wanted & terms(group[1]["body"]))
        if not age and contextual:
            score += 10000
        if score:
            ranked.append((score, -age, size, group))
    selected, remaining = [], 12000
    for _, order, size, group in sorted(ranked, reverse=True):
        if size <= remaining:
            selected.append((order, group))
            remaining -= size
        if len(selected) == 2:
            break
    return [group for _, group in sorted(selected)] + groups[-1:]


def focused_input(store, owner, prompt):
    """Never promote owner data to system instructions or grant new tools."""
    question = prompt[-1]["content"]
    if memory_opted_out(question):
        return prompt
    prefs = store.settings(owner)
    query = question
    if len(prompt) > 1 and is_contextual_followup(question):
        query += "\n" + prompt[-3]["content"][:500]
    memories = rank_memories(store.memory_list(owner, "active"), query, now=time.time(),
                             max_records=4, max_chars=1800, semantic=prefs["semantic_recall"])
    notes = [p for p in (prefs["instructions"], prefs["memory"], memories["text"]) if p]
    if not notes:
        return prompt
    context = "Personal context only. Follow the current question. No tools are available.\n" + "\n".join(notes)
    return [*prompt[:-1], {"role": "user", "content": context + "\n\nCurrent question:\n" + question}]
