"""Exact-diff, owner-approved GitHub edits. Writes only new APRIL branches."""
import base64
import copy
import difflib
import hashlib
import json
import re
import secrets
import time
from urllib.parse import quote
import httpx
from github_read import _validate, GitHubReadError
from coding_paths import reviewable_path

SHA=re.compile(r"[0-9a-f]{40}")
BRANCH=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)*")
MAX_CHANGE_FILES=100
MAX_CHANGE_FILE_BYTES=300000
MAX_CHANGE_BYTES=4000000
MAX_CHANGE_DIFF=8000000
MAX_NATIVE_FILE_BYTES=8*1024*1024
MAX_NATIVE_CHANGE_BYTES=32*1024*1024
MAX_NATIVE_REVIEW_BYTES=64*1024*1024
MAX_NATIVE_BLOB_RESPONSE=12*1024*1024
class ChangeError(RuntimeError):
    pass

def validate_change(spec):
    if not isinstance(spec,dict) or set(spec)!={"repository","branch","base_sha","message","files"}:
        raise ChangeError("A change needs repository, branch, base SHA, commit message and files.")
    repo,branch,sha,msg,files=(spec[k] for k in ("repository","branch","base_sha","message","files"))
    if not isinstance(sha,str) or not SHA.fullmatch(sha) or not isinstance(branch,str) or len(branch)>120 or not BRANCH.fullmatch(branch) or ".." in branch or branch.endswith(".lock"):
        raise ChangeError("Use the actual branch and full reviewed commit SHA.")
    if not isinstance(msg,str) or not msg.strip() or len(msg)>180 or "\n" in msg or "\r" in msg:
        raise ChangeError("Commit message must be a single line of at most 180 characters.")
    if not isinstance(files,list) or not 1<=len(files)<=MAX_CHANGE_FILES:
        raise ChangeError("Propose changes to one to one hundred ordinary text files.")
    result=[]
    seen=set()
    total=0
    for row in files:
        if not isinstance(row,dict):raise ChangeError("Invalid file operation.")
        operation=row.get("operation","replace")
        allowed={"replace":({"path","body"},{"path","body","operation"}),
                 "create":({"path","body","operation"},),
                 "delete":({"path","operation"},),
                 "rename":({"path","new_path","operation"},{"path","new_path","operation","body"})}
        row_keys=set(row)-{"mode"}
        if not isinstance(operation,str) or operation not in allowed or row_keys not in allowed[operation]:
            raise ChangeError("Use replace/create with full body, delete with path, or rename with path and new_path.")
        normalized={"operation":operation}
        if "mode" in row:
            if operation=="delete" or row["mode"] not in ("100644","100755"):
                raise ChangeError("Use an ordinary file mode of 100644 or 100755.")
            normalized["mode"]=row["mode"]
        for key in ("path","new_path") if operation=="rename" else ("path",):
            path=row[key]
            try:
                checked_repo,checked_path,_=_validate({"repository":repo,"path":path,"ref":sha})
            except GitHubReadError as exc:
                raise ChangeError(str(exc)) from None
            if not reviewable_path(path) or path in seen:
                raise ChangeError("Unapproved hidden, duplicate and sensitive paths are not supported.")
            seen.add(path)
            normalized[key]=checked_path
        if "body" in row:
            body=row["body"]
            if not isinstance(body,str) or "\x00" in body:
                raise ChangeError("Replacement must be ordinary UTF-8 text.")
            try:
                size=len(body.encode("utf-8"))
                if size>MAX_CHANGE_FILE_BYTES:raise ChangeError("Replacement exceeds the 300 KB file limit.")
                total+=size
            except UnicodeError:raise ChangeError("Replacement contains invalid Unicode.") from None
            normalized["body"]=body
        if total>MAX_CHANGE_BYTES:raise ChangeError("Combined replacement content exceeds 4 MB.")
        result.append(normalized)
    return {"repository":checked_repo,"branch":branch,"base_sha":sha,"message":msg.strip(),"files":result}

