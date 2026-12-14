"""Explicit HTTPS connection to an owner's independently provisioned worker."""
import asyncio
import copy
from contextlib import nullcontext
import hashlib
import ipaddress
import json
import math
import re
import socket
import time
import uuid
from urllib.parse import urlsplit

import httpx

import remote_threads
from chat import ChatError
from connections import PROVIDERS
from remote_worker import RemoteError,namespace,validate_job

SERVICE="local.april.chat.remote-worker"


def endpoint_url(value):
    if not isinstance(value,str) or len(value)>2000 or any(ord(c)<=32 or ord(c)>126 for c in value):raise RemoteError("Enter an HTTPS worker origin.")
    try:
        url=urlsplit(value)
        if url.scheme!="https" or not url.hostname or url.username or url.password or url.query or url.fragment or url.port not in (None,443) or url.path not in ("","/"):
            raise ValueError()
        if "." not in url.hostname or url.hostname.endswith((".local",".localhost",".internal")):raise ValueError()
        if not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?",part) for part in url.hostname.split(".")):raise ValueError()
        try:ipaddress.ip_address(url.hostname)
        except ValueError:pass
        else:raise ValueError()
        return "https://"+url.hostname.lower()
    except ValueError:raise RemoteError("Use a public HTTPS worker origin on port 443, without a path or credentials.") from None


def worker_endpoint(value):
    if isinstance(value,str) and value.startswith("ssh://"):
        from worker_ssh import destination
        return "ssh://"+destination(value)
    return endpoint_url(value)


async def public_host(host):
    try:
        rows=await asyncio.to_thread(socket.getaddrinfo,host,443,type=socket.SOCK_STREAM)
        if not rows or any(not ipaddress.ip_address(row[4][0]).is_global for row in rows):raise RemoteError("The worker resolves to a private or reserved address.")
    except (OSError,ValueError):raise RemoteError("The worker host could not be resolved safely.") from None


def _ident(value):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9a-f]{32}",value):raise RemoteError("Use an ID returned by this worker.")
    return value


