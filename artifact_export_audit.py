"""Inspect the bytes actually exported before presenting an artifact review.

The inventory verifies native structure, not visual correctness or calculations.
It contains counts and bounded diagnostics only, never hidden document content.
"""
import hashlib
import io
import math
from collections import Counter
import zipfile
from xml.etree import ElementTree

from artifacts import ArtifactError


def inspect_export(spec, raw):
    output = {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "format": spec["format"],
              "checks": [], "warnings": [], "inventory": [],
              "note": "Inspected the exact export bytes for native structure and content preservation. Layout heuristics, extracted text and object counts do not establish visual quality or formula results."}
    def check(message):
        if len(output["checks"]) < 12:
            output["checks"].append(message)
    def warn(message, page=1, location=""):
        if len(output["warnings"]) < 40:
            output["warnings"].append({"page": page, "check": message, "location": location,
                                       "page_exact": spec["format"] in {"pdf", "pptx"}, "source": "export"})
    try:
        if spec["format"] == "xlsx":
            from openpyxl import load_workbook
            source = spec.get("sheets", [{"name": "Data", **{key: spec[key] for key in ("rows", "charts", "chart") if key in spec}}])
            book = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
            try:
                if book.sheetnames != [sheet["name"] for sheet in source]:
                    raise ArtifactError("The exported workbook does not preserve the requested worksheet names and order.")
                total_formulas = 0
                for sheet, expected in zip(book.worksheets, source):
                    sheet.reset_dimensions()
                    found_rows = 0; formulas = 0; wide_integers = 0
                    width = len(expected["rows"][0])
                    for row in sheet.iter_rows():
                        if found_rows >= len(expected["rows"]) or len(row) != width:
                            raise ArtifactError("The exported workbook has unexpected row or column dimensions.")
                        for cell, value in zip(row, expected["rows"][found_rows]):
                            target = value.get("formula", value.get("value")) if isinstance(value, dict) else value
                            actual = cell.value
                            if target == "" and actual is None:
                                continue  # XLSX serializes empty text cells without a value.
                            if isinstance(target, str):
                                formula = isinstance(value, dict) and "formula" in value
                                if actual != target or (cell.data_type == "f") != formula:
                                    raise ArtifactError("The exported workbook changed a text or formula cell: " + sheet.title + "!" + cell.coordinate)
                                formulas += bool(formula)
                            elif type(target) in (int, float):
                                if type(actual) not in (int, float) or not math.isclose(actual, target, rel_tol=1e-14, abs_tol=0):
                                    raise ArtifactError("The exported workbook changed a numeric cell: " + sheet.title + "!" + cell.coordinate)
                                wide_integers += type(target) is int and abs(target) > 2**53
                            elif actual != target or type(actual) is not type(target):
                                raise ArtifactError("The exported workbook changed a cell value: " + sheet.title + "!" + cell.coordinate)
                        found_rows += 1
                    if found_rows != len(expected["rows"]):
                        raise ArtifactError("The exported workbook lost one or more requested rows.")
                    total_formulas += formulas
                    output["inventory"].append({"worksheet": sheet.title, "rows": found_rows, "columns": width, "formula_cells": formulas})
                    if formulas:
                        warn("Formula cells are preserved as formulas. Values are not calculated by APRIL; inspect recalculated results in your spreadsheet application.", location=sheet.title)
                    if wide_integers:
                        warn("Large numeric identifiers may exceed spreadsheet integer precision. Store identifiers as text when every digit matters.", location=sheet.title)
                check("Worksheet names, dimensions, text/formula types and numeric values match the requested workbook within numeric precision.")
                with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                    charts = sum(name.startswith("xl/charts/chart") and name.endswith(".xml") for name in archive.namelist())
                expected_charts = sum(len(sheet.get("charts", [sheet["chart"]] if "chart" in sheet else [])) for sheet in source)
                if charts != expected_charts:
                    raise ArtifactError("The exported workbook did not preserve the requested editable charts.")
                output["chart_count"] = charts
                check("Editable chart count matches the requested workbook.")
            finally:
                book.close()
        elif spec["format"] == "pptx":
            from pptx import Presentation
            deck = Presentation(io.BytesIO(raw))
            if len(deck.slides) != len(spec["slides"]):
                raise ArtifactError("The exported presentation has an unexpected slide count.")
            for page, (slide, expected) in enumerate(zip(deck.slides, spec["slides"]), 1):
                texts = [shape for shape in slide.shapes if shape.has_text_frame and shape.text.strip()]
                layout = expected["layout"]
                expected_texts = [element["text"] for element in expected.get("elements", []) if element["type"] == "text"] if layout == "custom" else [expected["title"]]
                if layout in ("title", "section"):
                    expected_texts.append(expected.get("subtitle", ""))
                elif layout == "bullets":
                    expected_texts.append("\n".join("• " + value for value in expected["bullets"]))
                elif layout == "two_column":
                    expected_texts.extend("\n".join(expected[key]) for key in ("left", "right"))
                elif layout == "dashboard":
                    expected_texts.extend(value for metric in expected["metrics"] for value in (metric["label"], metric["value"], metric["detail"]))
                    expected_texts.append(expected["insight"])
                elif layout == "image":
                    expected_texts.append(expected["caption"])
                actual_texts = Counter(shape.text for shape in texts)
                if any(actual_texts[value] < count for value, count in Counter(value for value in expected_texts if value.strip()).items()):
                    raise ArtifactError("An exported slide changed or omitted requested visible text.")
                images = sum(shape.shape_type == 13 for shape in slide.shapes)
                charts = sum(shape.has_chart for shape in slide.shapes)
                tables = sum(shape.has_table for shape in slide.shapes)
                expected_images = sum(element["type"] == "image" for element in expected.get("elements", [])) if expected["layout"] == "custom" else int(expected["layout"] == "image")
                if images != expected_images or charts != int(expected["layout"] == "chart") or tables != int(expected["layout"] == "table"):
                    raise ArtifactError("An exported slide lost a requested image, editable chart or table.")
                if layout == "table":
                    from artifact_render import _cell
                    table = next(shape.table for shape in slide.shapes if shape.has_table)
                    expected_rows = [expected["headers"], *expected["rows"]]
                    if len(table.rows) != len(expected_rows) or len(table.columns) != len(expected["headers"]):
                        raise ArtifactError("An exported presentation table changed dimensions.")
                    if any(table.cell(r, c).text != _cell(value).replace("\r\n", "\n").replace("\r", "\n")
                           for r, values in enumerate(expected_rows) for c, value in enumerate(values)):
                        raise ArtifactError("An exported presentation table changed requested cell text.")
                for index, shape in enumerate(slide.shapes, 1):
                    if min(shape.left, shape.top) < -9144 or shape.left+shape.width > deck.slide_width+9144 or shape.top+shape.height > deck.slide_height+9144:
                        warn("An exported object extends beyond the slide. Inspect and reposition it.", page, "Shape " + str(index))
                output["inventory"].append({"page": page, "text_boxes": len(texts), "images": images, "editable_charts": charts, "editable_tables": tables})
                if expected.get("notes") and slide.notes_slide.notes_text_frame.text != expected["notes"]:
                    raise ArtifactError("The exported presentation changed the requested speaker notes.")
            check("Slide count, requested visible text, native image/chart/table counts, table cell text and speaker notes match the presentation.")
            check("Inspected exported object bounds against each slide's actual dimensions.")
        elif spec["format"] == "docx":
            from docx import Document
            doc = Document(io.BytesIO(raw))
            from artifact_render import _blocks
            blocks = _blocks(spec)
            expected_texts = [spec["title"]]
            for block in blocks:
                if block["type"] in ("heading", "paragraph", "quote"):
                    expected_texts.append(block["text"])
                elif block["type"] in ("bullets", "numbered"):
                    expected_texts.extend(block["items"])
                elif block["type"] == "image":
                    expected_texts.append(block["caption"])
            actual_texts = Counter(paragraph.text for paragraph in doc.paragraphs)
            if any(actual_texts[value] < count for value, count in Counter(value for value in expected_texts if value.strip()).items()):
                raise ArtifactError("The exported document changed or omitted requested paragraph text.")
            expected_tables = [block for block in blocks if block["type"] == "table"]
            if len(doc.tables) != len(expected_tables):
                raise ArtifactError("The exported document did not preserve its requested tables.")
            for table, expected in zip(doc.tables, expected_tables):
                if len(table.rows) != len(expected["rows"])+1 or len(table.columns) != len(expected["headers"]):
                    raise ArtifactError("An exported document table has unexpected dimensions.")
                from artifact_render import _cell
                for row, values in zip(table.rows, [expected["headers"], *expected["rows"]]):
                    if any(cell.text != _cell(value).replace("\r\n", "\n").replace("\r", "\n")
                           for cell, value in zip(row.cells, values)):
                        raise ArtifactError("An exported document table changed requested cell text.")
            if len(doc.inline_shapes) != sum(block["type"] == "image" for block in blocks):
                raise ArtifactError("The exported document did not preserve its selected images.")
            output["inventory"] = [{"paragraphs": len(doc.paragraphs), "editable_tables": len(doc.tables), "images": len(doc.inline_shapes), "sections": len(doc.sections)}]
            check("Requested paragraph text, native document table dimensions and cell text, and selected image count match the document.")
        elif spec["format"] == "pdf":
            from pypdf import PdfReader
            doc = PdfReader(io.BytesIO(raw), strict=True)
            if doc.is_encrypted or not 1 <= len(doc.pages) <= 500:
                raise ArtifactError("The exported PDF has unsupported encryption or page count.")
            original_text = str(spec)
            for number, page in enumerate(doc.pages, 1):
                content = page.get_contents()
                if content is not None and len(content.get_data()) > 4*1024*1024:
                    raise ArtifactError("An exported PDF page exceeds the inspection limit.")
                extracted = page.extract_text() or ""
                output["inventory"].append({"page": number, "extracted_characters": len(extracted),
                    "width_points": round(float(page.mediabox.width), 2), "height_points": round(float(page.mediabox.height), 2)})
                if any(glyph in extracted and glyph not in original_text for glyph in ("\x00", "\ufffd", "\u25a0")):
                    warn("Extracted PDF text contains a replacement glyph absent from the source. Inspect font coverage and non-Latin characters.", number)
            check("PDF pages are readable and within the bounded review size.")
        else:
            raise ArtifactError("Native export inspection supports PDF and Office artifacts.")
        if spec["format"] != "pdf":
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                for entry in archive.infolist():
                    if entry.filename.endswith(".rels"):
                        root = ElementTree.fromstring(archive.read(entry))
                        if any(item.attrib.get("TargetMode") == "External" for item in root):
                            raise ArtifactError("The generated Office export unexpectedly references an external resource.")
            check("Generated Office package has no external resource relationships.")
        return output
    except ArtifactError:
        raise
    except Exception:
        raise ArtifactError("The generated file could not pass bounded native structure inspection. Regenerate it before reviewing.") from None
