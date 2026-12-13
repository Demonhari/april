"""Fixed schemas for documents, workbooks and presentation artifacts."""
import math
import re

from artifacts import ArtifactError, clean, FORMATS

MAX_CELLS = 500000
MAX_WORKBOOK_ROWS = 20000
MAX_WORKBOOK_COLUMNS = 100
MAX_WORKBOOK_TEXT = 16 * 1024 * 1024
SAFE_FUNCTIONS = {"CORREL", "SLOPE", "INTERCEPT", "RSQ", "FORECAST", "FORECAST.LINEAR", "PMT", "FV", "PV", "SUM", "AVERAGE", "MIN", "MAX", "COUNT", "COUNTA", "ROUND", "ROUNDUP", "ROUNDDOWN", "ABS", "IF", "IFERROR", "COUNTIF", "SUMIF", "AND", "OR", "NOT",
                  "COUNTIFS", "SUMIFS", "AVERAGEIF", "AVERAGEIFS", "SUMPRODUCT", "PRODUCT", "MEDIAN", "LARGE", "SMALL", "PERCENTILE", "STDEV.S", "STDEV.P", "VAR.S", "VAR.P",
                  "SQRT", "POWER", "MOD", "INT", "TRUNC", "SIGN", "CEILING", "FLOOR", "MROUND", "LEN", "LEFT", "RIGHT", "MID", "LOWER", "UPPER", "TRIM", "CONCATENATE",
                  "DATE", "YEAR", "MONTH", "DAY", "EOMONTH", "WEEKDAY", "DAYS", "VLOOKUP", "HLOOKUP", "INDEX", "MATCH",
                  "XLOOKUP", "XMATCH", "CONCAT", "TEXTJOIN", "EXACT", "FIND", "SUBSTITUTE", "REPLACE", "COUNTBLANK", "ISBLANK", "ISNUMBER", "ISTEXT", "ISLOGICAL"}
NUMBER_FORMATS = {"General", "0", "0.00", "0%", "0.0%", "0.00%", "#,##0", "#,##0.00", "$#,##0.00", "£#,##0.00", "₹#,##0.00", "yyyy-mm-dd"}


def plain(value, maximum=2000):
    if isinstance(value, str):
        if any(c in value for c in ("\ufffe","\uffff")):
            raise ArtifactError("Text contains unsupported Unicode characters.")
        return clean(value, maximum)
    if value is None or isinstance(value, bool):
        return value
    if type(value) in (int, float) and abs(value) <= 1e100 and math.isfinite(value):
        return value
    raise ArtifactError("Use plain finite values.")


def table(spec, max_rows=500, max_columns=12):
    headers, rows = spec.get("headers"), spec.get("rows")
    if not isinstance(headers, list) or not 1 <= len(headers) <= max_columns or not isinstance(rows, list) or len(rows) > max_rows:
        raise ArtifactError("Table dimensions exceed the supported limits.")
    headers = [clean(v, 160) for v in headers]
    result = []
    for row in rows:
        if not isinstance(row, list) or len(row) != len(headers):
            raise ArtifactError("Table rows must match the header width.")
        result.append([plain(v, 1000) for v in row])
    return {"headers": headers, "rows": result}


def image_spec(spec):
    index = spec.get("attachment")
    if type(index) is not int or not 0 <= index < 20:
        raise ArtifactError("Images must reference an explicitly selected attachment index.")
    return {"attachment": index, "caption": clean(spec.get("caption", ""), 1000)}


def document_blocks(value):
    if not isinstance(value, list) or len(value) > 100:
        raise ArtifactError("Documents support up to 100 structured blocks.")
    result = []
    for row in value:
        if not isinstance(row, dict):
            raise ArtifactError("Invalid document block.")
        kind = row.get("type")
        if kind in ("paragraph", "heading", "quote"):
            if set(row)-{"type", "text", "level", "align", "bold", "italic"}:
                raise ArtifactError("Invalid text block fields.")
            block = {"type": kind, "text": clean(row.get("text", ""), 12000)}
            if kind == "heading":
                level = row.get("level", 1)
                if type(level) is not int or not 1 <= level <= 3:
                    raise ArtifactError("Heading level must be 1, 2 or 3.")
                block["level"] = level
            for key in ("bold","italic"):
                if key in row:
                    if type(row[key]) is not bool:
                        raise ArtifactError("Text styling must use boolean flags.")
                    block[key]=row[key]
            if "align" in row:
                if row["align"] not in {"left","center","right","justify"}:
                    raise ArtifactError("Unsupported paragraph alignment.")
                block["align"]=row["align"]
        elif kind in {"bullets","numbered"}:
            if set(row) != {"type", "items"} or not isinstance(row["items"], list) or len(row["items"]) > 40:
                raise ArtifactError("Bullet lists support up to 40 items.")
            block = {"type": kind, "items": [clean(v, 2000) for v in row["items"]]}
        elif kind=="page_break":
            if set(row)!={"type"}:
                raise ArtifactError("A page break has no additional fields.")
            block={"type":"page_break"}
        elif kind == "table":
            if set(row) != {"type", "headers", "rows"}:
                raise ArtifactError("Invalid table fields.")
            block = {"type": kind, **table(row)}
        elif kind == "image":
            if set(row)-{"type", "attachment", "caption"}:
                raise ArtifactError("Invalid image fields.")
            block = {"type": kind, **image_spec(row)}
        else:
            raise ArtifactError("Unsupported document block.")
        result.append(block)
    if len(str(result)) > 240000:
        raise ArtifactError("Document blocks exceed the content limit.")
    return result


