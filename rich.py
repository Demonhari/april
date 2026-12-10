"""Validate model-authored data blocks and render only fixed safe components."""
import json
import math
import re
import xml.etree.ElementTree as ET
from html import escape
from artifacts import validate,ArtifactError
from git_changes import validate_change,ChangeError
from reviewed_actions import validate_action, action_label, ActionError
from document_edits import validate_edit
from artifact_design import GUIDANCE as ARTIFACT_DESIGN_GUIDANCE
from information_components import GUIDANCE as INFORMATION_GUIDANCE
from scenario_components import GUIDANCE as SCENARIO_GUIDANCE
from scientific_components import GUIDANCE as SCIENTIFIC_GUIDANCE
from rich_data import GUIDANCE as DATA_GUIDANCE

BLOCK_GUIDANCE=(
    "\nFor a source comparison use an april-evidence JSON fence with title and claims:[{claim,status,assessment,sources:[{title,url,note}]}]. "
    "Status is supported, conflicting or uncertain; supported/conflicting assessments need actual cited source links, conflicting needs at least two distinct sources, and missing evidence is uncertain. "
    "These are your assessments, not independently verified verdicts. Cite only evidence actually read and make disagreement and missing dates explicit in assessment. "
    "Evidence claims also accept counterevidence and next_check text. Sources may include stance supports/challenges/context and actual checked_at/published_at ISO timestamps with timezone. "
    "Evidence and timeline blocks may include coverage:{question,checked:[string],missing:[string],as_of,method}; checked means areas actually inspected, missing means unanswered areas or unavailable sources. Never claim exhaustive coverage without evidence. "
    "For a compact event history use april-timeline with title and events:[{when,title,detail,source:{title,url}}]; source and detail are optional, dates must come from supplied evidence. "
    "Timeline events may include end, category and status reported/planned/estimated/uncertain. The UI filters statuses and preserves your supplied order; do not present estimates as observed events. Timeline sources also accept checked_at/published_at. "
    "A source list can use april-sources with title and sources:[{title,url,note}]. Never fabricate sources or source quotations. "
    "\nFor sortable/filterable data use an april-table or april-comparison JSON fence with title, headers (strings), rows (plain values), and optional description. "
    'For a local practice quiz use april-quiz with {title,questions:[{question,options:["A","B"],answer:0,explanation}]}; answer is a zero-based option index. '
    'For structured user input use april-form with {title,fields:[{id:"topic",label:"Topic",type:"text",required:true}]}; field types are text, textarea, number, date, select and multi_select (select types need options). '
    "Forms only prepare a message for the owner's review and never submit automatically. Forms must not contain external submission URLs, scripts or credentials. "
    "Static Mermaid also supports an indented mindmap (one root, no icons/classes) and quadrantChart with points normalized to [0,1], title, x-axis/y-axis labels and quadrant-1 through quadrant-4 labels. "
    "\nWhen genuinely useful, you may emit a fenced april-chart JSON block with "
    '{"title":"Revenue","labels":["Jan","Feb"],"values":[10,20],"type":"bar"} '
    "or type line. For multiple series use series:[{name,values}] instead of values; labels are shared, and bar charts may use stacked:true. "
    "Line charts may supply x_values (one increasing finite number per label) for proportional horizontal spacing, plus x_coordinate_label to state its meaning and units. "
    "Never reorder or infer coordinates; april-data derives elapsed days only from increasing date-only YYYY-MM-DD values, without timezone conversion. "
    "Pie charts use one values list with nonnegative values. Scatter charts omit labels and use series:[{name,points:[[x,y],...]}]. "
    "Optional description, x_label and y_label explain the data. Charts support up to eight series and 250 points per series. Values must be actual supplied or calculated data, not invented. "
    "Use a fenced april-card JSON block with title and rows (array of [label,value] strings) "
    "for useful compact summaries. For editable standalone drafts use a fenced april-draft "
    'JSON block with title and body. For requested files, use a fenced april-artifact JSON block '
    'with format (docx/pdf/md/txt), title and body. DOCX/PDF can also use blocks: '
    '{type:"heading",text,level}, {type:"paragraph",text}, {type:"bullets",items}, '
    '{type:"table",headers,rows}, or {type:"image",attachment:0,caption}; image indexes refer only to explicitly selected image attachments. '
    'XLSX uses title and rectangular rows of plain values, typed {value,number_format} cells, or '
    'typed formula objects such as {formula:"=SUM(B2:B5)"}; formulas may reference cells on any sheet in this workbook; circular, external and dynamic references are rejected. '
    'For multiple worksheets use sheets:[{name,rows,charts?}] instead of rows. Each chart has type bar/line/pie/scatter, title, '
    'category_column and value_column or value_columns (1-based columns). '
    'PPTX uses title, theme light/dark and slides with title and layout: bullets (bullets), title/section (subtitle), '
    'two_column (left/right text arrays), table (headers/rows), chart (chart:{type:bar/line/pie,labels,series:[{name,values}]}), '
    'or image (attachment,caption); notes are optional. '
    'For a requested edit to an existing Office file, use april-file-edit JSON with format docx/xlsx/pptx, title, source_name, changes. '
    'DOCX/PPTX changes are {find,replace,expected_occurrences}; XLSX changes are {sheet,cell,value,expected_value?} with literal values. '
    'The owner selects the original, reviews the exact changes and saves an edited copy; never claim the source was changed. Only emit these blocks when '
    "helpful or requested. Files are created only after the owner chooses Save; do not claim a "
    "file was saved before that. Use $...$ or $...$ for equations. "
    "For an interactive calculator use an april-calculator JSON block with expression. "
    "For a reminder request use an april-reminder JSON block with title and when (RFC3339 including time zone). "
    "Reminders require owner approval and are visible only while APRIL is open. "
    "For a user-requested actionable checklist use an april-checklist JSON block with title and items (array of strings). "
    "Do not output executable HTML."
)+"\n"+ARTIFACT_DESIGN_GUIDANCE+"\n"+INFORMATION_GUIDANCE+"\n"+SCENARIO_GUIDANCE+"\n"+SCIENTIFIC_GUIDANCE+"\n"+DATA_GUIDANCE
def _payload(value):
    return escape(json.dumps(value,ensure_ascii=True,separators=(",",":")),quote=True)

