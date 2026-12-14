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
            return {key:row[key] for key in ("id","state","result","error")}|{"title":row["spec"]["title"]}|dialogue(row)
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
            return worker.cancel(owner,parts[1])
    raise error("Unsupported device operation.",404)
