"""Encrypted ten-minute static previews. The decryption key travels only in the fragment."""
import base64
import os
import re
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAX=7_500_000
PART=450000


def pack(source):
    from interactive_preview import _local_bootstrap,LOCKDOWN_SCRIPT,_policy
    from chat import ChatError
    # The shared page receives no API bridge, storage, or project access.
    if source.handler:
        raise ChatError("Only static builds can be shared.")
    html=('<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="'+
          _policy(source)+'"><script>'+LOCKDOWN_SCRIPT+'</script>'+_local_bootstrap(source)+source)
    body=html.encode()
    if len(body)+28>MAX:
        raise ChatError("Choose a preview under 7.5 MB after bundling.")
    key=os.urandom(32)
    nonce=os.urandom(12)
    ident=secrets.token_hex(24)
    sealed=nonce+AESGCM(key).encrypt(nonce,body,ident.encode())
    return ident,key,sealed


async def upload(client,owner,config,package,current):
    from chat import ChatError
    ident,key,raw=package
    for offset in range(0,len(raw),PART):
        if not current():
            raise ChatError("Preview cancelled.")
        client._assert_connection(owner,config)
        body={"id":ident,"part":offset//PART,"final":offset+PART>=len(raw),
              "data":base64.b64encode(raw[offset:offset+PART]).decode()}
        result=await client.request(owner,"POST","/v1/previews",body,config=config)
        if result!={"received":offset//PART,"ready":body["final"]}:
            raise ChatError("Preview unconfirmed. It will expire automatically.")
    client._assert_connection(owner,config)
    return config["endpoint"]+"/preview/#"+ident+"."+key.hex()


def setup(worker):
    worker.db.execute("""CREATE TABLE IF NOT EXISTS site_previews(
        id TEXT PRIMARY KEY,owner TEXT,expires REAL,part INTEGER,ready INTEGER,data BLOB)""")
    worker.db.execute("DELETE FROM site_previews WHERE expires<=?",(worker.clock(),))


def publish(worker,owner,method,data,error):
    if method!="POST" or not isinstance(data,dict) or not isinstance(data.get("id"),str) or not re.fullmatch("[0-9a-f]{48}",data["id"]):
        raise error("Invalid preview.")
    ident=data["id"]
    with worker.lock,worker.db:
        setup(worker)
        if set(data)=={"id","revoke"} and data["revoke"] is True:
            worker.db.execute("DELETE FROM site_previews WHERE id=? AND owner=?",(ident,owner))
            return {"revoked":True}
        if (set(data)!={"id","part","final","data"} or type(data["part"]) is not int
                or type(data["final"]) is not bool or not isinstance(data["data"],str) or len(data["data"])>600000):
            raise error("Invalid preview block.")
        part=data["part"]
        block=base64.b64decode(data["data"],validate=True)
        if not 0<len(block)<=PART or (not data["final"] and len(block)!=PART):
            raise error("Invalid block size.")
        if part==0:
            if worker.db.execute("SELECT count(*) FROM site_previews WHERE owner=?",(owner,)).fetchone()[0]>=8:
                raise error("Wait for older previews to expire.",429)
            worker.db.execute("INSERT OR IGNORE INTO site_previews VALUES(?,?,?,-1,0,?)",(ident,owner,worker.clock()+600,b""))
        row=worker.db.execute("SELECT data FROM site_previews WHERE id=? AND owner=? AND ready=0 AND part=?",
                              (ident,owner,part-1)).fetchone()
        if not row or len(row[0])+len(block)>MAX:
            raise error("Out of sequence or too large.",409)
        worker.db.execute("UPDATE site_previews SET data=?,part=?,ready=? WHERE id=?",(row[0]+block,part,data["final"],ident))
        return {"received":part,"ready":data["final"]}


def serve(worker,handler):
    path=handler.path
    if path=="/preview/":
        raw=b'<!doctype html><title>APRIL private preview</title><p id="state">Opening encrypted preview...</p><iframe sandbox="allow-scripts" referrerpolicy="no-referrer" title="Private preview" style="border:0;position:fixed;inset:0;width:100%;height:100%" hidden></iframe><script src="/preview/read.js"></script>'
        mime="text/html"
    elif path=="/preview/read.js":
        raw=(Path(__file__).parent/"deploy"/"remote-worker"/"preview.js").read_bytes()
        mime="text/javascript"
    else:
        with worker.lock,worker.db:
            setup(worker)
            row=worker.db.execute("SELECT data FROM site_previews WHERE id=? AND ready=1",(path[9:],)).fetchone()
        if not row:
            handler.send_error(404)
            return
        raw,mime=row[0],"application/octet-stream"
    handler.send_response(200)
    for k,v in (("Content-Type",mime),("Cache-Control","no-store"),("Content-Length",str(len(raw))),
                ("Referrer-Policy","no-referrer"),("X-Content-Type-Options","nosniff"),
                ("Content-Security-Policy","default-src 'none'; connect-src 'self'; script-src 'self' data: 'unsafe-inline'; "
                 "style-src 'unsafe-inline'; font-src data:; img-src data:; frame-src about:; frame-ancestors 'none'; "
                 "base-uri 'none'; form-action 'none'")):
        handler.send_header(k,v)
    handler.end_headers()
    handler.wfile.write(raw)
