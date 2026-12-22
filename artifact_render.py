"""Native Office/PDF renderers for validated, non-executable artifact data."""
import base64
import io
import re
from pathlib import Path
from xml.sax.saxutils import escape

from artifacts import ArtifactError


def selected_image(assets, index):
    """Use bytes from an already selected attachment; never interpret a path/URL."""
    if isinstance(assets,(list,tuple)):
        assets=[asset for asset in assets if isinstance(asset,dict) and asset.get("part",{}).get("type")=="input_image"]
    if not isinstance(assets, (list, tuple)) or type(index) is not int or not 0 <= index < len(assets):
        raise ArtifactError("Select the referenced image attachment before exporting.")
    asset = assets[index]
    part = asset.get("part", {}) if isinstance(asset, dict) else {}
    value = part.get("image_url", "")
    if part.get("type") != "input_image" or not isinstance(value, str) or not value.startswith("data:image/") or ";base64," not in value or len(value)>12*1024*1024:
        raise ArtifactError("The referenced attachment is not a supported image.")
    try:
        from PIL import Image,ImageOps
        raw = base64.b64decode(value.split(";base64,", 1)[1], validate=True)
        with Image.open(io.BytesIO(raw)) as source:
            if source.width*source.height > 12000000:
                raise ArtifactError("Image exceeds the 12 megapixel export limit.")
            source.seek(0)
            image = ImageOps.exif_transpose(source).convert("RGBA")
            image.thumbnail((2400, 2400))
            output = io.BytesIO()
            image.save(output, format="PNG")
            return output.getvalue(), image.size
    except ArtifactError:
        raise
    except Exception:
        raise ArtifactError("Could not read the selected image safely.") from None


def _blocks(spec):
    blocks = []
    for line in spec.get("body", "").splitlines():
        if line.startswith("## "):
            blocks.append({"type":"heading", "text":line[3:], "level":1})
        elif line.startswith("- "):
            blocks.append({"type":"bullets", "items":[line[2:]]})
        else:
            blocks.append({"type":"paragraph", "text":line})
    return blocks + spec.get("blocks", [])


def _cell(value):
    return "" if value is None else str(value)


def _line_width(value):
    from unicodedata import combining, east_asian_width
    return sum(2 if east_asian_width(char) in ("W", "F") else 1
               for char in value if not combining(char))


def _column_shares(rows):
    """Reserve a readable floor per column, then distribute by text pressure."""
    import math
    widths = [math.sqrt(min(80, max(4, max(_line_width(line) for value in column
                                             for line in _cell(value).split("\n")))))
              for column in zip(*rows)]
    total = sum(widths)
    return [.4 / len(widths) + .6 * width / total for width in widths]


def _display(value):
    if isinstance(value, dict):
        return _cell(value.get("value", ""))  # formula results are unknown
    return _cell(value)


def _wrapped_lines(value, width, points):
    import math
    capacity = max(1, (width - 2) * 10 / points)
    return sum(max(1, math.ceil(_line_width(line) / capacity)) for line in _display(value).split("\n"))


_MALAYALAM = re.compile(r"[\u0d00-\u0d7f][\u0d00-\u0d7f\u200c\u200d]*")
_MALAYALAM_FONTS = (
    "/System/Library/Fonts/Supplemental/Malayalam Sangam MN.ttc",
    "/System/Library/Fonts/Supplemental/Malayalam MN.ttc",
    "/Library/Fonts/NotoSansMalayalam-Regular.ttf",
    Path.home() / "Library/Fonts/NotoSansMalayalam-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansMalayalam-Regular.ttf",
)


