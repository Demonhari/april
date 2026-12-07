"""Validated reusable design settings and free-positioned slide components.

Only numeric geometry, text, palette values and selected image indices are
accepted. No HTML, CSS, paths, remote assets or executable template language.
"""
import math
import re
import unicodedata

from artifacts import ArtifactError, clean

DEFAULTS={"font":"Aptos","body_size":11,"accent":"287D86","ink":"162B3A","background":"FFFFFF",
          "page_size":"A4","orientation":"portrait","margin":0.7,"header":"","footer":"","page_numbers":True}
FONTS={"Aptos","Calibri","Arial","Helvetica","Georgia","Times New Roman","Verdana","DejaVu Sans"}
PRESETS={
    "executive":{"font":"Aptos","body_size":11,"accent":"254E70","ink":"172B3A","background":"FFFFFF","margin":.75},
    "research":{"font":"Arial","body_size":10,"accent":"006568","ink":"173438","background":"FFFFFF","margin":.8},
    "editorial":{"font":"Georgia","body_size":11,"accent":"65442F","ink":"302B28","background":"FFFFFF","margin":.85},
    "warm":{"font":"Calibri","body_size":11,"accent":"824A22","ink":"342D27","background":"FFFDF7","margin":.75},
    "monochrome":{"font":"Arial","body_size":11,"accent":"303030","ink":"202020","background":"FFFFFF","margin":.7},
}


def number(value,low,high,label):
    if type(value) not in (int,float) or not math.isfinite(value) or not low<=value<=high:
        raise ArtifactError(label+" is outside the supported range.")
    return value


def color(value):
    if not isinstance(value,str) or not re.fullmatch(r"#?[0-9a-fA-F]{6}",value):
        raise ArtifactError("Use a six-digit hexadecimal color.")
    return value.lstrip("#").upper()


def design(value):
    if not isinstance(value,dict) or set(value)-set(DEFAULTS)-{"preset"}:
        raise ArtifactError("Unsupported artifact design settings.")
    preset=value.get("preset")
    if preset is not None and (not isinstance(preset,str) or preset not in PRESETS):
        raise ArtifactError("Choose executive, research, editorial, warm or monochrome design.")
    result={**DEFAULTS,**PRESETS.get(preset,{}),**{key:item for key,item in value.items() if key!="preset"}}
    if result["font"] not in FONTS or result["page_size"] not in {"A4","Letter"} or result["orientation"] not in {"portrait","landscape"}:
        raise ArtifactError("Choose a supported font, page size and orientation.")
    result["body_size"]=number(result["body_size"],9,18,"Body font size")
    result["margin"]=number(result["margin"],0.35,1.5,"Page margin")
    for key in ("accent","ink","background"):
        result[key]=color(result[key])
    for key in ("header","footer"):
        result[key]=clean(result[key],200)
    if type(result["page_numbers"]) is not bool:
        raise ArtifactError("Choose whether to show page numbers.")
    return result


def dashboard_metrics(value):
    if not isinstance(value,list) or not 1<=len(value)<=6:
        raise ArtifactError("A dashboard slide needs one to six metrics.")
    result=[]
    for metric in value:
        if not isinstance(metric,dict) or not {"label","value"}<=set(metric) or set(metric)-{"label","value","detail"}:
            raise ArtifactError("A dashboard metric needs a label, value and optional detail.")
        row={"label":clean(metric["label"],80),"value":clean(metric["value"],40),"detail":clean(metric.get("detail",""),240)}
        if not row["label"].strip() or not row["value"].strip():
            raise ArtifactError("Dashboard metric labels and values cannot be blank.")
        result.append(row)
    return result


def contrast_ratio(foreground,background):
    def luminance(value):
        channels=[int(value[i:i+2],16)/255 for i in (0,2,4)]
        values=[v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in channels]
        return sum(a*b for a,b in zip(values,(.2126,.7152,.0722)))
    a,b=sorted((luminance(color(foreground)),luminance(color(background))))
    return (b+.05)/(a+.05)


