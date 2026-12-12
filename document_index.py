"""Bounded, offline text extraction from explicitly selected attachment bytes.

No paths, external relationships, scripts, macros or network resources are read.
The index contains excerpts and never substitutes for the original. Scanned PDF
OCR is a separate explicit action on selected pages.
"""
import base64
import hashlib
import io
import re
import posixpath
import zipfile
import xml.etree.ElementTree as ET

MAX_TEXT = 180000
from attachments import MAX_FILE_BYTES as MAX_BYTES
MAX_EXPANDED = 32 * 1024 * 1024
MAX_ENTRY = 8 * 1024 * 1024
CHUNK_VERSION = 1
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 180
MAX_CHUNKS = 256


def text_chunks(text):
    """Stable passages with offsets in the extracted text, never invented pages.

    Page/slide/sheet labels come from the extractor. Plain text uses character
    offsets. Overlap protects sentences at a boundary; retrieval removes near
    duplicate overlapping hits. No filesystem or model is involved.
    """
    if not isinstance(text, str):
        return []
    text = text[:MAX_TEXT]
    labels = list(re.finditer(r"(?m)^\[(Page [0-9]+(?: · OCR)?|Slide [0-9]+|Sheet [^\]\n]+)\]", text))
    output, start, label_index = [], 0, -1
    while start < len(text) and len(output) < MAX_CHUNKS:
        while label_index + 1 < len(labels) and labels[label_index + 1].start() <= start:
            label_index += 1
        end = min(len(text), start + CHUNK_SIZE)
        if end < len(text):
            boundary = text.rfind("\n", start + CHUNK_SIZE // 2, end)
            if boundary > start:
                end = boundary
        passage = text[start:end]
        if passage.strip():
            locations = ([labels[label_index].group(1)] if label_index >= 0 else [])
            locations += [marker.group(1) for marker in labels[label_index+1:] if start <= marker.start() < end]
            output.append({"ordinal": len(output) + 1, "start": start, "end": end,
                           "location": " / ".join(dict.fromkeys(locations)) if locations else "Text",
                           "text": passage, "digest": hashlib.sha256(passage.encode("utf-8")).hexdigest()})
        if end == len(text):
            break
        start = max(start + 1, end - CHUNK_OVERLAP)
    return output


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


def slide_paths(archive):
    """Presentation order is defined by relationships, not numbered filenames."""
    root=_xml(archive,"ppt/presentation.xml")
    relations=_xml(archive,"ppt/_rels/presentation.xml.rels")
    mapping={row.get("Id"):row for row in relations}
    output=[]
    for node in root.findall(".//{http://schemas.openxmlformats.org/presentationml/2006/main}sldId"):
        ident=node.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
        relation=mapping.get(ident)
        if relation is None or relation.get("TargetMode")=="External":
            raise IndexError("The presentation contains an unavailable slide relationship.")
        target=posixpath.normpath(posixpath.join("ppt",relation.get("Target","")))
        if not re.fullmatch(r"ppt/slides/slide[0-9]+\.xml",target) or target not in archive.namelist():
            raise IndexError("The presentation contains an unsupported slide path.")
        output.append(target)
    return output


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
                    names = slide_paths(archive)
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


def ocr_pdf(data, pages=None, renderer=None, recognizer=None):
    """On-device OCR of a bounded, owner-selected PDF page set.

    The injectable renderer/recognizer let offline tests verify limits without
    claiming macOS framework execution. Missing native support is reported.
    """
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise IndexError("Choose a PDF within the 32 MiB OCR limit.")
    if pages is not None and (not isinstance(pages, list) or not 1 <= len(pages) <= 20
            or any(type(page) is not int or page < 1 for page in pages) or len(set(pages)) != len(pages)):
        raise IndexError("Choose up to twenty distinct positive page numbers.")
    try:
        from pypdf import PdfReader
        from image_text import render_pdf_pages, extract_image_text
        reader = PdfReader(io.BytesIO(data), strict=True)
        if reader.is_encrypted:
            raise IndexError("Encrypted PDFs cannot be indexed with OCR.")
        count = len(reader.pages)
        if count == 0:
            raise IndexError("The selected PDF has no pages.")
        selected = sorted(pages) if pages is not None else list(range(1, min(count, 20)+1))
        if any(page > count for page in selected):
            raise IndexError("One of the selected pages is outside this PDF.")
        # Bound compressed-page expansion before the native rasterizer sees it.
        for number in selected:
            content = reader.pages[number-1].get_contents()
            if content is not None and len(content.get_data()) > 4*1024*1024:
                raise IndexError("A selected PDF page exceeds the OCR content limit.")
        pieces, processed, total = [], [], 0
        truncated = len(selected) < count
        for number, image in (renderer or render_pdf_pages)(data, selected):
            if number not in selected or number in processed or len(processed) >= 20:
                raise IndexError("The PDF renderer returned an unexpected page.")
            result = extract_image_text(image, recognizer=recognizer)
            processed.append(number)
            if result["units"] == 0:
                raise IndexError(result["status"])
            text = result["text"][:30000]
            pieces.append(f"[Page {number} · OCR]\n{text}")
            total += len(pieces[-1])
            truncated = truncated or result["truncated"] or len(result["text"]) > 30000
            if total >= MAX_TEXT:
                truncated = True
                break
        if not processed:
            raise IndexError("No PDF pages could be processed.")
        text = "\n\n".join(pieces)
        return {"text": text[:MAX_TEXT], "status": "Apple Vision PDF OCR excerpt; verify transcription. " + str(len(processed)) + " of " + str(count) + " pages processed.",
                "truncated": truncated or len(processed) < len(selected), "units": len(processed), "ocr": True, "pages": processed, "page_count": count}
    except IndexError:
        raise
    except ImportError:
        raise IndexError("PDF OCR needs the installed document and Apple Vision components.") from None
    except Exception:
        raise IndexError("PDF OCR is unavailable or this PDF could not be safely rendered. On-device PDF OCR requires the macOS app.") from None
