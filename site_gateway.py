"""Opt-in publishing service for one independent site. No shell, app code or URL fetches."""
import base64
import fcntl
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import tempfile

from site_releases import HEX, activate, current, require, stage, verify_tree


def install(root, payload):
    target=payload["target"]
    require(set(payload)=={"action","target","expected","manifest","data"})
    manifest=payload["manifest"]
    blobs=payload["data"]
    require(isinstance(manifest,list) and isinstance(blobs,list) and 1<=len(blobs)==len(manifest)<=2000)
    require(hashlib.sha256(json.dumps(manifest,sort_keys=True,separators=(",",":")).encode()).hexdigest()==target)
    if (root/target).exists():
        verify_tree(root/target,target)
        return
    require(len(list(root.glob("[a-f0-9]"*64)))<32)
    with tempfile.TemporaryDirectory() as directory:
        folder=Path(directory)
        (folder/"manifest.json").write_text(json.dumps({"files":manifest,"build_digest":target}))
        total=0
        for entry,blob in zip(manifest,blobs):
            path=entry["path"]
            require(isinstance(path,str) and 1<=len(path)<=1024 and len(path.split("/"))<=22)
            require(all(p and p.isprintable() and not p.startswith(".") and "\\" not in p
                        for p in path.split("/")))
            require(isinstance(blob,str) and len(blob)<=11200000)
            data=base64.b64decode(blob,validate=True)
            total+=len(data)
            require(total<=64*1024**2 and len(data)==entry["bytes"] and len(data)<=8*1024**2)
            file=folder/"site"/path
            file.parent.mkdir(parents=True,exist_ok=True)
            with file.open("xb") as output:
                output.write(data)
        require(stage(root,folder)==target)


def release(root, payload):
    from contextlib import ExitStack
    with ExitStack() as closer:
        lock=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        closer.callback(os.close,lock)
        fcntl.flock(lock,fcntl.LOCK_EX)
        if payload!={"action":"status"}:
            require(HEX.fullmatch(payload["target"]) and payload["expected"]==current(root))
            if payload["action"]=="publish":
                install(root,payload)
            else:
                require(payload["action"]=="activate" and set(payload)=={"action","target","expected"})
            activate(root,payload["target"],payload["expected"])
        return {"current":current(root),"versions":sorted(p.name for p in root.iterdir()
                if HEX.fullmatch(p.name) and not p.is_symlink() and p.is_dir())[:32]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        self.connection.settimeout(45)
        digest=os.environ.get("RELEASE_KEY_HASH","")
        key=self.headers.get("Authorization","")
        if (self.path!="/v1/releases" or self.headers.get("Origin") or
                not re.fullmatch(r"Bearer [a-zA-Z0-9_-]{43}",key) or
                not hmac.compare_digest(hashlib.sha256(key[7:].encode()).hexdigest(),digest)):
            self.send_error(403)
            return
        try:
            length=int(self.headers["Content-Length"])
            require(0<length<=96000000 and not self.headers.get("Transfer-Encoding"))
            result=release(Path("/releases"),json.loads(self.rfile.read(length)))
            result.update(host=os.environ["RELEASE_HOST"],access=os.environ["RELEASE_ACCESS"])
            data=json.dumps(result).encode()
        except (ValueError,OSError,KeyError,TypeError,RecursionError,AttributeError):
            self.send_error(409)
            return
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.end_headers()
        self.wfile.write(data)


if __name__=="__main__":
    HTTPServer(("0.0.0.0",8081),Handler).serve_forever()
