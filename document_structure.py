"""Bounded structural Office edits with exact source guards and review receipts."""
import re

from artifacts import ArtifactError, clean
from artifact_schema import document_blocks, plain, NUMBER_FORMATS


def validate_operation(fmt, change):
    op = change.get("operation")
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
        if kind in {"paragraph","heading"}:
            item=document.add_paragraph(block["text"],style="Heading "+str(block.get("level",1)) if kind=="heading" else None)
            nodes.append(item._p)
        elif kind=="bullets":
            for item in block["items"]:
                nodes.append(document.add_paragraph(item,style="List Bullet")._p)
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
