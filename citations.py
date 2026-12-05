"""Provider citation locations and bounded source receipts.

This module consumes actual Responses output annotations. It never discovers a
source by scraping answer text or claims that a cited page verifies an answer.
An unknown or ambiguous location stays in the source list instead of being
attached to a guessed claim. Source-card text is explicitly answer text, not a
quotation from a fetched page.
"""
import json
import re
from urllib.parse import parse_qsl, urlsplit

MAX_SOURCES = 40
MAX_ANNOTATIONS = 240
_MARKER = re.compile(r"\ue200(?:cite|citation)\ue202[^\ue200\ue201\r\n]{1,500}\ue201")
_SECRET_QUERY = re.compile(r"(?:^|[-_])(?:token|password|secret|signature|credential|api[-_]?key|authorization)(?:$|[-_])", re.I)


def source_url(value):
    # Import lazily: chat imports rich, and rich imports source components.
    from chat import external_url
    value = external_url(value)
    if not value:
        return None
    try:
        if any(_SECRET_QUERY.search(key) for key, _ in parse_qsl(urlsplit(value).query, keep_blank_values=True)):
            return None
    except ValueError:
        return None
    return value


def _plain(value, maximum=220):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c if ord(c) >= 32 else " " for c in value if not 0xD800 <= ord(c) <= 0xDFFF).split())[:maximum]


def _utf16_range(text, start, end):
    """Map only complete UTF-16 boundaries; never split a surrogate pair."""
    points = {0: 0}
    offset = 0
    for index, char in enumerate(text):
        offset += 2 if ord(char) > 0xffff else 1
        points[offset] = index + 1
        if offset > end:
            break
    if start in points and end in points:
        return points[start], points[end]
    return None


def annotation_range(text, annotation):
    """Resolve documented character offsets without guessing Unicode units.

    ASCII/BMP offsets are unambiguous. With supplementary characters, a whole
    provider citation marker or existing link can disambiguate code-point and
    UTF-16 positions. Other ambiguous offsets are deliberately left unlocated.
    Inclusive marker endpoints are recognized without deleting ordinary text.
    """
    start, end = annotation.get("start_index"), annotation.get("end_index")
    if type(start) is not int or type(end) is not int or start < 0 or end < start:
        return None
    if end > len(text) * 2 or start > len(text) * 2:
        return None
    candidates = []
    if end <= len(text):
        candidates.append((start, end))
    utf16 = _utf16_range(text, start, end)
    if utf16 is not None and utf16 not in candidates:
        candidates.append(utf16)
    # Exact marker/link spans provide evidence for the intended offset unit.
    matches = []
    url = annotation.get("url")
    for left, right in candidates:
        for finish in (right, right + 1):
            if finish > len(text):
                continue
            fragment = text[left:finish]
            if _MARKER.fullmatch(fragment) or (isinstance(url, str) and url in fragment and
                    re.fullmatch(r"\[[^\n]*\]\([^\n]+\)", fragment)):
                matches.append((left, finish))
    matches = list(dict.fromkeys(matches))
    if len(matches) == 1:
        return matches[0]
    return candidates[0] if len(candidates) == 1 else None


def _parts(items):
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        content = item.get("content")
        for part in content if isinstance(content, list) else []:
            if isinstance(part, dict) and part.get("type") in {"output_text", "text"} and isinstance(part.get("text"), str):
                yield part


def _annotations(part):
    annotations = part.get("annotations")
    for annotation in annotations[:MAX_ANNOTATIONS] if isinstance(annotations, list) else []:
        if isinstance(annotation, dict) and annotation.get("type") == "url_citation" and source_url(annotation.get("url")):
            yield annotation


def _number(state, url):
    urls = state.setdefault("urls", {})
    if url not in urls and len(urls) < MAX_SOURCES:
        urls[url] = len(urls) + 1
    return urls.get(url)


def _citation_link(number, annotation):
    url = annotation["url"].replace("<", "%3C").replace(">", "%3E")
    title = _plain(annotation.get("title")) or urlsplit(url).hostname
    title = title.replace("\\", "\\\\").replace('"', '\\"')
    return '[' + str(number) + '](<' + url + '> "Source ' + str(number) + ': ' + title + '")'


def _protected_spans(text):
    spans, opened, position = [], None, 0
    for line in text.splitlines(keepends=True):
        marker = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if marker:
            kind = marker[1][0]
            if opened is None:
                opened = (kind, len(marker[1]), position)
            elif kind == opened[0] and len(marker[1]) >= opened[1] and not line[marker.end():].strip():
                spans.append((opened[2], position + len(line), "fence"))
                opened = None
        position += len(line)
    if opened:
        spans.append((opened[2], len(text), "unclosed"))
    spans.extend((m.start(), m.end(), "inline") for m in re.finditer(r"(`+)[^\n]*?\1", text))
    spans.extend((m.start(), m.end(), "inline") for m in re.finditer(r"\[[^\n]*?\]\([^\n]*?\)", text))
    return spans


