"""Fixed, explicitly reviewed provider actions. Never registered as model function tools."""
import base64
import copy
import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import SMTP
from html import escape
from urllib.parse import quote
import httpx

WRITE_SCOPES={
    "gmail":"https://www.googleapis.com/auth/gmail.send",
    "calendar":"https://www.googleapis.com/auth/calendar.events",
    "drive":"https://www.googleapis.com/auth/drive.file",
}
SCHEMAS={
    ("gmail","send_mail"):("to","subject","body"),
    ("calendar","create_event"):("title","start","end","description","location"),
    ("drive","create_document"):("title","body"),
    ("render","deploy_commit"):("service_id","commit_sha","clear_cache"),
    ("github","create_pr"):("repository","head","base","head_sha","base_sha","title","body"),
    ("github","merge_pr"):("repository","number","head_sha","base"),
    ("github","create_issue"):("repository","title","body"),
    ("github","comment_issue"):("repository","number","body"),
    ("github","submit_review"):("repository","number","head_sha","event","body"),
    ("calendar","create_event_in_calendar"):("calendar_id","title","start","end","description","location","attendees"),
    ("gmail","reply_mail"):("message_id","thread_id","to","subject","body"),
}
LABELS=dict(zip(SCHEMAS,("Send email","Create calendar event","Create Google Doc","Trigger Render deployment","Create pull request","Merge pull request",
                       "Create issue","Post issue comment","Submit pull request review","Create calendar event and reviewed invitations","Reply to email thread")))
from connector_actions import SCHEMAS as EXTRA_ACTIONS, LABELS as EXTRA_LABELS
SCHEMAS.update(EXTRA_ACTIONS)
SCHEMAS["github","line_review"] = ("repository","number","head_sha","path","line","body")
LABELS["github","line_review"] = "Post pull request line comment"
LABELS.update(EXTRA_LABELS)

def action_catalog(providers):
    from project_actions import ARGUMENT_HELP, CONCURRENCY_NOTICE, NOTIFICATION_NOTICE
    result = []
    for (provider, action), fields in SCHEMAS.items():
        if provider not in providers:
            continue
        row = {"provider": provider, "action": action, "arguments": list(fields), "label": LABELS[provider, action]}
        if (provider, action) in ARGUMENT_HELP:
            row.update(argument_help=ARGUMENT_HELP[provider, action], notification_notice=NOTIFICATION_NOTICE)
            if action in {"update_issue", "update_task", "add_comment"}:
                row["concurrency_notice"] = CONCURRENCY_NOTICE
        result.append(row)
    return result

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

def recipients(values,limit=10,allow_empty=False):
    if not isinstance(values,list) or not (0 if allow_empty else 1)<=len(values)<=limit:
        raise ActionError("Provide an explicit bounded recipient list.")
    for address in values:
        text(address,254,single=True)
        match(r"[A-Za-z0-9.!#$%&'*+/=?^_~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",address)
    if len({x.lower() for x in values})!=len(values):raise ActionError("Duplicate recipients.")
    return values

