"""Use an authenticated worker as encrypted transport for existing project sync."""
import asyncio
import base64
import hashlib
import json
import re
import tempfile
import time
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from project_sync import MAGIC,SyncFolder,SyncError,_key,_seal
from worker_snapshots import NAME,MAX,LIMIT,BLOCK

PREFS=("theme","response_preferences","instructions","memory")


def collect(store,owner):
    prefs=store.settings(owner)
    memories=[{k:m[k] for k in ("memory_key","content","category","expires_at","pinned")}
              for m in store.memory_list(owner,"active") if not m["scope_project"] and not m["expired"]]
    return {"account":owner,"prefs":{k:prefs[k] for k in PREFS},"memories":memories}


def profile_open(data,password,owner):
    i=len(MAGIC)
    if not data.startswith(MAGIC) or len(data)>2_000_000:
        raise SyncError("Invalid profile.")
    raw=AESGCM(_key(password,data[i:i+16])).decrypt(data[i+16:i+28],data[i+28:],data[:i+16])
    profile=json.loads(raw)
    if profile["account"]!=owner or set(profile["prefs"])!=set(PREFS) or not isinstance(profile["memories"],list):
        raise SyncError("Profile belongs to another account.")
    return profile


class Relay:
    def __init__(self,client,owner):
        self.client=client
        self.owner=owner
        self.config=dict(client.config(owner))

    def request(self,current,**payload):
        if not current():
            raise SyncError("Sync stopped.")
        self.client._assert_connection(self.owner,self.config)
        result=asyncio.run(self.client.request(self.owner,"POST","/v1/snapshots",payload,config=self.config))
        self.client._assert_connection(self.owner,self.config)
        if not current():
            raise SyncError("Sync stopped.")
        return result

    def pull(self,current,prefix,profiles=False):
        files=self.request(current,op="list")["files"]
        if not isinstance(files,dict) or len(files)>32:
            raise SyncError("Snapshot limit reached.")
        total=0
        for name,record in files.items():
            if not NAME.fullmatch(name):
                raise SyncError("Invalid snapshot identifier.")
            if not name.startswith(prefix):
                continue
            digest,size=record
            if type(size) is not int or not 0<size<=(2_000_000 if profiles else MAX) or not re.fullmatch("[0-9a-f]{64}",digest):
                raise SyncError("Invalid snapshot metadata.")
            total+=size
            if total>LIMIT:
                raise SyncError("Snapshot quota exceeded.")
            raw=bytearray()
            for i in range(0,size,BLOCK):
                result=self.request(current,op="read",name=name,digest=digest,part=i//BLOCK)
                block=base64.b64decode(result["data"],validate=True)
                if len(block)!=min(BLOCK,size-i):
                    raise SyncError("Incomplete snapshot.")
                raw.extend(block)
            if hashlib.sha256(raw).hexdigest()!=digest:
                raise SyncError("Invalid snapshot hash.")
            yield name,digest,bytes(raw)

    def push(self,current,name,raw,old):
        digest=hashlib.sha256(raw).hexdigest()
        if digest==old:
            return
        for i in range(0,len(raw),BLOCK):
            response=self.request(current,op="write",name=name,digest=digest,previous=old,part=i//BLOCK,
                last=i+BLOCK>=len(raw),data=base64.b64encode(raw[i:i+BLOCK]).decode())
            if response!=({"stored":digest} if i+BLOCK>=len(raw) else {"received":i//BLOCK}):
                raise SyncError("Publication unconfirmed.")

    def run(self,session,current,profiles=False):
        with tempfile.TemporaryDirectory() as folder:
            sync=SyncFolder(session.store,self.owner,folder,session.password)
            sync.folder_key="worker:"+self.client.connection_identity(self.owner,self.config)
            originals={}
            for name,digest,raw in self.pull(current,sync._prefix()):
                (Path(folder)/name).write_bytes(raw)
                originals[name]=digest
            result=sync.run_account(current)
            for item in result:
                if item["published"]:
                    name=item["snapshot"]
                    self.push(current,name,(Path(folder)/name).read_bytes(),originals.get(name))
            if profiles:
                name="profile-"+sync.device
                saved=list(self.pull(current,name,True))
                profile=collect(sync.store,self.owner)
                if not saved or profile_open(saved[0][2],session.password,self.owner)!=profile:
                    raw=_seal(profile,session.password)
                    if len(raw)>2_000_000:
                        raise SyncError("Profile exceeds 2 MB.")
                    self.push(current,name,raw,saved[0][1] if saved else None)
            return result



class WorkerSync:
    def __init__(self,client,owner,store,password,profiles):
        self.relay=Relay(client,owner)
        self.store,self.owner,self.password,self.profiles=store,owner,password,profiles
        self.names=[]
        with tempfile.TemporaryDirectory() as folder:
            self.device=SyncFolder(store,owner,folder,password).device

    def status(self):
        return {"available_projects":self.names,"runs_while_closed":False,"worker":True,"profiles":self.profiles,"snapshots":len(self.names),"changed_snapshots":0}

    def available_projects(self):
        return self.names

    def run(self,project):
        raise SyncError("Use Sync account with worker to review and restart this account session.")

    def run_account(self,current):
        items=self.relay.run(self,current,self.profiles)
        self.names=[item["project"] for item in items if item["project"]]
        return items

    def restore(self,current,confirm):
        if not self.profiles:
            raise SyncError("Enable profile backup first.")
        restored=0
        for name,_,raw in self.relay.pull(current,"profile-",True):
            if name=="profile-"+self.device:
                continue
            profile=profile_open(raw,self.password,self.owner)
            old=collect(self.store,self.owner)
            values=profile["prefs"]
            if old["prefs"]!=values:
                body=json.dumps(values,indent=2,ensure_ascii=False)
                if len(body)<=32000 and confirm("Replace writing preferences and notes?","Device "+name[-8:]+"\n"+body):
                    if not current() or old!=collect(self.store,self.owner):
                        raise SyncError("Preferences changed. Review again.")
                    self.store.save_settings(self.owner,{**self.store.settings(self.owner),**values})
                    restored+=1
            keys={row["memory_key"] for row in old["memories"]}
            for item in profile["memories"]:
                if item["memory_key"] in keys or (item["expires_at"] and item["expires_at"]<=time.time()):
                    continue
                if not current():
                    raise SyncError("Sync stopped.")
                if confirm("Add a memory from "+name[-8:]+"?",json.dumps(item,indent=2,ensure_ascii=False)) and current():
                    self.store.memory_save(self.owner,item["memory_key"],item["content"],item["category"],
                        policy={"scope_project":"","expires_at":item["expires_at"],"pinned":item["pinned"]})
                    keys.add(item["memory_key"])
                    restored+=1
        return {"restored":restored}
