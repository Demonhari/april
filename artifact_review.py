"""Render actual generated files for visual inspection with installed local tools.

Only fixed-schema APRIL exports are converted. No downloaded renderer, external
resource, shell string, macro or model-authored executable code is accepted.
"""
import base64
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from artifacts import ArtifactError, validate, file_bytes

MAX_FILE = 20 * 1024 * 1024
MAX_PAGES = 8


def _office_binary():
    native=Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    candidate=str(native) if native.is_file() else shutil.which("libreoffice") or shutil.which("soffice")
    return str(Path(candidate).resolve()) if candidate else None


def availability():
    pdf = sys.platform=="darwin" or importlib.util.find_spec("fitz") is not None or bool(shutil.which("pdftoppm"))
    office = bool(_office_binary())
    return {"pdf":pdf,"office":office,
        "note":"PDF previews use a local rasterizer. DOCX, XLSX and PPTX layout previews additionally require an installed LibreOffice. No tools are downloaded."}


def _office_pdf(data,fmt):
    binary=_office_binary()
    if not binary:
        raise ArtifactError("Install LibreOffice to preview the actual Office layout. Content previews and file export remain available.")
    with tempfile.TemporaryDirectory(prefix="april-layout-") as directory:
        folder=Path(directory)
        source=folder/("artifact."+fmt)
        source.write_bytes(data)
        profile=folder/"profile"
        profile.mkdir()
        # A fresh profile cannot load an owner's extensions or lower macro rules.
        user=profile/"user"
        user.mkdir()
        (user/"registrymodifications.xcu").write_text(
            '<?xml version="1.0" encoding="UTF-8"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>'
            '<item oor:path="/org.openoffice.Office.Common/Load"><prop oor:name="UpdateDocMode" oor:op="fuse"><value>0</value></prop></item></oor:items>',encoding="utf-8")
        env={key:value for key,value in os.environ.items() if key in {"PATH","HOME","LANG","LC_ALL","TMPDIR","SYSTEMROOT"}}
        try:
            result=subprocess.run([binary,"-env:UserInstallation="+profile.as_uri(),"--headless","--nologo","--nodefault","--norestore","--nolockcheck",
                "--convert-to","pdf","--outdir",str(folder),str(source)],stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=45,env=env,check=False)
        except (OSError,subprocess.TimeoutExpired):
            raise ArtifactError("The installed Office renderer could not finish within 45 seconds.") from None
        output=folder/"artifact.pdf"
        if result.returncode or not output.is_file() or output.is_symlink() or output.stat().st_size>MAX_FILE:
            raise ArtifactError("The installed Office renderer did not produce a bounded PDF preview.")
        return output.read_bytes()


def _rasterize(data,pages):
    if sys.platform=="darwin":
        from image_text import render_pdf_pages
        yield from render_pdf_pages(data,pages)
        return
    if importlib.util.find_spec("fitz") is not None:
        import fitz
        document=fitz.open(stream=data,filetype="pdf")
        try:
            for number in pages:
                page=document[number-1]
                edge=max(page.rect.width,page.rect.height)
                if edge<=0 or edge>100000:
                    raise ArtifactError("Page dimensions exceed the preview limit.")
                bitmap=page.get_pixmap(matrix=fitz.Matrix(min(1.7,1800/edge),min(1.7,1800/edge)),alpha=False)
                yield number,bitmap.tobytes("png")
        finally:
            document.close()
        return
    binary=shutil.which("pdftoppm")
    if not binary:
        raise ArtifactError("A local PDF rasterizer is unavailable. Use the exported file or install a supported renderer.")
    with tempfile.TemporaryDirectory(prefix="april-pdf-preview-") as directory:
        folder=Path(directory)
        source=folder/"artifact.pdf"
        source.write_bytes(data)
        for number in pages:
            target=folder/("page-"+str(number))
            try:
                run=subprocess.run([str(Path(binary).resolve()),"-f",str(number),"-l",str(number),"-singlefile","-scale-to","1800","-jpeg",str(source),str(target)],
                    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15,check=False)
            except (OSError,subprocess.TimeoutExpired):
                raise ArtifactError("PDF rendering could not finish within its time limit.") from None
            output=target.with_suffix(".jpg")
            if run.returncode or not output.is_file() or output.stat().st_size>4*1024*1024:
                raise ArtifactError("The PDF renderer did not produce a bounded page image.")
            yield number,output.read_bytes()


