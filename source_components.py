"""Fixed source, evidence and timeline markup; supplied data is never HTML."""
import re
from html import escape
from urllib.parse import urlsplit

from artifacts import ArtifactError, clean
from citations import MAX_SOURCES, source_url


def _source_dates(source):
    from information_components import timestamp
    from datetime import timedelta
    if "checked_at" in source and "published_at" in source and timestamp(source["published_at"]) > timestamp(source["checked_at"]) + timedelta(minutes=5):
        raise ArtifactError("A source publication cannot postdate its source check.")
    result = []
    for key, label in (("checked_at", "Source checked"), ("published_at", "Published")):
        if key in source:
            result.append('<span class="caption source-date">' + label + ' ' + timestamp(source[key]).strftime("%Y-%m-%d %H:%M UTC") + '</span>')
    return ''.join(result)


def _coverage(value):
    if not isinstance(value, dict) or set(value) - {"question", "checked", "missing", "as_of", "method"}:
        raise ArtifactError("Unsupported research-coverage fields.")
    checked, missing = value.get("checked", []), value.get("missing", [])
    if not all(isinstance(rows, list) and len(rows) <= 20 for rows in (checked, missing)):
        raise ArtifactError("Research coverage supports up to twenty checked and missing areas.")
    output = ['<details class="research-coverage"><summary>Research coverage · ' + str(len(checked)) + ' checked · ' + str(len(missing)) + ' gaps</summary>']
    for key, label in (("question", "Question"), ("method", "Method")):
        if value.get(key):
            output.append('<p><strong>' + label + ':</strong> ' + escape(_text(value[key], 2000)) + '</p>')
    if "as_of" in value:
        from information_components import timestamp
        output.append('<p class="caption">Research snapshot ' + timestamp(value["as_of"]).strftime("%Y-%m-%d %H:%M UTC") + '</p>')
    for label, rows in (("Checked scope", checked), ("Not checked or unavailable", missing)):
        output.append('<strong>' + label + '</strong><ul>')
        output.extend('<li>' + escape(_text(row, 1200)) + '</li>' for row in rows)
        if not rows:
            output.append('<li>None reported.</li>')
        output.append('</ul>')
    output.append('<p class="caption">Reported coverage of this response; not an exhaustive search guarantee.</p></details>')
    return ''.join(output)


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
        if not isinstance(source, dict) or set(source) - {"number", "title", "url", "passages", "unlocated", "note", "checked_at", "published_at"}:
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
        output.append(_source_dates(source))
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
    if not isinstance(data, dict) or set(data) - {"title", "description", "claims", "coverage"}:
        raise ArtifactError("Unsupported evidence comparison fields.")
    claims = data.get("claims")
    if not isinstance(claims, list) or not 1 <= len(claims) <= 24:
        raise ArtifactError("Evidence comparisons support one to twenty-four claims.")
    output = ['<section class="rich-card evidence-comparison"><strong>' + escape(_text(data.get("title", "Evidence comparison"), 160)) + '</strong>']
    if data.get("description"):
        output.append('<p>' + escape(_text(data["description"], 2000)) + '</p>')
    if "coverage" in data:
        output.append(_coverage(data["coverage"]))
    output.append('<p class="caption">Assessment in this response; open the cited sources to review the evidence.</p>'
        '<label>Show claims <select class="evidence-filter"><option value="all">All claims</option><option value="supported">Supported assessment</option><option value="conflicting">Conflicting evidence</option><option value="uncertain">Unresolved</option></select></label><div class="evidence-claims">')
    statuses = {"supported": "Supported assessment", "conflicting": "Conflicting evidence", "uncertain": "Unresolved"}
    for claim in claims:
        if not isinstance(claim, dict) or set(claim) - {"claim", "status", "assessment", "sources", "counterevidence", "next_check"} or claim.get("status") not in statuses:
            raise ArtifactError("Each claim needs supported, conflicting or uncertain status.")
        sources = claim.get("sources", [])
        if not isinstance(sources, list) or len(sources) > 6 or claim["status"] != "uncertain" and not sources:
            raise ArtifactError("Supported and conflicting assessments need source links; use uncertain when evidence is missing.")
        if claim["status"] == "conflicting" and len(sources) < 2:
            raise ArtifactError("A conflict needs at least two source entries.")
        output.append('<article class="evidence-claim" data-evidence-status="' + claim["status"] + '"><div class="evidence-status">' + statuses[claim["status"]] + '</div><h4>' + escape(_text(claim.get("claim", ""), 2000)) + '</h4>')
        if claim.get("assessment"):
            output.append('<p>' + escape(_text(claim["assessment"], 4000)) + '</p>')
        if claim.get("counterevidence"):
            output.append('<div class="evidence-counter"><strong>Counterevidence or alternative explanation</strong><p>' + escape(_text(claim["counterevidence"], 3000)) + '</p></div>')
        if claim.get("next_check"):
            output.append('<p class="caption"><strong>To resolve:</strong> ' + escape(_text(claim["next_check"], 1600)) + '</p>')
        seen = set()
        for source in sources:
            if not isinstance(source, dict) or set(source) - {"title", "url", "note", "stance", "checked_at", "published_at"}:
                raise ArtifactError("Unsupported evidence source fields.")
            url = source.get("url")
            link = _link(url, source.get("title", "Source"))
            if url in seen:
                raise ArtifactError("Claim source links must be distinct.")
            seen.add(url)
            output.append('<div class="evidence-source">' + link)
            if "stance" in source:
                stances = {"supports": "Supports the claim", "challenges": "Challenges the claim", "context": "Background context"}
                if source["stance"] not in stances:
                    raise ArtifactError("Source stance must be supports, challenges or context.")
                output.append('<span class="caption evidence-stance">' + stances[source["stance"]] + '</span>')
            output.append(_source_dates(source))
            if source.get("note"):
                output.append('<p>' + escape(_text(source["note"], 2000)) + '</p>')
            output.append('</div>')
        output.append('</article>')
    output.append('</div><output class="evidence-count">' + str(len(claims)) + ' claims</output></section>')
    return ''.join(output)