def safe_formula(value, sheet, row, column, dimensions, order):
    """Validate a fixed Excel expression grammar without evaluating it.

References stay within the workbook. A bounded whole-workbook dependency check
rejects cycles after normalization, allowing forward references and later
worksheets. No external/named ranges, DDE or dynamic/external functions.
"""
    from openpyxl.formula import Tokenizer
    from openpyxl.utils.cell import range_boundaries
    if not isinstance(value, str) or not value.startswith("=") or len(value) > 500 or any(c in value for c in ("[", "]", "|", "\x00", "\n", "\r")):
        raise ArtifactError("Invalid formula.")
    try:
        tokens = [t for t in Tokenizer(value).items if t.type != "WHITE-SPACE"]
        if not tokens or len(tokens) > 120:
            raise ValueError()
        stack, want = [], True
        for token in tokens:
            if token.type in ("FUNC", "PAREN") and token.subtype == "OPEN":
                if not want or len(stack) >= 12:
                    raise ValueError()
                if token.type == "FUNC" and token.value[:-1].upper() not in SAFE_FUNCTIONS:
                    raise ValueError()
                stack.append(token.type)
            elif token.type in ("FUNC", "PAREN") and token.subtype == "CLOSE":
                if want or not stack or stack.pop() != token.type:
                    raise ValueError()
                want = False
            elif token.type == "SEP":
                if token.subtype != "ARG" or want or not stack or stack[-1] != "FUNC":
                    raise ValueError()
                want = True
            elif token.type == "OPERATOR-PREFIX":
                if not want or token.value not in ("+", "-"):
                    raise ValueError()
            elif token.type == "OPERATOR-INFIX":
                if want or token.value not in ("+", "-", "*", "/", "^", "&", "=", "<", ">", "<=", ">=", "<>"):
                    raise ValueError()
                want = True
            elif token.type == "OPERATOR-POSTFIX":
                if want or token.value != "%":
                    raise ValueError()
            elif token.type == "OPERAND":
                if not want:
                    raise ValueError()
                if token.subtype == "RANGE":
                    ref = token.value
                    target = sheet
                    if "!" in ref:
                        target, ref = ref.split("!", 1)
                        target = target.strip("'")
                    if target not in dimensions or not re.fullmatch(r"\$?[A-Z]{1,3}\$?[1-9][0-9]{0,5}(?::\$?[A-Z]{1,3}\$?[1-9][0-9]{0,5})?", ref):
                        raise ValueError()
                    c1, r1, c2, r2 = range_boundaries(ref)
                    height, width = dimensions[target]
                    if not 1 <= r1 <= r2 <= height or not 1 <= c1 <= c2 <= width:
                        raise ValueError()
                elif token.subtype == "NUMBER":
                    if not math.isfinite(float(token.value)) or abs(float(token.value)) > 1e100:
                        raise ValueError()
                elif token.subtype == "TEXT":
                    if len(token.value) > 200:
                        raise ValueError()
                elif token.subtype != "LOGICAL":
                    raise ValueError()
                want = False
            else:
                raise ValueError()
        if want or stack:
            raise ValueError()
    except Exception:
        raise ArtifactError("Use supported formulas referencing bounded cells in this workbook; external and dynamic formulas are not allowed.") from None
    return value