def validate_action(spec):
    if not isinstance(spec,dict) or set(spec)!={"provider","action","arguments"}:
        raise ActionError("Invalid action proposal.")
    p,a,args=(spec[k] for k in ("provider","action","arguments"))
    if not isinstance(p,str) or not isinstance(a,str) or (p,a) not in SCHEMAS or not isinstance(args,dict) or set(args)!=set(SCHEMAS[p,a]):
        raise ActionError("Unknown action or invalid arguments.")
    if (p,a) in EXTRA_ACTIONS:
        from connector_actions import validate_extra
        return validate_extra(spec)
    args=copy.deepcopy(args)
    if p=="gmail":
        recipients(args["to"])
        text(args["subject"],250,single=True)
        text(args["body"],20000,blank=True)
        if a=="reply_mail":
            match(r"[A-Za-z0-9_-]{1,150}",args["message_id"])
            match(r"[A-Za-z0-9_-]{1,150}",args["thread_id"])
    elif p=="calendar":
        text(args["title"],250,single=True)
        text(args["description"],8000,blank=True)
        text(args["location"],500,blank=True,single=True)
        start,end=instant(args["start"]),instant(args["end"])
        if not timedelta(0)<end-start<=timedelta(days=31):raise ActionError("Invalid event duration.")
        args["start"],args["end"]=start.isoformat(),end.isoformat()
        if a=="create_event_in_calendar":
            match(r"[A-Za-z0-9_.@+-]{1,254}",args["calendar_id"])
            if args["calendar_id"] in (".",".."):raise ActionError("Invalid calendar ID.")
            recipients(args["attendees"],20,True)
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
        if a in ("create_issue","comment_issue","submit_review","line_review"):
            text(args["body"],12000,blank=a=="create_issue")
            if a=="create_issue":text(args["title"],250,single=True)
            else:
                if type(args["number"]) is not int or not 1<=args["number"]<=1000000000:raise ActionError("Invalid issue or PR number.")
                if a=="line_review":
                    from coding_paths import reviewable_path
                    sha(args["head_sha"])
                    if not reviewable_path(args["path"]) or type(args["line"]) is not int or not 1<=args["line"]<=10000000:
                        raise ActionError("Choose an ordinary file and a valid line number.")
                if a=="submit_review":
                    sha(args["head_sha"])
                    if args["event"] not in ("COMMENT","APPROVE","REQUEST_CHANGES"):raise ActionError("Invalid review event.")
        elif a=="create_pr":
            branch(args["base"])
            sha(args["head_sha"])
            branch(args["head"])
            sha(args["base_sha"])
            if args["head"]==args["base"]:raise ActionError("Head and base must differ.")
            text(args["title"],250,single=True)
            text(args["body"],12000,blank=True)
        else:
            branch(args["base"])
            sha(args["head_sha"])
            if type(args["number"]) is not int or not 1<=args["number"]<=1000000000:raise ActionError("Invalid PR number.")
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
    if (p,a) in EXTRA_ACTIONS:
        from connector_actions import execute_extra
        return await execute_extra(spec,token,transport)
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
            payload={}
            if a=="reply_mail":
                original=await req("GET","https://gmail.googleapis.com/gmail/v1/users/me/messages/"+v["message_id"],params={"format":"metadata","metadataHeaders":["Message-ID","References","Subject"]})
                if original.get("threadId")!=v["thread_id"]:raise ActionError("The reviewed message does not belong to this thread.")
                headers={str(h.get("name","")).lower():h.get("value","") for h in original.get("payload",{}).get("headers",[]) if isinstance(h,dict)}
                message_id=text(headers.get("message-id",""),998,single=True)
                references=text(headers.get("references",""),4000,blank=True,single=True)
                if not re.fullmatch(r"<[^<>\s]+>",message_id):raise ActionError("The message has no safe reply identifier.")
                original_subject=headers.get("subject", "")
                if original_subject:
                    from email.header import decode_header,make_header
                    try:original_subject=str(make_header(decode_header(text(original_subject,998,single=True))))
                    except (ValueError,LookupError,UnicodeError):raise ActionError("Could not verify the original reply subject.") from None
                    normalize=lambda subject:re.sub(r"^(?:re\s*:\s*)+","",subject,flags=re.I).strip().casefold()
                    if normalize(original_subject)!=normalize(v["subject"]):raise ActionError("Reply subject must match the original thread subject.")
                message["In-Reply-To"]=message_id
                message["References"]=(references+" "+message_id).strip()
                payload["threadId"]=v["thread_id"]
            payload["raw"]=base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
            result=await req("POST","https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                             payload)
            fields=("id","threadId")
        elif p=="calendar":
            attendees=v.get("attendees",[])
            calendar=quote(v.get("calendar_id","primary"),safe="")
            payload={"summary":v["title"],"start":{"dateTime":v["start"]},"end":{"dateTime":v["end"]},
                     "description":escape(v["description"]),"location":v["location"]}
            if attendees:payload["attendees"]=[{"email":address} for address in attendees]
            result=await req("POST","https://www.googleapis.com/calendar/v3/calendars/"+calendar+"/events",
                            payload,params={"sendUpdates":"all" if attendees else "none"})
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
            if a=="create_issue":
                result=await req("POST",root+"/issues",{k:v[k] for k in ("title","body")})
                fields=("id","number","html_url","state")
            elif a=="comment_issue":
                result=await req("POST",root+"/issues/"+str(v["number"])+"/comments",{"body":v["body"]})
                fields=("id","html_url","created_at")
            elif a in ("submit_review","line_review"):
                url=root+"/pulls/"+str(v["number"])
                current=await req("GET",url)
                if current.get("state")!="open" or current.get("head",{}).get("sha")!=v["head_sha"]:raise ActionError("The reviewed PR head changed. Prepare again.")
                if a=="line_review":
                    result=await req("POST",url+"/comments",{"commit_id":v["head_sha"],"side":"RIGHT",
                        "path":v["path"],"line":v["line"],"body":v["body"]})
                else:
                    result=await req("POST",url+"/reviews",{"commit_id":v["head_sha"],"event":v["event"],"body":v["body"]})
                fields=("id","html_url","state","commit_id")
            elif a=="create_pr":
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
                return {"action":action_label(spec),"provider":p,"operation":a,"verified":True,"observed_at":datetime.now(timezone.utc).isoformat(),
                        "repository":v["repository"],"number":v["number"],"merged":True,"sha":str(result.get("sha",""))[:64]}
        if not result.get("id"):raise ActionError("Provider did not confirm a resource ID. Check before retrying.")
        receipt={"action":action_label(spec),"provider":p,"operation":a,"verified":True,"observed_at":datetime.now(timezone.utc).isoformat(),
                 **{k:result[k] for k in fields if k in result and isinstance(result[k],(str,int))}}
        if p=="render":
            receipt.update({"service_id":v["service_id"],"requested_commit":v["commit_sha"],"deployment_started":True,
                            "deployment_succeeded":result.get("status")=="live" and result.get("commit",{}).get("id")==v["commit_sha"],
                            "next_step":"Use deployment_status with service_id and deploy_id to verify the deployment outcome.","deploy_id":result["id"]})
        if p=="github":receipt["repository"]=v["repository"]
        if p=="calendar":receipt["calendar_id"]=v.get("calendar_id","primary")
        return receipt
