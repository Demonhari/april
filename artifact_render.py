"""Native Office/PDF renderers for validated, non-executable artifact data."""
import base64
import io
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


def render_file(spec, assets=None):
    fmt = spec["format"]
    if fmt in ("txt", "md"):
        return spec["body"].encode("utf-8")
    buf = io.BytesIO()
    if fmt == "docx":
        from docx import Document
        from docx.shared import Inches, Pt
        doc = Document()
        doc.styles["Normal"].font.name = "Calibri"
        doc.styles["Normal"].font.size = Pt(11)
        doc.add_heading(spec["title"], 0)
        for block in _blocks(spec):
            kind = block["type"]
            if kind == "heading":
                doc.add_heading(block["text"], block["level"])
            elif kind == "paragraph":
                doc.add_paragraph(block["text"])
            elif kind == "bullets":
                for item in block["items"]:
                    doc.add_paragraph(item, style="List Bullet")
            elif kind == "table":
                table = doc.add_table(rows=1, cols=len(block["headers"]))
                table.style = "Table Grid"
                for cell, text in zip(table.rows[0].cells, block["headers"]):
                    cell.text = text
                    for run in cell.paragraphs[0].runs:
                        run.bold = True
                for values in block["rows"]:
                    for cell, value in zip(table.add_row().cells, values):
                        cell.text = _cell(value)
                doc.add_paragraph()
            elif kind == "image":
                data, size = selected_image(assets, block["attachment"])
                width = min(6.2, size[0]/max(size[1],1)*5.5)
                doc.add_picture(io.BytesIO(data), width=Inches(width))
                if block["caption"]:
                    doc.add_paragraph(block["caption"], style="Caption")
        doc.save(buf)
    elif fmt == "pdf":
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.pagesizes import A4
        from reportlab.lib import colors
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        styles = getSampleStyleSheet()
        for path in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
            if Path(path).is_file():
                try:
                    pdfmetrics.registerFont(TTFont("AprilBody",path))
                    for style in styles.byName.values():
                        style.fontName="AprilBody"
                    break
                except Exception:
                    pass
        story = [Paragraph(escape(spec["title"]),styles["Title"]), Spacer(1,16)]
        width = A4[0]-100
        def para(value,style="BodyText"):
            return Paragraph(escape(_cell(value)).replace("\n","<br/>"),styles[style])
        for block in _blocks(spec):
            kind=block["type"]
            if kind=="heading":
                story.append(para(block["text"],"Heading"+str(block["level"])))
            elif kind=="paragraph":
                story.extend([para(block["text"]),Spacer(1,6)])
            elif kind=="bullets":
                for item in block["items"]:
                    story.extend([Paragraph(escape(item),styles["BodyText"],bulletText="•"),Spacer(1,4)])
            elif kind=="table":
                values=[[para(v) for v in block["headers"]]]+[[para(v) for v in row] for row in block["rows"]]
                table=Table(values,colWidths=[width/len(block["headers"])]*len(block["headers"]),repeatRows=1,hAlign="LEFT")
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
        SimpleDocTemplate(buf,pagesize=A4,title=spec["title"],leftMargin=50,rightMargin=50,topMargin=50,bottomMargin=50).build(story)
    elif fmt=="xlsx":
        _workbook(spec,buf)
    elif fmt=="pptx":
        _presentation(spec,buf,assets)
    return buf.getvalue()