def quality_warnings(spec):
    """Bounded content/layout heuristics, never a claim that pixels were reviewed."""
    issues=[]
    style={**DEFAULTS,**spec.get("design",{})}
    if spec.get("format")=="pptx" and spec.get("theme")=="dark" and "design" not in spec:
        style.update(ink="F2F5F8",background="101E2B")
    def add(page,message,location=""):
        if len(issues)<40 and not any(row["page"]==page and row["check"]==message and row.get("location","")==location for row in issues):
            issues.append({"page":page,"check":message,"location":location,
                           "page_exact":spec.get("format")=="pptx","source":"layout heuristic"})
    if contrast_ratio(style["ink"],style["background"])<4.5:
        add(1,"Body text has low palette contrast; inspect legibility throughout the export.")
    if contrast_ratio(style["accent"],style["background"])<3:
        add(1,"Accent text has low palette contrast; inspect headings and small labels.")
    if len(style["header"])+len(style["footer"])>180:
        add(1,"Long header or footer; inspect page furniture for clipping.")
    if spec.get("format")=="pptx":
        for page,slide in enumerate(spec["slides"],1):
            if len(slide["title"])>100:add(page,"Long slide title; verify wrapping.")
            layout=slide["layout"]
            if layout=="custom":
                text_elements=[e for e in slide["elements"] if e["type"]=="text"]
                if not any(e.get("text","").strip() or e["type"]=="image" for e in slide["elements"]):
                    add(page,"This custom slide has no visible text or image content.")
                for element_index,element in enumerate(slide["elements"]):
                    if element["type"]!="text":
                        continue
                    size=element["font_size"]
                    if size<14:add(page,"Small custom text; inspect legibility at presentation size.")
                    capacity=max(1,(element["width"]*72-14.4)/(size*.52))
                    units=lambda line:sum(2 if unicodedata.east_asian_width(char) in {"W","F"} else 0 if unicodedata.combining(char) else 1 for char in line)
                    lines=sum(max(1,math.ceil(units(line)/capacity)) for line in element["text"].split("\n"))
                    if lines*size*1.2>element["height"]*72-7.2:
                        add(page,"Custom text may overflow or shrink to fit; inspect the actual rendered slide.")
                    # A shape fully behind this text can supply its real backdrop.
                    backdrop=style["background"]
                    for prior in slide["elements"][:element_index]:
                        if (prior["type"]=="shape" and prior["x"]<=element["x"] and prior["y"]<=element["y"]
                                and prior["x"]+prior["width"]>=element["x"]+element["width"]
                                and prior["y"]+prior["height"]>=element["y"]+element["height"]):backdrop=prior["fill"]
                    if contrast_ratio(element["color"],backdrop)<3:
                        add(page,"Custom text has low contrast against its known background; inspect layering.")
                    for later in slide["elements"][element_index+1:]:
                        if (later["type"]=="shape" and later.get("shape") in {"rectangle","rounded_rectangle"}
                                and later["x"]<=element["x"] and later["y"]<=element["y"]
                                and later["x"]+later["width"]>=element["x"]+element["width"]
                                and later["y"]+later["height"]>=element["y"]+element["height"]):
                            add(page,"A later opaque shape covers this text box. Move the shape behind the text or revise the layering.","Component "+str(element_index+1))
                        elif later["type"]=="shape" and later.get("shape") in {"rectangle","rounded_rectangle"}:
                            overlap=max(0,min(element["x"]+element["width"],later["x"]+later["width"])-max(element["x"],later["x"]))*max(0,min(element["y"]+element["height"],later["y"]+later["height"])-max(element["y"],later["y"]))
                            if overlap>.20*element["width"]*element["height"]:
                                add(page,"A later shape overlaps part of this text box; inspect the rendered slide for obscured text.","Component "+str(element_index+1))
                for index,a in enumerate(text_elements):
                    for b in text_elements[index+1:]:
                        area=max(0,min(a["x"]+a["width"],b["x"]+b["width"])-max(a["x"],b["x"]))*max(0,min(a["y"]+a["height"],b["y"]+b["height"])-max(a["y"],b["y"]))
                        if area>.15*min(a["width"]*a["height"],b["width"]*b["height"]):
                            add(page,"Text boxes overlap; inspect layering and reading order.")
            elif layout in {"bullets","two_column"}:
                values=slide.get("bullets",slide.get("left",[])+slide.get("right",[]))
                if sum(len(v) for v in values)>1800:add(page,"Dense slide text; consider splitting content across slides.")
                if not slide["title"].strip() and not any(v.strip() for v in values):add(page,"The slide has no visible text content.")
            elif layout=="table" and (len(slide["headers"])>6 or any(len(str(v))>90 for row in slide["rows"] for v in row)):
                add(page,"Dense slide table; inspect wrapping and minimum readable text size.")
            elif layout=="chart" and len(slide["chart"]["labels"])>12:
                add(page,"Many chart categories; inspect axis-label collisions.")
            elif layout=="dashboard" and any(len(m["value"])>18 or len(m["detail"])>160 for m in slide["metrics"]):
                add(page,"Dense dashboard metric; inspect values and supporting detail for shrink-to-fit.")
    elif spec.get("format") in {"pdf","docx"}:
        blocks=spec.get("blocks",[])
        for index,block in enumerate(blocks):
            if block["type"]=="table" and len(block["headers"])>6 and style["orientation"]=="portrait":
                add(1,"Wide document table on portrait pages; inspect wrapping or use landscape orientation.")
            if block["type"]=="heading" and (index==len(blocks)-1 or blocks[index+1]["type"]=="page_break"):
                add(1,"A heading has no following content before the next explicit page break or end of document. Check heading placement.","Block "+str(index+1)+"; rendered page must be inspected")
            if block["type"]=="page_break" and (index==len(blocks)-1 or blocks[index+1]["type"]=="page_break"):
                add(1,"Consecutive or trailing explicit page breaks may create an unintended blank page.","Block "+str(index+1)+"; rendered page must be inspected")
    elif spec.get("format")=="xlsx":
        sheets=spec.get("sheets",[{"name":"Data",**{key:spec[key] for key in ("rows","layout") if key in spec}}])
        for sheet in sheets:
            rows=sheet["rows"];layout=sheet.get("layout",{});width=len(rows[0])
            if width>8 and layout.get("orientation",style["orientation"])=="portrait":
                add(1,"This wide worksheet prints on one page across; portrait scaling may make its text too small. Inspect the rendered workbook or use landscape printing.","Worksheet "+sheet["name"])
            if len(rows)>40 and layout.get("freeze_panes","A2") in {"", "A1"}:
                add(1,"A long worksheet has no frozen header; consider freezing the first row for navigation.","Worksheet "+sheet["name"])
            if any(isinstance(cell,dict) and "number_format" in cell and isinstance(cell.get("value"),str) and cell["number_format"] not in {"General"} for row in rows for cell in row):
                add(1,"A numeric display format is assigned to literal text. Formatting does not convert text to numeric values; confirm the intended cell types.","Worksheet "+sheet["name"])
    return issues


