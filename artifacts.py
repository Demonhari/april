"""Create bounded data-only files. Only a user-selected Save dialog writes a file."""
import os
import re
import tempfile
from pathlib import Path

FORMATS={"md","txt","pdf","docx","xlsx","pptx"}
class ArtifactError(RuntimeError):
    pass

def clean(value,max_chars=120000):
    if not isinstance(value,str) or len(value)>max_chars:
        raise ArtifactError("Text exceeds the supported limit.")
    return "".join(c for c in value if c in "\t\n\r" or ord(c)>=32 and not 0xD800<=ord(c)<=0xDFFF)

def validate(spec):
    from artifact_schema import validate as validate_spec
    return validate_spec(spec)


def file_bytes(spec, assets=None):
    from artifact_render import render_file
    return render_file(validate(spec), assets=assets)


def suggested_name(spec):
    safe=re.sub(r"[^A-Za-z0-9 _.-]","_",spec["title"]).strip(" .")[:80] or "APRIL output"
    return safe+"."+spec["format"]

def write_selected(path,data,overwrite=False):
    """The caller obtains path and overwrite consent from native dialogs."""
    path=Path(path)
    if path.is_symlink():
        raise ArtifactError("Choose a regular output file, not a symbolic link.")
    if not overwrite:
        try:
            with path.open("xb") as stream:
                stream.write(data)
        except FileExistsError:
            raise ArtifactError("File already exists. Choose a new name.") from None
        return
    fd,name=tempfile.mkstemp(prefix=".april-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(data)
        os.replace(name,path)
    finally:
        if os.path.exists(name):
            os.unlink(name)