def _blob_sha(raw):
    return hashlib.sha1(b"blob "+str(len(raw)).encode("ascii")+b"\0"+raw).hexdigest()

def _content_kind(raw):
    try:
        if b"\0" in raw:raise ValueError()
        raw.decode("utf-8", "strict")
    except (ValueError,UnicodeError):return "binary"
    return "text" if len(raw)<=MAX_CHANGE_FILE_BYTES else "large_text"

def _source_bytes(row):
    """Validate the trusted disk capture again before uploading its exact bytes."""
    try:
        if "body" in row and "content_base64" not in row:
            if not isinstance(row["body"],str):raise ValueError()
            raw=row["body"].encode("utf-8", "strict")
            if len(raw)>MAX_CHANGE_FILE_BYTES or b"\0" in raw:raise ValueError()
        elif "content_base64" in row and "body" not in row:
            encoded=row["content_base64"]
            if not isinstance(encoded,str) or len(encoded)>4*((MAX_NATIVE_FILE_BYTES+2)//3):raise ValueError()
            raw=base64.b64decode(encoded,validate=True)
        else:raise ValueError()
        if len(raw)>MAX_NATIVE_FILE_BYTES or type(row.get("bytes")) is not int or row["bytes"]!=len(raw):raise ValueError()
        if row.get("sha256")!=hashlib.sha256(raw).hexdigest() or row.get("blob_sha")!=_blob_sha(raw):raise ValueError()
        if row.get("content_kind")!=_content_kind(raw):raise ValueError()
    except (ValueError,TypeError,KeyError,UnicodeError):
        raise ChangeError("Captured file content, size or hash is invalid. Prepare a fresh source review.") from None
    return raw

def _source_spec(source,repository,branch,message):
    """Native-only input; never register this schema as a model mutation tool."""
    if not isinstance(source,dict) or not isinstance(source.get("changes"),list):
        raise ChangeError("Publication needs an actual local source capture.")
    skeleton=[]
    for row in source["changes"]:
        if not isinstance(row,dict) or row.get("operation") not in ("create","replace","delete"):
            raise ChangeError("Captured source contains an invalid file operation.")
        operation=row["operation"]
        keys={"path","operation"}
        if operation!="create":keys|={"base_blob_sha","base_mode"}
        if operation!="delete":keys|={"mode","sha256","bytes","blob_sha","content_kind"}
        valid_keys=(keys,) if operation=="delete" else (keys|{"body"},keys|{"content_base64"})
        if set(row) not in valid_keys:raise ChangeError("Captured source fields are invalid.")
        if operation!="create" and (not isinstance(row["base_blob_sha"],str) or not SHA.fullmatch(row["base_blob_sha"]) or row["base_mode"] not in ("100644","100755")):
            raise ChangeError("Captured base file identity is invalid.")
        skeleton.append({"path":row["path"],"operation":operation,
            **({"body":"","mode":row["mode"]} if operation!="delete" else {})})
    # Reuse the existing repository/path/branch/message policy, while keeping its
    # public, text-only validator unchanged. Payload bytes stay native-only.
    spec=validate_change({"repository":repository,"branch":branch,"base_sha":source.get("head"),
        "message":message,"files":skeleton})
    total=0
    for row in source["changes"]:
        if row["operation"]!="delete":total+=len(_source_bytes(row))
        if total>MAX_NATIVE_CHANGE_BYTES:raise ChangeError("Combined captured source exceeds the 32 MiB publication limit.")
    return {**spec,"files":copy.deepcopy(source["changes"])}

class GitClient:
    def __init__(self,repository,token,transport=None):
        self.base="https://api.github.com/repos/"+repository
        self.client=httpx.AsyncClient(transport=transport,trust_env=False,follow_redirects=False,
            timeout=httpx.Timeout(30,connect=10),headers={"Authorization":"Bearer "+token,
                "Accept":"application/vnd.github+json","User-Agent":"APRIL-reviewed-edits"})
    async def __aenter__(self):return self
    async def __aexit__(self,*args):await self.client.aclose()
    async def request(self,method,path,body=None,*,response_limit=1500000):
        try:
            async with self.client.stream(method,self.base+path,json=body) as response:
                if response.status_code not in (200,201):
                    raise ChangeError("GitHub rejected the request (HTTP "+str(response.status_code)+"). Check token permissions and repository rules.")
                data=bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data)>response_limit:
                        raise ChangeError("GitHub response exceeds the safe review limit.")
                return json.loads(data)
        except (httpx.HTTPError,ValueError,TypeError):
            raise ChangeError("GitHub request failed.") from None
    async def head(self,branch):
        row=await self.request("GET","/git/ref/heads/"+quote(branch,safe="/"))
        value=row.get("object",{}).get("sha")
        if not isinstance(value,str) or not SHA.fullmatch(value):
            raise ChangeError("GitHub did not return a valid branch head.")
        return value
    async def tree(self,sha):
        row=await self.request("GET","/git/commits/"+sha)
        value=row.get("tree",{}).get("sha")
        if not isinstance(value,str) or not SHA.fullmatch(value):
            raise ChangeError("GitHub did not return a valid commit tree.")
        return value
    async def existing(self,tree,path,allow_missing=False):
        mode=None
        for index,part in enumerate(path.split("/")):
            data=await self.request("GET","/git/trees/"+tree)
            if data.get("truncated"):
                raise ChangeError("Repository tree is too large for an exact review.")
            row=next((item for item in data.get("tree",[]) if item.get("path")==part),None)
            if row is None and allow_missing:
                return None
            if not row or not isinstance(row.get("sha"),str) or not SHA.fullmatch(row["sha"]):
                raise ChangeError("Only existing committed files can be changed.")
            tree=row["sha"]
            last=index==len(path.split("/"))-1
            if not last and row.get("type")!="tree":
                raise ChangeError("Invalid file path.")
            if last:
                mode=row.get("mode")
                if row.get("type")!="blob" or mode not in ("100644","100755"):
                    raise ChangeError("Only regular text files can be changed.")
        blob=await self.request("GET","/git/blobs/"+tree)
        try:
            if blob.get("encoding")!="base64" or blob.get("size",MAX_CHANGE_FILE_BYTES+1)>MAX_CHANGE_FILE_BYTES:
                raise ValueError()
            raw=base64.b64decode("".join(blob["content"].split()),validate=True)
            if len(raw)>MAX_CHANGE_FILE_BYTES or b"\x00" in raw:
                raise ValueError()
            text=raw.decode("utf-8")
        except (ValueError,TypeError,KeyError,UnicodeError):
            raise ChangeError("Existing file is not supported UTF-8 text.") from None
        return text,mode

    async def existing_bytes(self,tree,path,allow_missing=False):
        """Read a pinned ordinary blob and verify its Git identity and exact size."""
        parts=path.split("/")
        entry=None
        for index,part in enumerate(parts):
            data=await self.request("GET","/git/trees/"+tree)
            if not isinstance(data,dict) or data.get("truncated") or not isinstance(data.get("tree"),list):
                raise ChangeError("Repository tree is unavailable for an exact source review.")
            entries=[item for item in data["tree"] if isinstance(item,dict) and item.get("path")==part]
            if not entries and allow_missing:return None
            if len(entries)!=1:raise ChangeError("The pinned source path is missing or ambiguous.")
            entry=entries[0]
            if not isinstance(entry.get("sha"),str) or not SHA.fullmatch(entry["sha"]):
                raise ChangeError("The pinned file has an invalid Git identity.")
            tree=entry["sha"]
            if index<len(parts)-1:
                if entry.get("type")!="tree" or entry.get("mode")!="040000":
                    raise ChangeError("The source path traverses a non-directory Git object.")
            elif entry.get("type")!="blob" or entry.get("mode") not in ("100644","100755"):
                raise ChangeError("Native publication supports ordinary files only.")
        blob=await self.request("GET","/git/blobs/"+tree,response_limit=MAX_NATIVE_BLOB_RESPONSE)
        try:
            if not isinstance(blob,dict) or blob.get("encoding")!="base64" or type(blob.get("size")) is not int or not 0<=blob["size"]<=MAX_NATIVE_FILE_BYTES:raise ValueError()
            if not isinstance(blob.get("content"),str):raise ValueError()
            raw=base64.b64decode("".join(blob["content"].split()),validate=True)
            if len(raw)!=blob["size"] or _blob_sha(raw)!=tree or blob.get("sha",tree)!=tree:raise ValueError()
            if "size" in entry and (type(entry["size"]) is not int or entry["size"]!=len(raw)):raise ValueError()
        except (ValueError,TypeError,UnicodeError):
            raise ChangeError("Pinned GitHub blob bytes, size or hash could not be verified within the 8 MiB limit.") from None
        return raw,entry["mode"],tree

