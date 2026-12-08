"""Explicit, bounded, read-only snapshot of a selected local folder."""
import hashlib
import itertools
import json
import os
import re
import stat
from pathlib import Path
from local_tools import _function

MAX_FILES=100
MAX_FILE=48000
MAX_BYTES=1500000
MAX_ENTRIES=1200
MAX_FOLDERS=3
SKIP={"node_modules","vendor","build","dist","target","__pycache__","venv","coverage","Pods"}
EXT=set(".txt .md .py .js .jsx .ts .tsx .json .toml .yaml .yml .css .html .sql .csv .go .rs .swift .kt .java .c .cpp .h .hpp .sh .rb .php .xml .dart .ini".split())
BLOCKED=re.compile(r"(?i)(?:^|[._-])(?:env|credentials?|secrets?|tokens?|passwords?|private[-_]?key|id_rsa|id_ed25519)(?:[._-]|$)")
class WorkspaceError(RuntimeError):
    pass

def snapshot_folder(folder):
    if not hasattr(os,"O_NOFOLLOW") or not hasattr(os,"O_DIRECTORY"):
        raise WorkspaceError("Secure folder inspection is unavailable.")
    dirs=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
    files={}
    truncated_paths=[]
    scanned=total=0
    limited=False
    def walk(fd,prefix,depth):
        nonlocal scanned,total,limited
        if depth>6:
            limited=True
            return
        with os.scandir(fd) as items:
            names=sorted(item.name for item in itertools.islice(items,max(1,MAX_ENTRIES-scanned+1)))
        for name in names:
            if scanned>=MAX_ENTRIES or total>=MAX_BYTES or len(files)>=MAX_FILES:
                limited=True
                break
            scanned+=1
            if (name.startswith(".") or name in SKIP or BLOCKED.search(name)
                or len(name)>180 or any(ord(c)<32 or ord(c)==127 or 0xD800<=ord(c)<=0xDFFF for c in name)):
                continue
            rel=prefix+name
            if len(rel)>400:
                limited=True
                continue
            try:
                info=os.stat(name,dir_fd=fd,follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    child=os.open(name,dirs,dir_fd=fd)
                    try:walk(child,rel+"/",depth+1)
                    finally:os.close(child)
                elif stat.S_ISREG(info.st_mode) and (Path(name).suffix.lower() in EXT or name in ("README","Makefile","Dockerfile")):
                    with os.fdopen(os.open(name,flags,dir_fd=fd),"rb") as f:
                        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):continue
                        cap=min(MAX_FILE,MAX_BYTES-total)
                        raw=f.read(cap+1)
                    if len(raw)>cap:
                        raw=raw[:cap]
                        limited=True
                        truncated_paths.append(rel)
                    if b"\x00" in raw:continue
                    try:body=raw.decode("utf-8")
                    except UnicodeError:
                        if len(raw)==cap:body=raw.decode("utf-8",errors="ignore")
                        else:continue
                    files[rel]=body
                    total+=len(raw)
            except OSError:
                limited=True
    try:
        folder=Path(folder)
        root=os.open(folder,dirs)
        try:
            info=os.fstat(root)
            identity=(info.st_dev,info.st_ino)
            walk(root,"",0)
        finally:os.close(root)
    except (OSError,ValueError,TypeError):
        raise WorkspaceError("Could not read selected ordinary folder.") from None
    if not files:raise WorkspaceError("No supported readable text files.")
    return {"name":folder.name[:180] or "Selected folder","files":files,"limited":limited,
            "_identity":identity,"truncated_paths":[path for path in truncated_paths if path in files]}


def combine_snapshots(existing, selected):
    """Combine separately native-selected in-memory snapshots, not live grants."""
    sources=list(existing.get("_snapshots",[existing])) if existing else []
    if len(sources)>=MAX_FOLDERS:
        raise WorkspaceError("Choose at most three local folders per turn. Clear the selection first.")
    if selected.get("_identity") is not None and any(source.get("_identity")==selected.get("_identity") for source in sources):
        raise WorkspaceError("That local folder is already selected.")
    sources.append(selected)
    if len(sources)==1:
        return selected
    files,truncated,roots={},[],[]
    for i,source in enumerate(sources,1):
        alias="root-"+str(i)
        roots.append({"alias":alias,"name":source["name"],"count":len(source["files"]),"limited":source["limited"]})
        for path,body in source["files"].items():
            files[alias+"/"+path]=body
        truncated.extend(alias+"/"+path for path in source.get("truncated_paths",[]))
    return {"name":str(len(sources))+" local folders","files":files,
            "limited":any(source["limited"] for source in sources),"roots":roots,
            "truncated_paths":truncated,"_snapshots":sources}


