"""Optional browser access with a separate revocable device credential."""
import hashlib
import hmac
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
            return {key:row[key] for key in ("id","state","result","error")}|{"title":row["spec"]["title"]}
        if method=="POST" and parts[2:]==["cancel"] and payload=={}:
            return worker.cancel(owner,parts[1])
    raise error("Unsupported device operation.",404)