def _workbook(spec,buf):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.chart import BarChart,LineChart,PieChart,ScatterChart,Reference,Series
    book=Workbook()
    book.remove(book.active)
    sheets=spec.get("sheets",[{"name":"Data",**{k:spec[k] for k in ("rows","chart","charts") if k in spec}}])
    for item in sheets:
        ws=book.create_sheet(item["name"])
        for ri,row in enumerate(item["rows"],1):
            for ci,value in enumerate(row,1):
                raw=value.get("formula",value.get("value")) if isinstance(value,dict) else value
                cell=ws.cell(ri,ci,value=raw)
                if isinstance(value,str) or isinstance(value,dict) and "value" in value and isinstance(raw,str):
                    cell.data_type="s"
                if isinstance(value,dict) and "number_format" in value:
                    cell.number_format=value["number_format"]
                if ri==1:
                    cell.font=Font(bold=True,color="FFFFFF")
                    cell.fill=PatternFill("solid",fgColor="28485E")
                cell.alignment=Alignment(vertical="top",wrap_text=True)
        ws.freeze_panes="A2"
        ws.auto_filter.ref=ws.dimensions
        for ci in range(1,ws.max_column+1):
            ws.column_dimensions[get_column_letter(ci)].width=min(46,max(12,max(len(str(ws.cell(ri,ci).value or "")) for ri in range(1,min(ws.max_row,100)+1))+2))
        charts=item.get("charts",[item["chart"]] if "chart" in item else [])
        for index,chart_spec in enumerate(charts):
            chart={"bar":BarChart,"line":LineChart,"pie":PieChart,"scatter":ScatterChart}[chart_spec["type"]]()
            chart.title=chart_spec["title"]
            columns=chart_spec.get("value_columns",[chart_spec.get("value_column")])
            for column in columns:
                if chart_spec["type"]=="scatter":
                    x=Reference(ws,min_col=chart_spec["category_column"],min_row=2,max_row=ws.max_row)
                    y=Reference(ws,min_col=column,min_row=2,max_row=ws.max_row)
                    chart.series.append(Series(y,x,title=str(ws.cell(1,column).value or "Values")))
                else:
                    chart.add_data(Reference(ws,min_col=column,min_row=1,max_row=ws.max_row),titles_from_data=True)
            if chart_spec["type"]!="scatter":
                chart.set_categories(Reference(ws,min_col=chart_spec["category_column"],min_row=2,max_row=ws.max_row))
            chart.height=8
            chart.width=15
            ws.add_chart(chart,get_column_letter(ws.max_column+2)+str(2+index*17))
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
    ink=RGBColor.from_string("F2F5F8" if dark else "162B3A")
    muted=RGBColor.from_string("B9C8D5" if dark else "4F6474")
    accent=RGBColor.from_string("38B6B2")
    def text(slide,value,x,y,w,h,size=24,bold=False,color=None):
        box=slide.shapes.add_textbox(Inches(x),Inches(y),Inches(w),Inches(h))
        frame=box.text_frame
        frame.word_wrap=True
        frame.auto_size=MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        for index,line in enumerate(value.split("\n")):
            paragraph=frame.paragraphs[0] if index==0 else frame.add_paragraph()
            paragraph.text=line
            paragraph.font.name="Aptos"
            paragraph.font.size=Pt(size)
            paragraph.font.bold=bold
            paragraph.font.color.rgb=color or ink
            paragraph.space_after=Pt(12)
        return box
    for number,row in enumerate(spec["slides"],1):
        slide=deck.slides.add_slide(deck.slide_layouts[6])
        fill=slide.background.fill;fill.solid();fill.fore_color.rgb=RGBColor.from_string("101E2B" if dark else "FFFFFF")
        bar=slide.shapes.add_shape(MSO_SHAPE.RECTANGLE,0,0,deck.slide_width,Inches(.12))
        bar.fill.solid();bar.fill.fore_color.rgb=accent;bar.line.fill.background()
        layout=row["layout"]
        if layout in ("title","section"):
            text(slide,row["title"],.8,2.0,11.7,1.7,42,True)
            text(slide,row.get("subtitle",""),.85,4.0,11.5,1.7,24,color=muted)
        else:
            text(slide,row["title"],.65,.45,12.0,1.0,32,True)
            if layout=="bullets":
                content="\n".join("• "+v for v in row["bullets"])
                text(slide,content,.85,1.7,11.6,4.9,24 if len(content)<1000 else 18)
            elif layout=="two_column":
                for key,x in (("left",.8),("right",6.9)):
                    content="\n".join(row[key])
                    text(slide,content,x,1.7,5.5,4.9,22 if len(content)<800 else 17)
            elif layout=="table":
                values=[row["headers"],*row["rows"]]
                table=slide.shapes.add_table(len(values),len(row["headers"]),Inches(.7),Inches(1.7),Inches(11.9),Inches(min(4.9,.42*len(values)))).table
                for ri,values_row in enumerate(values):
                    for ci,value in enumerate(values_row):
                        cell=table.cell(ri,ci)
                        cell.text=_cell(value)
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
        text(slide,str(number),12.3,7.0,.5,.3,10,color=muted)
        if row.get("notes"):
            slide.notes_slide.notes_text_frame.text=row["notes"]
    deck.save(buf)