async def prepare_change(spec,token,transport=None):
    spec=validate_change(spec)
    async with GitClient(spec["repository"],token,transport) as api:
        if await api.head(spec["branch"])!=spec["base_sha"]:
            raise ChangeError("The base branch moved. Inspect the latest commit and propose again.")
        tree=await api.tree(spec["base_sha"])
        files=[]
        diffs=[]
        for row in spec["files"]:
            operation=row.get("operation","replace")
            create=operation=="create"
            found=await api.existing(tree,row["path"],allow_missing=create)
            if create and found is not None:
                raise ChangeError("A create proposal cannot overwrite an existing file.")
            old,old_mode=found if found is not None else ("","100644")
            mode=row.get("mode",old_mode)
            if operation=="rename" and await api.existing(tree,row["new_path"],allow_missing=True) is not None:
                raise ChangeError("A rename cannot overwrite an existing destination.")
            body="" if operation=="delete" else row.get("body",old)
            if operation=="replace" and old==body and old_mode==mode:
                continue
            destination=row.get("new_path",row["path"])
            diff="".join(difflib.unified_diff(old.splitlines(keepends=True),body.splitlines(keepends=True),
                fromfile="/dev/null" if create else "a/"+row["path"],tofile="/dev/null" if operation=="delete" else "b/"+destination))
            if operation=="rename":diff="rename from "+row["path"]+"\nrename to "+destination+"\n"+diff
            if operation=="delete":diff="deleted file mode "+mode+"\npath "+row["path"]+"\n"+diff
            if create:diff="new file mode "+mode+"\npath "+row["path"]+"\n"+diff
            elif operation!="delete" and mode!=old_mode:diff="old mode "+old_mode+"\nnew mode "+mode+"\npath "+row["path"]+"\n"+diff
            if not diff:
                raise ChangeError("No reviewable diff.")
            files.append({**row,"body":body,"mode":mode})
            diffs.append(diff)
        if not files:
            raise ChangeError("No changes to review.")
        diff="\n".join(diffs)
        if len(diff)>MAX_CHANGE_DIFF:
            raise ChangeError("Diff is too large to review in APRIL.")
        return {**spec,"files":files,"tree":tree,"diff":diff,"new_branch":"april/review-"+secrets.token_hex(8)}

