"""Standalone optional backend distributed inside an APRIL hosting handoff."""
import base64
import hashlib
import hmac
import http.client
from urllib.parse import quote
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import re
import sqlite3
import time
import uuid


PAGE="""<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Member storage</title><style>body{font:16px system-ui;margin:auto;padding:1rem;max-width:42rem}
input,button,textarea{font:inherit;padding:.5rem;margin:.25rem;max-width:90%}
textarea{display:block;width:90%}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style>
<h1>Member storage</h1><input type=password id=key placeholder="Member code" autocomplete=off>
<button id=login>Sign in</button><button id=out>Sign out</button>
<section hidden id=storage><textarea rows=4 id=record maxlength=10000 placeholder="New record"></textarea>
<button id=save>Save record</button><input id=file type=file><button id=upload>Upload</button>
<div id=connections></div><div id=rows></div></section><pre id=result role=status></pre><script src="/_april/client.js"></script></html>"""

JS=r"""'use strict';
const $=id=>document.getElementById(id);
let epoch=0;
function logout(){
  epoch++;$('storage').hidden=true;$('rows').replaceChildren();$('result').textContent='';
  for(const id of ['key','record','file'])$(id).value='';
}
async function call(op,data={}){
  const generation=epoch;
  const r=await fetch('/_april/data',{method:'POST',redirect:'error',cache:'no-store',
    headers:{'Content-Type':'application/json','X-April-Key':$('key').value},body:JSON.stringify({op,...data})});
  if(!r.ok||epoch!==generation)throw Error();
  const value=await r.json();if(epoch!==generation)throw Error();return value;
}
async function refresh(){
  const v=await call('list');$('rows').replaceChildren();$('storage').hidden=false;
  $('result').textContent='Signed in as '+v.user+(v.visits?' · Page requests per day '+JSON.stringify(v.visits):'');
  $('connections').replaceChildren();
  for(const app of v.connections||[]){
    const button=document.createElement('button');
    button.textContent=app==='calendar'?'Read upcoming calendar events':'Read assigned GitHub issues';
    button.onclick=guard(async()=>{
      if(!confirm("Fetch up to ten titles from your "+app+" account through this site?"))return;
      const result=await call('read',{app});
      $('result').textContent=result.titles.join('\n')||'No matches.';
    });
    $('connections').append(button);
  }
  for(const item of v.items){
    const box=document.createElement('article'),text=document.createElement('pre');
    text.textContent=item.content||item.name+' · '+item.size+' bytes';box.append(text);
    if(item.name){
      const get=document.createElement('button');get.textContent='Download';
      get.onclick=guard(async()=>{
        const result=await call('get',{id:item.id});
        const url=URL.createObjectURL(new Blob([Uint8Array.from(atob(result.data),s=>s.charCodeAt(0))],{type:'application/octet-stream'}));
        const a=document.createElement('a');a.href=url;a.download=item.name;a.click();setTimeout(()=>URL.revokeObjectURL(url),3000);
      });box.append(get);
    }
    const remove=document.createElement('button');remove.textContent='Delete';
    remove.onclick=guard(async()=>{if(confirm('Remove this item?')){await call('delete',{id:item.id});await refresh();}});
    box.append(remove);$('rows').append(box);
  }
}
function guard(fn){return async()=>{try{await fn();}catch{$('result').textContent='Check your sign-in, connection and storage limits. Refresh before trying again.';}};}
$('login').onclick=guard(refresh);$('out').onclick=logout;
$('key').oninput=()=>{epoch++;$('rows').replaceChildren();$('storage').hidden=true;$('result').textContent='';$('file').value=$('record').value='';};
$('save').onclick=guard(async()=>{await call('save',{content:$('record').value});$('record').value='';await refresh();});
$('upload').onclick=guard(async()=>{
  const f=$('file').files[0],gen=epoch;if(!f||f.size>2000000)throw Error();
  const bytes=new Uint8Array(await f.arrayBuffer());if(gen!==epoch)throw Error();
  let text='';for(let i=0;i<bytes.length;i+=8192)text+=String.fromCharCode(...bytes.subarray(i,i+8192));
  await call('upload',{name:f.name,data:btoa(text)});$('file').value='';await refresh();
});
addEventListener('pagehide',logout);"""


