"""Reviewable edits to selected Office files, returned as a separate byte copy."""
import base64
import io
import re
import xml.etree.ElementTree as ET

from artifacts import ArtifactError, clean
from artifact_schema import plain
from document_index import checked_archive


def validate_edit(spec):
    if not isinstance(spec, dict) or set(spec)-{"format","title","source_name","changes"} or spec.get("format") not in ("docx","xlsx","pptx"):
        raise ArtifactError("Choose a DOCX, XLSX or PPTX edit proposal.")
    result={"format":spec["format"],"title":clean(spec.get("title","Edited copy"),180)}
    if "source_name" in spec:
        result["source_name"]=clean(spec["source_name"],180)
    changes=spec.get("changes")
    if not isinstance(changes,list) or not 1<=len(changes)<=100:
        raise ArtifactError("An edit supports 1–100 explicit changes.")
    normalized=[]
    for change in changes:
        if not isinstance(change,dict):
            raise ArtifactError("Invalid document change.")
        if "operation" in change:
            from document_structure import validate_operation
            normalized.append(validate_operation(result["format"],change))
            continue
        if result["format"]=="xlsx":
            if set(change)-{"sheet","cell","value","expected_value"} or not {"sheet","cell","value"}<=set(change):
                raise ArtifactError("A spreadsheet change needs sheet, cell and value.")
            sheet=clean(change["sheet"],31)
            cell=change["cell"]
            if not isinstance(cell,str) or not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,4}",cell):
                raise ArtifactError("Use an explicit worksheet cell address.")
            from openpyxl.utils.cell import coordinate_from_string,column_index_from_string
            column,row=coordinate_from_string(cell)
            if row>20000 or column_index_from_string(column)>100:
                raise ArtifactError("Cell edits are limited to the first 20,000 rows and 100 columns.")
            item={"sheet":sheet,"cell":cell,"value":plain(change["value"],2000)}
            if "expected_value" in change:
                item["expected_value"]=plain(change["expected_value"],2000)
        else:
            if set(change)!={"find","replace","expected_occurrences"}:
                raise ArtifactError("Text changes need exact find/replace text and an expected occurrence count.")
            find=clean(change["find"],4000)
            replacement=clean(change["replace"],8000)
            count=change["expected_occurrences"]
            if not find or type(count) is not int or not 1<=count<=1000:
                raise ArtifactError("Choose nonempty exact text and 1–1,000 expected occurrences.")
            item={"find":find,"replace":replacement,"expected_occurrences":count}
        normalized.append(item)
    result["changes"]=normalized
    return result


def _source_bytes(source,spec):
    if not isinstance(source,dict) or not isinstance(source.get("name"),str) or not source["name"].lower().endswith("."+spec["format"]):
        raise ArtifactError("Select an original file matching the proposed format.")
    if spec.get("source_name") and source["name"]!=spec["source_name"]:
        raise ArtifactError("Selected filename does not match the proposal.")
    part=source.get("part",{})
    encoded=part.get("file_data","")
    if part.get("type")!="input_file" or not isinstance(encoded,str) or ";base64," not in encoded or len(encoded)>46*1024*1024:
        raise ArtifactError("Select a supported file attachment.")
    try:
        data=base64.b64decode(encoded.split(";base64,",1)[1],validate=True)
        with checked_archive(data) as archive:
            for name in archive.namelist():
                lower=name.lower()
                if any(marker in lower for marker in ("vbaproject", "activex/", "oleobject", "externallinks/")):
                    raise ArtifactError("This file contains active or external content that cannot be preserved in an edited copy.")
                if name.endswith((".xml",".rels")):
                    raw=archive.read(name)
                    declarations=raw.replace(b"\x00",b"").upper()
                    if b"<!DOCTYPE" in declarations or b"<!ENTITY" in declarations:
                        raise ArtifactError("Unsupported document XML.")
                    root=ET.fromstring(raw)
                    if name.endswith(".rels"):
                        for relationship in root:
                            if relationship.get("TargetMode")=="External" and not relationship.get("Type","").endswith("/hyperlink"):
                                raise ArtifactError("Externally linked document resources cannot be copied.")
        return data
    except ArtifactError:
        raise
    except Exception:
        raise ArtifactError("Could not read the selected Office file safely.") from None