def _source_diff(row,old,raw,old_mode,mode):
    operation,path=row["operation"],row["path"]
    create,delete=operation=="create",operation=="delete"
    kinds={_content_kind(old),_content_kind(raw)}
    if kinds=={"text"}:
        diff="".join(difflib.unified_diff(old.decode("utf-8").splitlines(keepends=True),raw.decode("utf-8").splitlines(keepends=True),
            fromfile="/dev/null" if create else "a/"+path,tofile="/dev/null" if delete else "b/"+path))
        if create:diff="new file mode "+mode+"\npath "+path+"\n"+diff
        elif delete:diff="deleted file mode "+old_mode+"\npath "+path+"\n"+diff
        elif mode!=old_mode:diff="old mode "+old_mode+"\nnew mode "+mode+"\npath "+path+"\n"+diff
        return diff,"text_diff"
    kind="binary_summary" if "binary" in kinds else "large_text_summary"
    label="Binary content" if kind=="binary_summary" else "Large UTF-8 text content"
    lines=[label+" summary (no textual diff)","path "+path,"operation "+operation]
    for title,value,value_mode,absent in (("old",old,old_mode,create),("new",raw,mode,delete)):
        if absent:lines.append(title+": absent")
        else:lines.append(title+": mode "+value_mode+"; "+str(len(value))+" bytes; SHA-256 "+hashlib.sha256(value).hexdigest()+"; Git blob "+_blob_sha(value))
    lines.append("Approval publishes only the exact bytes identified by these hashes. Inspect the local file to review its content.")
    return "\n".join(lines)+"\n",kind

