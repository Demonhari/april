"""Session-only second-screen access via a user-managed encrypted local forward."""
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
import time


PAGE="""<!doctype html><html lang="en"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>APRIL · Paired Mac</title><style>body{font:16px system-ui;margin:auto;padding:1rem;max-width:48rem;color-scheme:light dark}
button,input,textarea,select{font:inherit;padding:.6em;border-radius:10px;margin:.3em 0;max-width:95%}
textarea{display:block;width:90%}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}
section{border:1px solid #9996;padding:.8rem;border-radius:1rem}</style><h2>APRIL · Paired Mac</h2>
<input type=password autocomplete=off placeholder="Session code" id="key">
<button id="refresh">Connect or refresh</button><button id="lock">Disconnect</button>
<p role=status id="status"></p><section id="build" hidden><h3>Pending on Mac</h3><pre id="request"></pre>
<button id="approve">Run once</button> <button id="decline">Decline</button></section>
<select id="chat" aria-label="Conversation"></select><main></main>
<textarea id="draft" rows=4 maxlength=8000 placeholder="Message"></textarea><button id="send">Send on Mac</button>
<button id="cancel" hidden>Stop my running task</button><script src="/client.js"></script></html>"""
CLIENT=r"""'use strict';
const $=id=>document.getElementById(id),status=$('status'),chat=$('chat'),log=document.querySelector('main');
let task=null,request=null,busy=false,epoch=0;
function lock(){
  task=null;$('cancel').hidden=true;
  epoch++;request=null;log.replaceChildren();chat.replaceChildren();$('build').hidden=true;
  for(const id of ['draft','key'])$(id).value='';
  $('request').textContent='';status.textContent='Disconnected.';
}
async function run(op,chatId=chat.value){
  if(busy||!$('key').value)return;
  busy=true;const gen=epoch;
  try{
    const data={op,chat:chatId};
    if(op==='stop')data.id=task.id;
    if(op==='send')data.text=$('draft').value;
    if(['approve','decline'].includes(op))data.id=request.id;
    const r=await fetch('/session',{method:'POST',credentials:'omit',redirect:'error',
      headers:{Authorization:'Bearer '+$('key').value,'Content-Type':'application/json'},body:JSON.stringify(data)});
    if(gen!==epoch)return;
    if(!r.ok){if(r.status===403)lock();throw Error();}
    const v=await r.json();if(gen!==epoch)return;
    if(op==='send')$('draft').value='';
    chat.replaceChildren();for(const c of v.chats)chat.add(new Option(c.title,c.id));chat.value=v.chat;
    log.replaceChildren();for(const row of v.messages){
      const item=document.createElement('pre');item.textContent=row.role+' · '+row.status+'\n'+row.body;log.append(item);
    }
    request=v.pending;$('build').hidden=!request;$('request').textContent=request?.note||'';
    task=v.task;$('cancel').hidden=!task||task.stopping;
    status.textContent=v.remaining+' turns left · '+Math.ceil(v.expires_in/60)+' min · '+(task?.activity||v.status);
    $('send').disabled=!v.remaining;
  }catch{status.textContent='Check the connection, chat and session. Refresh before retrying a request.';}
  finally{busy=false;}
}
$('cancel').onclick=()=>{if(task&&confirm('Stop this task on your Mac?'))run('stop');};
$('refresh').onclick=()=>run('read');$('lock').onclick=lock;chat.onchange=()=>run('read');
$('key').oninput=()=>{epoch++;task=null;$('cancel').hidden=true;log.replaceChildren();chat.replaceChildren();request=null;$('build').hidden=true;};
for(const op of ['send','approve','decline'])$(op).onclick=()=>run(op);
addEventListener('pagehide',lock);
setInterval(()=>{if(!document.hidden&&chat.value)run('read');},6000);
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def send(self,status,body="",mime="application/json"):
        raw=body.encode()
        self.send_response(status)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
                         "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.headers.get("Host")!=self.server.address:
            return self.send(403)
        if self.path=="/":
            return self.send(200,PAGE,"text/html")
        if self.path=="/client.js":
            return self.send(200,CLIENT,"text/javascript")
        self.send(404)

    def do_POST(self):
        server=self.server
        if (self.path!="/session" or self.headers.get("Host")!=server.address or
                self.headers.get("Origin")!="http://"+server.address or
                self.headers.get("Content-Type")!="application/json" or self.headers.get("Transfer-Encoding") or
                not hmac.compare_digest(hashlib.sha256(self.headers.get("Authorization","").encode()).digest(),server.digest)):
            return self.send(403)
        try:
            size=int(self.headers.get("Content-Length",""))
            if not 1<=size<=50000:
                raise ValueError()
            payload=json.loads(self.rfile.read(size))
            response=server.dispatch(server,payload)
        except PermissionError:
            return self.send(403)
        except Exception:
            return self.send(409)
        self.send(200,json.dumps(response))


class Session(ThreadingHTTPServer):
    def __init__(self,dispatch,key,owner,ids,model,turns):
        super().__init__(("127.0.0.1",0),Handler)
        self.address="127.0.0.1:"+str(self.server_port)
        self.owner,self.ids,self.model,self.remaining=owner,tuple(ids),model,turns
        self.digest=hashlib.sha256(("Bearer "+key).encode()).digest()
        self.started={}
        self.until=time.monotonic()+3600
        self.pending=None
        self.status="Ready"
        self.dispatch=dispatch
        self.running=False

    def start(self):
        self.running=True
        threading.Thread(target=self.serve_forever,args=(.25,),daemon=True).start()

    def service_actions(self):
        if time.monotonic()>=self.until:
            self.end()

    def end(self):
        self.until=0
        self.pending=None
        if self.running:
            self.running=False
            def close():
                self.shutdown()
                self.server_close()
            threading.Thread(target=close,daemon=True).start()
        else:
            self.server_close()


def code():
    return secrets.token_urlsafe(18)
