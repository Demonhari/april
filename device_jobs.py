"""Optional browser access with a separate revocable device credential."""
import hashlib
import hmac
import json
from pathlib import Path
import re

ASSETS={"/phone/":("phone.html","text/html"),"/phone/app.js":("app.js","text/javascript"),
        "/phone/style.css":("style.css","text/css")}


def serve(handler):
    filename,mime=ASSETS[handler.path]
    data=(Path(__file__).resolve().parent/"deploy"/"remote-worker"/filename).read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type",mime+"; charset=utf-8")
    handler.send_header("Content-Length",str(len(data)))
    handler.send_header("Cache-Control","no-store")
    handler.send_header("X-Content-Type-Options","nosniff")
    handler.send_header("Referrer-Policy","no-referrer")
    handler.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
    handler.end_headers()
    handler.wfile.write(data)


def dialogue(row):
    """Only prompts specifically shared for devices and completed mobile exchanges."""
    spec=row["spec"]
    if (row["state"]!="completed" or not row["result"].strip() or
            ("dialogue" not in spec and row["source"]!="mobile")):
        return {}
    def excerpt(text):
        return text if len(text)<=6000 else text[:5980]+" [excerpt]"
    pairs=[*spec.get("dialogue",[]),{"question":excerpt(spec["prompt"]),"answer":excerpt(row["result"])}]
    while len(pairs)>6 or sum(len(x) for pair in pairs for x in pair.values())>18000:
        pairs.pop(0)
    reference={"reference":spec["reference"]} if "reference" in spec else {}
    digest=hashlib.sha256(json.dumps([row["id"],pairs,reference],sort_keys=True).encode()).hexdigest()
    return {"dialogue":pairs,"revision":digest,**reference}


def launch_seal(account, owner, ident, created, spec):
    """Bind the reviewed instructions to this worker, owner, job and device configuration."""
    raw=json.dumps([owner,ident,created,spec],sort_keys=True).encode()
    return hmac.new(account["device_key_sha256"].encode(),raw,hashlib.sha256).hexdigest()


def proposal_revision(row,seal):
    """Identify exactly the finished proposal and verified source the phone reviewed."""
    if row["state"]!="completed" or not row["result"].strip():
        return None
    receipt=next((e["result"] for e in reversed(row["evidence"]) if
                  e.get("namespace")=="worker" and e.get("tool")=="isolated_check"),None)
    if not isinstance(receipt,dict) or not re.fullmatch("[a-f0-9]{64}",str(receipt.get("final"))):
        return None
    return hashlib.sha256(json.dumps([seal,row["result"],receipt["final"]]).encode()).hexdigest()


def project_view(worker, owner, row):
    spec=row["spec"]
    if not spec.get("session",{}).get("phone"):
        return {}
    account=worker.account(owner)
    with worker.lock:
        original=worker.db.execute("SELECT device_seal FROM jobs WHERE owner=? AND id=?",
                                   (owner,row["id"])).fetchone()
    if not original or not account.get("device_key_sha256"):
        return {}
    seal=launch_seal(account,owner,row["id"],row["created"],spec)
    if not hmac.compare_digest(original[0],seal):
        return {}
    from work_engine import _redact_text
    secrets=(account["api_key"],account["chatgpt_access_token"],*account["providers"].values())
    review=json.dumps(spec,ensure_ascii=False,indent=2,sort_keys=True)
    if _redact_text(review,secrets)!=review:
        return {}
    expires=row["created"]+86400
    events=[e["result"] for e in row["evidence"] if e.get("namespace")=="worker"
            and e.get("tool")=="project_progress" and isinstance(e.get("result"),dict)]
    view={"review":review,"expires":expires,"events":events,"omitted":row["evidence_omitted"]}
    if row["state"]=="waiting_device" and row["created"]<=worker.clock()<expires:
        view["revision"]=hashlib.sha256(seal.encode()).hexdigest()
    if spec["session"].get("followups") and row["state"]=="completed":
        with worker.lock:
            child=worker.db.execute("""SELECT c.child_id,j.state FROM continuation_receipts c
                LEFT JOIN jobs j ON j.owner=c.owner AND j.id=c.child_id
                WHERE c.owner=? AND c.parent_id=?""",(owner,row["id"])).fetchone()
        if child:
            view["successor"]={"id":child[0],"state":child[1] or "removed"}
        elif (account.get("allow_isolated_checks") and "github" in account["providers"]
              and row["finished"] is not None and row["finished"]<=worker.clock()<row["finished"]+86400):
            revision=proposal_revision(row,seal)
            if revision:
                view["next"]={"revision":revision,"remaining":spec["session"]["followups"],
                              "expires":row["finished"]+86400}
    return {"project":view}