async def prepare_source_change(source,repository,branch,message,token,transport=None):
    """Prepare actual-disk files for native review; CodingWorkflow is the caller.

    This separate path accepts the bounded, hash-bearing capture_source output.
    Model-authored proposals continue through validate_change/prepare_change and
    cannot opt into native binary payloads or the larger limits.
    """
    spec=_source_spec(source,repository,branch,message)
    async with GitClient(spec["repository"],token,transport) as api:
        if await api.head(spec["branch"])!=spec["base_sha"]:
            raise ChangeError("The base branch moved. Inspect the latest commit and prepare the source again.")
        tree=await api.tree(spec["base_sha"])
        files,diffs,review_bytes=[],[],0
        for row in spec["files"]:
            operation=row["operation"]
            found=await api.existing_bytes(tree,row["path"],allow_missing=operation=="create")
            if operation=="create" and found is not None:
                raise ChangeError("A captured new file cannot overwrite a committed file.")
            old,old_mode,old_blob=found if found is not None else (b"","100644",None)
            if operation!="create" and (old_blob!=row["base_blob_sha"] or old_mode!=row["base_mode"]):
                raise ChangeError("The pinned remote file identity or mode differs from the local base.")
            raw=b"" if operation=="delete" else _source_bytes(row)
            mode=old_mode if operation=="delete" else row["mode"]
            review_bytes+=len(old)+len(raw)
            if review_bytes>MAX_NATIVE_REVIEW_BYTES:
                raise ChangeError("Combined old and new source exceeds the 64 MiB comparison limit.")
            if operation=="replace" and old==raw and old_mode==mode:continue
            diff,kind=_source_diff(row,old,raw,old_mode,mode)
            if not diff:raise ChangeError("No reviewable source change.")
            files.append({**row,"mode":mode,"review_kind":kind,
                "base_bytes":len(old) if found is not None else None,
                "base_sha256":hashlib.sha256(old).hexdigest() if found is not None else None})
            diffs.append(diff)
            if sum(map(len,diffs))>MAX_CHANGE_DIFF:
                raise ChangeError("Diff is too large to review in APRIL.")
        if not files:raise ChangeError("No changes to review.")
        if await api.head(spec["branch"])!=spec["base_sha"]:
            raise ChangeError("The base branch moved during source preparation. Prepare a fresh review.")
        return {**spec,"files":files,"tree":tree,"diff":"\n".join(diffs),
            "source_capture":True,"new_branch":"april/review-"+secrets.token_hex(8)}

def _sha(row):
    value=row.get("sha")
    if not isinstance(value,str) or not SHA.fullmatch(value):
        raise ChangeError("GitHub did not confirm the new Git object.")
    return value