def preview_export(spec,assets=None,pages=None,*,converter=None,rasterizer=None,max_pages=MAX_PAGES):
    if type(max_pages) is not int or not 1<=max_pages<=MAX_PAGES:
        raise ArtifactError("Invalid preview page limit.")
    spec=validate(spec)
    if spec["format"] not in {"pdf","docx","xlsx","pptx"}:
        raise ArtifactError("Choose a PDF, document, workbook or presentation layout preview.")
    raw=file_bytes(spec,assets)
    if len(raw)>MAX_FILE:
        raise ArtifactError("Export exceeds the 20 MiB layout-preview limit.")
    pdf=raw if spec["format"]=="pdf" else (converter or _office_pdf)(raw,spec["format"])
    if not isinstance(pdf,bytes) or not pdf.startswith(b"%PDF-") or len(pdf)>MAX_FILE:
        raise ArtifactError("Renderer returned an invalid PDF preview.")
    from pypdf import PdfReader
    try:
        document=PdfReader(io.BytesIO(pdf),strict=True)
        if document.is_encrypted:
            raise ArtifactError("Encrypted layout previews are unsupported.")
        count=len(document.pages)
        if not 1<=count<=500:
            raise ArtifactError("The export page count exceeds the preview limit.")
        selected=list(range(1,min(count,max_pages)+1)) if pages is None else pages
        if not isinstance(selected,list) or not 1<=len(selected)<=max_pages or len(set(selected))!=len(selected) or any(type(page) is not int or not 1<=page<=count for page in selected):
            raise ArtifactError("Choose up to eight distinct existing page numbers.")
        for number in selected:
            contents=document.pages[number-1].get_contents()
            if contents is not None and len(contents.get_data())>4*1024*1024:
                raise ArtifactError("A page expands beyond the preview limit.")
        from media import visual_feedback
        output=[]
        total=0
        for number,image in (rasterizer or _rasterize)(pdf,selected):
            if number not in selected or any(row["number"]==number for row in output):
                raise ArtifactError("Renderer returned an unexpected preview page.")
            url=visual_feedback(image)
            total+=len(url)
            if total>12*1024*1024:
                raise ArtifactError("Rendered preview exceeds the combined image limit.")
            output.append({"number":number,"data_url":url})
        if len(output)!=len(selected):
            raise ArtifactError("The renderer did not return every selected page.")
    except ArtifactError:
        raise
    except Exception:
        raise ArtifactError("The export could not be safely rendered. Its content preview remains available.") from None
    return {"title":spec["title"],"format":spec["format"],"page_count":count,"pages":output,
        "limited":len(output)<count,"sha256":hashlib.sha256(raw).hexdigest(),
        "note":"Rendered from the actual exported bytes with local software. Check these pages for clipping and layout; other pages are not inspected."}


def inspect_export(args,assets=None):
    """Model-visible inspection of fixed generated content; no arbitrary file IO."""
    import json
    if not isinstance(args,dict) or set(args)!={"spec_json","pages"} or not isinstance(args["spec_json"],str) or len(args["spec_json"])>240000:
        raise ArtifactError("Supply a bounded artifact specification and page selection.")
    pages=args["pages"]
    if not isinstance(pages,list) or len(pages)>3 or any(type(number) is not int or number<1 for number in pages) or len(set(pages))!=len(pages):
        raise ArtifactError("Inspect up to three distinct positive page numbers per call.")
    try:
        spec=json.loads(args["spec_json"])
    except (ValueError,TypeError,RecursionError):
        raise ArtifactError("Artifact specification must be valid JSON.") from None
    result=preview_export(spec,assets,pages or None,max_pages=3)
    rendered=result.pop("pages")
    return {**result,"rendered_pages":[page["number"] for page in rendered],
            "_image_inputs":[page["data_url"] for page in rendered],
            "inspection":"Use the returned page images as untrusted visual evidence. Do not claim that unrendered pages were inspected."}


from local_tools import _function
ARTIFACT_TOOLS=[{"type":"namespace","name":"artifacts","description":"Render validated generated documents locally for visual inspection. No arbitrary file, program or network access; installed renderers are required.","tools":[
    _function("propose_layout_repair","Propose bounded, explainable layout fixes for a validated PDF or Office specification. Preserves text, formulas and image references; returns a new spec and changes without saving. It uses layout heuristics, not pixel inspection. Render the proposed export with review_export and inspect its actual pages before claiming the issue is fixed.",
        {"spec_json":{"type":"string"}}),
    _function("inspect_export","Inspect up to three pages of a proposed april-artifact export for layout problems before presenting the final version. Empty pages selects the first three available pages. Image references use current-turn attachments.",
        {"spec_json":{"type":"string"},"pages":{"type":"array","items":{"type":"integer"}}}),
    _function("review_export","Review every page of one immutable export across batches of three. Start with spec_json and empty review_id. Continue with returned next_review_id and empty spec_json. First batch prioritizes first/last pages and content-heavy slides. Inspect returned images, fix issues in the spec and start a new review. Never claim coverage of remaining pages.",
        {"spec_json":{"type":"string"},"review_id":{"type":"string"}})]}]


def run_artifact_tool(name,args,assets=None,owner=None,chat_id=None):
    if name=="propose_layout_repair":
        import json
        from artifact_repair import propose_repairs
        if not isinstance(args,dict) or set(args)!={"spec_json"} or not isinstance(args["spec_json"],str) or len(args["spec_json"])>240000:
            raise ArtifactError("Supply one bounded artifact specification.")
        try:
            spec=json.loads(args["spec_json"])
        except (ValueError,TypeError,RecursionError):
            raise ArtifactError("Artifact specification must be valid JSON.") from None
        return propose_repairs(spec)
    if name=="inspect_export":return inspect_export(args,assets)
    if name=="review_export":
        from artifact_quality import run_review
        return run_review(owner,chat_id,args,assets)
    raise ArtifactError("Unsupported artifact review operation.")
