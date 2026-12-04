"""Create bounded data-only files. Only a user-selected Save dialog writes a file."""
import io
import json
import math
import os
import re
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

FORMATS={"md","txt","pdf","docx","xlsx","pptx"}
class ArtifactError(RuntimeError):
    pass

def clean(value,max_chars=120000):
    if not isinstance(value,str) or len(value)>max_chars:
        raise ArtifactError("Text exceeds the supported limit.")
    return "".join(c for c in value if c in "\t\n\r" or ord(c)>=32 and not 0xD800<=ord(c)<=0xDFFF)

def validate(spec):
    if not isinstance(spec,dict) or spec.get("format") not in FORMATS:
        raise ArtifactError("Choose a supported file format.")
    fmt=spec["format"]
    title=clean(spec.get("title","APRIL output"),180).strip() or "APRIL output"
    base={"format":fmt,"title":title}
    if fmt in {"md","txt","pdf","docx"}:
        if set(spec)-{"format","title","body"}:
            raise ArtifactError("Invalid document fields.")
        return {**base,"body":clean(spec.get("body",""))}
    if fmt=="xlsx":
        rows=spec.get("rows")
        if set(spec)-{"format","title","rows","chart"} or not isinstance(rows,list) or not 1<=len(rows)<=2000:
            raise ArtifactError("Spreadsheet needs 1–2,000 rows.")
        width=None
        output=[]
        for row in rows:
            if not isinstance(row,list) or not 1<=len(row)<=30:
                raise ArtifactError("Spreadsheet supports up to 30 columns.")
            if width is None:
                width=len(row)
            if len(row)!=width:
                raise ArtifactError("Spreadsheet rows must have equal widths.")
            cells=[]
            for cell in row:
                if isinstance(cell,str):
                    cells.append(clean(cell,500))
                elif isinstance(cell,dict) and set(cell)=={"formula"}:
                    formula=cell["formula"]
                    match=re.fullmatch(r"=(SUM|AVERAGE|MIN|MAX|COUNT)\(([A-Z]{1,2})([1-9][0-9]{0,3}):([A-Z]{1,2})([1-9][0-9]{0,3})\)",formula) if isinstance(formula,str) else None
                    if not match:
                        raise ArtifactError("Only typed same-sheet aggregate formulas are supported.")
                    from openpyxl.utils import column_index_from_string
                    c1,c2=column_index_from_string(match[2]),column_index_from_string(match[4])
                    r1,r2=int(match[3]),int(match[5])
                    if not 1<=c1<=c2<=width or not 1<=r1<=r2<=len(rows):
                        raise ArtifactError("Formula range must be inside the supplied worksheet.")
                    # Aggregate formulas may refer only to earlier rows, preventing circular
                    # dependencies, external calls, hyperlinks and arbitrary expressions.
                    if r2>=len(output)+1:
                        raise ArtifactError("Formula range must be above the formula cell.")
                    cells.append({"formula":formula})
                elif type(cell) in (int,float) and math.isfinite(cell) and abs(cell)<=1e100:
                    cells.append(cell)
                elif cell is None or isinstance(cell,bool):
                    cells.append(cell)
                else:
                    raise ArtifactError("Spreadsheet cells must be plain values.")
            output.append(cells)
        result={**base,"rows":output}
        if "chart" in spec:
            chart=spec["chart"]
            if (not isinstance(chart,dict) or set(chart)!={"type","title","category_column","value_column"}
                    or chart["type"] not in ("bar","line")
                    or type(chart["category_column"]) is not int or type(chart["value_column"]) is not int
                    or not 1<=chart["category_column"]<=width or not 1<=chart["value_column"]<=width
                    or chart["category_column"]==chart["value_column"] or not 2<=len(output)<=201):
                raise ArtifactError("Chart needs distinct columns and 1–200 data rows.")
            cat=chart["category_column"]-1
            val=chart["value_column"]-1
            if any(type(row[val]) not in (int,float) or type(row[cat]) not in (str,int,float)
                   for row in output[1:]):
                raise ArtifactError("Chart needs numeric values and plain category labels.")
            result["chart"]={**chart,"title":clean(chart["title"],160)}
        return result
    slides=spec.get("slides")
    if set(spec)-{"format","title","slides"} or not isinstance(slides,list) or not 1<=len(slides)<=30:
        raise ArtifactError("Presentation needs 1–30 slides.")
    output=[]
    for slide in slides:
        if not isinstance(slide,dict) or set(slide)!={"title","bullets"} or not isinstance(slide["bullets"],list) or len(slide["bullets"])>8:
            raise ArtifactError("Each slide needs a title and up to eight bullets.")
        output.append({"title":clean(slide["title"],180),"bullets":[clean(b,450) for b in slide["bullets"]]})
    return {**base,"slides":output}

