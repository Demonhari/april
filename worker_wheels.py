"""Stage operator-supplied pure Python wheels in a disposable worker copy, offline."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
from zipfile import ZipFile, BadZipFile

from chat import ChatError


def stage(root, contents, owner):
    """Require a project lock AND a matching account-specific, operator-owned artifact."""
    try:
        if not re.fullmatch("[0-9a-f]{64}",owner):
            raise ValueError()
        base=Path(os.environ["APRIL_WHEELHOUSE"])
        directory=base/owner
        if not base.is_absolute() or directory.resolve()!=directory:
            raise ValueError()
        for folder in (base,directory):
            info=folder.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077:
                raise ValueError()
        lock=contents["april-wheels.json"][0]
        if len(lock)>12000:
            raise ValueError()
        names=json.loads(lock.decode("utf-8"))
        if not isinstance(names,dict) or not 1<=len(names)<=32:
            raise ValueError()
        remaining=64*1024*1024
        count=0
        taken={path.split("/")[0].casefold() for path in contents}
        for name,digest in names.items():
            if (not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{1,180}-py3-none-any\.whl",name)
                    or not isinstance(digest,str) or not re.fullmatch(r"[a-f0-9]{64}",digest)):
                raise ValueError()
            path=directory/name
            info=path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o022
                    or info.st_nlink!=1 or info.st_size>16000000):
                raise ValueError()
            with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),"rb") as file:
                raw=file.read(16000001)
            if hashlib.sha256(raw).hexdigest()!=digest:
                raise ValueError()
            roots=set()
            with ZipFile(io.BytesIO(raw)) as wheel:
                for item in wheel.infolist():
                    count+=1
                    parts=item.filename.removesuffix("/").split("/")
                    remaining-=item.file_size
                    if (remaining<0 or count>5000 or len(parts)>20 or len(item.filename)>500
                            or stat.S_IFMT(item.external_attr>>16) not in (0,stat.S_IFREG,stat.S_IFDIR)
                            or any(not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.+-]*",p) for p in parts)
                            or parts[0].casefold() in taken
                            or parts[0].lower().endswith(".data")
                            or parts[-1].lower().endswith((".so",".dylib",".pyd",".pth",".pyc"))
                            or parts[0].lower() in ("sitecustomize.py","usercustomize.py","sitecustomize","usercustomize")):
                        raise ValueError()
                    roots.add(parts[0].casefold())
                    if item.is_dir():
                        continue
                    target=root.joinpath(*parts)
                    target.parent.mkdir(parents=True,exist_ok=True)
                    with target.open("xb") as output:
                        output.write(wheel.read(item))
            if not roots:
                raise ValueError()
            taken.update(roots)
        return len(names)
    except (KeyError,TypeError,ValueError,OSError,RuntimeError,IndexError,BadZipFile,RecursionError):
        raise ChatError("Check the project wheel lock, owner directory, SHA-256 hashes and pure Python package contents.") from None