def _chart(data):
    from chart_render import render_chart
    try:
        return render_chart(data)
    except (ArtifactError, ValueError, TypeError, OverflowError):
        return None

def render_block(kind,source):
    if len(source)>220000:
        return None
    try:
        data=json.loads(source)
        if kind=="april-data":
            from rich_data import render_data
            return render_data(data)
        if kind=="april-map":
            from scientific_components import render_map
            return render_map(data)
        if kind=="april-plot3d":
            from scientific_components import render_plot3d
            return render_plot3d(data)
        if kind=="april-scenario":
            from scenario_components import render_scenario
            return render_scenario(data)
        if kind=="april-layout":
            from scenario_components import render_layout
            return render_layout(data,render_block)
        if kind in {"april-sources", "april-evidence", "april-timeline"}:
            from source_components import render
            return render(kind, data)
        if kind in {"april-places", "april-products", "april-images", "april-weather", "april-market", "april-sports", "april-hourly", "april-rates", "april-standings", "april-route"}:
            from information_components import render
            return render(kind, data)
        if kind in {"april-table", "april-comparison", "april-quiz", "april-form"}:
            from rich_components import render
            return render(kind, data)
        if kind=="april-chart":
            return _chart(data)
        if kind=="april-card":
            if not isinstance(data,dict) or set(data)!={"title","rows"} or not isinstance(data["title"],str) or len(data["title"])>160 or not isinstance(data["rows"],list) or len(data["rows"])>15:
                return None
            rows=[]
            for row in data["rows"]:
                if not isinstance(row,list) or len(row)!=2 or any(not isinstance(s,str) or len(s)>600 for s in row):
                    return None
                rows.append("<div class='rich-row'><span>"+escape(row[0])+"</span><strong>"+escape(row[1])+"</strong></div>")
            return '<section class="rich-card"><strong>'+escape(data["title"])+"</strong>"+"".join(rows)+"</section>"
        if kind=="april-draft":
            if not isinstance(data,dict) or set(data)!={"title","body"} or not isinstance(data["title"],str) or len(data["title"])>180 or not isinstance(data["body"],str) or len(data["body"])>120000:
                return None
            return '<section class="rich-card draft-block"><strong>'+escape(data["title"])+'</strong><textarea class="draft-text" rows="8">'+escape(data["body"])+'</textarea><div class="rich-actions"><button class="draft-copy">Copy draft</button><button class="draft-save">Save DOCX</button></div></section>'
        if kind=="april-checklist":
            if (not isinstance(data,dict) or set(data)!={"title","items"} or not isinstance(data["title"],str)
                    or len(data["title"])>160 or not isinstance(data["items"],list) or not 1<=len(data["items"])<=30
                    or any(not isinstance(item,str) or not item.strip() or len(item)>500 for item in data["items"])):
                return None
            return '<section class="rich-card checklist-block"><strong>'+escape(data["title"])+'</strong><output class="check-progress"></output>'+''.join(
                '<label><input type="checkbox"> '+escape(item)+'</label>' for item in data["items"])+'</section>'
        if kind=="april-calculator":
            if not isinstance(data,dict) or set(data)!={"expression"} or not isinstance(data["expression"],str) or len(data["expression"])>256:
                return None
            return '<section class="rich-card calculator-block"><strong>Calculator</strong><input class="calc-expression" value="'+escape(data["expression"],quote=True)+'" maxlength="256"><button class="calc-run primary">Calculate</button><output class="calc-result"></output></section>'
        if kind=="april-reminder":
            if not isinstance(data,dict) or set(data)!={"title","when"} or not isinstance(data["title"],str) or len(data["title"])>200 or not isinstance(data["when"],str) or len(data["when"])>50:
                return None
            return '<section class="rich-card"><strong>'+escape(data["title"])+'</strong><div class="caption">'+escape(data["when"])+' · local reminder</div><button class="reminder-add primary" data-spec="'+_payload(data)+'">Add reminder</button></section>'
        if kind=="april-action":
            spec=validate_action(data)
            return '<section class="rich-card"><strong>'+escape(action_label(spec))+'</strong><div class="caption">External action proposal · not executed</div><button class="action-review primary" data-spec="'+_payload(spec)+'">Review action</button></section>'
        if kind=="april-github-edit":
            spec=validate_change(data)
            return '<section class="rich-card"><strong>Proposed GitHub changes</strong><div>'+escape(spec["repository"]+" · "+spec["branch"])+'</div><div class="caption">'+escape(str(len(spec["files"]))+" files · not yet applied")+'</div><button class="git-review primary" data-spec="'+_payload(spec)+'">Review exact diff</button></section>'
        if kind=="april-file-edit":
            spec=validate_edit(data)
            return '<section class="rich-card"><strong>'+escape(spec["title"])+'</strong><div class="caption">'+escape(spec.get("source_name",spec["format"].upper()+" original")+" · "+str(len(spec["changes"]))+" proposed edits")+'</div><button class="file-edit-review primary" data-spec="'+_payload(spec)+'">Review edited copy</button></section>'
        if kind=="april-artifact":
            spec=validate(data)
            from artifact_preview import preview
            count=(str(len(spec["sheets"]))+" sheets" if spec["format"]=="xlsx" and "sheets" in spec else
                   str(len(spec["rows"]))+" rows" if spec["format"]=="xlsx" else
                   str(len(spec["slides"]))+" slides" if spec["format"]=="pptx" else
                   str(len(spec.get("blocks",[])))+" blocks" if spec.get("blocks") else str(len(spec["body"]))+" characters")
            return '<section class="rich-card artifact-block"><strong>'+escape(spec["title"])+'</strong><div class="caption">'+escape(spec["format"].upper()+" · "+count)+'</div><details><summary>Preview contents</summary>'+preview(spec)+'</details><button class="artifact-save primary" data-spec="'+_payload(spec)+'">Save file</button></section>'
    except (ArtifactError,ChangeError,ActionError,ValueError,TypeError,OverflowError,RecursionError,KeyError):
        return None
    return None