def _anchor(text, end, protected):
    extra = ""
    for left, right, kind in protected:
        if left < end < right or kind == "unclosed" and left < end <= right:
            if kind == "unclosed":
                return None
            end = right
            if kind == "fence":
                extra = "\n\n"
    return end, extra


def _close_unfinished_fence(text):
    for left, _, kind in _protected_spans(text):
        if kind == "unclosed":
            marker = re.match(r" {0,3}(`{3,}|~{3,})", text[left:])
            return "\n" + marker[1] + "\n" if marker else ""
    return ""


def _annotate_locations(text, locations, state):
    insertions, replacements = {}, {}
    protected = _protected_spans(text)
    for annotation, location in locations:
        number = _number(state, annotation["url"])
        if number is None or location is None:
            continue
        start, end = location
        in_protected = any(left <= start and end <= right for left, right, _ in protected)
        if _MARKER.fullmatch(text[start:end]) and not in_protected:
            # Provider citation tokens contain no prose and can be replaced.
            # Conflicting overlapping spans are left untouched, not guessed.
            if any(start < other_end and end > other_start and (start, end) != (other_start, other_end)
                   for other_start, other_end in replacements):
                continue
            links = replacements.setdefault((start, end), [])
        else:
            anchor = _anchor(text, end, protected)
            if anchor is None:
                continue
            end, prefix = anchor
            links = insertions.setdefault((end, prefix), [])
        link = _citation_link(number, annotation)
        if link not in links:
            links.append(link)
    edits = [(start, end, ' '.join(links)) for (start, end), links in replacements.items()]
    edits += [(end, end, prefix + ' ' + ' '.join(links)) for (end, prefix), links in insertions.items()
              if not any(start < end < finish for start, finish in replacements)]
    for start, end, replacement in sorted(edits, reverse=True):
        text = text[:start] + replacement + text[end:]
    return text


def annotate_text(text, annotations, state):
    """Add links at known citation positions, retaining all ordinary text."""
    return _annotate_locations(text, ((ann, annotation_range(text, ann)) for ann in annotations), state)


def annotate_response(streamed_text, items, state=None):
    """Only rewrite when completed output exactly matches the emitted round."""
    state = state if isinstance(state, dict) else {}
    parts = list(_parts(items))
    # A refusal or gateway mismatch is not a license to relocate annotations.
    if ''.join(part["text"] for part in parts) != streamed_text:
        return streamed_text
    # Resolve offsets in each provider content part, then protect Markdown over
    # the entire emitted round (a fence may span multiple content parts).
    locations, offset = [], 0
    for part in parts:
        for annotation in _annotations(part):
            location = annotation_range(part["text"], annotation)
            locations.append((annotation, (offset + location[0], offset + location[1]) if location is not None else None))
        offset += len(part["text"])
    return _annotate_locations(streamed_text, locations, state)


def source_receipt(items, state=None):
    """Data-only source cards, preserving first title and exact answer passages."""
    state = state if isinstance(state, dict) else {}
    sources, omitted, annotations_limited = {}, set(), False
    for part in _parts(items):
        if isinstance(part.get("annotations"), list) and len(part["annotations"]) > MAX_ANNOTATIONS:
            annotations_limited = True
        for annotation in _annotations(part):
            url = annotation["url"]
            number = _number(state, url)
            if number is None:
                omitted.add(url)
                continue
            source = sources.setdefault(url, {"number": number, "url": url,
                "title": _plain(annotation.get("title")) or urlsplit(url).hostname,
                "passages": [], "unlocated": False})
            location = annotation_range(part["text"], annotation)
            if location is None:
                source["unlocated"] = True
                continue
            start, end = location
            fragment = part["text"][start:end]
            if _MARKER.fullmatch(fragment):
                # The preceding answer sentence is context, never a page quote.
                start = max(part["text"].rfind("\n", 0, start) + 1, start - 300)
                fragment = part["text"][start:location[0]]
            passage = _plain(fragment, 400)
            if passage and passage not in source["passages"] and len(source["passages"]) < 3:
                source["passages"].append(passage)
    if not sources:
        return ""
    result = {"title": "Web sources", "sources": sorted(sources.values(), key=lambda row: row["number"])}
    if omitted:
        result["description"] = str(len(omitted)) + " additional source links exceeded this response's local display limit."
    if annotations_limited:
        result["description"] = (result.get("description", "") + " Some citation annotations exceeded the local processing limit.").strip()
    # Markdown treats an open code fence as extending to EOF. Close it before
    # appending native source cards so the receipt cannot become example code.
    close = _close_unfinished_fence(''.join(part["text"] for part in _parts(items)))
    return close + '\n\n```april-sources\n' + json.dumps(result, ensure_ascii=False, separators=(',', ':')) + '\n```'
