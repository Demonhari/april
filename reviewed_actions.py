"""Fixed, explicitly reviewed provider actions. Never registered as model function tools."""
import base64
import copy
import json
import re
import secrets
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.policy import SMTP
from html import escape
from urllib.parse import quote
import httpx

WRITE_SCOPES={
    "gmail":"https://www.googleapis.com/auth/gmail.send",
    "calendar":"https://www.googleapis.com/auth/calendar.events.owned",
    "drive":"https://www.googleapis.com/auth/drive.file",
}
SCHEMAS={
    ("gmail","send_mail"):("to","subject","body"),
    ("calendar","create_event"):("title","start","end","description","location"),
    ("drive","create_document"):("title","body"),
    ("render","deploy_commit"):("service_id","commit_sha","clear_cache"),
    ("github","create_pr"):("repository","head","base","head_sha","base_sha","title","body"),
    ("github","merge_pr"):("repository","number","head_sha","base"),
}
LABELS=dict(zip(SCHEMAS,("Send email","Create calendar event","Create Google Doc","Trigger Render deployment","Create pull request","Merge pull request")))
class ActionError(RuntimeError):
    pass

def text(value,limit,blank=False,single=False):
    if (not isinstance(value,str) or len(value)>limit or (not blank and not value.strip())
        or any((ord(c)<32 and c not in "\n\r\t") or ord(c)==127 or 0xD800<=ord(c)<=0xDFFF
               or 0x202A<=ord(c)<=0x202E or 0x2066<=ord(c)<=0x2069 for c in value)
        or (single and any(ord(c)<32 for c in value))):
        raise ActionError("Invalid or oversized action text.")
    return value

def match(pattern,value):
    if not isinstance(value,str) or not re.fullmatch(pattern,value):
        raise ActionError("Invalid action identifier.")
    return value

def sha(value):
    return match(r"[0-9a-f]{40}",value)

def branch(value):
    match(r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)*",value)
    if len(value)>120 or ".." in value or value.endswith(".") or any(x.endswith(".lock") for x in value.split("/")):
        raise ActionError("Invalid branch.")
    return value

def instant(value):
    text(value,50,single=True)
    try:
        d=datetime.fromisoformat(value.replace("Z","+00:00"))
        if d.tzinfo is None or d.utcoffset() is None:raise ValueError()
        return d
    except (ValueError,OverflowError):
        raise ActionError("Use timezone-aware RFC3339 times.") from None

def validate_action(spec):
    if not isinstance(spec,dict) or set(spec)!={"provider","action","arguments"}:
        raise ActionError("Invalid action proposal.")
    p,a,args=(spec[k] for k in ("provider","action","arguments"))
    if not isinstance(p,str) or not isinstance(a,str) or (p,a) not in SCHEMAS or not isinstance(args,dict) or set(args)!=set(SCHEMAS[p,a]):
        raise ActionError("Unknown action or invalid arguments.")
    args=copy.deepcopy(args)
    if p=="gmail":
        to=args["to"]
        if not isinstance(to,list) or not 1<=len(to)<=10:raise ActionError("Use 1–10 explicit recipients.")
        for address in to:
            text(address,254,single=True)
            match(r"[A-Za-z0-9.!#$%&'*+/=?^_~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",address)
        if len({x.lower() for x in to})!=len(to):raise ActionError("Duplicate recipients.")
        text(args["subject"],250,single=True)
        text(args["body"],20000,blank=True)
    elif p=="calendar":
        text(args["title"],250,single=True)
        text(args["description"],8000,blank=True)
        text(args["location"],500,blank=True,single=True)
        start,end=instant(args["start"]),instant(args["end"])
        if not timedelta(0)<end-start<=timedelta(days=31):raise ActionError("Invalid event duration.")
        args["start"],args["end"]=start.isoformat(),end.isoformat()
    elif p=="drive":
        text(args["title"],180,single=True)
        text(args["body"],50000,blank=True)
    elif p=="render":
        match(r"srv-[A-Za-z0-9_-]{1,100}",args["service_id"])
        sha(args["commit_sha"])
        if type(args["clear_cache"]) is not bool:raise ActionError("clear_cache must be boolean.")
    else:
        match(r"[A-Za-z0-9][A-Za-z0-9-]{0,99}/[A-Za-z0-9_.-]{1,100}",args["repository"])
        if args["repository"].split("/")[-1] in (".",".."):raise ActionError("Invalid repository.")
        branch(args["base"])
        sha(args["head_sha"])
        if a=="create_pr":
            branch(args["head"])
            sha(args["base_sha"])
            if args["head"]==args["base"]:raise ActionError("Head and base must differ.")
            text(args["title"],250,single=True)
            text(args["body"],12000,blank=True)
        elif type(args["number"]) is not int or not 1<=args["number"]<=1000000000:
            raise ActionError("Invalid PR number.")
    return {"provider":p,"action":a,"arguments":args}

def action_label(spec):
    return LABELS[spec["provider"],spec["action"]]

