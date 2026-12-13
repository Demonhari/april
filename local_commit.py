"""Create a local review commit without checking out, moving HEAD or pushing."""
import hashlib
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import time

from chat import ChatError
from git_changes import _source_bytes, _source_diff
from git_workspace import capture_source, _run


def commit_staged(workspace, owner, author, email, message, confirm):
    for value, size in ((author,100),(email,200),(message,180)):
        if (not isinstance(value,str) or not 1 <= len(value) <= size or value.strip()!=value
                or not value.isprintable() or "<" in value or ">" in value):
            raise ChatError("Check the author, email and single-line commit message.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+",email):
        raise ChatError("Enter the email to record on the commit.")
    folder = workspace._require(owner)
    identity = workspace.identity
    git = shutil.which("git")
    directory = folder/".git"
    if (not git or Path(git).resolve().is_relative_to(folder) or not directory.is_dir()
            or directory.is_symlink() or (directory/"commondir").exists()
            or (directory/"objects").is_symlink() or (directory/"objects/info/alternates").exists()):
        raise ChatError("Select a standalone Git checkout and an external Git installation.")
    source = capture_source(workspace,owner,include_bodies=True,staged_only=True)
    if not 1 <= len(source["changes"]) <= 100:
        raise ChatError("Stage one to 100 eligible changes first.")

    def run(args, body=b"", index=None, limit=8*1024*1024):
        if workspace._require(owner)!=folder or workspace.identity!=identity:
            raise ChatError("Coding workspace changed.")
        code, data, cut = _run(git,folder,args,body,limit,index_file=index)
        if code or cut:
            raise ChatError("Local Git could not finish. Check the review branch before trying again.")
        return data

    changes = bytearray()
    diff = ""
    for row in source["changes"]:
        path = row["path"]
        old = run(["cat-file","blob",row["base_blob_sha"]]) if "base_blob_sha" in row else b""
        new = _source_bytes(row) if row["operation"]!="delete" else b""
        change, _ = _source_diff(row,old,new,row.get("base_mode","100644"),row.get("mode","100644"))
        diff += change + "\n"
        if len(diff)>18000:
            raise ChatError("Stage fewer changes for a readable native review.")
        # Use only reviewed entries. Do not include unrelated protected index paths.
        changes.extend((row.get("mode","0")+" "+row.get("blob_sha","0"*40)+"\t"+path+"\0").encode())
    branch = "april/review-"+secrets.token_hex(8)
    person = f"{author} <{email}>"
    description = (f"Create local branch {branch} from {source['head']}\n{person}\n{message}\n"
                   "HEAD, your working files and the current index stay in place. No push or "
                   "test certification. Only these staged changes will be included.\n\n"+diff)
    if not confirm("Create local review commit?",description):
        return False
    def check():
        if capture_source(workspace,owner,staged_only=True)["digest"]!=source["digest"]:
            raise ChatError("Staged files changed. Review them again.")
    check()
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        index = Path(tmp)/"index"
        run(["read-tree",source["head"]],index=index)
        run(["update-index","-z","--index-info"],bytes(changes),index=index)
        tree = run(["write-tree"],index=index).decode("ascii").strip()
    if not re.fullmatch("[0-9a-f]{40}",tree):
        raise ChatError("Unexpected Git tree.")
    stamp = f"{person} {int(time.time())} +0000"
    raw = (f"tree {tree}\nparent {source['head']}\nauthor {stamp}\ncommitter {stamp}\n\n{message}\n").encode()
    commit = run(["hash-object","-w","-t","commit","--stdin"],raw).decode("ascii").strip()
    if commit != hashlib.sha1(b"commit %d\0"%len(raw)+raw).hexdigest():
        raise ChatError("Unexpected local commit identity.")
    check()
    run(["update-ref","--no-deref","refs/heads/"+branch,commit,"0"*40])
    return {"branch":branch,"commit":commit,"tree":tree,"source_digest":source["digest"]}