def slide_elements(value):
    if not isinstance(value,list) or not 1<=len(value)<=40:
        raise ArtifactError("A custom slide supports 1–40 data components.")
    output=[]
    for item in value:
        if not isinstance(item,dict) or item.get("type") not in {"text","image","shape"}:
            raise ArtifactError("Custom slide components are text, image or shape.")
        kind=item["type"]; common={"type","x","y","width","height"}
        extra={"text":{"text","font_size","bold","italic","color","align"},
               "image":{"attachment","caption"},"shape":{"shape","fill","line"}}[kind]
        if set(item)-common-extra or not common<=set(item):
            raise ArtifactError("A component needs type, x, y, width and height.")
        row={"type":kind,**{key:number(item[key],0 if key in {"x","y"} else .05,13.333 if key in {"x","width"} else 7.5,key)
                           for key in ("x","y","width","height")}}
        if row["x"]+row["width"]>13.334 or row["y"]+row["height"]>7.501:
            raise ArtifactError("Custom slide components must fit inside the 13.333 × 7.5 inch slide.")
        if kind=="text":
            row.update(text=clean(item.get("text",""),6000),font_size=number(item.get("font_size",24),8,72,"Text size"),
                       bold=item.get("bold",False),italic=item.get("italic",False),color=color(item.get("color","162B3A")),align=item.get("align","left"))
            if type(row["bold"]) is not bool or type(row["italic"]) is not bool or row["align"] not in {"left","center","right"}:
                raise ArtifactError("Choose ordinary text style and alignment.")
        elif kind=="image":
            from artifact_schema import image_spec
            row.update(image_spec(item))
        else:
            row.update(shape=item.get("shape","rectangle"),fill=color(item.get("fill","287D86")),line=color(item.get("line",item.get("fill","287D86"))))
            if row["shape"] not in {"rectangle","rounded_rectangle","ellipse"}:
                raise ArtifactError("Choose a rectangle, rounded rectangle or ellipse.")
        output.append(row)
    return output


