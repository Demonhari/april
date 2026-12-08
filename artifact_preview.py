"""Static, escaped previews and reusable data-only templates for exported files."""
from copy import deepcopy
from html import escape

from artifacts import ArtifactError, validate


TEMPLATES = {
    "executive-dashboard": {"name":"Executive dashboard", "format":"pptx", "title":"Executive review", "design":{"preset":"executive"}, "slides":[
        {"title":"Executive review", "layout":"title", "subtitle":"Reporting period · Owner · Decision needed"},
        {"title":"Outcomes and evidence", "layout":"dashboard", "metrics":[
            {"label":"Primary outcome","value":"Not supplied","detail":"Replace with a measured result and period."},
            {"label":"Target","value":"Not supplied","detail":"Record the agreed target and baseline."},
            {"label":"Confidence","value":"Not assessed","detail":"State source quality and missing evidence."},
            {"label":"Next milestone","value":"Not scheduled","detail":"Record owner, date and success measure."}],
         "insight":"Use actual supplied evidence for every metric; unavailable values remain explicit."},
        {"title":"Decisions and next actions", "layout":"table", "headers":["Decision","Evidence needed","Owner","By"], "rows":[["","","",""]]}]},
    "decision-brief": {"name":"Decision brief with evidence", "format":"docx", "title":"Decision brief", "design":{"preset":"editorial"}, "blocks":[
        {"type":"heading","text":"Decision and recommendation","level":1},
        {"type":"paragraph","text":"State the decision needed, the recommendation and who owns it."},
        {"type":"heading","text":"Evidence and alternatives","level":1},
        {"type":"table","headers":["Option","Evidence","Tradeoff"],"rows":[["","",""]]},
        {"type":"heading","text":"Counterevidence and uncertainty","level":1},
        {"type":"paragraph","text":"Identify facts that challenge the recommendation and unresolved questions."},
        {"type":"heading","text":"Action and review","level":1},
        {"type":"table","headers":["Action","Owner","Due","Success measure"],"rows":[["","","",""]]}]},
    "meeting-notes": {"name": "Meeting notes", "format": "docx", "title": "Meeting notes", "blocks": [
        {"type": "heading", "text": "Meeting notes", "level": 1},
        {"type": "paragraph", "text": "Date: \nAttendees: \nPurpose: "},
        {"type": "heading", "text": "Decisions", "level": 2},
        {"type": "bullets", "items": ["Record the decision and its rationale."]},
        {"type": "heading", "text": "Actions", "level": 2},
        {"type": "table", "headers": ["Action", "Owner", "Due"], "rows": [["", "", ""]]}]},
    "project-brief": {"name": "Project brief", "format": "docx", "title": "Project brief", "blocks": [
        {"type": "heading", "text": "Project brief", "level": 1},
        {"type": "heading", "text": "Goal and success measures", "level": 2},
        {"type": "paragraph", "text": "Describe the intended outcome and how it will be measured."},
        {"type": "heading", "text": "Scope and milestones", "level": 2},
        {"type": "table", "headers": ["Milestone", "Owner", "Target", "Evidence"], "rows": [["", "", "", ""]]},
        {"type": "heading", "text": "Risks and open decisions", "level": 2},
        {"type": "bullets", "items": ["Record the risk, impact and mitigation."]}]},
    "budget": {"name": "Budget workbook", "format": "xlsx", "title": "Budget", "rows": [
        ["Category", "Planned", "Actual", "Remaining"],
        ["People", {"value": 0, "number_format": "#,##0.00"}, {"value": 0, "number_format": "#,##0.00"}, {"formula": "=B2-C2"}],
        ["Services", 0, 0, {"formula": "=B3-C3"}],
        ["Other", 0, 0, {"formula": "=B4-C4"}],
        ["Total", {"formula": "=SUM(B2:B4)"}, {"formula": "=SUM(C2:C4)"}, {"formula": "=B5-C5"}]]},
    "review-deck": {"name": "Project review slides", "format": "pptx", "title": "Project review", "theme": "light", "slides": [
        {"title": "Project review", "layout": "title", "subtitle": "Project · Owner · Date"},
        {"title": "Progress and evidence", "layout": "two_column", "left": ["Completed milestones", "Measured outcomes"], "right": ["Evidence and sources", "Open questions"]},
        {"title": "Next decisions", "layout": "table", "headers": ["Decision", "Owner", "By"], "rows": [["", "", ""]]}]},
    "branded-report": {"name":"Branded report", "format":"docx", "title":"Research report",
        "design":{"accent":"146C69","font":"Aptos","header":"PROJECT RESEARCH","footer":"Prepared for review","page_numbers":True},
        "blocks":[{"type":"heading","text":"Executive finding","level":1},{"type":"paragraph","text":"State the finding and the evidence supporting it."},
                  {"type":"quote","text":"Include a short attributed source quotation where useful."},{"type":"page_break"},
                  {"type":"heading","text":"Evidence and recommendations","level":1},{"type":"numbered","items":["Describe the evidence and its limits.","Explain the recommended action."]}]},
    "custom-story": {"name":"Editable custom slide layout","format":"pptx","title":"Product story","design":{"accent":"146C69","background":"F7FAF8","ink":"16372D","page_numbers":False},
        "slides":[{"title":"Product story","layout":"custom","elements":[
            {"type":"shape","shape":"rounded_rectangle","x":.6,"y":.6,"width":4,"height":6.2,"fill":"146C69"},
            {"type":"text","x":.9,"y":1.3,"width":3.4,"height":2,"text":"A clear product story","font_size":32,"bold":True,"color":"FFFFFF"},
            {"type":"text","x":5.2,"y":1.4,"width":7.2,"height":1.3,"text":"Show the outcome","font_size":36,"bold":True},
            {"type":"text","x":5.2,"y":3,"width":7.2,"height":2.8,"text":"Describe the problem, the useful change and the evidence. Replace this text, add selected images, and keep every element editable.","font_size":24}]}]},
}


