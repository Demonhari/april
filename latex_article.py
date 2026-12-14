"""Small, non-executable LaTeX article dialect compiled directly to a local PDF."""
import base64
import html
import io
import re

from artifacts import ArtifactError

COMMANDS = {
    "alpha":"α", "beta":"β", "gamma":"γ", "delta":"δ", "Delta":"Δ", "theta":"θ",
    "lambda":"λ", "mu":"μ", "pi":"π", "sigma":"σ", "Sigma":"Σ", "phi":"φ",
    "omega":"ω", "Omega":"Ω", "epsilon":"ε", "infty":"∞", "sum":"∑", "int":"∫",
    "times":"×", "pm":"±", "leq":"≤", "geq":"≥", "neq":"≠", "approx":"≈",
    "cdot":"·", "rightarrow":"→", "to":"→", "sin":"sin", "cos":"cos", "log":"log",
    "%":"%", "&":"&", "_":"_", "$":"$", "#":"#", "{":"{", "}":"}", ",":" ",
}
TAGS = {"textbf":"b", "emph":"i", "textit":"i", "text":"span", "mathrm":"span",
        "^":"super", "_":"sub"}
TOKEN = re.compile(r"\\(?:[a-zA-Z]+|.)|.",re.S)


def _inline(line, display=False):
    """Only fixed tags reach ReportLab. Neither HTML nor TeX interprets user text."""
    tokens=iter(TOKEN.findall(line))
    math=display

    def group(depth):
        if next(tokens,None)!="{":
            raise ArtifactError("Expected a group in braces.")
        return parse(depth+1)

    def parse(depth):
        nonlocal math
        if depth>10:
            raise ArtifactError("Reduce nested groups to ten levels.")
        out=[]
        for token in tokens:
            if token=="}" and depth:
                return "".join(out)
            if token=="$":
                if display or depth:
                    raise ArtifactError("Place math delimiters outside groups.")
                math=not math
            elif token in ("^","_") and math:
                following=next(tokens,None)
                if following=="{":
                    content=parse(depth+1)
                elif following and following.isalnum():
                    content=following
                else:
                    raise ArtifactError("Use a letter, digit or group for a script.")
                tag=TAGS[token]
                out.append(f"<{tag}>{content}</{tag}>")
            elif token=="{":
                out.append(parse(depth+1))
            elif token in ("}","^","_","&","#","\\"):
                raise ArtifactError("Unexpected special character. Check grouping and escapes.")
            elif token.startswith("\\"):
                cmd=token[1:]
                if cmd in COMMANDS:
                    out.append(html.escape(COMMANDS[cmd]))
                elif cmd in TAGS:
                    tag=TAGS[cmd]
                    out.append(f"<{tag}>{group(depth)}</{tag}>")
                elif cmd=="frac" and math:
                    out.append(f"({group(depth)})/({group(depth)})")
                elif cmd=="sqrt" and math:
                    out.append(f"√({group(depth)})")
                else:
                    raise ArtifactError("Unsupported LaTeX command. Use the article subset.")
            else:
                out.append(html.escape(token))
        if depth or math!=display:
            raise ArtifactError("Close the group or math delimiter.")
        return "".join(out)

    return parse(0)


def compile_article(source):
    from reportlab.lib.styles import getSampleStyleSheet,ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate,Paragraph,PageBreak
    if (not isinstance(source,str) or not source.strip() or len(source)>32000 or
            source.count("\n")>1000 or "^^" in source or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]",source)):
        raise ArtifactError("Use up to 32,000 characters and 1,000 lines without control escapes.")
    styles=getSampleStyleSheet()
    styles["BodyText"].fontSize=12
    styles["BodyText"].leading=18
    equation=ParagraphStyle("Equation",parent=styles["BodyText"],alignment=1,fontSize=15,leading=23,spaceAfter=10)
    paragraphs=[]
    pending=[]
    title=author=""
    stage=0

    def flush():
        if pending:
            paragraphs.append(Paragraph(" ".join(pending),styles["BodyText"]))
            pending.clear()

    for number,raw in enumerate(source.splitlines(),1):
        try:
            line=re.split(r"(?<!\\)%",raw,1)[0].strip()
            if not line:
                flush()
                continue
            if stage==0 and line==r"\documentclass{article}":
                stage=1
                continue
            if stage==1:
                meta=re.fullmatch(r"\\(title|author)\{(.+)\}",line)
                if meta:
                    if meta[1]=="title":title=_inline(meta[2])
                    else:author=_inline(meta[2])
                    continue
                if line==r"\begin{document}":
                    stage=2
                    continue
            if stage!=2:
                raise ArtifactError("Use an article header and document environment on separate lines.")
            heading=re.fullmatch(r"\\(section|subsection)\*?\{(.+)\}",line)
            if heading:
                flush()
                style=styles["Heading1" if heading[1]=="section" else "Heading2"]
                paragraphs.append(Paragraph(_inline(heading[2]),style))
            elif line==r"\maketitle" and title:
                flush()
                paragraphs.append(Paragraph(title,styles["Title"]))
                title=""
                if author:paragraphs.append(Paragraph(author,styles["Italic"]))
            elif line==r"\newpage":
                flush()
                paragraphs.append(PageBreak())
            elif line.startswith(r"\[") and line.endswith(r"\]"):
                flush()
                paragraphs.append(Paragraph(_inline(line[2:-2],True),equation))
            elif line==r"\end{document}":
                flush()
                stage=3
            else:
                pending.append(_inline(line))
        except ArtifactError as exc:
            raise ArtifactError(f"Line {number}. {exc}") from None
    if stage!=3 or not any(isinstance(x,Paragraph) for x in paragraphs):
        raise ArtifactError("Include document content and close with \\end{document}.")
    data=io.BytesIO()
    document=SimpleDocTemplate(data,pagesize=(595,842),invariant=1)
    document.build(paragraphs)
    if document.page>40:
        raise ArtifactError("Use up to 40 PDF pages.")
    return data.getvalue(),document.page


def render_page(source,page):
    from artifact_review import _rasterize
    pdf,count=compile_article(source)
    if type(page) is not int or not 1<=page<=count:
        raise ArtifactError("Select an existing page.")
    _,image=next(_rasterize(pdf,[page]))
    if len(image)>4*1024*1024:
        raise ArtifactError("The rendered page is too large.")
    mime="image/png" if image.startswith(b"\x89PNG") else "image/jpeg"
    return {"page":page,"count":count,"image":f"data:{mime};base64,"+base64.b64encode(image).decode("ascii")}