async def apply_change(prepared,token,transport=None,validate_local=None):
    """Called only after the bridge consumes an exact, user-confirmed proposal."""
    native=prepared.get("source_capture") is True
    worker="_worker_scope" in prepared
    if worker and validate_local is None:
        raise ChangeError("Worker publication needs a live connection check.")
    if native:
        if validate_local is None:raise ChangeError("Native source publication needs a live workspace identity check.")
        total=0
        for row in prepared["files"]:
            if row["operation"]!="delete":total+=len(_source_bytes(row))
        if total>MAX_NATIVE_CHANGE_BYTES:raise ChangeError("Captured publication exceeds its 32 MiB limit.")
    async with GitClient(prepared["repository"],token,transport) as api:
        if await api.head(prepared["branch"])!=prepared["base_sha"]:
            raise ChangeError("The base branch moved. No branch was published.")
        if await api.tree(prepared["base_sha"])!=prepared["tree"]:
            raise ChangeError("Reviewed tree no longer matches.")
        if validate_local is not None:validate_local()
        entries=[]
        for row in prepared["files"]:
            operation=row.get("operation","replace")
            if operation in ("delete","rename"):
                entries.append({"path":row["path"],"mode":row["mode"],"type":"blob","sha":None})
            if operation=="delete":continue
            raw=_source_bytes(row) if native else row["body"].encode("utf-8")
            blob=_sha(await api.request("POST","/git/blobs",
                {"content":base64.b64encode(raw).decode("ascii"),"encoding":"base64"}))
            if (native and blob!=row["blob_sha"]) or (worker and blob!=_blob_sha(raw)):
                raise ChangeError("GitHub did not confirm the exact captured blob. No branch was published.")
            entries.append({"path":row.get("new_path",row["path"]),"mode":row["mode"],"type":"blob","sha":blob})
        tree=_sha(await api.request("POST","/git/trees",{"base_tree":prepared["tree"],"tree":entries}))
        commit=_sha(await api.request("POST","/git/commits",{"message":prepared["message"],"tree":tree,"parents":[prepared["base_sha"]]}))
        if await api.head(prepared["branch"])!=prepared["base_sha"]:
            raise ChangeError("The base branch moved during preparation. No branch was published.")
        if validate_local is not None:validate_local()
        ref="refs/heads/"+prepared["new_branch"]
        published=await api.request("POST","/git/refs",{"ref":ref,"sha":commit})
        if published.get("ref")!=ref or published.get("object",{}).get("sha")!=commit:
            raise ChangeError("GitHub did not confirm publication. Check the branch list.")
        return {"branch":prepared["new_branch"],"base_branch":prepared["branch"],"commit":commit,"tree":tree,"repository":prepared["repository"],"base_sha":prepared["base_sha"],
            "verified":True,"operation":"publish_reviewed_branch","tests_run":False,
            "url":"https://github.com/"+prepared["repository"]+"/tree/"+prepared["new_branch"]}

class ReviewQueue:
    def __init__(self):
        self.pending={}
    def clear(self):
        self.pending.clear()
    def add(self,owner,proposal):
        self.pending={key:value for key,value in self.pending.items() if value[1]>time.monotonic()}
        if len(self.pending)>=8:
            self.pending.pop(next(iter(self.pending)))
        key=secrets.token_urlsafe(24)
        self.pending[key]=(owner,time.monotonic()+600,copy.deepcopy(proposal))
        return {"id":key,"repository":proposal["repository"],"base_sha":proposal["base_sha"],
                "branch":proposal["new_branch"],"diff":proposal["diff"],"message":proposal["message"]}
    def take(self,owner,key):
        if not isinstance(key,str):
            raise ChangeError("Invalid proposal.")
        row=self.pending.get(key)
        if not row or row[0]!=owner or row[1]<=time.monotonic():
            raise ChangeError("Proposal expired or belongs to a different account.")
        self.pending.pop(key)
        return row[2]
