"""Bounded, offline text extraction from explicitly selected attachment bytes.

No paths, external relationships, scripts, macros or network resources are read.
The index contains excerpts; it is not OCR and never substitutes for the original.
"""
import base64
import io
import re
import zipfile
import xml.etree.ElementTree as ET

MAX_TEXT = 180000
MAX_BYTES = 8 * 1024 * 1024
MAX_EXPANDED = 32 * 1024 * 1024
MAX_ENTRY = 8 * 1024 * 1024


class IndexError(ValueError):
    pass


def checked_archive(data):
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise IndexError("Document exceeds the extraction limit.")
    archive = zipfile.ZipFile(io.BytesIO(data))
    infos = archive.infolist()
    if len(infos) > 2500 or sum(i.file_size for i in infos) > MAX_EXPANDED:
        archive.close()
        raise IndexError("Document expands beyond the extraction limit.")
    if any(i.file_size > MAX_ENTRY or i.flag_bits & 1 for i in infos):
        archive.close()
        raise IndexError("Document contains an unsupported oversized or encrypted entry.")
    return archive


def _xml(archive, name):
    raw = archive.read(name)
    declarations=raw.replace(b"\x00",b"").upper()
    if b"<!DOCTYPE" in declarations or b"<!ENTITY" in declarations:
        raise IndexError("Document XML declarations are unsupported.")
    return ET.fromstring(raw)


def extract_text(data, suffix):
    """Return an honest index status. A failed index does not discard an attachment."""
    try:
        if not isinstance(data, bytes) or len(data) > MAX_BYTES:
            raise IndexError("Document exceeds the extraction limit.")
        pieces = []
        truncated = False
        units = 0
        if suffix == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data), strict=True)
            if reader.is_encrypted:
                raise IndexError("Encrypted PDFs cannot be indexed.")
            count = len(reader.pages)
            truncated = count > 120
            total = 0
            for number in range(min(count, 120)):
                page = reader.pages[number]
                # Bound extracted page content before running the layout parser.
                content = page.get_contents()
                if content is not None and len(content.get_data()) > 4 * 1024 * 1024:
                    truncated = True
                    continue
                text = page.extract_text() or ""
                pieces.append(f"[Page {number + 1}]\n{text[:30000]}")
                total += len(pieces[-1])
                units += 1
                if len(text) > 30000:
                    truncated = True
                if total >= MAX_TEXT:
                    truncated = True
                    break
        elif suffix in (".docx", ".pptx", ".xlsx"):
            with checked_archive(data) as archive:
                if suffix == ".docx":
                    root = _xml(archive, "word/document.xml")
                    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                    for paragraph in root.findall(".//w:p", ns):
                        pieces.append("".join(t.text or "" for t in paragraph.findall(".//w:t", ns)))
                    units = len(pieces)
                elif suffix == ".pptx":
                    names = sorted((n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide[0-9]+\.xml", n)),
                                   key=lambda n: int(re.search(r"slide([0-9]+)", n)[1]))
                    truncated = len(names) > 100
                    for index, name in enumerate(names[:100], 1):
                        root = _xml(archive, name)
                        texts = [n.text or "" for n in root.iter() if n.tag.endswith("}t")]
                        pieces.append(f"[Slide {index}]\n" + "\n".join(texts))
                    units = min(len(names), 100)
                else:
                    # Validate all XML before openpyxl parses it. Its reader never
                    # evaluates formulas; keep_links=False discards external links.
                    for name in archive.namelist():
                        if name.endswith((".xml", ".rels")):
                            _xml(archive, name)
                    from openpyxl import load_workbook
                    book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
                    try:
                        truncated = len(book.worksheets) > 20
                        total = 0
                        for sheet in book.worksheets[:20]:
                            pieces.append("[Sheet " + sheet.title + "]")
                            units += 1
                            if (sheet.max_row or 0) > 2000 or (sheet.max_column or 0) > 50:
                                truncated = True
                            for row in sheet.iter_rows(min_row=1, max_row=min(sheet.max_row or 2000, 2000),
                                                       max_col=min(sheet.max_column or 50, 50), values_only=True):
                                line = "\t".join("" if value is None else str(value)[:1000] for value in row)
                                pieces.append(line)
                                total += len(line)
                                if total >= MAX_TEXT:
                                    truncated = True
                                    break
                            if total >= MAX_TEXT:
                                break
                    finally:
                        book.close()
        else:
            return {"text": "", "status": "No embedded text index for this format.", "truncated": False, "units": 0}
        text = "\n".join(pieces).replace("\x00", "")
        truncated = truncated or len(text) > MAX_TEXT
        text = text[:MAX_TEXT]
        # Page labels alone do not mean a scanned PDF has extractable text.
        has_text = bool(re.sub(r"\[(?:Page|Slide|Sheet) [^\]]+\]", "", text).strip())
        return {"text": text if has_text else "", "status": "Indexed text excerpt" if has_text else "No embedded text; OCR was not performed.",
                "truncated": truncated, "units": units}
    except ImportError:
        return {"text": "", "status": "Text extraction dependency is unavailable.", "truncated": False, "units": 0}
    except Exception:
        return {"text": "", "status": "Text could not be extracted within the safe document limits.", "truncated": False, "units": 0}


def index_attachment(row):
    """Index only already authorized bytes held in an attachment, never a path."""
    part = row.get("part", {}) if isinstance(row, dict) else {}
    if part.get("type") == "input_text" and isinstance(part.get("text"), str):
        value = part["text"]
        return {"text": value[:MAX_TEXT], "status": "Indexed text excerpt", "truncated": len(value) > MAX_TEXT or "[Attachment excerpt truncated" in value, "units": 1}
    if part.get("type") == "input_image":
        raw=part.get("image_url","")
        if isinstance(raw,str) and raw.startswith("data:image/") and ";base64," in raw and len(raw)<=MAX_BYTES*4//3+500:
            try:
                from image_text import extract_image_text
                return extract_image_text(base64.b64decode(raw.split(";base64,",1)[1],validate=True))
            except (ValueError,TypeError):
                pass
        return {"text":"","status":"Image OCR is unavailable for this attachment.","truncated":False,"units":0}
    raw = part.get("file_data", "")
    if not isinstance(raw, str) or len(raw) > MAX_BYTES * 4 // 3 + 500 or ";base64," not in raw:
        return {"text": "", "status": "No embedded text index for this format.", "truncated": False, "units": 0}
    try:
        data = base64.b64decode(raw.split(";base64,", 1)[1], validate=True)
    except (ValueError, TypeError):
        return {"text": "", "status": "Invalid document encoding.", "truncated": False, "units": 0}
    name = row.get("name", "")
    suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return extract_text(data, suffix)
