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
    digest=hashlib.sha256(json.dumps([row["id"],pairs],sort_keys=True).encode()).hexdigest()
    return {"dialogue":pairs,"revision":digest}


def launch_seal(account, owner, ident, created, spec):
    """Bind the reviewed instructions to this worker, owner, job and device configuration."""
    raw=json.dumps([owner,ident,created,spec],sort_keys=True).encode()
    return hmac.new(account["device_key_sha256"].encode(),raw,hashlib.sha256).hexdigest()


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
    return {"project":view}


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
                    "title":"Conversation · "+prompt.strip()[:90],"prompt":prompt,"dialogue":previous["dialogue"]},
                    payload["request_key"],source="mobile",parent_id=parts[1])
        if method=="POST" and parts[2:]==["cancel"] and payload=={}:
            row=worker.cancel(owner,parts[1])
            return {key:row[key] for key in ("id","state")}
    raise error("Unsupported device operation.",404)