def account(key,accounts):
    if not isinstance(key,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",key):
        raise PermissionError()
    digest=hashlib.sha256(key.encode()).hexdigest()
    users=[u for u,d in accounts.items() if hmac.compare_digest(d,digest)]
    if len(users)!=1 or not re.fullmatch(r"[\w.-]{1,80}",users[0]):
        raise PermissionError()
    return users[0]


def setup(db):
    db.row_factory=sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS visits(day TEXT PRIMARY KEY,count INTEGER)")
    db.execute("""CREATE TABLE IF NOT EXISTS entries(id TEXT PRIMARY KEY,user TEXT,
                  content TEXT,name TEXT,data BLOB,size INTEGER,created INTEGER)""")


def connections(user):
    configured = json.loads(os.environ.get("SITE_CONNECTIONS_JSON") or "{}")
    if not isinstance(configured,dict) or not isinstance(configured.get(user, {}),dict):
        raise ValueError()
    return {app:key for app,key in configured.get(user,{}).items()
            if app in ("github","calendar") and isinstance(key,str) and re.fullmatch(r"[!-~]{10,4096}",key)}


def member_read(user, app):
    token = connections(user).get(app)
    if not token:
        raise PermissionError()
    if app=="github":
        host, path = "api.github.com", "/issues?filter=assigned&state=open&per_page=10"
    else:
        start = quote(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        host = "www.googleapis.com"
        path = "/calendar/v3/calendars/primary/events?maxResults=10&singleEvents=true&orderBy=startTime&fields=items(summary)&timeMin="+start
    conn = http.client.HTTPSConnection(host,timeout=8)
    try:
        conn.request("GET",path, headers={"User-Agent":"APRIL member site","Accept":"application/json",
                                         "Authorization":"Bearer "+token})
        reply = conn.getresponse()
        if reply.status != 200:
            raise ValueError()
        raw = reply.read(512001)
        if len(raw)>512000:
            raise ValueError()
        items = json.loads(raw)
        if app=="calendar" and isinstance(items,dict):
            items = items.get("items",[])
        if not isinstance(items,list):
            raise ValueError()
        field = "title" if app=="github" else "summary"
        return {"titles":[row[field][:300] for row in items[:10] if isinstance(row,dict)
                          and isinstance(row.get(field),str) and token not in row[field]]}
    except http.client.HTTPException:
        raise ValueError() from None
    finally:
        conn.close()


def process(db,user,request,admin):
    if not isinstance(request,dict):
        raise ValueError()
    op=request.get("op")
    if op=="read" and set(request)=={"op","app"}:
        return member_read(user,request["app"])
    if op=="list":
        items=db.execute("SELECT id,content,name,size,created FROM entries WHERE user=? ORDER BY created DESC",(user,))
        result={"user":user,"items":[dict(row) for row in items]}
        available=connections(user)
        if available:
            result["connections"]=sorted(available)
        if user==admin:
            result["visits"]=dict(db.execute("SELECT day,count FROM visits ORDER BY day DESC LIMIT 30"))
        return result
    if op in ("delete","get"):
        args=(user,request["id"])
        row=db.execute("SELECT data FROM entries WHERE user=? AND id=?",args).fetchone()
        if not row:
            raise PermissionError()
        if op=="get":
            return {"data":base64.b64encode(row["data"]).decode()}
        db.execute("DELETE FROM entries WHERE user=? AND id=?",args)
        return {"deleted":True}
    name=content=""
    data=b""
    if op=="save":
        content=request["content"]
        if not isinstance(content,str) or not 1<=len(content.strip()) or len(content)>10000:
            raise ValueError()
    elif op=="upload":
        name=request["name"]
        data=base64.b64decode(request["data"],validate=True)
        if (not isinstance(name,str) or not re.fullmatch(r"[\w -][\w .()-]{0,119}",name)
                or not 1<=len(data)<=2000000):
            raise ValueError()
    else:
        raise ValueError()
    size=len(data)+len(content.encode())
    count,used=db.execute("SELECT count(*),coalesce(sum(size),0) FROM entries WHERE user=?",(user,)).fetchone()
    if count>=100 or used+size>20000000:
        raise ValueError()
    ident=uuid.uuid4().hex
    db.execute("INSERT INTO entries VALUES(?,?,?,?,?,?,?)",(ident,user,content,name,data,size,int(time.time())))
    return {"id":ident}


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def reply(self,status,body="",mime="application/json"):
        raw=body.encode()
        self.send_response(status)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'none'; connect-src 'self'; script-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path=="/_april/":
            return self.reply(200,PAGE,"text/html")
        if self.path=="/_april/client.js":
            return self.reply(200,JS,"text/javascript")
        if self.path=="/count":
            with self.server.db as db:
                db.execute("INSERT INTO visits VALUES(date('now'),1) ON CONFLICT(day) DO UPDATE SET count=count+1")
            return self.reply(200)
        self.reply(404)

    def do_POST(self):
        try:
            if (self.path!="/_april/data" or self.headers.get("Origin")!=os.environ["SITE_ORIGIN"]
                    or self.headers.get("Content-Type")!="application/json" or self.headers.get("Transfer-Encoding")):
                raise PermissionError()
            user=account(self.headers.get("X-April-Key"),self.server.accounts)
            size=int(self.headers.get("Content-Length",""))
            if not 1<=size<=2800000:
                raise ValueError()
            request=json.loads(self.rfile.read(size))
            with self.server.db as db:
                result=process(db,user,request,os.environ.get("SITE_ADMIN"))
        except PermissionError:
            return self.reply(403)
        except (KeyError,ValueError,TypeError,OSError,sqlite3.Error,RecursionError):
            return self.reply(400)
        self.reply(200,json.dumps(result))


if __name__=="__main__":
    server=HTTPServer(("0.0.0.0",8080),Handler)
    server.accounts=json.loads(os.environ["SITE_ACCOUNTS"])
    if not isinstance(server.accounts,dict) or not server.accounts or any(
            not isinstance(d,str) or not re.fullmatch("[a-f0-9]{64}",d) for d in server.accounts.values()):
        raise SystemExit("Configure member account digests.")
    server.db=sqlite3.connect("/data/site.db")
    setup(server.db)
    server.serve_forever()
