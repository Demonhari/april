"""One disposable, pipe-only project API per explicitly approved protected preview."""
import json
import os
from pathlib import Path
import select
import subprocess
import time
import uuid

from interactive_preview import PreviewError

# This fixed program is an argument to the *container* interpreter. No source
# is written to the Mac or interpreted in the host Python process.
_CONTROLLER = r"""
import json,os,runpy,sys
runpy.run_path("/opt/april/preview_container_entry.py")["verify_runtime"]()
send=sys.stdout
sys.stdout=sys.stderr
with open("/tmp/april_api.py","x",encoding="utf8") as dst:
    dst.write(json.loads(sys.stdin.readline()))
handle=runpy.run_path("/tmp/april_api.py")["handle"]
if not callable(handle): raise ValueError()
print("ready",file=send,flush=True)
for line in sys.stdin:
    method,path,body=json.loads(line)
    result=json.dumps(handle(method,path,body),allow_nan=False)
    if len(result)>65536: break
    print(result,file=send,flush=True)
"""


class PreviewAPI:
    def __init__(self,runtime,directory,source):
        from container_preview import _docker_args, _docker_env, _profile_path
        self.runtime = runtime
        self.name = "april-preview-"+uuid.uuid4().hex
        self.remaining = 100
        self.proc = None
        args = _docker_args(runtime,self.name,Path(directory)/"api.cid",_profile_path())
        args[-1:] = ["--entrypoint","/usr/bin/timeout",args[-1],"-k","2","900",
                     "/usr/bin/python3","-I","-u","-c",_CONTROLLER]
        try:
            self.proc = subprocess.Popen(args,env=_docker_env(),stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0)
            os.set_blocking(self.proc.stdin.fileno(),False)
            if self.exchange(source,12) != b"ready":
                raise ValueError()
        except Exception:
            self.close()
            raise PreviewError("The protected API did not start. Check april_api.py and its handle function.") from None

    def exchange(self,value,timeout):
        deadline = time.monotonic()+timeout
        raw = memoryview(json.dumps(value,allow_nan=False).encode()+b"\n")
        writer = self.proc.stdin.fileno()
        reader = self.proc.stdout.fileno()
        while raw:
            if not select.select([],[writer],[],max(0,deadline-time.monotonic()))[1]:
                raise TimeoutError()
            raw = raw[os.write(writer,raw[:4096]):]
        out = bytearray()
        while len(out)<=65536 and time.monotonic()<deadline:
            if not select.select([reader],[],[],max(0,deadline-time.monotonic()))[0]:
                break
            chunk = os.read(reader,4096)
            if not chunk:
                break
            out.extend(chunk)
            if out.endswith(b"\n") and len(out)<=65537:
                return bytes(out[:-1])
        raise ValueError()

    def request(self,method,path,data):
        if (not self.proc or self.remaining<=0 or method not in ("GET","POST")
                or not path.startswith("/api/") or len(path)>1024 or len(data)>8192):
            return None
        self.remaining -= 1
        try:
            body = json.loads(data) if data else None
            reply = self.exchange([method,path,body],3)
            return json.dumps(json.loads(reply),allow_nan=False).encode()
        except Exception:
            self.close()
            return None

    def close(self):
        from container_preview import _remove_container
        if self.proc:
            proc,self.proc = self.proc,None
            proc.stdin.close()
            _remove_container(self.runtime,self.name)
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)
            proc.stdout.close()