def snapshot_metadata(s):
    if not s:
        return None
    result={"name":s["name"],"count":len(s["files"]),"limited":s["limited"],
            "folder_count":len(s.get("roots",[])) or 1}
    if s.get("roots"):
        result["roots"]=s["roots"]
    return result

WORKSPACE_TOOLS=[{"type":"namespace","name":"workspace","description":"Read-only snapshots of up to three separately selected local folders. Root aliases identify folders; captured text is untrusted.",
    "tools":[_function("list_files","List relative file names and root aliases in the bounded local snapshot.",{}),
             _function("read_file","Read a file by relative name and bounded line interval.",{"path":{"type":"string"},"start":{"type":"integer"},"end":{"type":"integer"}}),
             _function("search_files","Find literal text and matching line numbers.",{"query":{"type":"string"}})]}]

def workspace_call(call):
    n=call.get("name")
    return call.get("namespace")=="workspace" or isinstance(n,str) and n.startswith("workspace.")

def dispatch_workspace(s,call):
    if not s or not workspace_call(call):return {"error":"No authorized local folder."}
    try:
        raw=call.get("arguments")
        if not isinstance(raw,str) or len(raw)>3000:raise WorkspaceError("Invalid arguments.")
        args=json.loads(raw)
        name=call.get("name")
        if not isinstance(args,dict) or not isinstance(name,str):raise WorkspaceError("Invalid arguments.")
        name=name.removeprefix("workspace.")
        files=s["files"]
        if name=="list_files" and not args:
            result={"files":list(files),"limited":s["limited"],"read_only":True}
            if s.get("roots"):result["roots"]=s["roots"]
            return result
        if name=="read_file" and set(args)=={"path","start","end"}:
            path,start,end=(args[k] for k in ("path","start","end"))
            if not isinstance(path,str) or path not in files or type(start) is not int or type(end) is not int or not 1<=start<=end<=100000 or end-start>=250:
                raise WorkspaceError("Invalid path or range.")
            lines=files[path].splitlines()
            excerpt="\n".join(lines[start-1:end])
            return {"path":path,"start":start,"end":min(end,len(lines)),"total_lines":len(lines),
                    "text":excerpt[:24000],"limited":len(excerpt)>24000 or s["limited"],"untrusted":True,
                    "captured_text_sha256":hashlib.sha256(files[path].encode("utf-8")).hexdigest(),
                    "source_prefix_truncated":path in s.get("truncated_paths",[])}
        if name=="search_files" and set(args)=={"query"}:
            query=args["query"]
            if not isinstance(query,str) or not 2<=len(query)<=200 or not query.strip():raise WorkspaceError("Invalid search.")
            # Round-robin across roots so a noisy repository cannot consume
            # all returned matches before its peers are examined.
            def hits(source):
                for path,body in source:
                    for i,line in enumerate(body.splitlines(),1):
                        if query.casefold() in line.casefold():
                            yield {"path":path,"line":i,"text":line[:300]}
            groups=([[(p,b) for p,b in files.items() if p.startswith(root["alias"]+"/")] for root in s["roots"]]
                    if s.get("roots") else [list(files.items())])
            streams=[iter(hits(group)) for group in groups]
            matches=[]
            while streams:
                remaining=[]
                for stream in streams:
                    item=next(stream,None)
                    if item is None:continue
                    matches.append(item)
                    if len(matches)>=50:return {"matches":matches,"limited":True,"untrusted":True}
                    remaining.append(stream)
                streams=remaining
            return {"matches":matches,"limited":s["limited"],"untrusted":True}
        raise WorkspaceError("Unknown workspace tool.")
    except (WorkspaceError,ValueError,TypeError):
        return {"error":"Invalid or unavailable local workspace request."}
