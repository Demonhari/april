"""Fixed source, evidence and timeline markup; supplied data is never HTML."""
import re
from html import escape
from urllib.parse import urlsplit

from artifacts import ArtifactError, clean
from citations import MAX_SOURCES, source_url


def _text(value, limit=500):
    result = clean(value, limit)
    if any(0xD800 <= ord(c) <= 0xDFFF or c in {"\ufffe", "\uffff"} for c in result):
        raise ArtifactError("Unsupported Unicode in source text.")
    return result


def _link(url, title, number=None):
    if not source_url(url):
        raise ArtifactError("Sources need ordinary public HTTPS links without embedded credentials.")
    label = (str(number) + ". " if number is not None else "") + _text(title, 220)
    return '<button type="button" class="external-link source-title" data-external-url="' + escape(url, quote=True) + '">' + escape(label) + '</button>'


def render_sources(data):
    if not isinstance(data, dict) or set(data) - {"title", "description", "sources"}:
        raise ArtifactError("Unsupported source card fields.")
    sources = data.get("sources")
    if not isinstance(sources, list) or not 1 <= len(sources) <= MAX_SOURCES:
        raise ArtifactError("Source cards support one to forty sources.")
    output = ['<section class="rich-card response-sources"><details><summary>' + escape(_text(data.get("title", "Sources"), 160)) +
        ' <span class="source-count">' + str(len(sources)) + '</span></summary>']
    if data.get("description"):
        output.append('<p>' + escape(_text(data["description"], 2000)) + '</p>')
    output.append('<p class="caption">Cited links and passages from this response. A citation is not an independent fact check.</p><ol class="source-list">')
    numbers, urls = set(), set()
    for index, source in enumerate(sources):
        if not isinstance(source, dict) or set(source) - {"number", "title", "url", "passages", "unlocated", "note"}:
            raise ArtifactError("Unsupported source fields.")
        number = source.get("number", index + 1)
        url = source.get("url")
        if type(number) is not int or not 1 <= number <= MAX_SOURCES or number in numbers:
            raise ArtifactError("Source numbers and URLs must be distinct.")
        numbers.add(number)
        # Validate before storing/using a potentially non-hashable supplied URL.
        link = _link(url, source.get("title", "Source"), number)
        if url in urls:
            raise ArtifactError("Source numbers and URLs must be distinct.")
        urls.add(url)
        passages = source.get("passages", [])
        unlocated = source.get("unlocated", False)
        if not isinstance(passages, list) or len(passages) > 3 or type(unlocated) is not bool:
            raise ArtifactError("Sources support up to three answer passages.")
        output.append('<li data-source-number="' + str(number) + '">' + link + '<div class="caption source-domain">' + escape(urlsplit(url).hostname) + '</div>')
        for passage in passages:
            output.append('<div class="source-passage"><span class="caption">Response passage</span><p>' + escape(_text(passage, 400)) + '</p></div>')
        if unlocated:
            output.append('<p class="caption">The provider did not return a usable location for at least one citation to this source.</p>')
        if source.get("note"):
            output.append('<p>' + escape(_text(source["note"], 1000)) + '</p>')
        output.append('</li>')
    output.append('</ol></details></section>')
    return ''.join(output)


def render_evidence(data):
    if not isinstance(data, dict) or set(data) - {"title", "description", "claims"}:
        raise ArtifactError("Unsupported evidence comparison fields.")
    claims = data.get("claims")
    if not isinstance(claims, list) or not 1 <= len(claims) <= 24:
        raise ArtifactError("Evidence comparisons support one to twenty-four claims.")
    output = ['<section class="rich-card evidence-comparison"><strong>' + escape(_text(data.get("title", "Evidence comparison"), 160)) + '</strong>']
    if data.get("description"):
        output.append('<p>' + escape(_text(data["description"], 2000)) + '</p>')
    output.append('<p class="caption">Assessment in this response; open the cited sources to review the evidence.</p>'
        '<label>Show claims <select class="evidence-filter"><option value="all">All claims</option><option value="supported">Supported assessment</option><option value="conflicting">Conflicting evidence</option><option value="uncertain">Unresolved</option></select></label><div class="evidence-claims">')
    statuses = {"supported": "Supported assessment", "conflicting": "Conflicting evidence", "uncertain": "Unresolved"}
    for claim in claims:
        if not isinstance(claim, dict) or set(claim) - {"claim", "status", "assessment", "sources"} or claim.get("status") not in statuses:
            raise ArtifactError("Each claim needs supported, conflicting or uncertain status.")
        sources = claim.get("sources", [])
        if not isinstance(sources, list) or len(sources) > 6 or claim["status"] != "uncertain" and not sources:
            raise ArtifactError("Supported and conflicting assessments need source links; use uncertain when evidence is missing.")
        if claim["status"] == "conflicting" and len(sources) < 2:
            raise ArtifactError("A conflict needs at least two source entries.")
        output.append('<article class="evidence-claim" data-evidence-status="' + claim["status"] + '"><div class="evidence-status">' + statuses[claim["status"]] + '</div><h4>' + escape(_text(claim.get("claim", ""), 2000)) + '</h4>')
        if claim.get("assessment"):
            output.append('<p>' + escape(_text(claim["assessment"], 4000)) + '</p>')
        seen = set()
        for source in sources:
            if not isinstance(source, dict) or set(source) - {"title", "url", "note"}:
                raise ArtifactError("Unsupported evidence source fields.")
            url = source.get("url")
            link = _link(url, source.get("title", "Source"))
            if url in seen:
                raise ArtifactError("Claim source links must be distinct.")
            seen.add(url)
            output.append('<div class="evidence-source">' + link)
            if source.get("note"):
                output.append('<p>' + escape(_text(source["note"], 2000)) + '</p>')
            output.append('</div>')
        output.append('</article>')
    output.append('</div><output class="evidence-count">' + str(len(claims)) + ' claims</output></section>')
    return ''.join(output)


def render_timeline(data):
    if not isinstance(data, dict) or set(data) - {"title", "description", "events"}:
        raise ArtifactError("Unsupported timeline fields.")
    events = data.get("events")
    if not isinstance(events, list) or not 1 <= len(events) <= 40:
        raise ArtifactError("Timelines support one to forty events.")
    output = ['<section class="rich-card response-timeline"><strong>' + escape(_text(data.get("title", "Timeline"), 160)) + '</strong>']
    if data.get("description"):
        output.append('<p>' + escape(_text(data["description"], 2000)) + '</p>')
    output.append('<ol>')
    for event in events:
        if not isinstance(event, dict) or set(event) - {"when", "title", "detail", "source"}:
            raise ArtifactError("Unsupported timeline event fields.")
        output.append('<li><div class="timeline-when">' + escape(_text(event.get("when", ""), 100)) + '</div><div><strong>' + escape(_text(event.get("title", ""), 220)) + '</strong>')
        if event.get("detail"):
            output.append('<p>' + escape(_text(event["detail"], 2000)) + '</p>')
        if "source" in event:
            source = event["source"]
            if not isinstance(source, dict) or set(source) != {"title", "url"}:
                raise ArtifactError("A timeline source needs a title and URL.")
            output.append(_link(source["url"], source["title"]))
        output.append('</div></li>')
    output.append('</ol></section>')
    return ''.join(output)


def render(kind, data):
    renderer = {"april-sources": render_sources, "april-evidence": render_evidence, "april-timeline": render_timeline}.get(kind)
    return renderer(data) if renderer else None
