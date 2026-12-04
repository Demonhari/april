"""Exact-diff, owner-approved GitHub edits. Writes only new APRIL branches."""
import base64
import copy
import difflib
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

class GitClient:
    def __init__(self,repository,token,transport=None):
        self.base="https://api.github.com/repos/"+repository
        self.client=httpx.AsyncClient(transport=transport,trust_env=False,follow_redirects=False,
            timeout=httpx.Timeout(30,connect=10),headers={"Authorization":"Bearer "+token,
                "Accept":"application/vnd.github+json","User-Agent":"APRIL-reviewed-edits"})
    async def __aenter__(self):return self
    async def __aexit__(self,*args):await self.client.aclose()
    async def request(self,method,path,body=None):
        try:
            async with self.client.stream(method,self.base+path,json=body) as response:
                if response.status_code not in (200,201):
                    raise ChangeError("GitHub rejected the request (HTTP "+str(response.status_code)+"). Check token permissions and repository rules.")
                data=bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data)>1500000:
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

def _sha(row):
    value=row.get("sha")
    if not isinstance(value,str) or not SHA.fullmatch(value):
        raise ChangeError("GitHub did not confirm the new Git object.")
    return value

async def apply_change(prepared,token,transport=None,validate_local=None):
    """Called only after the bridge consumes an exact, user-confirmed proposal."""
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
            blob=_sha(await api.request("POST","/git/blobs",
                {"content":base64.b64encode(row["body"].encode("utf-8")).decode("ascii"),"encoding":"base64"}))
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