def workbook(spec, base):
    multiple = "sheets" in spec
    if set(spec)-{"format", "title", "rows", "chart", "charts", "sheets", "design", "layout"} or multiple and any(k in spec for k in ("rows", "chart", "charts", "layout")):
        raise ArtifactError("Use either rows or named sheets.")
    sheets = spec.get("sheets") if multiple else [{"name":"Data", "rows":spec.get("rows"), **{k:spec[k] for k in ("chart","charts","layout") if k in spec}}]
    if not isinstance(sheets, list) or not 1 <= len(sheets) <= 30:
        raise ArtifactError("A workbook supports 1–30 worksheets.")
    dimensions, order, total, text_size = {}, {}, 0, 0
    for index, item in enumerate(sheets):
        if not isinstance(item, dict) or set(item)-{"name", "rows", "chart", "charts", "layout"}:
            raise ArtifactError("Invalid worksheet fields.")
        name = item.get("name", "")
        rows = item.get("rows")
        if (not isinstance(name, str) or not name.strip() or len(name) > 31 or re.search(r"[\[\]:*?/\\'\x00-\x1f\ud800-\udfff\ufffe\uffff]", name)
                or name.casefold() in {n.casefold() for n in dimensions}):
            raise ArtifactError("Use distinct valid worksheet names up to 31 characters.")
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_WORKBOOK_ROWS or not isinstance(rows[0], list) or not 1 <= len(rows[0]) <= MAX_WORKBOOK_COLUMNS:
            raise ArtifactError("Each sheet supports 1–20,000 rows and up to 100 columns.")
        if any(not isinstance(r, list) or len(r) != len(rows[0]) for r in rows):
            raise ArtifactError("Spreadsheet rows must have equal widths.")
        dimensions[name] = (len(rows), len(rows[0]))
        order[name] = index
        total += len(rows)*len(rows[0])
    if total > MAX_CELLS:
        raise ArtifactError("Workbook exceeds 500,000 cells. Use the CSV workbook importer for larger tabular sources.")
    normalized = []
    for item in sheets:
        name = item["name"]
        rows = []
        for ri, row in enumerate(item["rows"], 1):
            cells = []
            for ci, cell in enumerate(row, 1):
                text_size += len(str(cell).encode("utf-8",errors="replace"))
                if text_size > MAX_WORKBOOK_TEXT:
                    raise ArtifactError("Workbook content exceeds 16 MiB of text.")
                if isinstance(cell, dict):
                    if set(cell) == {"formula"}:
                        cell = {"formula":safe_formula(cell["formula"], name, ri, ci, dimensions, order)}
                    elif set(cell) == {"value", "number_format"} and isinstance(cell["number_format"],str) and cell["number_format"] in NUMBER_FORMATS:
                        cell = {"value":plain(cell["value"], 500), "number_format":cell["number_format"]}
                    else:
                        raise ArtifactError("Invalid typed spreadsheet cell.")
                else:
                    cell = plain(cell, 500)
                cells.append(cell)
            rows.append(cells)
        output = {"name":name, "rows":rows}
        if "layout" in item:
            from artifact_design import sheet_layout
            output["layout"]=sheet_layout(item["layout"],dimensions[name][1])
        charts = item.get("charts", [item["chart"]] if "chart" in item else [])
        if "charts" in item and "chart" in item or not isinstance(charts, list) or len(charts) > 4:
            raise ArtifactError("Use up to four charts per worksheet.")
        checked = []
        for chart in charts:
            if not isinstance(chart, dict) or set(chart)-{"type", "title", "category_column", "value_column", "value_columns"}:
                raise ArtifactError("Invalid chart fields.")
            kind, cat = chart.get("type"), chart.get("category_column")
            columns = chart.get("value_columns", [chart.get("value_column")])
            if (kind not in ("bar", "line", "pie", "scatter") or type(cat) is not int or not 1 <= cat <= dimensions[name][1]
                    or not isinstance(columns, list) or not 1 <= len(columns) <= 5
                    or any(type(c) is not int or not 1 <= c <= dimensions[name][1] or c == cat for c in columns)
                    or len(set(columns)) != len(columns)
                    or kind == "pie" and len(columns) != 1 or not 2 <= len(rows) <= 10001):
                raise ArtifactError("Chart needs distinct valid columns and 1–10,000 data rows.")
            for row in rows[1:]:
                def value(v):return v.get("value") if isinstance(v,dict) and "value" in v else v
                if (any(type(value(row[c-1])) not in (int, float) for c in columns)
                        or type(value(row[cat-1])) not in ((int,float) if kind=="scatter" else (str,int,float))):
                    raise ArtifactError("Chart needs numeric series and plain categories.")
            normalized_chart = {"type":kind, "title":clean(chart.get("title", ""),160), "category_column":cat}
            normalized_chart["value_column" if "value_columns" not in chart else "value_columns"] = columns[0] if "value_columns" not in chart else columns
            checked.append(normalized_chart)
        if "chart" in item:
            output["chart"] = checked[0]
        elif checked:
            output["charts"] = checked
        normalized.append(output)
    from formula_dependencies import validate_acyclic, FormulaDependencyError
    try:
        validate_acyclic(normalized)
    except FormulaDependencyError as exc:
        raise ArtifactError(str(exc)) from None
    if multiple:
        return {**base, "sheets":normalized}
    return {**base, **{k:v for k,v in normalized[0].items() if k != "name"}}