MATH_TAGS=set("math mrow mi mn mo mtext mspace msup msub msubsup mfrac msqrt mroot munder mover munderover mtable mtr mtd mstyle mfenced mpadded mphantom menclose merror mmultiscripts mprescripts none".split())
MATH_ATTRS=set("display mathvariant stretchy fence separator lspace rspace form accent accentunder width height depth columnalign rowalign columnspacing rowspacing linethickness notation mathsize scriptlevel displaystyle".split())
def math_html(tex,options):
    if len(tex)>2000:
        return escape(tex)
    try:
        from latex2mathml.converter import convert
        xml=convert(tex,display="block" if options.get("display_mode") else "inline")
        if len(xml)>50000:
            return escape(tex)
        root=ET.fromstring(xml)
        def scrub(node):
            tag=node.tag.rsplit("}",1)[-1]
            if tag not in MATH_TAGS:
                raise ValueError("Unsupported MathML")
            attrs="".join(" "+key+'="'+escape(value,quote=True)+'"' for key,value in node.attrib.items() if key in MATH_ATTRS)
            return "<"+tag+attrs+">"+escape(node.text or "")+"".join(scrub(child)+escape(child.tail or "") for child in node)+"</"+tag+">"
        return scrub(root)
    except Exception:
        return escape(tex)

def highlighted(code,language):
    if len(code)>100000 or not re.fullmatch(r"[A-Za-z0-9_+.#-]{1,35}",language):
        return None
    try:
        from pygments import highlight
        from pygments.lexers import get_lexer_by_name
        from pygments.formatters import HtmlFormatter
        lexer=get_lexer_by_name(language)
        return '<pre><code class="language-'+escape(language,quote=True)+'">'+highlight(
            code,lexer,HtmlFormatter(nowrap=True,classprefix="hl-"))+'</code></pre>\n'
    except Exception:
        return None