class RemoteClient:
    def __init__(self,store,backend):
        self.store,self.backend=store,backend
        self.cache={}
        with store.lock,store.db:
            store.db.executescript("""
                CREATE TABLE IF NOT EXISTS remote_requests(id TEXT PRIMARY KEY,owner TEXT NOT NULL,
                    endpoint TEXT NOT NULL,kind TEXT NOT NULL,created REAL NOT NULL,state TEXT NOT NULL,
                    payload_digest TEXT NOT NULL,remote_id TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS remote_imports(owner TEXT NOT NULL,endpoint TEXT NOT NULL,
                    job_id TEXT NOT NULL,chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                    PRIMARY KEY(owner,endpoint,job_id));
            """)

            remote_threads.schema(store.db)

    def config(self,owner):
        key=namespace(owner)
        if key not in self.cache:
            try:raw=self.backend.get_password(SERVICE,key)
            except Exception:raise RemoteError("Worker Keychain access failed.") from None
            try:
                value=json.loads(raw) if raw else None
                if value is not None and (not isinstance(value,dict) or set(value)-{"endpoint","api_key","info","connection_id"}
                        or not {"endpoint","api_key","info"} <= set(value) or worker_endpoint(value["endpoint"])!=value["endpoint"]):raise ValueError()
                if value is not None and "connection_id" in value and not re.fullmatch(r"[0-9a-f]{32}",str(value["connection_id"])):raise ValueError()
            except (ValueError,TypeError,KeyError):raise RemoteError("The saved worker connection needs reconnecting.") from None
            self.cache[key]=value
        value=self.cache[key]
        if value is None:raise RemoteError("Connect an explicitly provisioned worker first.")
        return value

    def connection_identity(self, owner, config=None):
        config = config or self.config(owner)
        # Legacy connections have no generated identity. Bind their saved opt-in
        # locally to the credential without exposing or uploading that digest.
        identity = config.get("connection_id") or hashlib.sha256(config["api_key"].encode()).hexdigest()
        return hashlib.sha256(json.dumps([namespace(owner), config["endpoint"], identity]).encode()).hexdigest()

    def _assert_connection(self, owner, config):
        current = self.config(owner)
        if (self.connection_identity(owner, current) != self.connection_identity(owner, config)
                or current["api_key"] != config["api_key"]):
            raise RemoteError("The worker connection changed. Review the current connection before importing.")

    def state(self,owner):
        if not owner:return {"connected":False}
        try:value=self.config(owner)
        except RemoteError:return {"connected":False,"owner_namespace":namespace(owner)}
        return {"connected":True,"endpoint":value["endpoint"],"owner_namespace":namespace(owner),"info":value["info"],
                "connection_id":value.get("connection_id", "legacy")}

    async def request(self,owner,method,path,payload=None,*,config=None,transport=None):
        config=config or self.config(owner)
        endpoint=worker_endpoint(config["endpoint"])
        if endpoint.startswith("ssh://"):
            from worker_ssh import WorkerSSH
            transport=transport or WorkerSSH(endpoint)
            endpoint="https://worker.invalid"
        elif transport is None:await public_host(urlsplit(endpoint).hostname)
        headers={"Authorization":"Bearer "+config["api_key"],"X-April-Owner":namespace(owner),"Accept":"application/json"}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30,connect=10),trust_env=False,follow_redirects=False,transport=transport) as client:
                async with client.stream(method,endpoint+path,json=payload,headers=headers) as response:
                    raw=bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw)>1_000_000:raise RemoteError("The worker response exceeds its limit.")
                    value=json.loads(raw)
                    if not isinstance(value,dict):raise RemoteError("The worker returned invalid data.")
                    # A misconfigured server must not reflect the API credential into the WebView/history.
                    value=json.loads(json.dumps(value).replace(config["api_key"],"[worker credential redacted]"))
                    if response.status_code not in (200,201):
                        message=value.get("error")
                        raise RemoteError(str(message)[:1000] if isinstance(message,str) else "Worker request was rejected.",response.status_code)
                    return value
        except (httpx.HTTPError,ValueError,UnicodeError):
            raise RemoteError("The worker request did not return a confirmed result. Refresh remote jobs before repeating a submission.",503) from None

    async def connect(self,owner,endpoint,api_key,transport=None):
        endpoint=worker_endpoint(endpoint)
        if not isinstance(api_key,str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}",api_key):raise RemoteError("Enter the worker's random API key in the native secure field.")
        config={"endpoint":endpoint,"api_key":api_key,"info":{},"connection_id":uuid.uuid4().hex}
        info=await self.request(owner,"GET","/v1/status",config=config,transport=transport)
        if info.get("owner_namespace")!=namespace(owner) or info.get("read_only") is not True:
            raise RemoteError("This worker does not confirm the current account's read-only namespace.")
        models=info.get("models");providers=info.get("providers")
        if not isinstance(models,list) or not 1<=len(models)<=30 or any(not isinstance(m,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}",m) for m in models):raise RemoteError("The worker returned invalid model choices.")
        if not isinstance(providers,list) or len(providers)>len(PROVIDERS) or any(not isinstance(p,str) or p not in PROVIDERS for p in providers) or type(info.get("allow_web")) is not bool:
            raise RemoteError("The worker returned invalid provider permissions.")
        config["info"]={"models":models,"providers":providers,"allow_web":info["allow_web"],"read_only":True}
        for feature in ("health_supported","email_supported","watch_supported","proposals_supported","checks_supported","device_supported","project_supported","dialogue_supported","adaptive_supported","linked_supported","session_supported",
                        "project_followups_supported","reference_supported"):
            if info.get(feature) is True:config["info"][feature]=True
        if info.get("recovery_supported") is True:
            config["info"]["recovery_supported"]=True
            config["info"]["max_total_seconds"]=min(7200,info["max_total_seconds"]) if type(info.get("max_total_seconds")) is int and info["max_total_seconds"]>0 else 900
            config["info"]["max_segments"]=min(12,info["max_segments"]) if type(info.get("max_segments")) is int and info["max_segments"]>0 else 1
        try:self.backend.set_password(SERVICE,namespace(owner),json.dumps(config))
        except Exception:raise RemoteError("The worker key could not be saved in Keychain.") from None
        self.cache[namespace(owner)]=config
        return self.state(owner)

    def disconnect(self,owner):
        key=namespace(owner)
        try:
            if self.backend.get_password(SERVICE,key) is not None:self.backend.delete_password(SERVICE,key)
        except Exception:raise RemoteError("The worker key could not be removed from Keychain.") from None
        self.cache.pop(key,None)
        return True

    async def submit(self,owner,spec,*,schedule=None,transport=None,linked=None):
        config=copy.deepcopy(self.config(owner));info=config["info"]
        checked=validate_job(spec,{"models":info["models"],"providers":dict.fromkeys(info["providers"]),
            "allow_web":info["allow_web"],"allow_isolated_checks":info.get("checks_supported",False),
            "dialogue_supported":info.get("dialogue_supported",False),"phone_launch_supported":info.get("device_supported",False),
            "reference_supported":info.get("reference_supported",False)})
        if checked.get("session",{}).get("followups") and not info.get("project_followups_supported"):
            raise RemoteError("Upgrade and reconnect your worker to continue coding from your phone.")
        if "session" in checked and not info.get("session_supported"):
            raise RemoteError("Upgrade and reconnect the worker before choosing a project session.")
        if linked:
            if not info.get("linked_supported") or remote_threads.prepare(self.store,owner,linked[0],checked)!=linked:
                raise RemoteError("Review this conversation on a connected, updated device worker.")
        if checked.get("watch",{}).get("adaptive") and not info.get("adaptive_supported"):
            raise RemoteError("Update and reconnect your worker before scheduling adaptive runs.")
        if "dialogue" in checked and schedule is not None:
            raise RemoteError("Conversation handoffs require an explicit one-time review.")
        if "project" in checked.get("code",{}) and not info.get("project_supported"):
            raise RemoteError("Upgrade and reconnect your project worker.")
        if "code" in checked and (schedule is not None and "watch" not in checked or not info.get("proposals_supported")):
            raise RemoteError("Choose GitHub proposal support and a finite watch for scheduled checks.")
        if "watch" in checked and (schedule is None or not info.get("watch_supported")):
            raise RemoteError("Update and reconnect the worker before enabling a watch.")
        if "limits" in checked and not info.get("recovery_supported"):
            raise RemoteError("Update and reconnect the worker to use longer work limits.")
        if "limits" in checked and (checked["limits"]["max_minutes"]*60>info.get("max_total_seconds",900)
                                  or checked["limits"]["max_segments"]>info.get("max_segments",1)):
            raise RemoteError("Choose work limits within this worker's advertised time and segment bounds.")
        key=uuid.uuid4().hex
        payload={"job":checked,"request_key":key}
        if "dialogue" in checked:
            from remote_worker import MAX_REQUEST
            if len(json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode())>MAX_REQUEST:
                raise RemoteError("This handoff exceeds 32 KB. Shorten the request or omit the file excerpt.")
        kind="job"
        if schedule is not None:
            if not isinstance(schedule,dict) or set(schedule)!={"first_run","interval_seconds"}:raise RemoteError("Invalid schedule options.")
            payload.update(schedule);kind="schedule"
        with self.store.lock,self.store.db:
            self.store.db.execute("INSERT INTO remote_requests(id,owner,endpoint,kind,created,state,payload_digest) VALUES(?,?,?,?,?,'pending',?)",
                (key,owner,config["endpoint"],kind,time.time(),hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()))
        try:
            self._assert_connection(owner, config)
            result=await self.request(owner,"POST","/v1/"+("jobs" if kind=="job" else "schedules"),payload,config=config,transport=transport)
            remote_id=_ident(result.get("id"))
        except Exception:
            with self.store.lock,self.store.db:self.store.db.execute("UPDATE remote_requests SET state='uncertain' WHERE id=? AND owner=?",(key,owner))
            raise
        with self.store.lock,self.store.db:
            self.store.db.execute("UPDATE remote_requests SET state='confirmed',remote_id=? WHERE id=? AND owner=?",(remote_id,key,owner))
            if linked:
                remote_threads.remember(self.store.db,owner,self.connection_identity(owner,config),remote_id,linked)
        return result

    async def jobs(self,owner,transport=None):return await self.request(owner,"GET","/v1/jobs",transport=transport)

    async def health(self,owner,transport=None):
        value=await self.request(owner,"GET","/v1/health",transport=transport)
        if value.get("owner_namespace")!=namespace(owner) or value.get("read_only") is not True:
            raise RemoteError("The worker health response does not match the current account.")
        credentials=value.get("credentials")
        if not isinstance(credentials,dict) or not isinstance(credentials.get("chatgpt"),dict) or not isinstance(credentials.get("providers"),dict):
            raise RemoteError("The worker returned invalid credential health.")
        if set(credentials["providers"])-set(PROVIDERS):raise RemoteError("The worker returned an unknown provider health entry.")
        for item in [credentials["chatgpt"],*credentials["providers"].values()]:
            if not isinstance(item,dict) or item.get("state") not in {"unknown","valid","expiring","expired"}:
                raise RemoteError("The worker returned invalid credential health.")
            for key in ("expires_at","seconds_remaining"):
                if item.get(key) is not None and (type(item[key]) not in {int,float} or not 0<=item[key]<4_102_444_800 or not math.isfinite(item[key])):
                    raise RemoteError("The worker returned invalid credential expiry.")
        return value

    async def email_receipts(self,owner,transport=None,*,config=None):
        value=await self.request(owner,"GET","/v1/email",config=config,transport=transport)
        if value.get("owner_namespace")!=namespace(owner) or value.get("read_only") is not True or not isinstance(value.get("routes"),list) or not isinstance(value.get("receipts"),list) or len(value["routes"])>50 or len(value["receipts"])>100:
            raise RemoteError("The worker returned invalid inbox receipts.")
        for route in value["routes"]:
            if (not isinstance(route,dict) or not isinstance(route.get("providers"),list)
                    or any(not isinstance(name,str) or name not in PROVIDERS for name in route["providers"])
                    or not isinstance(route.get("senders"),list) or len(route["senders"])>30
                    or any(not isinstance(sender,str) or len(sender)>254 for sender in route["senders"])
                    or any(not isinstance(route.get(name),str) or len(route[name])>254 for name in ("id","recipient","title"))
                    or type(route.get("owner_replies",False)) is not bool or type(route.get("enabled")) is not bool or type(route.get("web")) is not bool):
                raise RemoteError("The worker returned an invalid inbox route.")
        for receipt in value["receipts"]:
            if (not isinstance(receipt,dict) or any(not isinstance(receipt.get(name),str) or len(receipt[name])>254
                    for name in ("id","route_id","job_id","sender","recipient","subject","state"))
                    or receipt.get("reply_status","") not in ("","waiting","uncertain","accepted","cancelled")
                    or type(receipt.get("received")) not in {int,float} or not 0<=receipt["received"]<4_102_444_800
                    or any(type(receipt.get(name)) is not int or not 0<=receipt[name]<=5 for name in ("attachment_count","attachment_omitted"))):
                raise RemoteError("The worker returned an invalid inbox receipt.")
        return value
    async def prepare_email_reply(self,owner,receipt_id,transport=None):
        """Read a completed inbound job and prepare a local, unsent draft."""
        from remote_email import mailbox
        if not isinstance(receipt_id,str) or not re.fullmatch(r"[0-9a-f]{64}",receipt_id):
            raise RemoteError("Use a verified email receipt ID.")
        config=copy.deepcopy(self.config(owner))
        if not config["info"].get("email_supported"):
            raise RemoteError("This worker does not advertise verified email intake.")
        self._assert_connection(owner,config)
        inbox=await self.email_receipts(owner,transport,config=config)
        self._assert_connection(owner,config)
        receipts=[r for r in inbox["receipts"] if r["id"]==receipt_id]
        if len(receipts)!=1 or receipts[0]["state"]!="completed":
            raise RemoteError("Choose a completed verified email receipt.")
        receipt=receipts[0]
        routes=[r for r in inbox["routes"] if r["id"]==receipt["route_id"]]
        if len(routes)!=1 or not routes[0]["enabled"]:
            raise RemoteError("The original inbox route is no longer active.")
        route=routes[0]
        try:
            sender=mailbox(receipt["sender"])
            recipient=mailbox(receipt["recipient"])
            if recipient!=mailbox(route["recipient"]) or sender not in {mailbox(s) for s in route["senders"]}:
                raise ValueError()
        except Exception:
            raise RemoteError("The receipt addresses do not match the current verified route.") from None
        subject=receipt["subject"]
        if any(ord(c)<32 or ord(c)==127 for c in subject):
            raise RemoteError("The receipt subject contains invalid header characters.")
        subject=subject if subject.lower().startswith("re:") else "Re: "+subject
        job_id=_ident(receipt["job_id"])
        job=await self.request(owner,"GET","/v1/jobs/"+job_id,config=config,transport=transport)
        self._assert_connection(owner,config)
        if job.get("id")!=job_id or job.get("source")!="email" or job.get("state")!="completed":
            raise RemoteError("The selected receipt does not match a completed inbound-email job.")
        result=job.get("result")
        if not isinstance(result,str) or not result.strip() or len(result)>250000:
            raise RemoteError("The worker returned no usable completed result.")
        result="".join(c for c in result if c in "\n\t" or ord(c)>=32 and ord(c)!=127)
        if not result.strip():
            raise RemoteError("The worker returned no usable completed result.")
        return {"receipt_id":receipt_id,"job_id":job_id,"to":sender,"subject":subject[:254],
                "body":result[:16000],"truncated":len(result)>16000,"sent":False,
                "attachment_count":receipt["attachment_count"],"attachment_omitted":receipt["attachment_omitted"],
                "note":"Review and edit this worker-generated text before copying it to your mail app. No email has been sent. Check the saved task's attachment coverage and verify its claims."}

    async def recovery(self,owner,ident,transport=None):
        config=copy.deepcopy(self.config(owner))
        if not config["info"].get("recovery_supported"):
            raise RemoteError("Update and reconnect this worker to review recovery plans.")
        ident=_ident(ident)
        plan=await self.request(owner,"GET","/v1/jobs/"+ident+"/recovery",config=config,transport=transport)
        self._assert_connection(owner,config)
        if (plan.get("id")!=ident or not isinstance(plan.get("digest"),str)
                or not re.fullmatch(r"[0-9a-f]{64}",plan["digest"])):
            raise RemoteError("The worker returned an invalid recovery plan.")
        validate_job(plan.get("spec"))
        return plan

    async def resume(self,owner,ident,digest,transport=None):
        ident=_ident(ident);config=copy.deepcopy(self.config(owner))
        if not config["info"].get("recovery_supported") or not isinstance(digest,str) or not re.fullmatch(r"[0-9a-f]{64}",digest):
            raise RemoteError("Review the worker's current recovery plan first.")
        key=uuid.uuid4().hex
        payload={"digest":digest,"request_key":key}
        with self.store.lock,self.store.db:
            self.store.db.execute("INSERT INTO remote_requests(id,owner,endpoint,kind,created,state,payload_digest) VALUES(?,?,?,'continuation',?,'pending',?)",
                (key,owner,config["endpoint"],time.time(),hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()))
        try:
            self._assert_connection(owner,config)
            value=await self.request(owner,"POST","/v1/jobs/"+ident+"/resume",payload,config=config,transport=transport)
            remote_id=_ident(value.get("id"))
            self._assert_connection(owner,config)
        except Exception:
            with self.store.lock,self.store.db:self.store.db.execute("UPDATE remote_requests SET state='uncertain' WHERE id=? AND owner=?",(key,owner))
            raise
        with self.store.lock,self.store.db:self.store.db.execute("UPDATE remote_requests SET state='confirmed',remote_id=? WHERE id=? AND owner=?",(remote_id,key,owner))
        return value
    async def schedules(self,owner,transport=None):return await self.request(owner,"GET","/v1/schedules",transport=transport)
    async def change_schedule(self,owner,ident,enabled,transport=None):
        if type(enabled) is not bool:raise RemoteError("Choose enabled or paused.")
        return await self.request(owner,"PATCH","/v1/schedules/"+_ident(ident),{"enabled":enabled},transport=transport)
    async def cancel(self,owner,ident,transport=None):return await self.request(owner,"POST","/v1/jobs/"+_ident(ident)+"/cancel",{},transport=transport)
    async def remove(self,owner,ident,transport=None):return await self.request(owner,"DELETE","/v1/jobs/"+_ident(ident),transport=transport)
    async def remove_schedule(self,owner,ident,transport=None):return await self.request(owner,"DELETE","/v1/schedules/"+_ident(ident),transport=transport)

    async def import_result(self,owner,ident,transport=None,*,config=None,ensure_current=None,commit_lock=None,completed_only=False):
        ident=_ident(ident);config=copy.deepcopy(config or self.config(owner));endpoint=config["endpoint"]
        self._assert_connection(owner, config)
        if ensure_current:ensure_current()
        result=await self.request(owner,"GET","/v1/jobs/"+ident,config=config,transport=transport)
        if result.get("id")!=ident or result.get("state") not in {"completed","failed","interrupted","cancelled","paused"}:raise RemoteError("Wait for this job to finish before importing its result.")
        if completed_only and result["state"] != "completed":raise RemoteError("Automatic import accepts only completed results.")
        spec=validate_job(result.get("spec"))
        text=result.get("result","")
        if not isinstance(text,str) or len(text)>250000:raise RemoteError("The remote result exceeds the import limit.")
        if result["state"] == "completed" and not text.strip():raise RemoteError("The worker reported completion without a result.")
        status="complete" if result["state"]=="completed" else "failed"
        note=("Remote read-only task · "+endpoint+"\nJob: "+ident+" · "+result["state"]+"\n\n")
        if "reference" in spec:
            ref=spec["reference"]
            note+="Shared file excerpt · "+str(len(ref["text"]))+" characters · SHA-256 "+hashlib.sha256(
                ref["text"].encode()).hexdigest()+"\n\n"
        if status!="complete":note+="This result is incomplete. Review it before continuing.\n\n"
        # Acquire the bridge account guard before the database lock, matching
        # normal UI writes. Account switches cannot race the final import.
        with commit_lock or nullcontext(), self.store.lock,self.store.db:
            self._assert_connection(owner, config)
            if ensure_current:ensure_current()
            old=self.store.db.execute("SELECT chat_id FROM remote_imports WHERE owner=? AND endpoint=? AND job_id=?",(owner,endpoint,ident)).fetchone()
            if old:return {"chat_id":old[0],"imported":False}
            connection = self.connection_identity(owner,config)
            result["spec"] = spec
            linked = remote_threads.destination(self.store.db,owner,connection,result)
            chat_id = linked or str(uuid.uuid4())
            if not linked:
                self.store.db.execute("INSERT INTO chats(id,owner,title,updated) VALUES(?,?,?,?)",(chat_id,owner,"Remote · "+spec["title"][:140],time.time()))
            for pair in ([] if linked else spec.get("dialogue", [])):
                self.store.db.executemany("INSERT INTO messages(chat_id,role,body,status) VALUES(?,?,?,'complete')",
                    [(chat_id,"user","Device context · "+pair["question"]),
                     (chat_id,"assistant","Device context · "+pair["answer"])])
            self.store.db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?,'user',?,'complete')",(chat_id,spec["prompt"]))
            self.store.db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?,'assistant',?,?)",(chat_id,note+text,status))
            if linked:
                remote_threads.advance(self.store.db,owner,connection,chat_id,result)
            self.store.db.execute("INSERT INTO remote_imports VALUES(?,?,?,?)",(owner,endpoint,ident,chat_id))
        return {"chat_id":chat_id,"imported":True,"state":result["state"]}
