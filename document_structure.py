"""Bounded structural Office edits with exact source guards and review receipts."""
import re

from artifacts import ArtifactError, clean
from artifact_schema import document_blocks, plain, NUMBER_FORMATS


def validate_operation(fmt, change):
    op = change.get("operation")
    if fmt == "docx" and op == "replace_phrase":
        if (set(change) != {"operation","paragraph","expected","replacement"}
                or type(change["paragraph"]) is not int or not 1 <= change["paragraph"] <= 5000):
            raise ArtifactError("Select one paragraph and an exact phrase.")
        expected = clean(change["expected"], 4000)
        replacement = clean(change["replacement"], 4000)
        if (not expected.strip() or expected != change["expected"] or replacement != change["replacement"]
                or any(ch in expected+replacement for ch in "\n\r\t")):
            raise ArtifactError("Use an exact nonempty phrase and single-line text.")
        return dict(change)
    if fmt == "pptx" and op == "distribute_text":
        if (set(change) != {"operation","slide","expected_title","texts","axis"}
                or change["axis"] not in ("horizontal","vertical")):
            raise ArtifactError("Choose horizontal or vertical distribution.")
        alignment = {k:v for k,v in change.items() if k not in ("operation","axis")}
        checked = validate_operation("pptx", {**alignment,"operation":"align_text","edge":"left"})
        if len(checked["texts"]) < 3:
            raise ArtifactError("Choose at least three different boxes.")
        return {**change,"texts":checked["texts"],"expected_title":checked["expected_title"]}
    if fmt == "docx" and op == "replace_run":
        if (set(change) != {"operation","paragraph","run","expected","replacement"}
                or any(type(change[k]) is not int or not 1<=change[k]<=5000 for k in ("paragraph","run"))):
            raise ArtifactError("Choose a paragraph and run by one-based index and exact text.")
        return {**change,"expected":clean(change["expected"],4000),"replacement":clean(change["replacement"],4000)}
    if fmt == "pptx" and op == "align_text":
        if (set(change) != {"operation","slide","expected_title","texts","edge"}
                or change["edge"] not in ("left","right","top","bottom")
                or not isinstance(change["texts"],list) or not 2 <= len(change["texts"]) <= 12
                or type(change["slide"]) is not int or not 1 <= change["slide"] <= 100):
            raise ArtifactError("Choose 2–12 text boxes and a common edge.")
        texts=[clean(v,4000) for v in change["texts"]]
        if len(set(texts)) != len(texts) or any(not s.strip() for s in texts):
            raise ArtifactError("Use distinct exact text labels.")
        return {**change,"texts":texts,"expected_title":clean(change["expected_title"],4000)}
    if fmt == "xlsx" and op == "data_bar":
        from artifact_design import color
        if set(change) != {"operation","sheet","range","color"}:
            raise ArtifactError("Select a numeric range and a bar color.")
        region = validate_operation("xlsx", {"operation":"format_range","sheet":change["sheet"],
            "range":change["range"],"number_format":"0.00","bold":False})
        return {**change,"sheet":region["sheet"],"color":color(change["color"])}
    if fmt == "docx" and op == "table_cell":
        if (set(change) != {"operation", "table", "row", "column", "expected", "replacement"}
                or any(type(change[k]) is not int or not 1 <= change[k] <= limit
                       for k, limit in (("table", 100), ("row", 2000), ("column", 50)))):
            raise ArtifactError("Supply one-based table, row and column with exact current and replacement text.")
        return {**change, "expected": clean(change["expected"], 4000), "replacement": clean(change["replacement"], 4000)}
    if fmt == "pptx" and op == "position_text":
        if (set(change) != {"operation", "slide", "expected_title", "text", "box"}
                or type(change["slide"]) is not int or not 1 <= change["slide"] <= 100
                or not isinstance(change["box"], list) or len(change["box"]) != 4
                or any(type(n) not in (int, float) or not 0 <= n <= 100 for n in change["box"])):
            raise ArtifactError("Choose one slide and a [left, top, width, height] box in slide percentages.")
        x, y, width, height = change["box"]
        if width < 3 or height < 3 or x + width > 100 or y + height > 100:
            raise ArtifactError("Keep the entire text box within the slide.")
        return {**change, "expected_title": clean(change["expected_title"], 4000), "text": clean(change["text"], 4000)}
    if fmt=="xlsx" and op=="worksheet_layout":
        from artifact_design import sheet_layout
        if set(change)!={"operation","sheet","columns","layout"} or type(change["columns"]) is not int or not 1<=change["columns"]<=50:
            raise ArtifactError("Worksheet layout needs the exact current column count and a layout.")
        return {**change,"sheet":clean(change["sheet"],31),"layout":sheet_layout(change["layout"],change["columns"])}
    if fmt in {"docx","pptx"} and op=="format_text":
        from artifact_design import number,color,FONTS
        expected={"operation","text","expected_occurrences","font","font_size","bold","italic","color","align"} | ({"slide","expected_title"} if fmt=="pptx" else set())
        if set(change)!=expected or type(change["expected_occurrences"]) is not int or not 1<=change["expected_occurrences"]<=100 or change["font"] not in FONTS or type(change["bold"]) is not bool or type(change["italic"]) is not bool or change["align"] not in {"left","center","right","justify"}:
            raise ArtifactError("Text formatting needs exact text, occurrence count and supported style values.")
        result={**change,"text":clean(change["text"],6000),"font_size":number(change["font_size"],8,72,"Text size"),"color":color(change["color"])}
        if fmt=="pptx":
            if type(change["slide"]) is not int or not 1<=change["slide"]<=100:
                raise ArtifactError("Choose an existing slide.")
            result["expected_title"]=clean(change["expected_title"],4000)
        return result
    if fmt == "docx" and op in {"append_blocks", "insert_blocks"}:
        expected = {"operation","blocks"} | ({"after_text"} if op=="insert_blocks" else set())
        if set(change)!=expected:
            raise ArtifactError("Document insertion needs blocks and an exact anchor when inserting.")
        blocks=document_blocks(change["blocks"])
        if not 1<=len(blocks)<=30 or any(block["type"]=="image" for block in blocks):
            raise ArtifactError("Insert 1–30 text, heading, bullet or table blocks.")
        return {"operation":op,"blocks":blocks,**({"after_text":clean(change["after_text"],4000)} if op=="insert_blocks" else {})}
    if fmt=="docx" and op=="paragraph_style":
        if set(change)!={"operation","text","style","expected_occurrences"} or change["style"] not in {"Normal","Title","Subtitle","Heading 1","Heading 2","Heading 3","List Bullet","List Number"}:
            raise ArtifactError("Choose an ordinary paragraph style and exact text.")
        count=change["expected_occurrences"]
        if type(count) is not int or not 1<=count<=100:
            raise ArtifactError("Choose 1–100 exact paragraph occurrences.")
        return {**change,"text":clean(change["text"],4000)}
    if fmt=="pptx" and op=="reorder_slides":
        order=change.get("order")
        if set(change)!={"operation","order"} or not isinstance(order,list) or not 1<=len(order)<=100 or any(type(n) is not int for n in order) or sorted(order)!=list(range(1,len(order)+1)):
            raise ArtifactError("Slide order must list every current slide number exactly once.")
        return {"operation":op,"order":list(order)}
    if fmt=="pptx" and op in {"slide_notes","delete_slide"}:
        required={"operation","slide","expected_title"} | ({"text"} if op=="slide_notes" else set())
        if set(change)!=required or type(change["slide"]) is not int or not 1<=change["slide"]<=100:
            raise ArtifactError("Choose an existing slide and its exact title.")
        return {**change,"expected_title":clean(change["expected_title"],4000),**({"text":clean(change["text"],8000)} if op=="slide_notes" else {})}
    if fmt=="pptx" and op=="append_slide":
        if set(change)!={"operation","title","bullets","notes"} or not isinstance(change["bullets"],list) or len(change["bullets"])>8:
            raise ArtifactError("Append a title, up to eight bullets and speaker notes.")
        return {"operation":op,"title":clean(change["title"],180),"bullets":[clean(v,450) for v in change["bullets"]],"notes":clean(change["notes"],8000)}
    if fmt=="xlsx" and op in {"add_sheet","append_rows"}:
        required={"operation","sheet","rows"} | ({"expected_rows"} if op=="append_rows" else set())
        if set(change)!=required:
            raise ArtifactError("Worksheet operations need a name, literal rows and the current row count for appends.")
        name=clean(change["sheet"],31)
        if not name.strip() or re.search(r"[\[\]:*?/\\'\x00-\x1f]",name):
            raise ArtifactError("Choose an ordinary worksheet name.")
        rows=change["rows"]
        if not isinstance(rows,list) or not 1<=len(rows)<=1000 or not all(isinstance(row,list) and 1<=len(row)<=50 for row in rows) or len({len(row) for row in rows})!=1:
            raise ArtifactError("Append 1–1,000 rectangular rows with up to 50 columns.")
        if op=="append_rows" and (type(change["expected_rows"]) is not int or not 0<=change["expected_rows"]<=2000):
            raise ArtifactError("Supply the worksheet's current row count.")
        return {**change,"sheet":name,"rows":[[plain(value,2000) for value in row] for row in rows]}
    if fmt == "xlsx" and op == "color_scale":
        from artifact_design import color
        if set(change) != {"operation", "sheet", "range", "low", "high"}:
            raise ArtifactError("Select a range and low and high colors.")
        region = validate_operation("xlsx", {"operation": "format_range", "sheet": change["sheet"],
            "range": change["range"], "number_format": "0.00", "bold": False})
        return {**change, "sheet": region["sheet"], "low": color(change["low"]), "high": color(change["high"])}
    if fmt=="xlsx" and op=="format_range":
        if set(change)!={"operation","sheet","range","number_format","bold"} or change["number_format"] not in NUMBER_FORMATS or type(change["bold"]) is not bool:
            raise ArtifactError("Choose a bounded cell range, supported number format and bold setting.")
        if not isinstance(change["range"],str) or not re.fullmatch(r"[A-Z]{1,2}[1-9][0-9]{0,3}:[A-Z]{1,2}[1-9][0-9]{0,3}",change["range"]):
            raise ArtifactError("Use an explicit rectangular cell range.")
        from openpyxl.utils.cell import range_boundaries
        c1,r1,c2,r2=range_boundaries(change["range"])
        if not 1<=c1<=c2<=50 or not 1<=r1<=r2<=2000 or (c2-c1+1)*(r2-r1+1)>10000:
            raise ArtifactError("Formatting is limited to 10,000 cells within 2,000 rows and 50 columns.")
        return {**change,"sheet":clean(change["sheet"],31)}
    raise ArtifactError("Unsupported structural edit operation for this format.")