def render_timeline(data):
    if not isinstance(data, dict) or set(data) - {"title", "description", "events", "coverage"}:
        raise ArtifactError("Unsupported timeline fields.")
    events = data.get("events")
    if not isinstance(events, list) or not 1 <= len(events) <= 40:
        raise ArtifactError("Timelines support one to forty events.")
    output = ['<section class="rich-card response-timeline"><strong>' + escape(_text(data.get("title", "Timeline"), 160)) + '</strong>']
    if data.get("description"):
        output.append('<p>' + escape(_text(data["description"], 2000)) + '</p>')
    if "coverage" in data:
        output.append(_coverage(data["coverage"]))
    statuses = {"reported": "Reported event", "planned": "Planned", "estimated": "Estimated", "uncertain": "Unresolved"}
    output.append('<label class="timeline-controls">Show events <select class="timeline-filter"><option value="all">All events</option>' + ''.join('<option value="' + key + '">' + value + '</option>' for key, value in statuses.items()) + '</select></label><ol>')
    for event in events:
        if not isinstance(event, dict) or set(event) - {"when", "title", "detail", "source", "status", "end", "category"}:
            raise ArtifactError("Unsupported timeline event fields.")
        status = event.get("status", "reported")
        if status not in statuses:
            raise ArtifactError("Unsupported timeline-event status.")
        when = _text(event.get("when", ""), 100)
        if "end" in event:
            when += " – " + _text(event["end"], 100)
        output.append('<li data-timeline-status="' + status + '"><div class="timeline-when">' + escape(when) + '</div><div><strong>' + escape(_text(event.get("title", ""), 220)) + '</strong><span class="caption timeline-status">' + statuses[status] + '</span>')
        if event.get("category"):
            output.append('<span class="information-label">' + escape(_text(event["category"], 100)) + '</span>')
        if event.get("detail"):
            output.append('<p>' + escape(_text(event["detail"], 2000)) + '</p>')
        if "source" in event:
            source = event["source"]
            if not isinstance(source, dict) or not {"title", "url"} <= set(source) or set(source) - {"title", "url", "checked_at", "published_at"}:
                raise ArtifactError("A timeline source needs a title and URL.")
            output.append(_link(source["url"], source["title"]))
            output.append(_source_dates(source))
        output.append('</div></li>')
    output.append('</ol><output class="timeline-count">' + str(len(events)) + ' events</output></section>')
    return ''.join(output)


def render(kind, data):
    renderer = {"april-sources": render_sources, "april-evidence": render_evidence, "april-timeline": render_timeline}.get(kind)
    return renderer(data) if renderer else None