def _pdf_markup(spec, styles):
    """Only insert fixed font tags, and only after escaping the supplied text."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont, TTFError

    needed = {ord(char) for run in _MALAYALAM.findall(str(spec)) for char in run
              if "\u0d00" <= char <= "\u0d7f"}
    if not needed:
        return escape
    for index, path in enumerate(_MALAYALAM_FONTS):
        if not Path(path).is_file():
            continue
        name = "AprilMalayalam" + str(index)
        try:
            font = TTFont(name, path)
            if not all(font.face.charToGlyph.get(code) for code in needed):
                continue
            pdfmetrics.registerFont(font)
            pdfmetrics.registerFontFamily(name, normal=name, bold=name, italic=name, boldItalic=name)
        except (OSError, ValueError, RuntimeError, TTFError):
            continue
        for style in styles.byName.values():
            style.shaping = True
        return lambda text: _MALAYALAM.sub(lambda m: f'<font name="{name}">{m[0]}</font>', escape(text))
    raise ArtifactError("No installed PDF font covers this Malayalam text. Install Noto Sans Malayalam or export a DOCX.")


def render_file(spec, assets=None):
    fmt = spec["format"]
    if fmt in ("txt", "md"):
        return spec["body"].encode("utf-8")
    buf = io.BytesIO()
    from artifact_design import DEFAULTS
    design={**DEFAULTS,**spec.get("design",{})}
    if fmt == "docx":
        from docx import Document
        from docx.shared import Inches, Pt, RGBColor
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        doc = Document()
        background=OxmlElement("w:background");background.set(qn("w:color"),design["background"])
        doc._element.insert(0,background)
        doc.styles["Normal"].font.name = design["font"]
        doc.styles["Normal"].font.size = Pt(design["body_size"])
        doc.styles["Normal"].font.color.rgb=RGBColor.from_string(design["ink"])
        section=doc.sections[0]
        width,height=(8.27,11.69) if design["page_size"]=="A4" else (8.5,11)
        if design["orientation"]=="landscape":width,height=height,width
        section.page_width=Inches(width);section.page_height=Inches(height)
        for name in ("left_margin","right_margin","top_margin","bottom_margin"):
            setattr(section,name,Inches(design["margin"]))
        section.header.paragraphs[0].text=design["header"]
        footer=section.footer.paragraphs[0];footer.text=design["footer"]
        if design["page_numbers"]:
            run=footer.add_run(" · " if design["footer"] else "")
            field=OxmlElement("w:fldSimple");field.set(qn("w:instr"),"PAGE");run._r.addnext(field)
        for name in ("Title","Heading 1","Heading 2","Heading 3"):
            doc.styles[name].font.color.rgb=RGBColor.from_string(design["accent"])
            doc.styles[name].font.name=design["font"]
        doc.styles["Normal"].paragraph_format.widow_control = True
        doc.add_heading(spec["title"], 0).paragraph_format.keep_with_next = True
        for block in _blocks(spec):
            kind = block["type"]
            if kind == "heading":
                doc.add_heading(block["text"], block["level"]).paragraph_format.keep_with_next = True
            elif kind in {"paragraph","quote"}:
                paragraph=doc.add_paragraph(block["text"],style="Quote" if kind=="quote" else None)
                paragraph.alignment={"left":WD_ALIGN_PARAGRAPH.LEFT,"center":WD_ALIGN_PARAGRAPH.CENTER,"right":WD_ALIGN_PARAGRAPH.RIGHT,"justify":WD_ALIGN_PARAGRAPH.JUSTIFY}[block.get("align","left")]
                for run in paragraph.runs:
                    run.bold=block.get("bold",False);run.italic=block.get("italic",kind=="quote")
            elif kind in {"bullets","numbered"}:
                for item in block["items"]:
                    doc.add_paragraph(item, style="List Bullet" if kind=="bullets" else "List Number")
            elif kind=="page_break":
                doc.add_page_break()
            elif kind == "table":
                table = doc.add_table(rows=1, cols=len(block["headers"]))
                table.style = "Table Grid"
                table.autofit = False
                shares = _column_shares([block["headers"], *block["rows"]])
                for column, first, share in zip(table.columns, table.rows[0].cells, shares):
                    column.width = first.width = Inches((width - 2 * design["margin"]) * share)
                repeat=OxmlElement("w:tblHeader");table.rows[0]._tr.get_or_add_trPr().append(repeat)
                for cell, text in zip(table.rows[0].cells, block["headers"]):
                    cell.text = text
                    for run in cell.paragraphs[0].runs:
                        run.bold = True
                for values in block["rows"]:
                    added = table.add_row()
                    if max(len(_cell(v)) for v in values) <= 180:
                        added._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
                    for cell, value in zip(added.cells, values):
                        cell.text = _cell(value)
                doc.add_paragraph()
            elif kind == "image":
                data, size = selected_image(assets, block["attachment"])
                image_width = min(width-2*design["margin"], size[0]/max(size[1],1)*5.5)
                doc.add_picture(io.BytesIO(data), width=Inches(image_width))
                if block["caption"]:
                    doc.paragraphs[-1].paragraph_format.keep_with_next = True
                    doc.add_paragraph(block["caption"], style="Caption")
        doc.save(buf)
    elif fmt == "pdf":
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.pagesizes import A4, letter, landscape
        from reportlab.lib import colors
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        styles = getSampleStyleSheet()
        serif=design["font"] in {"Georgia","Times New Roman"}
        family="Georgia" if design["font"]=="Georgia" else "Times New Roman" if serif else "Arial"
        fallback="DejaVuSerif.ttf" if serif else "DejaVuSans.ttf"
        for path in ("/System/Library/Fonts/Supplemental/"+family+".ttf", "/usr/share/fonts/truetype/dejavu/"+fallback):
            if Path(path).is_file():
                try:
                    pdfmetrics.registerFont(TTFont("AprilBody",path))
                    for style in styles.byName.values():
                        style.fontName="AprilBody"
                    break
                except Exception:
                    pass
        styles["BodyText"].fontSize=design["body_size"];styles["BodyText"].leading=design["body_size"]*1.4
        for style in styles.byName.values():style.textColor=colors.HexColor("#"+design["ink"])
        for name in ("Title","Heading1","Heading2","Heading3"):
            styles[name].textColor=colors.HexColor("#"+design["accent"])
        markup = _pdf_markup(spec, styles)
        story = [Paragraph(markup(spec["title"]),styles["Title"]), Spacer(1,16)]
        pagesize=A4 if design["page_size"]=="A4" else letter
        if design["orientation"]=="landscape":pagesize=landscape(pagesize)
        margin=design["margin"]*72
        width = pagesize[0]-2*margin
        def para(value,style="BodyText"):
            return Paragraph(markup(_cell(value)).replace("\n","<br/>"),styles[style])
        for block in _blocks(spec):
            kind=block["type"]
            if kind=="heading":
                story.append(para(block["text"],"Heading"+str(block["level"])))
            elif kind in {"paragraph","quote"}:
                value=markup(block["text"]).replace("\n","<br/>")
                if block.get("bold"):value="<b>"+value+"</b>"
                if block.get("italic",kind=="quote"):value="<i>"+value+"</i>"
                style=ParagraphStyle("Styled",parent=styles["BodyText"],alignment={"left":0,"center":1,"right":2,"justify":4}[block.get("align","left")],leftIndent=18 if kind=="quote" else 0)
                story.extend([Paragraph(value,style),Spacer(1,6)])
            elif kind in {"bullets","numbered"}:
                for number,item in enumerate(block["items"],1):
                    story.extend([Paragraph(markup(item),styles["BodyText"],bulletText="•" if kind=="bullets" else str(number)+"."),Spacer(1,4)])
            elif kind=="page_break":
                story.append(PageBreak())
            elif kind=="table":
                values=[[para(v) for v in block["headers"]]]+[[para(v) for v in row] for row in block["rows"]]
                shares = _column_shares([block["headers"], *block["rows"]])
                table=Table(values,colWidths=[(width-12)*share for share in shares],
                            repeatRows=1,splitByRow=1,splitInRow=1,hAlign="LEFT")
                table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#e3edf4")),
                    ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#c8d3df")),("VALIGN",(0,0),(-1,-1),"TOP"),
                    ("LEFTPADDING",(0,0),(-1,-1),6),("RIGHTPADDING",(0,0),(-1,-1),6),
                    ("TOPPADDING",(0,0),(-1,-1),6),("BOTTOMPADDING",(0,0),(-1,-1),6)]))
                story.extend([table,Spacer(1,12)])
            elif kind=="image":
                raw,size=selected_image(assets,block["attachment"])
                scale=min(width/size[0],400/size[1],1)
                story.append(Image(io.BytesIO(raw),width=size[0]*scale,height=size[1]*scale))
                if block["caption"]:
                    story.append(para(block["caption"],"Caption" if "Caption" in styles else "BodyText"))
                story.append(Spacer(1,12))
        def furniture(canvas,doc):
            canvas.saveState();canvas.setFillColor(colors.HexColor("#"+design["background"]));canvas.rect(0,0,*pagesize,stroke=0,fill=1)
            canvas.setFillColor(colors.HexColor("#"+design["ink"]));canvas.setFont(styles["BodyText"].fontName,9)
            def draw_line(text, y):
                if not _MALAYALAM.search(text):
                    canvas.drawString(margin, y, text)
                    return
                style = ParagraphStyle("Furniture", parent=styles["BodyText"], fontSize=9, leading=10)
                line = Paragraph(markup(text), style)
                _, height = line.wrap(width, margin)
                if height > margin:
                    raise ArtifactError("Shorten the PDF header or footer to fit the page margin.")
                line.drawOn(canvas, margin, y - height / 2)
            if design["header"]:draw_line(design["header"], pagesize[1]-margin*.55)
            footer=design["footer"]+(" · " if design["footer"] and design["page_numbers"] else "")+(str(doc.page) if design["page_numbers"] else "")
            if footer:draw_line(footer, margin*.5)
            canvas.restoreState()
        SimpleDocTemplate(buf,pagesize=pagesize,title=spec["title"],leftMargin=margin,rightMargin=margin,topMargin=margin,bottomMargin=margin).build(story,onFirstPage=furniture,onLaterPages=furniture)
    elif fmt=="xlsx":
        _workbook(spec,buf)
    elif fmt=="pptx":
        _presentation(spec,buf,assets)
    return buf.getvalue()


def _workbook(spec,buf):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.chart import BarChart,LineChart,PieChart,ScatterChart,Reference,Series
    # Streaming worksheets keep large exports from allocating a normal Cell
    # object for every value. Source rows and total text remain schema-bounded.
    book=Workbook(write_only=True)
    from artifact_design import DEFAULTS
    design={**DEFAULTS,**spec.get("design",{})}
    sheets=spec.get("sheets",[{"name":"Data",**{k:spec[k] for k in ("rows","chart","charts","layout") if k in spec}}])
    font=Font(name=design["font"],size=design["body_size"],color=design["ink"])
    header_font=Font(name=design["font"],size=design["body_size"],bold=True,color="FFFFFF")
    fill=PatternFill("solid",fgColor=design["background"])
    header_fill=PatternFill("solid",fgColor=design["accent"])
    alignment=Alignment(vertical="top",wrap_text=True)
    for item in sheets:
        ws=book.create_sheet(item["name"])
        height,width=len(item["rows"]),len(item["rows"][0])
        layout=item.get("layout",{})
        ws.freeze_panes=layout.get("freeze_panes","A2")
        if layout.get("autofilter",True):ws.auto_filter.ref="A1:"+get_column_letter(width)+str(height)
        ws.sheet_properties.pageSetUpPr.fitToPage=True;ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=0
        ws.page_setup.orientation=layout.get("orientation",design["orientation"])
        ws.print_title_rows="1:1"
        if layout.get("tab_color"):ws.sheet_properties.tabColor=layout["tab_color"]
        for ci in range(1,width+1):
            if "column_widths" in layout:
                size = layout["column_widths"][ci-1]
            else:
                size = min(46, max(12, max(_line_width(line) for row in item["rows"]
                                            for line in _display(row[ci-1]).split("\n")) + 2))
            ws.column_dimensions[get_column_letter(ci)].width = size
        widths = [ws.column_dimensions[get_column_letter(i+1)].width for i in range(width)]
        for ri,row in enumerate(item["rows"],1):
            lines = max(_wrapped_lines(value, size, design["body_size"]) for value, size in zip(row, widths))
            if lines > 1 or ri == 1:
                ws.row_dimensions[ri].height = min(409, 6 + lines * design["body_size"] * 1.4)
            cells=[]
            for ci,value in enumerate(row,1):
                raw=value.get("formula",value.get("value")) if isinstance(value,dict) else value
                cell=WriteOnlyCell(ws,value=raw)
                if isinstance(value,str) or isinstance(value,dict) and "value" in value and isinstance(raw,str):
                    cell.data_type="s"
                if isinstance(value,dict) and "number_format" in value:
                    cell.number_format=value["number_format"]
                cell.font=header_font if ri==1 else font
                cell.fill=header_fill if ri==1 else fill
                cell.alignment=alignment
                cells.append(cell)
            ws.append(cells)
        charts=item.get("charts",[item["chart"]] if "chart" in item else [])
        for index,chart_spec in enumerate(charts):
            chart={"bar":BarChart,"line":LineChart,"pie":PieChart,"scatter":ScatterChart}[chart_spec["type"]]()
            chart.title=chart_spec["title"]
            columns=chart_spec.get("value_columns",[chart_spec.get("value_column")])
            for column in columns:
                if chart_spec["type"]=="scatter":
                    x=Reference(ws,min_col=chart_spec["category_column"],min_row=2,max_row=height)
                    y=Reference(ws,min_col=column,min_row=2,max_row=height)
                    header=item["rows"][0][column-1]
                    chart.series.append(Series(y,x,title=str(header.get("value",header.get("formula","Values")) if isinstance(header,dict) else header or "Values")))
                else:
                    chart.add_data(Reference(ws,min_col=column,min_row=1,max_row=height),titles_from_data=True)
            if chart_spec["type"]!="scatter":
                chart.set_categories(Reference(ws,min_col=chart_spec["category_column"],min_row=2,max_row=height))
            chart.height=8
            chart.width=15
            ws.add_chart(chart,get_column_letter(width+2)+str(2+index*17))
    book.save(buf)


def _presentation(spec,buf,assets):
    from pptx import Presentation
    from pptx.util import Inches,Pt
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_AUTO_SIZE
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.chart.data import CategoryChartData
    deck=Presentation()
    deck.slide_width=Inches(13.333)
    deck.slide_height=Inches(7.5)
    dark=spec.get("theme")=="dark"
    from artifact_design import DEFAULTS
    design={**DEFAULTS,**spec.get("design",{})}
    ink=RGBColor.from_string(design["ink"] if "design" in spec else "F2F5F8" if dark else "162B3A")
    background_hex=design["background"] if "design" in spec else "101E2B" if dark else "FFFFFF"
    from artifact_design import contrast_ratio
    muted=RGBColor.from_string("B9C8D5" if contrast_ratio("B9C8D5",background_hex)>contrast_ratio("4F6474",background_hex) else "4F6474")
    accent=RGBColor.from_string(design["accent"])
    def text(slide,value,x,y,w,h,size=24,bold=False,color=None):
        box=slide.shapes.add_textbox(Inches(x),Inches(y),Inches(w),Inches(h))
        frame=box.text_frame
        frame.word_wrap=True
        frame.auto_size=MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        for index,line in enumerate(value.split("\n")):
            paragraph=frame.paragraphs[0] if index==0 else frame.add_paragraph()
            paragraph.text=line
            paragraph.font.name=design["font"]
            paragraph.font.size=Pt(size)
            paragraph.font.bold=bold
            paragraph.font.color.rgb=color or ink
            paragraph.space_after=Pt(12)
        return box
    for number,row in enumerate(spec["slides"],1):
        slide=deck.slides.add_slide(deck.slide_layouts[6])
        fill=slide.background.fill;fill.solid();fill.fore_color.rgb=RGBColor.from_string(design["background"] if "design" in spec else "101E2B" if dark else "FFFFFF")
        bar=slide.shapes.add_shape(MSO_SHAPE.RECTANGLE,0,0,deck.slide_width,Inches(.12))
        bar.fill.solid();bar.fill.fore_color.rgb=accent;bar.line.fill.background()
        layout=row["layout"]
        if layout=="custom":
            from pptx.enum.text import PP_ALIGN
            for element in row["elements"]:
                x,y,w,h=(element[key] for key in ("x","y","width","height"))
                if element["type"]=="text":
                    box=text(slide,element["text"],x,y,w,h,element["font_size"],element["bold"],RGBColor.from_string(element["color"]))
                    for para in box.text_frame.paragraphs:
                        para.font.italic=element["italic"];para.alignment={"left":PP_ALIGN.LEFT,"center":PP_ALIGN.CENTER,"right":PP_ALIGN.RIGHT}[element["align"]]
                elif element["type"]=="shape":
                    shape=slide.shapes.add_shape({"rectangle":MSO_SHAPE.RECTANGLE,"rounded_rectangle":MSO_SHAPE.ROUNDED_RECTANGLE,"ellipse":MSO_SHAPE.OVAL}[element["shape"]],Inches(x),Inches(y),Inches(w),Inches(h))
                    shape.fill.solid();shape.fill.fore_color.rgb=RGBColor.from_string(element["fill"]);shape.line.color.rgb=RGBColor.from_string(element["line"])
                else:
                    raw,size=selected_image(assets,element["attachment"]);scale=min(w/size[0],h/size[1]);iw,ih=size[0]*scale,size[1]*scale
                    slide.shapes.add_picture(io.BytesIO(raw),Inches(x+(w-iw)/2),Inches(y+(h-ih)/2),width=Inches(iw),height=Inches(ih))
        elif layout in ("title","section"):
            text(slide,row["title"],.8,2.0,11.7,1.7,42,True)
            text(slide,row.get("subtitle",""),.85,4.0,11.5,1.7,24,color=muted)
        else:
            text(slide,row["title"],.65,.45,12.0,1.0,32,True)
            if layout=="bullets":
                content="\n".join("• "+v for v in row["bullets"])
                text(slide,content,.85,1.7,11.6,4.9,24 if len(content)<1000 else 18)
            elif layout=="dashboard":
                metrics=row["metrics"]
                columns=1 if len(metrics)==1 else 2 if len(metrics) in {2,4} else 3
                rows=(len(metrics)+columns-1)//columns
                width=(11.93-(columns-1)*.25)/columns
                height=4.45 if rows==1 else 2.1
                panel_hex=''.join(f'{round(int(background_hex[i:i+2],16)*.94+int(design["accent"][i:i+2],16)*.06):02X}' for i in (0,2,4))
                for index,metric in enumerate(metrics):
                    x=.7+(index%columns)*(width+.25);y=1.65+(index//columns)*(height+.25)
                    panel=slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE,Inches(x),Inches(y),Inches(width),Inches(height))
                    panel.fill.solid();panel.fill.fore_color.rgb=RGBColor.from_string(panel_hex);panel.line.fill.background()
                    text(slide,metric["label"],x+.2,y+.16,width-.4,.45,16,True,color=muted)
                    text(slide,metric["value"],x+.2,y+.7,width-.4,.75,34,True,color=ink)
                    if metric["detail"]:text(slide,metric["detail"],x+.2,y+1.5,width-.4,max(.4,height-1.65),15,color=muted)
                if row["insight"]:text(slide,row["insight"],.75,6.25,11.85,.55,16,color=muted)
            elif layout=="two_column":
                for key,x in (("left",.8),("right",6.9)):
                    content="\n".join(row[key])
                    text(slide,content,x,1.7,5.5,4.9,22 if len(content)<800 else 17)
            elif layout=="table":
                values=[row["headers"],*row["rows"]]
                table=slide.shapes.add_table(len(values),len(row["headers"]),Inches(.7),Inches(1.7),Inches(11.9),Inches(min(4.9,.42*len(values)))).table
                for column, share in zip(table.columns, _column_shares(values)):
                    column.width = Inches(11.9 * share)
                for ri,values_row in enumerate(values):
                    for ci,value in enumerate(values_row):
                        cell=table.cell(ri,ci)
                        cell.text=_cell(value)
                        cell.text_frame.word_wrap = True
                        cell.fill.solid();cell.fill.fore_color.rgb=RGBColor.from_string("28485E" if ri==0 else ("E8EFF4" if ri%2 else "F8FAFC"))
                        for paragraph in cell.text_frame.paragraphs:
                            paragraph.font.size=Pt(13 if len(values)>8 else 16)
                            paragraph.font.color.rgb=RGBColor.from_string("FFFFFF" if ri==0 else "162B3A")
                            paragraph.font.bold=ri==0
            elif layout=="chart":
                source=row["chart"]
                data=CategoryChartData();data.categories=source["labels"]
                for series in source["series"]:
                    data.add_series(series["name"],series["values"])
                chart=slide.shapes.add_chart({"bar":XL_CHART_TYPE.COLUMN_CLUSTERED,"line":XL_CHART_TYPE.LINE,"pie":XL_CHART_TYPE.PIE}[source["type"]],
                    Inches(.8),Inches(1.7),Inches(11.7),Inches(4.9),data).chart
                chart.has_legend=len(source["series"])>1 or source["type"]=="pie"
                if source["title"]:
                    chart.has_title=True;chart.chart_title.text_frame.text=source["title"]
            elif layout=="image":
                raw,size=selected_image(assets,row["attachment"])
                scale=min(11.7/size[0],4.6/size[1])
                w,h=size[0]*scale,size[1]*scale
                slide.shapes.add_picture(io.BytesIO(raw),Inches((13.333-w)/2),Inches(1.65),width=Inches(w),height=Inches(h))
                if row["caption"]:
                    text(slide,row["caption"],.8,6.3,11.7,.55,14,color=muted)
        if design["page_numbers"]:text(slide,str(number),12.3,7.0,.5,.3,10,color=muted)
        if design["footer"]:text(slide,design["footer"],.65,7.0,11.2,.3,9,color=muted)
        if design["header"]:text(slide,design["header"],.65,.16,12,.22,8,color=muted)
        if row.get("notes"):
            slide.notes_slide.notes_text_frame.text=row["notes"]
    deck.save(buf)