def slide_chart(chart):
    if not isinstance(chart, dict) or set(chart)-{"type","labels","values","series","title"}:
        raise ArtifactError("Invalid presentation chart.")
    labels, kind = chart.get("labels"), chart.get("type")
    series = chart.get("series", [{"name":chart.get("title","Values"),"values":chart.get("values")}])
    if (kind not in ("bar","line","pie") or not isinstance(labels,list) or not 1<=len(labels)<=30
            or not isinstance(series,list) or not 1<=len(series)<=5 or kind=="pie" and len(series)!=1):
        raise ArtifactError("Use a bar, line or pie chart with up to 30 categories and five series.")
    output=[]
    for item in series:
        if (not isinstance(item,dict) or set(item)!={"name","values"} or not isinstance(item["values"],list)
                or len(item["values"])!=len(labels) or any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>1e100 for v in item["values"])):
            raise ArtifactError("Chart series must contain finite numbers matching the categories.")
        output.append({"name":clean(item["name"],100),"values":item["values"]})
    return {"type":kind,"labels":[clean(v,100) for v in labels],"series":output,"title":clean(chart.get("title",""),160)}


def validate(spec):
    if not isinstance(spec,dict) or spec.get("format") not in FORMATS:
        raise ArtifactError("Choose a supported file format.")
    fmt=spec["format"]
    base={"format":fmt,"title":clean(spec.get("title","APRIL output"),180).strip() or "APRIL output"}
    if "design" in spec:
        from artifact_design import design
        if fmt in {"txt","md"}:
            raise ArtifactError("Design settings require an Office or PDF export.")
        base["design"]=design(spec["design"])
    if fmt in ("txt","md","docx","pdf"):
        if set(spec)-{"format","title","body","blocks","design"}:
            raise ArtifactError("Invalid document fields.")
        result={**base,"body":clean(spec.get("body",""))}
        if "blocks" in spec:
            if fmt in ("txt","md"):
                raise ArtifactError("Structured blocks require DOCX or PDF.")
            result["blocks"]=document_blocks(spec["blocks"])
        return result
    if fmt=="xlsx":
        return workbook(spec,base)
    if set(spec)-{"format","title","slides","theme","design"} or spec.get("theme","light") not in ("light","dark"):
        raise ArtifactError("Invalid presentation fields.")
    slides=spec.get("slides")
    if not isinstance(slides,list) or not 1<=len(slides)<=40:
        raise ArtifactError("Presentation supports 1–40 slides.")
    output=[]
    for item in slides:
        if not isinstance(item,dict) or set(item)-{"title","layout","subtitle","bullets","left","right","headers","rows","chart","attachment","caption","notes","elements","metrics","insight"}:
            raise ArtifactError("Invalid slide fields.")
        layout=item.get("layout","bullets")
        row={"title":clean(item.get("title",""),180),"layout":layout}
        if layout=="custom":
            from artifact_design import slide_elements
            row["elements"]=slide_elements(item.get("elements"))
        elif layout=="dashboard":
            from artifact_design import dashboard_metrics
            row["metrics"]=dashboard_metrics(item.get("metrics"))
            row["insight"]=clean(item.get("insight",""),350)
        elif layout in ("title","section"):
            row["subtitle"]=clean(item.get("subtitle",""),2000)
        elif layout=="bullets":
            values=item.get("bullets",[])
            if not isinstance(values,list) or len(values)>8:
                raise ArtifactError("A slide supports up to eight bullets.")
            row["bullets"]=[clean(v,450) for v in values]
        elif layout=="two_column":
            for key in ("left","right"):
                values=item.get(key)
                if not isinstance(values,list) or len(values)>8:
                    raise ArtifactError("Each slide column supports up to eight text items.")
                row[key]=[clean(v,450) for v in values]
        elif layout=="table":
            row.update(table(item,12,8))
        elif layout=="chart":
            row["chart"]=slide_chart(item.get("chart"))
        elif layout=="image":
            row.update(image_spec(item))
        else:
            raise ArtifactError("Unsupported slide layout.")
        if "notes" in item:
            row["notes"]=clean(item["notes"],5000)
        output.append(row)
    return {**base,"theme":spec.get("theme","light"),"slides":output}
