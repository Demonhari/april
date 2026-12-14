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
import json,os,runpy,sys,sqlite3
runpy.run_path("/opt/april/preview_container_entry.py")["verify_runtime"]()
send=sys.stdout
sys.stdout=sys.stderr
with open("/tmp/april_api.py","x",encoding="utf8") as dst:
    source,state=json.loads(sys.stdin.readline())
    dst.write(source)
db=sqlite3.connect(":memory:",isolation_level=None)
db.execute("PRAGMA temp_store=MEMORY")
db.execute("PRAGMA page_size=1024")
db.execute("PRAGMA max_page_count=256")
db.execute("PRAGMA trusted_schema=OFF")
reserved="__april_preview_sqlite_v1"
saved=state.pop(reserved,None)
if saved:
    if not isinstance(saved,str) or len(saved)>32768: raise ValueError()
    db.executescript(saved)
app=runpy.run_path("/tmp/april_api.py",init_globals={"preview_state":state,"preview_db":db})
handle=app["handle"]
if not callable(handle): raise ValueError()
def respond(value):
    if reserved in state: raise ValueError()
    outgoing=state.copy()
    if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
        if db.in_transaction: raise ValueError()
        outgoing[reserved]="\n".join(db.iterdump())
    reply=json.dumps([value,outgoing],allow_nan=False)
    if len(reply)>99328: raise ValueError()
    print(reply,file=send,flush=True)
respond(app["render"]() if callable(app.get("render")) else "")
for line in sys.stdin:
    method,path,body=json.loads(line)
    respond(handle(method,path,body))
"""


class PreviewAPI:
    def __init__(self,runtime,directory,source,state=None):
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
            self.state = state if state is not None else {}
            self.markup = self.receive([source,self.state.get("data",{})],12)
            if not isinstance(self.markup,str) or "\0" in self.markup:
                raise ValueError()
        except Exception:
            self.close()
            raise PreviewError("The protected API did not start. Check april_api.py and its handle function.") from None

    def receive(self,value,timeout):
        reply,state=json.loads(self.exchange(value,timeout))
        if (not isinstance(state,dict) or len(json.dumps(state,allow_nan=False))>32768
                or len(json.dumps(reply,allow_nan=False))>65536):
            raise ValueError()
        self.state["data"]=state
        return reply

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
        while len(out)<=99328 and time.monotonic()<deadline:
            if not select.select([reader],[],[],max(0,deadline-time.monotonic()))[0]:
                break
            chunk = os.read(reader,4096)
            if not chunk:
                break
            out.extend(chunk)
            if out.endswith(b"\n") and len(out)<=99329:
                return bytes(out[:-1])
        raise ValueError()

    def request(self,method,path,data):
        if (not self.proc or self.remaining<=0 or method not in ("GET","POST","PUT","PATCH","DELETE")
                or not path.startswith("/api/") or len(path)>1024 or len(data)>8192):
            return None
        self.remaining -= 1
        try:
            body = json.loads(data) if data else None
            reply = self.receive([method,path,body],3)
            return json.dumps(reply,allow_nan=False).encode()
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


class SavedPreviewState:
    """Only the bounded JSON value crosses the container boundary. Keys are native only."""
    def __init__(self,store,owner,chat,revision):
        import hashlib
        self.store=store
        self.scope=(owner,chat,hashlib.sha256(json.dumps(revision).encode()).hexdigest())
        with store.lock,store.db:
            store._require(owner,chat)
            store.db.execute("""CREATE TABLE IF NOT EXISTS saved_preview_data(
                owner TEXT, chat TEXT REFERENCES chats(id) ON DELETE CASCADE, revision TEXT,
                value TEXT NOT NULL, PRIMARY KEY(owner,chat,revision))""")

    def get(self,key,default):
        with self.store.lock:
            self.store._require(*self.scope[:2])
            row=self.store.db.execute("SELECT value FROM saved_preview_data WHERE owner=? AND chat=? AND revision=?",
                                      self.scope).fetchone()
        return json.loads(row[0]) if row else default

    def __setitem__(self,key,data):
        value=json.dumps(data,allow_nan=False)
        if key!="data" or not isinstance(data,dict) or len(value)>32768:
            raise ValueError("Preview state must be a JSON object up to 32 KB.")
        with self.store.lock,self.store.db:
            self.store._require(*self.scope[:2])
            self.store.db.execute("INSERT OR REPLACE INTO saved_preview_data VALUES(?,?,?,?)",(*self.scope,value))

    def clear_chat(self):
        with self.store.lock,self.store.db:
            self.store._require(*self.scope[:2])
            self.store.db.execute("DELETE FROM saved_preview_data WHERE owner=? AND chat=?",self.scope[:2])
