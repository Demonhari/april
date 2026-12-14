"""Owner-operated release switch for an APRIL export. Run on your own host."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import uuid

HEX=re.compile(r"[a-f0-9]{64}\Z")
MARK="april-release.txt"


def require(condition):
    if not condition:
        raise ValueError("Release verification failed. Check paths, hashes and current version.")


def ordinary(root,path,maximum):
    require(isinstance(path,str) and 1<=len(path)<=1024)
    parts=path.split("/")
    require(len(parts)<=22 and all(p and p.isprintable() and not p.startswith(".")
                                   and "\\" not in p for p in parts))
    fd=os.open(root,os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW)
    try:
        for folder in parts[:-1]:
            child=os.open(folder,os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd)
            fd=child
        item=os.stat(parts[-1],dir_fd=fd,follow_symlinks=False)
        require(stat.S_ISREG(item.st_mode) and item.st_size<=maximum and item.st_nlink==1)
        with os.fdopen(os.open(parts[-1],os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW,dir_fd=fd),"rb") as source:
            require(os.path.samestat(item,os.fstat(source.fileno())))
            raw=source.read(maximum+1)
            require(len(raw)==item.st_size)
            return raw
    finally:
        os.close(fd)


def stage(root,export):
    manifest=json.loads(ordinary(export,"manifest.json",4000000))
    rows=manifest["files"]
    digest=hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    require(digest==manifest["build_digest"] and isinstance(rows,list) and 1<=len(rows)<=2000)
    final=root/digest
    require(not os.path.lexists(final))
    tmp=Path(tempfile.mkdtemp(dir=root))
    total=0
    try:
        for entry in rows:
            name=entry["path"]
            require(name!=MARK)
            data=ordinary(export/"site",name,8*1024**2)
            total+=len(data)
            require(total<=64*1024**2 and entry["bytes"]==len(data)
                    and hashlib.sha256(data).hexdigest()==entry["sha256"])
            target=tmp/name
            target.parent.mkdir(parents=True,exist_ok=True)
            with target.open("xb") as output:
                output.write(data)
        require((tmp/"index.html").is_file())
        (tmp/MARK).write_text(digest+"\n")
        tmp.rename(final)
        return digest
    except BaseException:
        shutil.rmtree(tmp)
        raise


def current(root):
    live=root/"live"
    if not os.path.lexists(live):
        return "none"
    value=os.readlink(live)
    require(HEX.fullmatch(value))
    return value


def verify_tree(folder,target):
    rows=[]
    total=visited=0

    def inspect(directory,depth):
        nonlocal total,visited
        require(depth<=21)
        for entry in sorted(directory.iterdir(),key=lambda p:p.name):
            visited+=1
            require(visited<=4001 and not entry.is_symlink())
            if entry.is_dir():
                inspect(entry,depth+1)
                continue
            name=entry.relative_to(folder).as_posix()
            if name==MARK:
                continue
            data=ordinary(folder,name,8*1024**2)
            total+=len(data)
            require(total<=64*1024**2 and len(rows)<2000)
            rows.append(dict(path=name,bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))

    inspect(folder,0)
    require(target==hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(",",":")).encode()).hexdigest())


def activate(root,target,expected):
    require(HEX.fullmatch(target) and expected==current(root))
    require(ordinary(root/target,MARK,65)==(target+"\n").encode())
    verify_tree(root/target,target)
    hold=root/("pending-"+uuid.uuid4().hex)
    hold.symlink_to(target)
    try:
        os.replace(hold,root/"live")
    finally:
        hold.unlink(missing_ok=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="action",required=True)
    commands.add_parser("status")
    commands.add_parser("stage").add_argument("export",type=Path)
    switch=commands.add_parser("use")
    switch.add_argument("digest")
    switch.add_argument("--current",required=True)
    args=parser.parse_args()
    root=Path(__file__).resolve().parent/"published"
    root.mkdir(mode=0o700,exist_ok=True)
    require(not root.is_symlink() and root.stat().st_uid==os.getuid() and not root.stat().st_mode&0o022)
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        if args.action=="stage":
            print("Staged",stage(root,args.export))
        elif args.action=="use":
            require(HEX.fullmatch(args.digest) and args.current==current(root))
            if input(f"Serve {args.digest} in place of {args.current}? Type PUBLISH to switch. ")!="PUBLISH":
                return
            activate(root,args.digest,args.current)
        print("Selected",current(root))
        print("Available",*(p.name for p in root.iterdir() if HEX.fullmatch(p.name)))
    finally:
        os.close(fd)


if __name__=="__main__":
    main()
