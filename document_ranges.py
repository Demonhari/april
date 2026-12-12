"""Read bounded ranges from already selected library bytes, beyond an excerpt.

No filesystem or network access. The original bytes are identified by a digest;
range and truncation metadata prevent a selected excerpt posing as a full read.
"""
import base64
import hashlib
import io
import re

from document_index import IndexError, MAX_BYTES, checked_archive, _xml, slide_paths

MAX_RANGE_TEXT = 60000
RANGE_LIMITS = {"pages":20, "slides":20, "paragraphs":100, "rows":250, "lines":200}


def read_range(attachment, unit, start, end, sheet=""):
    if unit not in RANGE_LIMITS or type(start) is not int or type(end) is not int or not 1<=start<=end<=100000 or end-start+1>RANGE_LIMITS[unit]:
        raise IndexError("Choose a bounded positive range: 20 pages/slides, 100 paragraphs, 250 rows or 200 lines.")
    if not isinstance(sheet,str) or len(sheet)>100:
        raise IndexError("Choose the exact worksheet name.")
    name = attachment.get("name","")
    part = attachment.get("part",{})
    suffix = "."+name.rsplit(".",1)[-1].casefold() if "." in name else ""
    rows, total, limited = [], 0, False
    if part.get("type")=="input_text" and isinstance(part.get("text"),str):
        if unit!="lines":
            raise IndexError("Use line numbers for a text attachment.")
        raw=part["text"].encode("utf-8")
        lines=part["text"].splitlines(); total=len(lines)
        rows=[(n,lines[n-1]) for n in range(start,min(end,total)+1)]
        limited="[Attachment excerpt truncated" in part["text"]
    else:
        encoded=part.get("file_data","")
        if not isinstance(encoded,str) or ";base64," not in encoded or len(encoded)>MAX_BYTES*4//3+500:
            raise IndexError("This library entry has no readable original document bytes.")
        try:
            raw=base64.b64decode(encoded.split(";base64,",1)[1],validate=True)
        except (ValueError,TypeError):
            raise IndexError("Invalid document encoding.") from None
        if len(raw)>MAX_BYTES:
            raise IndexError("Original document exceeds the 32 MiB range-read limit.")
        if suffix==".pdf" and unit=="pages":
            from pypdf import PdfReader
            reader=PdfReader(io.BytesIO(raw),strict=True)
            if reader.is_encrypted:
                raise IndexError("Encrypted PDF pages cannot be read.")
            total=len(reader.pages)
            for n in range(start,min(end,total)+1):
                page=reader.pages[n-1]; contents=page.get_contents()
                if contents is not None and len(contents.get_data())>4*1024*1024:
                    raise IndexError("A requested PDF page expands beyond the limit.")
                rows.append((n,page.extract_text() or "[No embedded text; select this page for OCR.]"))
        elif suffix in {".docx",".pptx",".xlsx"}:
            with checked_archive(raw) as archive:
                if suffix==".docx" and unit=="paragraphs":
                    root=_xml(archive,"word/document.xml"); ns={"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                    paras=root.findall(".//w:p",ns); total=len(paras)
                    rows=[(n,"".join(t.text or "" for t in paras[n-1].findall(".//w:t",ns))) for n in range(start,min(end,total)+1)]
                elif suffix==".pptx" and unit=="slides":
                    slides=slide_paths(archive)
                    total=len(slides)
                    for n in range(start,min(end,total)+1):
                        root=_xml(archive,slides[n-1]); rows.append((n,"\n".join(t.text or "" for t in root.iter() if t.tag.endswith("}t"))))
                elif suffix==".xlsx" and unit=="rows":
                    for entry in archive.namelist():
                        if entry.endswith((".xml",".rels")):
                            _xml(archive,entry)
                    from openpyxl import load_workbook
                    book=load_workbook(io.BytesIO(raw),read_only=True,data_only=False,keep_links=False)
                    try:
                        names=book.sheetnames
                        if not sheet:
                            return {"name":name,"unit":"rows","sheets":names,"requires_sheet":True,"source_sha256":hashlib.sha256(raw).hexdigest()}
                        if sheet not in names:
                            raise IndexError("Worksheet not found in this document.")
                        tab=book[sheet]; total=tab.max_row or 0; limited=(tab.max_column or 0)>50
                        for n,values in enumerate(tab.iter_rows(min_row=start,max_row=min(end,total),max_col=min(tab.max_column or 50,50),values_only=True),start):
                            rows.append((n,"\t".join("" if v is None else str(v) for v in values)))
                    finally:
                        book.close()
                else:
                    raise IndexError("Choose paragraphs for DOCX, slides for PPTX, or rows and a worksheet for XLSX.")
        else:
            raise IndexError("This document format does not support the selected range unit.")
    if start>total or not rows:
        raise IndexError("The selected range is outside this document.")
    pieces, included, used, truncated_units = [], [], 0, []
    for number,text in rows:
        heading=f"[{unit.rstrip('s').title()} {number}"+(" · "+sheet if sheet else "")+"]\n"
        available=MAX_RANGE_TEXT-used-len(heading)-2
        if available<=0:
            limited=True; break
        excerpt=text[:available]
        if len(excerpt)<len(text):
            limited=True; truncated_units.append(number)
        pieces.append(heading+excerpt); included.append(number); used+=len(heading)+len(excerpt)+2
        if truncated_units:
            break
    return {"name":name,"unit":unit,"sheet":sheet,"start":start,"end":included[-1],"total_units":total,
            "requested_end":end,"text":"\n\n".join(pieces),"source_sha256":hashlib.sha256(raw).hexdigest(),
            "truncated":limited,"truncated_units":truncated_units,
            "next_start":included[-1]+1 if included[-1]<total else None,
            "coverage":"Only the returned range was read; unreturned units were not inspected. Spreadsheet ranges include the first 50 columns."}