class ActionQueue:
    def __init__(self):
        self.pending={}
    def clear(self):
        self.pending.clear()
    def add(self,owner,spec):
        spec=validate_action(spec)
        now=time.monotonic()
        self.pending={k:v for k,v in self.pending.items() if v[1]>now}
        if len(self.pending)>=8:self.pending.pop(next(iter(self.pending)))
        key=secrets.token_urlsafe(24)
        self.pending[key]=(owner,now+600,spec)
        return {"id":key,"label":action_label(spec),"preview":json.dumps(spec,ensure_ascii=False,indent=2)}
    def take(self,owner,key):
        if not isinstance(key,str):raise ActionError("Invalid review.")
        row=self.pending.get(key)
        if not row or row[0]!=owner or row[1]<=time.monotonic():raise ActionError("Review expired or belongs to another account.")
        self.pending.pop(key)
        return row[2]

async def execute_action(spec,token,transport=None):
    """Only called by native approval bridge. Fixed hosts, no redirects or retries."""
    spec=validate_action(spec)
    p,a,v=(spec[k] for k in ("provider","action","arguments"))
    async with httpx.AsyncClient(transport=transport,trust_env=False,follow_redirects=False,
        timeout=httpx.Timeout(30,connect=10),headers={"Authorization":"Bearer "+token,"Accept":"application/json","User-Agent":"APRIL-reviewed-actions"}) as client:
        async def req(method,url,body=None,**kwargs):
            try:
                async with client.stream(method,url,json=body,**kwargs) as response:
                    if not 200<=response.status_code<300:
                        raise ActionError("Provider rejected the action (HTTP "+str(response.status_code)+"). Check permissions and resource.")
                    data=bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data)>1000000:raise ActionError("Response too large. Check the provider before retrying.")
                result=json.loads(data)
                if not isinstance(result,dict):raise ValueError()
                return result
            except (httpx.HTTPError,ValueError,UnicodeError):
                raise ActionError("Provider outcome could not be verified. Check the provider before retrying. No automatic retries.") from None
        if p=="gmail":
            message=EmailMessage(policy=SMTP)
            message["To"]=", ".join(v["to"])
            message["Subject"]=v["subject"]
            message.set_content(v["body"])
            result=await req("POST","https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                             {"raw":base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")})
            fields=("id","threadId")
        elif p=="calendar":
            result=await req("POST","https://www.googleapis.com/calendar/v3/calendars/primary/events",
                {"summary":v["title"],"start":{"dateTime":v["start"]},"end":{"dateTime":v["end"]},
                 "description":escape(v["description"]),"location":v["location"]},params={"sendUpdates":"none"})
            fields=("id","htmlLink","status")
        elif p=="drive":
            boundary="april_"+secrets.token_hex(24)
            meta=json.dumps({"name":v["title"],"mimeType":"application/vnd.google-apps.document"},ensure_ascii=False)
            payload=("--"+boundary+"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"+meta+
                     "\r\n--"+boundary+"\r\nContent-Type: text/plain; charset=UTF-8\r\n\r\n"+v["body"]+
                     "\r\n--"+boundary+"--\r\n").encode("utf-8")
            result=await req("POST","https://www.googleapis.com/upload/drive/v3/files",content=payload,
                headers={"Content-Type":"multipart/related; boundary="+boundary},params={"uploadType":"multipart","fields":"id,name,webViewLink"})
            fields=("id","name","webViewLink")
        elif p=="render":
            result=await req("POST","https://api.render.com/v1/services/"+v["service_id"]+"/deploys",
                {"commitId":v["commit_sha"],"clearCache":"clear" if v["clear_cache"] else "do_not_clear"})
            fields=("id","status")
        else:
            root="https://api.github.com/repos/"+v["repository"]
            if a=="create_pr":
                for ref,expected in ((v["head"],v["head_sha"]),(v["base"],v["base_sha"])):
                    row=await req("GET",root+"/git/ref/heads/"+quote(ref,safe="/"))
                    if row.get("object",{}).get("sha")!=expected:raise ActionError("A reviewed branch moved. Prepare again.")
                result=await req("POST",root+"/pulls",{k:v[k] for k in ("head","base","title","body")})
                fields=("id","number","html_url","state")
            else:
                url=root+"/pulls/"+str(v["number"])
                row=await req("GET",url)
                if row.get("state")!="open" or row.get("head",{}).get("sha")!=v["head_sha"] or row.get("base",{}).get("ref")!=v["base"]:
                    raise ActionError("The reviewed PR changed. Prepare again.")
                result=await req("PUT",url+"/merge",{"sha":v["head_sha"],"merge_method":"merge"})
                if result.get("merged") is not True:raise ActionError("GitHub did not confirm merge.")
                return {"action":action_label(spec),"merged":True,"sha":str(result.get("sha",""))[:64]}
        if not result.get("id"):raise ActionError("Provider did not confirm a resource ID. Check before retrying.")
        return {"action":action_label(spec),**{k:result[k] for k in fields if k in result and isinstance(result[k],(str,int))}}
