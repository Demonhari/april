"""Validated reusable design settings and free-positioned slide components.

Only numeric geometry, text, palette values and selected image indices are
accepted. No HTML, CSS, paths, remote assets or executable template language.
"""
import math
import re

from artifacts import ArtifactError, clean

DEFAULTS={"font":"Aptos","body_size":11,"accent":"287D86","ink":"162B3A","background":"FFFFFF",
          "page_size":"A4","orientation":"portrait","margin":0.7,"header":"","footer":"","page_numbers":True}
FONTS={"Aptos","Calibri","Arial","Helvetica","Georgia","Times New Roman","Verdana","DejaVu Sans"}


def number(value,low,high,label):
    if type(value) not in (int,float) or not math.isfinite(value) or not low<=value<=high:
        raise ArtifactError(label+" is outside the supported range.")
    return value


def color(value):
    if not isinstance(value,str) or not re.fullmatch(r"#?[0-9a-fA-F]{6}",value):
        raise ArtifactError("Use a six-digit hexadecimal color.")
    return value.lstrip("#").upper()


def design(value):
    if not isinstance(value,dict) or set(value)-set(DEFAULTS):
        raise ArtifactError("Unsupported artifact design settings.")
    result={**DEFAULTS,**value}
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


GUIDANCE="""Artifact design: DOCX/PDF/XLSX/PPTX accept optional design with font (Aptos/Calibri/Arial/Helvetica/Georgia/Times New Roman/Verdana/DejaVu Sans), body_size 9–18, six-digit accent/ink/background colors, page_size A4/Letter, orientation portrait/landscape, margin .35–1.5 inches, header/footer text and page_numbers boolean. Document blocks also accept numbered lists, quote and page_break. Workbook sheets accept layout with column_widths, freeze_panes, autofilter, orientation and tab_color. PPTX custom slides use layout:'custom', elements:[{type:'text'|'image'|'shape',x,y,width,height,...}] within 13.333×7.5 inches. Text elements use text,font_size,bold,italic,color,align; image elements reference attachment indices; shape elements use rectangle/rounded_rectangle/ellipse with fill/line colors. These are editable native shapes, not screenshots. Use artifacts.review_export to inspect the same actual exported bytes in successive batches and report remaining pages honestly."""
