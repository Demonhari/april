"""Prepare a repository ZIP as bounded untrusted text, without extraction."""
import io
import re
import stat
import zipfile
from pathlib import PurePosixPath

MAX_ENTRIES = 12000
MAX_EXCERPT = 152000
PRIMARY = ("readme.md", "agents.md", "package.json", "pyproject.toml", "requirements.txt",
           "cargo.toml", "go.mod", "dockerfile", "makefile", "app.py", "main.py", "index.ts")
IGNORE = {"node_modules","vendor","__pycache__","__macosx","dist","build","coverage","venv"}
EXT = {".jsx",".tsx",".kt",".kts",".vue",".svelte",".dart",".rb",".php",".gradle",".cs",".m",".mm",".toml",".scss"}


def repository_excerpt(data, extensions):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        entries=z.infolist()
        if len(entries)>MAX_ENTRIES:
            raise ValueError("Archive contains too many entries.")
        eligible=[]
        for info in entries:
            name=info.filename
            path=PurePosixPath(name)
            if (len(name)>400 or not path.parts or name.startswith("/") or "\\" in name or ":" in name
                    or any(ord(c)<32 for c in name) or any(p.startswith(".") or p.casefold() in IGNORE for p in path.parts)
                    or info.is_dir() or info.flag_bits & 1 or info.file_size>500000
                    or stat.S_ISLNK(info.external_attr>>16)
                    or info.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED)
                    or re.search(r"(?:credential|secret|id_rsa|private[-_]?key|token[s]?\.)",name,re.I)):
                continue
            leaf=path.name.casefold()
            if path.suffix.lower() not in extensions|EXT and leaf not in PRIMARY:
                continue
            rank=PRIMARY.index(leaf) if leaf in PRIMARY else len(PRIMARY)
            eligible.append(((rank,len(path.parts),name.casefold()),info))
        eligible.sort(key=lambda row:row[0])
        listing="\n".join(info.filename[:180] for _,info in eligible[:120])
        remaining=MAX_EXCERPT-len(listing)
        excerpts=[]
        for _,info in eligible[:80]:
            if remaining<600:break
            size=min(12000,remaining-512)
            with z.open(info) as handle:
                raw=handle.read(size)
            if b"\x00" in raw:continue
            text=raw.decode("utf-8",errors="replace")
            excerpt=f"File: {info.filename} ({len(raw)}/{info.file_size} bytes)\n{text}"
            excerpts.append(excerpt)
            remaining-=len(excerpt)+2
        return (f"ZIP source sample only. {len(entries)} entries, {len(eligible)} eligible, "
                f"{len(excerpts)} excerpts. Hidden, generated, unsupported and oversized paths may be omitted. "
                "No archive was extracted or run.\nZIP listing (eligible paths, first 120):\n"+
                listing+"\n\n"+"\n\n".join(excerpts))