def templates():
    return [{"id": key, "name": value["name"], "format": value["format"]} for key, value in TEMPLATES.items()]


def template(ident):
    if not isinstance(ident, str) or ident not in TEMPLATES:
        raise ArtifactError("Choose an available artifact template.")
    spec = deepcopy(TEMPLATES[ident])
    del spec["name"]
    return validate(spec)


def _value(value):
    if isinstance(value, dict):
        value = value.get("formula", value.get("value"))
    return escape("" if value is None else str(value))


def _table(headers, rows, limit=100):
    return ('<div class="table-scroll"><table><thead><tr>' + ''.join('<th>'+_value(v)+'</th>' for v in headers)
            + '</tr></thead><tbody>' + ''.join('<tr>'+''.join('<td>'+_value(v)+'</td>' for v in row)+'</tr>' for row in rows[:limit])
            + '</tbody></table></div>' + ('<p class="caption">Preview limited to '+str(limit)+' rows. The export includes all validated rows.</p>' if len(rows)>limit else ''))


def _image_preview(block, assets):
    caption = escape(block.get("caption", ""))
    index = block["attachment"]
    if assets is not None and 0 <= index < len(assets):
        return '<figure><img alt="'+caption+'" src="'+escape(assets[index], quote=True)+'" style="max-width:100%;max-height:320px;object-fit:contain"><figcaption>'+caption+'</figcaption></figure>'
    return '<p class="caption">Selected image '+str(index+1)+': '+caption+'</p>'


def _blocks(blocks, assets=None):
    output = []
    for block in blocks:
        kind = block["type"]
        if kind == "heading":
            level = block.get("level", 1)+1
            output.append('<h'+str(level)+'>'+escape(block["text"])+'</h'+str(level)+'>')
        elif kind in {"paragraph","quote"}:
            output.append('<p>'+escape(block["text"]).replace('\n','<br>')+'</p>')
        elif kind in {"bullets","numbered"}:
            tag="ol" if kind=="numbered" else "ul"
            output.append('<'+tag+'>'+''.join('<li>'+escape(item)+'</li>' for item in block["items"])+ '</'+tag+'>')
        elif kind=="page_break":
            output.append('<hr><p class="caption">Page break</p>')
        elif kind == "table":
            output.append(_table(block["headers"], block["rows"]))
        elif kind == "image":
            output.append(_image_preview(block, assets))
    return ''.join(output)