def _docx_blocks(document,blocks,after=None):
    for block in blocks:
        kind=block["type"]
        nodes=[]
        if kind in {"paragraph","heading","quote"}:
            item=document.add_paragraph(block["text"],style="Heading "+str(block.get("level",1)) if kind=="heading" else "Quote" if kind=="quote" else None)
            from docx.enum.text import WD_ALIGN_PARAGRAPH
            item.alignment={"left":WD_ALIGN_PARAGRAPH.LEFT,"center":WD_ALIGN_PARAGRAPH.CENTER,"right":WD_ALIGN_PARAGRAPH.RIGHT,"justify":WD_ALIGN_PARAGRAPH.JUSTIFY}[block.get("align","left")]
            for run in item.runs:
                run.bold=block.get("bold",False);run.italic=block.get("italic",kind=="quote")
            nodes.append(item._p)
        elif kind in {"bullets","numbered"}:
            for item in block["items"]:
                nodes.append(document.add_paragraph(item,style="List Bullet" if kind=="bullets" else "List Number")._p)
        elif kind=="page_break":
            nodes.append(document.add_page_break()._p)
        else:
            table=document.add_table(rows=1,cols=len(block["headers"]))
            table.style="Table Grid"
            for cell,value in zip(table.rows[0].cells,block["headers"]):
                cell.text=str(value)
            for values in block["rows"]:
                for cell,value in zip(table.add_row().cells,values):
                    cell.text="" if value is None else str(value)
            nodes.append(table._tbl)
        if after is not None:
            for node in nodes:
                after.addnext(node)
                after=node