def _replace_nodes(nodes,find,replacement):
    original=[node.text or "" for node in nodes]
    body="".join(original)
    matches=list(re.finditer(re.escape(find),body))
    offsets=[]
    position=0
    for text in original:
        offsets.append((position,position+len(text)))
        position+=len(text)
    for match in reversed(matches):
        start,end=match.span()
        first=next(i for i,(a,b) in enumerate(offsets) if a<=start<b)
        last=next(i for i,(a,b) in enumerate(offsets) if a<end<=b)
        left,right=start-offsets[first][0],end-offsets[last][0]
        if first==last:
            text=nodes[first].text or ""
            nodes[first].text=text[:left]+replacement+text[right:]
        else:
            nodes[first].text=(nodes[first].text or "")[:left]+replacement
            for i in range(first+1,last):
                nodes[i].text=""
            nodes[last].text=(nodes[last].text or "")[right:]
        for i in range(first,last+1):
            nodes[i].set("{http://www.w3.org/XML/1998/namespace}space","preserve")
    return len(matches)


def prepare_file_edit(source,spec):
    """Build immutable edited bytes and a review payload; no filesystem writes."""
    spec=validate_edit(spec)
    data=_source_bytes(source,spec)
    output=io.BytesIO()
    preview=[]
    if spec["format"]=="xlsx":
        from openpyxl import load_workbook
        book=load_workbook(io.BytesIO(data),keep_links=False)
        try:
            if len(book.worksheets)>30 or sum((s.max_row or 0)*(s.max_column or 0) for s in book.worksheets)>500000:
                raise ArtifactError("Workbook exceeds the edited-copy limit.")
            for change in spec["changes"]:
                if "operation" in change:
                    from document_structure import apply_operation
                    preview.append(apply_operation(book,"xlsx",change))
                    continue
                if change["sheet"] not in book.sheetnames:
                    raise ArtifactError("The requested worksheet does not exist.")
                cell=book[change["sheet"]][change["cell"]]
                before=cell.value
                if "expected_value" in change and before!=change["expected_value"]:
                    raise ArtifactError("The source cell differs from the reviewed expected value.")
                cell.value=change["value"]
                if isinstance(change["value"],str):
                    cell.data_type="s"
                preview.append({"sheet":change["sheet"],"cell":change["cell"],"before":str(before) if before is not None else None,"after":change["value"]})
            if sum((sheet.max_row or 0)*(sheet.max_column or 0) for sheet in book.worksheets)>500000:
                raise ArtifactError("Edited workbook exceeds the 500,000-cell limit.")
            book.save(output)
        finally:
            book.close()
    else:
        if spec["format"]=="docx":
            from docx import Document
            document=Document(io.BytesIO(data))
            roots=[document.element]
            for relationship in document.part.rels.values():
                if not relationship.is_external and relationship.reltype.endswith(("/header","/footer")):
                    roots.append(relationship.target_part.element)
            namespace="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        else:
            from pptx import Presentation
            document=Presentation(io.BytesIO(data))
            if len(document.slides)>100:
                raise ArtifactError("Presentation exceeds the edited-copy limit.")
            roots=[slide.element for slide in document.slides]
            namespace="http://schemas.openxmlformats.org/drawingml/2006/main"
        paragraphs=[]
        seen=set()
        for root in roots:
            for paragraph in root.iter("{"+namespace+"}p"):
                if paragraph in seen:
                    continue
                seen.add(paragraph)
                paragraphs.append(list(paragraph.iter("{"+namespace+"}t")))
        if len(paragraphs)>20000:
            raise ArtifactError("Document exceeds the edited-copy paragraph limit.")
        for change in spec["changes"]:
            if "operation" in change:
                from document_structure import apply_operation
                preview.append(apply_operation(document,spec["format"],change))
                # Later exact replacements inspect the newly changed structure.
                if spec["format"]=="pptx":
                    roots=[slide.element for slide in document.slides]
                paragraphs=[list(p.iter("{"+namespace+"}t")) for root in roots for p in root.iter("{"+namespace+"}p")]
                if len(paragraphs)>20000:
                    raise ArtifactError("Edited document exceeds the paragraph limit.")
                continue
            count=sum("".join(n.text or "" for n in nodes).count(change["find"]) for nodes in paragraphs)
            if count!=change["expected_occurrences"]:
                raise ArtifactError("Exact text occurrence count differs from the proposal; review the source again.")
            for nodes in paragraphs:
                _replace_nodes(nodes,change["find"],change["replace"])
            preview.append({**change,"matched_occurrences":count})
        document.save(output)
    raw=output.getvalue()
    if len(raw)>20*1024*1024:
        raise ArtifactError("Edited copy exceeds the 20 MiB export limit.")
    return {"data":raw,"spec":spec,"preview":preview,"source_name":source["name"]}


def edit_file_bytes(source,spec):
    return prepare_file_edit(source,spec)["data"]