def continue_project(worker,owner,ident,payload,error):
    """The phone can supply instructions only. Consume the parent grant once, atomically."""
    from remote_worker import validate_job
    if (not isinstance(payload,dict) or set(payload)!={"revision","prompt"}
            or not isinstance(payload["prompt"],str) or not 1<=len(payload["prompt"])<=8000):
        raise error("Review the project and enter up to 8,000 characters.")
    with worker.lock,worker.db:
        parent=worker.detail(owner,ident)
        account=worker.account(owner)
        prior=validate_job(parent["spec"],account)
        grant=project_view(worker,owner,parent).get("project",{}).get("next")
        if not grant or payload["revision"]!=grant["revision"]:
            raise error("This review expired, changed or was used. Refresh the project.",409)
        from work_engine import _redact_text
        secrets=(account["api_key"],account["chatgpt_access_token"],*account["providers"].values())
        if _redact_text(payload["prompt"],secrets)!=payload["prompt"]:
            raise error("Remove credentials from the instructions.")
        session=prior["session"].copy()
        remaining=session.pop("followups")-1
        if remaining:
            session["followups"]=remaining
        code=prior["code"]
        child=prior|{"title":"Phone follow-up · "+code["repository"][:120],"prompt":payload["prompt"],
                     "code":code|{"project":code["project"]|{"previous":ident}},"session":session}
        key="phone-project:"+grant["revision"]
        job=worker.submit(owner,child,key,parent_id=ident,commit=False)
        if job["state"]!="waiting_device":
            raise error("Refresh the project before continuing.",409)
        worker.db.execute("""INSERT INTO continuation_receipts(owner,parent_id,child_id,request_key,created)
                            VALUES(?,?,?,?,?)""",(owner,ident,job["id"],key,job["created"]))
        # The explicit phone confirmation covered this child. No second device release.
        worker.db.execute("UPDATE jobs SET state='queued' WHERE owner=? AND id=?",(owner,job["id"]))
        return {"id":job["id"],"state":"queued"}


def end_project(worker,owner,ident,error):
    """An owner can revoke an unused grant without deleting the completed proposal."""
    with worker.lock,worker.db:
        row=worker.detail(owner,ident)
        if not row["spec"].get("session",{}).get("followups"):
            raise error("Choose a project with unused phone runs.",409)
        updated=worker.db.execute("""UPDATE jobs SET device_seal='' WHERE owner=? AND id=?
            AND state='completed' AND device_seal<>'' AND NOT EXISTS
            (SELECT 1 FROM continuation_receipts WHERE owner=? AND parent_id=?)""",
            (owner,ident,owner,ident))
        if not updated.rowcount:
            raise error("This grant ended or the next run has already started. Refresh your jobs.",409)
        return {"id":ident,"ended":True}


def launch(worker, owner, ident, payload, error):
    from remote_worker import validate_job
    if not isinstance(payload,dict) or set(payload)!={"revision"}:
        raise error("Review the exact project run.")
    with worker.lock,worker.db:
        row=worker.detail(owner,ident)
        revision=project_view(worker,owner,row).get("project",{}).get("revision")
        if not revision or payload["revision"]!=revision:
            raise error("This run is unavailable or has already been decided. Refresh it.",409)
        validate_job(row["spec"],worker.account(owner))
        updated=worker.db.execute("""UPDATE jobs SET state='queued'
                 WHERE owner=? AND id=? AND state='waiting_device' AND source='manual'""",(owner,ident))
        if updated.rowcount!=1:
            raise error("Refresh this job before continuing.",409)
        return {"id":ident,"state":"queued"}


def request(worker,method,parts,headers,payload,error):
    auth=headers.get("Authorization","")
    if not isinstance(auth,str) or not re.fullmatch("Device [A-Za-z0-9_-]{43,100}",auth):
        raise error("Device access denied.",401)
    digest=hashlib.sha256(auth[7:].encode()).hexdigest()
    matches=[o for o,a in worker.accounts.items() if hmac.compare_digest(a.get("device_key_sha256",""),digest)]
    if len(matches)!=1:
        raise error("Device access denied.",401)
    owner=matches[0]
    if method=="GET" and parts==["status"]:
        return {"models":worker.account(owner)["models"]}
    if parts==["jobs"]:
        if method=="GET":
            return {"jobs":worker.list_jobs(owner)}
        if method=="POST" and isinstance(payload,dict) and set(payload)=={"model","request_key","prompt"}:
            prompt=payload["prompt"]
            if isinstance(prompt,str) and 1<=len(prompt.strip())<=8000:
                return worker.submit(owner,{"model":payload["model"],"providers":[],"web":False,
                                     "title":"Mobile · "+prompt.strip()[:90],"prompt":prompt},payload["request_key"],source="mobile")
    if len(parts) in (2,3) and parts[0]=="jobs" and re.fullmatch("[a-f0-9]{32}",parts[1]):
        if method=="GET" and len(parts)==2:
            row=worker.detail(owner,parts[1])
            return ({key:row[key] for key in ("id","state","result","error")}
                    |{"title":row["spec"]["title"]}|dialogue(row)|project_view(worker,owner,row))
        if method=="POST" and parts[2:]==["launch"]:
            return launch(worker,owner,parts[1],payload,error)
        if method=="POST" and parts[2:]==["project"]:
            return continue_project(worker,owner,parts[1],payload,error)
        if (method=="POST" and parts[2:]==["reply"] and isinstance(payload,dict) and
                set(payload)=={"prompt","model","revision","request_key"}):
            with worker.lock:
                previous=dialogue(worker.detail(owner,parts[1]))
                if not previous or previous["revision"]!=payload["revision"]:
                    raise error("Refresh this shared conversation before continuing.",409)
                prompt=payload["prompt"]
                if not isinstance(prompt,str) or not 1<=len(prompt.strip())<=8000:
                    raise error("Enter a follow-up question.")
                return worker.submit(owner,{"model":payload["model"],"providers":[],"web":False,
                    "title":"Conversation · "+prompt.strip()[:90],"prompt":prompt,"dialogue":previous["dialogue"],
                    **({"reference":previous["reference"]} if "reference" in previous else {})},
                    payload["request_key"],source="mobile",parent_id=parts[1])
        if method=="POST" and parts[2:]==["cancel"] and payload=={}:
            row=worker.cancel(owner,parts[1])
            return {key:row[key] for key in ("id","state")}
    raise error("Unsupported device operation.",404)