def preview(spec, *, calculate=False, assets=None):
    """Escaped content preview; optional bounded Space-only arithmetic."""
    spec = validate(spec)
    if assets is not None:
        from space_assets import checked_assets
        assets = checked_assets(assets)
    kind = spec["format"]
    output = ['<section class="artifact-preview"><h3>'+escape(spec["title"])+'</h3>']
    if kind in {"txt", "md", "docx", "pdf"}:
        if spec["body"] or "blocks" not in spec:
            output.append('<pre class="artifact-prose">'+escape(spec["body"])+'</pre>')
        if "blocks" in spec:
            output.append(_blocks(spec["blocks"], assets))
    elif kind == "xlsx":
        if calculate:
            from space_formula_preview import calculated_rows
            sheets = calculated_rows(spec)
        else:
            sheets = spec.get("sheets", [{"name": spec["title"], "rows": spec.get("rows", [])}])
        for sheet in sheets:
            rows = sheet["rows"]
            output.append('<h4>'+escape(sheet["name"])+'</h4>')
            if rows:
                output.append(_table(rows[0], rows[1:]))
        if calculate:
            output.append('<p class="caption">Local calculation of a bounded numeric formula subset in dependency order, including forward and cross-sheet references. Unsupported or invalid results are marked not calculated. Exported formulas remain unchanged; verify in your spreadsheet application.</p>')
        else:
            output.append('<p class="caption">Formula expressions are shown here. Your spreadsheet application calculates the exported workbook.</p>')
    elif kind == "pptx":
        for index, slide in enumerate(spec["slides"], 1):
            output.append('<article class="slide-preview"><span class="caption">Slide '+str(index)+'</span><h3>'+escape(slide["title"])+'</h3>')
            layout = slide["layout"]
            if layout=="custom":
                for element in slide["elements"]:
                    label=element["text"] if element["type"]=="text" else "Selected image "+str(element["attachment"]+1) if element["type"]=="image" else element["shape"]
                    output.append('<p>'+escape(label)+' <span class="caption">('+str(element["x"])+', '+str(element["y"])+') · '+str(element["width"])+' × '+str(element["height"])+' in</span></p>')
                    if element["type"] == "image" and assets is not None:
                        output.append(_image_preview(element, assets))
            elif layout in {"title", "section"}:
                output.append('<p>'+escape(slide["subtitle"])+'</p>')
            elif layout == "bullets":
                output.append(_blocks([{"type": "bullets", "items": slide["bullets"]}]))
            elif layout == "two_column":
                output.append('<div class="preview-columns">'+''.join('<div>'+_blocks([{"type":"bullets","items":slide[key]}])+'</div>' for key in ("left","right"))+'</div>')
            elif layout == "dashboard":
                output.append(_table(["Metric","Value","Detail"],[[m["label"],m["value"],m["detail"]] for m in slide["metrics"]]))
                if slide["insight"]:output.append('<p>'+escape(slide["insight"])+'</p>')
            elif layout == "table":
                output.append(_table(slide["headers"], slide["rows"]))
            elif layout == "chart":
                chart = slide["chart"]
                output.append(_table(["Category"]+[s["name"] for s in chart["series"]], [[label]+[s["values"][i] for s in chart["series"]] for i,label in enumerate(chart["labels"])]))
            elif layout == "image":
                output.append(_blocks([{"type":"image", **slide}], assets))
            if slide.get("notes"):
                output.append('<details><summary>Speaker notes</summary><p>'+escape(slide["notes"])+'</p></details>')
            output.append('</article>')
    output.append('<p class="caption">Content preview; exported pagination, charts and slide styling may differ.</p></section>')
    return ''.join(output)