def _slide_title(slide):
    if slide.shapes.title is not None:
        return slide.shapes.title.text
    return next((shape.text for shape in slide.shapes if shape.has_text_frame and shape.text.strip()),"")


def apply_operation(document,fmt,change):
    op=change["operation"]
    if fmt=="docx":
        if op == "replace_phrase":
            from docx.oxml.ns import qn
            try:
                paragraph = document.paragraphs[change["paragraph"]-1]
            except IndexError:
                raise ArtifactError("Paragraph is missing.") from None
            runs = paragraph.runs
            if (any(child.tag not in (qn("w:pPr"),qn("w:r")) for child in paragraph._p)
                    or any(child.tag not in (qn("w:t"),qn("w:rPr")) for run in runs for child in run._r)):
                raise ArtifactError("Select ordinary text without fields, links, or embedded objects.")
            expected, text = change["expected"], paragraph.text
            start = text.find(expected)
            if start < 0 or text.find(expected,start+1) >= 0:
                raise ArtifactError("Choose one unambiguous occurrence in the selected paragraph.")
            end, offset = start+len(expected), 0
            for run in runs:
                before = run.text
                finish = offset + len(before)
                if offset < end and finish > start:
                    prefix = before[:max(0,start-offset)]
                    replacement = change["replacement"] if offset <= start else ""
                    run.text = prefix + replacement + before[end-offset:]
                offset = finish
            return {**change,"before":text[max(0,start-120):end+120],
                    "after":paragraph.text[max(0,start-120):start+len(change["replacement"])+120]}
        if op == "replace_run":
            from docx.oxml.ns import qn
            try:
                run = document.paragraphs[change["paragraph"]-1].runs[change["run"]-1]
            except IndexError:
                raise ArtifactError("Paragraph or run is missing.") from None
            if run.text != change["expected"] or any(node.tag not in (qn("w:t"),qn("w:rPr")) for node in run._r):
                raise ArtifactError("Select a simple text run with the exact current wording.")
            run.text = change["replacement"]
            return dict(change)
        if op == "table_cell":
            from docx.oxml.ns import qn
            try:
                table = document.tables[change["table"] - 1]
                row = table.rows[change["row"] - 1]
                if len(row.cells) != len(table.columns):
                    raise ArtifactError("This row has an irregular layout.")
                cell = row.cells[change["column"] - 1]
            except IndexError:
                raise ArtifactError("The target table cell does not exist.") from None
            if (len(cell.paragraphs) != 1 or cell.tables or cell.text != change["expected"]
                    or cell._tc.xpath("./w:tcPr/w:vMerge|./w:tcPr/w:gridSpan")
                    or len(cell.paragraphs[0].runs) != 1):
                raise ArtifactError("Select a simple unmerged table cell with exact text in one run.")
            paragraph = cell.paragraphs[0]
            run = paragraph.runs[0]
            if (run.text != cell.text or any(child.tag not in (qn("w:r"), qn("w:pPr")) for child in paragraph._p)
                    or any(child.tag not in (qn("w:rPr"), qn("w:t")) for child in run._r)):
                raise ArtifactError("Complex table cell content needs manual review.")
            run.text = change["replacement"]
            return dict(change)
        if op in {"append_blocks","insert_blocks"}:
            after=None
            if op=="insert_blocks":
                matches=[paragraph for paragraph in document.paragraphs if paragraph.text==change["after_text"]]
                if len(matches)!=1:
                    raise ArtifactError("Insertion anchor must match one exact top-level paragraph.")
                after=matches[0]._p
            _docx_blocks(document,change["blocks"],after)
            return {"operation":op,"blocks_inserted":len(change["blocks"]),**({"after_text":change["after_text"]} if after is not None else {})}
        matches=[p for p in document.paragraphs if p.text==change["text"]]
        if len(matches)!=change["expected_occurrences"]:
            raise ArtifactError("Paragraph style occurrence count differs from the proposal.")
        for paragraph in matches:
            if op=="format_text":
                from docx.shared import Pt,RGBColor
                from docx.enum.text import WD_ALIGN_PARAGRAPH
                paragraph.alignment={"left":WD_ALIGN_PARAGRAPH.LEFT,"center":WD_ALIGN_PARAGRAPH.CENTER,"right":WD_ALIGN_PARAGRAPH.RIGHT,"justify":WD_ALIGN_PARAGRAPH.JUSTIFY}[change["align"]]
                for run in paragraph.runs:
                    run.font.name=change["font"];run.font.size=Pt(change["font_size"]);run.bold=change["bold"];run.italic=change["italic"];run.font.color.rgb=RGBColor.from_string(change["color"])
            else:
                paragraph.style=change["style"]
        return {**change,"paragraphs_changed":len(matches)}
    if fmt=="xlsx":
        if op=="add_sheet":
            if change["sheet"].casefold() in {name.casefold() for name in document.sheetnames} or len(document.worksheets)>=30:
                raise ArtifactError("Choose a new worksheet name within the thirty-sheet edit limit.")
            sheet=document.create_sheet(change["sheet"])
        else:
            if change["sheet"] not in document.sheetnames:
                raise ArtifactError("The requested worksheet does not exist.")
            sheet=document[change["sheet"]]
        if op == "data_bar":
            from openpyxl.formatting.rule import DataBarRule
            if any(type(cell.value) not in (int,float) for row in sheet[change["range"]] for cell in row):
                raise ArtifactError("Data bars require a populated numeric range.")
            sheet.conditional_formatting.add(change["range"],DataBarRule(
                start_type="min",end_type="max",color="FF"+change["color"],showValue=True))
            return dict(change)
        if op == "color_scale":
            from openpyxl.formatting.rule import ColorScaleRule
            if any(type(cell.value) not in (int, float) for row in sheet[change["range"]] for cell in row):
                raise ArtifactError("Color scale needs a populated numeric range.")
            sheet.conditional_formatting.add(change["range"], ColorScaleRule(
                start_type="min", start_color="FF" + change["low"], end_type="max", end_color="FF" + change["high"]))
            return dict(change)
        if op=="worksheet_layout":
            if sheet.max_column!=change["columns"]:
                raise ArtifactError("Worksheet column count differs from the proposal.")
            from openpyxl.utils import get_column_letter
            layout=change["layout"]
            for index,width in enumerate(layout.get("column_widths",[]),1):sheet.column_dimensions[get_column_letter(index)].width=width
            if "freeze_panes" in layout:sheet.freeze_panes=layout["freeze_panes"]
            if "autofilter" in layout:sheet.auto_filter.ref=sheet.dimensions if layout["autofilter"] else None
            if "orientation" in layout:sheet.page_setup.orientation=layout["orientation"]
            if "tab_color" in layout:sheet.sheet_properties.tabColor=layout["tab_color"]
            return dict(change)
        if op in {"add_sheet","append_rows"}:
            current=0 if sheet.max_row==1 and sheet.max_column==1 and sheet["A1"].value is None else sheet.max_row
            if op=="append_rows" and current!=change["expected_rows"]:
                raise ArtifactError("Worksheet row count changed. Review the source again.")
            if current+len(change["rows"])>2000:
                raise ArtifactError("The edited worksheet would exceed 2,000 rows.")
            for values in change["rows"]:
                current+=1
                for column,value in enumerate(values,1):
                    cell=sheet.cell(current,column,value)
                    if isinstance(value,str):
                        cell.data_type="s"
            return {"operation":op,"sheet":sheet.title,"rows_added":len(change["rows"])}
        from copy import copy
        for row in sheet[change["range"]]:
            for cell in row:
                cell.number_format=change["number_format"]
                font=copy(cell.font)
                font.bold=change["bold"]
                cell.font=font
        return dict(change)
    if op=="reorder_slides":
        slides=list(document.slides._sldIdLst)
        if len(slides)!=len(change["order"]):
            raise ArtifactError("Presentation slide count differs from the reviewed order.")
        for slide in slides:
            document.slides._sldIdLst.remove(slide)
        for index in change["order"]:
            document.slides._sldIdLst.append(slides[index-1])
        return dict(change)
    if op=="append_slide":
        from pptx.util import Pt
        if len(document.slides)>=100:
            raise ArtifactError("Presentation would exceed 100 slides.")
        # Use a blank layout, preserving the original deck's dimensions/theme.
        layout=next((layout for layout in document.slide_layouts if not layout.placeholders),document.slide_layouts[-1])
        slide=document.slides.add_slide(layout)
        for shape in list(slide.shapes):
            if shape.is_placeholder:
                shape._element.getparent().remove(shape._element)
        width,height=document.slide_width,document.slide_height
        title=slide.shapes.add_textbox(int(width*.06),int(height*.06),int(width*.88),int(height*.2))
        title.text=change["title"]
        title.text_frame.paragraphs[0].font.size=Pt(30)
        body=slide.shapes.add_textbox(int(width*.08),int(height*.3),int(width*.84),int(height*.6))
        body.text_frame.word_wrap=True
        for index,value in enumerate(change["bullets"]):
            paragraph=body.text_frame.paragraphs[0] if index==0 else body.text_frame.add_paragraph()
            paragraph.text="• "+value
            paragraph.font.size=Pt(20)
        slide.notes_slide.notes_text_frame.text=change["notes"]
        return {"operation":op,"slide":len(document.slides),"title":change["title"]}
    if change["slide"]>len(document.slides):
        raise ArtifactError("The requested slide does not exist.")
    slide=document.slides[change["slide"]-1]
    if _slide_title(slide)!=change["expected_title"]:
        raise ArtifactError("The slide title differs from the proposal. Review the source again.")
    if op == "distribute_text":
        axis, size, limit = (("left","width",document.slide_width) if change["axis"] == "horizontal"
                             else ("top","height",document.slide_height))
        boxes = []
        for text in change["texts"]:
            matches = [s for s in slide.shapes if s.has_text_frame and s.text == text]
            if len(matches) != 1 or matches[0].rotation:
                raise ArtifactError("Use unique labels on unrotated text boxes.")
            boxes.append(matches[0])
        boxes.sort(key=lambda box: getattr(box,axis))
        start = getattr(boxes[0],axis)
        stop = getattr(boxes[-1],axis) + getattr(boxes[-1],size)
        free = stop-start-sum(getattr(box,size) for box in boxes)
        if free < 0 or start < 0 or stop > limit:
            raise ArtifactError("The selected boxes need more space between the outer edges.")
        occupied = 0
        for index,box in enumerate(boxes):
            setattr(box,axis,start+occupied+round(index*free/(len(boxes)-1)))
            occupied += getattr(box,size)
        return dict(change)
    if op == "align_text":
        edge = change["edge"]
        axis, size, limit = (("left","width",document.slide_width) if edge in ("left","right")
                             else ("top","height",document.slide_height))
        boxes = []
        for text in change["texts"]:
            matches = [s for s in slide.shapes if s.has_text_frame and s.text == text]
            if len(matches)!=1 or matches[0].rotation:
                raise ArtifactError("Each text box must be unique and unrotated.")
            boxes.append(matches[0])
        far = edge in ("right","bottom")
        target = getattr(boxes[0],axis) + (getattr(boxes[0],size) if far else 0)
        positions = [target - (getattr(box,size) if far else 0) for box in boxes]
        if any(pos<0 or pos+getattr(box,size)>limit for pos,box in zip(positions,boxes)):
            raise ArtifactError("Alignment would move text off the slide.")
        for box,pos in zip(boxes,positions):
            setattr(box,axis,pos)
        return dict(change)
    if op == "position_text":
        matches = [s for s in slide.shapes if s.has_text_frame and s.text == change["text"]]
        if len(matches) != 1 or matches[0].rotation:
            raise ArtifactError("Choose one unrotated text box with unique exact text.")
        shape = matches[0]
        shape.left, shape.top, shape.width, shape.height = (
            round(size * n / 100) for size, n in zip(
                [document.slide_width, document.slide_height] * 2, change["box"]))
        return dict(change)
    if op=="format_text":
        from pptx.util import Pt
        from pptx.dml.color import RGBColor
        from pptx.enum.text import PP_ALIGN
        paragraphs=[p for shape in slide.shapes if shape.has_text_frame for p in shape.text_frame.paragraphs if p.text==change["text"]]
        if len(paragraphs)!=change["expected_occurrences"]:
            raise ArtifactError("Slide text occurrence count differs from the proposal.")
        for paragraph in paragraphs:
            paragraph.alignment={"left":PP_ALIGN.LEFT,"center":PP_ALIGN.CENTER,"right":PP_ALIGN.RIGHT,"justify":PP_ALIGN.JUSTIFY}[change["align"]]
            for font in [paragraph.font,*[run.font for run in paragraph.runs]]:
                font.name=change["font"];font.size=Pt(change["font_size"]);font.bold=change["bold"];font.italic=change["italic"];font.color.rgb=RGBColor.from_string(change["color"])
        return {**change,"paragraphs_changed":len(paragraphs)}
    if op=="slide_notes":
        before=slide.notes_slide.notes_text_frame.text
        slide.notes_slide.notes_text_frame.text=change["text"]
        return {**change,"before":before}
    if len(document.slides)<=1:
        raise ArtifactError("Keep at least one slide in the presentation.")
    slide_id=document.slides._sldIdLst[change["slide"]-1]
    document.part.drop_rel(slide_id.rId)
    document.slides._sldIdLst.remove(slide_id)
    return dict(change)