def file_bytes(spec):
    spec=validate(spec)
    fmt=spec["format"]
    if fmt in {"txt","md"}:
        return spec["body"].encode("utf-8")
    buf=io.BytesIO()
    if fmt=="docx":
        from docx import Document
        doc=Document()
        doc.add_heading(spec["title"],0)
        for line in spec["body"].splitlines():
            if line.startswith("## "):
                doc.add_heading(line[3:],1)
            elif line.startswith("- "):
                doc.add_paragraph(line[2:],style="List Bullet")
            else:
                doc.add_paragraph(line)
        doc.save(buf)
    elif fmt=="xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
        from openpyxl.utils import get_column_letter
        book=Workbook()
        ws=book.active
        ws.title="Data"
        for i,row in enumerate(spec["rows"],1):
            for j,value in enumerate(row,1):
                cell=ws.cell(i,j,value=value["formula"] if isinstance(value,dict) else value)
                if isinstance(value,str):
                    # Raw strings cannot become formulas or external links.
                    cell.data_type="s"
                if i==1:
                    cell.font=Font(bold=True,color="FFFFFF")
                    cell.fill=PatternFill("solid",fgColor="334155")
                cell.alignment=Alignment(vertical="top",wrap_text=True)
        ws.freeze_panes="A2"
        ws.auto_filter.ref=ws.dimensions
        for i in range(1,ws.max_column+1):
            ws.column_dimensions[get_column_letter(i)].width=min(46,max(12,max(len(str(ws.cell(j,i).value or "")) for j in range(1,min(ws.max_row,100)+1))+2))
        if "chart" in spec:
            from openpyxl.chart import BarChart, LineChart, Reference
            chart_spec=spec["chart"]
            chart=BarChart() if chart_spec["type"]=="bar" else LineChart()
            chart.title=chart_spec["title"]
            chart.add_data(Reference(ws,min_col=chart_spec["value_column"],min_row=1,max_row=ws.max_row),titles_from_data=True)
            chart.set_categories(Reference(ws,min_col=chart_spec["category_column"],min_row=2,max_row=ws.max_row))
            ws.add_chart(chart,get_column_letter(ws.max_column+2)+"2")
        book.save(buf)
    elif fmt=="pptx":
        from pptx import Presentation
        from pptx.util import Pt
        deck=Presentation()
        for row in spec["slides"]:
            slide=deck.slides.add_slide(deck.slide_layouts[1])
            slide.shapes.title.text=row["title"]
            body=slide.placeholders[1].text_frame
            body.clear()
            for i,bullet in enumerate(row["bullets"]):
                p=body.paragraphs[0] if i==0 else body.add_paragraph()
                p.text=bullet
                p.font.size=Pt(20)
        deck.save(buf)
    elif fmt=="pdf":
        from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        styles=getSampleStyleSheet()
        for candidate in ("/System/Library/Fonts/Supplemental/Arial.ttf",
                          "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
            if Path(candidate).is_file():
                try:
                    pdfmetrics.registerFont(TTFont("AprilBody",candidate))
                    for key in ("BodyText","Title","Heading2"):
                        styles[key].fontName="AprilBody"
                    break
                except Exception:
                    pass
        story=[Paragraph(escape(spec["title"]),styles["Title"]),Spacer(1,12)]
        for line in spec["body"].splitlines():
            if line.startswith("## "):
                story.append(Paragraph(escape(line[3:]),styles["Heading2"]))
            elif line.strip():
                story.append(Paragraph(escape(line),styles["BodyText"]))
                story.append(Spacer(1,4))
            else:
                story.append(Spacer(1,6))
        SimpleDocTemplate(buf,pagesize=A4,title=spec["title"]).build(story)
    return buf.getvalue()

def suggested_name(spec):
    safe=re.sub(r"[^A-Za-z0-9 _.-]","_",spec["title"]).strip(" .")[:80] or "APRIL output"
    return safe+"."+spec["format"]

def write_selected(path,data,overwrite=False):
    """The caller obtains path and overwrite consent from native dialogs."""
    path=Path(path)
    if path.is_symlink():
        raise ArtifactError("Choose a regular output file, not a symbolic link.")
    if not overwrite:
        try:
            with path.open("xb") as stream:
                stream.write(data)
        except FileExistsError:
            raise ArtifactError("File already exists. Choose a new name.") from None
        return
    fd,name=tempfile.mkstemp(prefix=".april-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(data)
        os.replace(name,path)
    finally:
        if os.path.exists(name):
            os.unlink(name)
