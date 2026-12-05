"""Large native-selected CSV exports without serializing every row through chat.

The CSV bytes are fixed before validation. Strings remain literal (including
formula-like cells); optional number conversion preserves leading-zero IDs.
"""
import csv
import hashlib
import io
import math
import os
import re
import stat
from pathlib import Path

from artifacts import ArtifactError

MAX_SOURCE = 32 * 1024 * 1024
MAX_ROWS = 100000
MAX_COLUMNS = 100
MAX_CELLS = 1000000
MAX_OUTPUT = 64 * 1024 * 1024


def read_selected(path):
    path=Path(path)
    if path.suffix.lower() not in {".csv",".tsv"}:
        raise ArtifactError("Choose a CSV or TSV file.")
    fd=os.open(path,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0))
    with os.fdopen(fd,"rb") as handle:
        info=os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=MAX_SOURCE:
            raise ArtifactError("Choose an ordinary CSV/TSV file up to 32 MiB.")
        raw=handle.read(MAX_SOURCE+1)
    if not raw or len(raw)>MAX_SOURCE:
        raise ArtifactError("CSV source exceeds 32 MiB.")
    return raw


def _value(value,infer):
    if len(value)>32767 or any(c in value for c in ("\x00","\ufffe","\uffff")) or any(ord(c)<32 and c not in "\r\n\t" for c in value):
        raise ArtifactError("A CSV cell contains unsupported controls or exceeds Excel's 32,767-character limit.")
    candidate=value.strip()
    if infer and re.fullmatch(r"[+-]?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]{1,3})?",candidate):
        # Excel retains only 15 significant digits; longer identifiers stay text.
        significant=re.sub(r"[^0-9]","",candidate.split("e")[0].split("E")[0]).lstrip("0")
        if len(significant)<=15:
            number=float(candidate) if any(c in candidate for c in ".eE") else int(candidate)
            if math.isfinite(number) and abs(number)<=1e100:return number
    return value


def _rows(raw,delimiter):
    try:
        stream=io.StringIO(raw.decode("utf-8-sig"),newline="")
        yield from csv.reader(stream,delimiter=delimiter,strict=True)
    except (UnicodeError,csv.Error):
        raise ArtifactError("The source must be valid UTF-8 CSV/TSV with ordinary quoted cells.") from None


def create_workbook(raw,*,delimiter=",",infer_numbers=True):
    if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_SOURCE or delimiter not in {",","\t",";","|"} or type(infer_numbers) is not bool:
        raise ArtifactError("Choose a supported delimiter and a CSV source up to 32 MiB.")
    count,width,numeric,formula_like=0,None,0,0;preview=[];widths=[]
    for row in _rows(raw,delimiter):
        if width is None:
            width=len(row)
            if not 1<=width<=MAX_COLUMNS:raise ArtifactError("CSV workbooks support 1–100 columns.")
            widths=[12]*width
        count+=1
        if count>MAX_ROWS or count*width>MAX_CELLS:raise ArtifactError("CSV workbook exceeds 100,000 rows or 1,000,000 cells.")
        if len(row)!=width:raise ArtifactError("CSV row "+str(count)+" has a different column count. Fix the source or choose its delimiter.")
        values=[_value(value,infer_numbers and count>1) for value in row]
        numeric+=sum(type(value) in (int,float) for value in values)
        formula_like+=sum(isinstance(value,str) and value.lstrip().startswith(("=","+","-","@")) for value in values)
        if count<=20:preview.append(values)
        if count<=100:
            widths=[min(48,max(old,len(str(value))+2)) for old,value in zip(widths,values)]
    if not count:raise ArtifactError("CSV source is empty.")
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font,PatternFill
    from openpyxl.utils import get_column_letter
    book=Workbook(write_only=True);sheet=book.create_sheet("Data");sheet.freeze_panes="A2"
    sheet.auto_filter.ref="A1:"+get_column_letter(width)+str(count)
    for index,value in enumerate(widths,1):sheet.column_dimensions[get_column_letter(index)].width=value
    bold=Font(bold=True,color="FFFFFF");fill=PatternFill("solid",fgColor="2878B5")
    output=io.BytesIO()
    try:
        for index,row in enumerate(_rows(raw,delimiter),1):
            cells=[]
            for value in row:
                value=_value(value,infer_numbers and index>1);cell=WriteOnlyCell(sheet,value=value)
                if isinstance(value,str):cell.data_type="s"
                if index==1:cell.font=bold;cell.fill=fill
                cells.append(cell)
            sheet.append(cells)
        book.save(output)
    finally:
        book.close()
    data=output.getvalue()
    if len(data)>MAX_OUTPUT:raise ArtifactError("Generated workbook exceeds 64 MiB.")
    return {"data":data,"rows":count,"columns":width,"cells":count*width,"preview":preview,
            "numeric_cells":numeric,"literal_formula_like_cells":formula_like,"source_sha256":hashlib.sha256(raw).hexdigest(),
            "sha256":hashlib.sha256(data).hexdigest(),"note":"First row is a header. Formula-like strings and identifiers stay literal. Numeric conversion applies only when selected; this does not execute formulas or macros."}