def sheet_layout(value,columns):
    if not isinstance(value,dict) or set(value)-{"column_widths","freeze_panes","autofilter","orientation","tab_color"}:
        raise ArtifactError("Unsupported worksheet layout.")
    result={}
    if "column_widths" in value:
        widths=value["column_widths"]
        if not isinstance(widths,list) or len(widths)!=columns:
            raise ArtifactError("Supply one width for each worksheet column.")
        result["column_widths"]=[number(v,5,80,"Column width") for v in widths]
    if "freeze_panes" in value:
        pane=value["freeze_panes"]
        if not isinstance(pane,str) or not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,4}",pane):
            raise ArtifactError("Use a cell reference for frozen panes.")
        from openpyxl.utils.cell import coordinate_from_string,column_index_from_string
        col,row=coordinate_from_string(pane)
        if column_index_from_string(col)>columns+1 or row>20001:
            raise ArtifactError("Frozen panes exceed this worksheet.")
        result["freeze_panes"]=pane
    if "autofilter" in value:
        if type(value["autofilter"]) is not bool:
            raise ArtifactError("Choose whether to show worksheet filters.")
        result["autofilter"]=value["autofilter"]
    if "orientation" in value:
        if value["orientation"] not in {"portrait","landscape"}:
            raise ArtifactError("Choose portrait or landscape worksheet printing.")
        result["orientation"]=value["orientation"]
    if "tab_color" in value:
        result["tab_color"]=color(value["tab_color"])
    return result


GUIDANCE="""Artifact design: DOCX/PDF/XLSX/PPTX accept optional design with preset executive/research/editorial/warm/monochrome, and explicit overrides for font (Aptos/Calibri/Arial/Helvetica/Georgia/Times New Roman/Verdana/DejaVu Sans), body_size 9–18, six-digit accent/ink/background colors, page_size A4/Letter, orientation portrait/landscape, margin .35–1.5 inches, header/footer text and page_numbers boolean. Presets expand into ordinary editable native styling. Document blocks also accept numbered lists, quote and page_break. Workbook sheets accept layout with column_widths, freeze_panes, autofilter, orientation and tab_color. PPTX dashboard slides use layout:'dashboard', metrics:[{label,value,detail?}] with one to six metrics and optional insight. Values are strings of actual supplied or calculated facts; missing metrics must remain explicitly unavailable. PPTX custom slides use layout:'custom', elements:[{type:'text'|'image'|'shape',x,y,width,height,...}] within 13.333×7.5 inches. Text elements use text,font_size,bold,italic,color,align; image elements reference attachment indices; shape elements use rectangle/rounded_rectangle/ellipse with fill/line colors. These are editable native shapes, not screenshots. Use artifacts.review_export to inspect the same actual exported bytes in successive batches and report remaining pages honestly. Contrast, text-density and overlap warnings are heuristics; actual page rendering is still needed for visual review."""
