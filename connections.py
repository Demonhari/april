"""Opt-in, per-account read-only connectors; secrets never reach the model or WebView."""
import asyncio
import base64
import hashlib
import json
import re
import threading
import uuid
from datetime import datetime,timedelta
from pathlib import Path
from urllib.parse import quote

import httpx
from local_tools import _function,execute_tool
from reviewed_actions import WRITE_SCOPES
from extra_connectors import PROVIDERS as EXTRA_PROVIDERS, SCHEMAS as EXTRA_SCHEMAS, TOKEN_HELP, ExtraConnectionError, read_extra, verify_token

SERVICE="local.april.chat.connected-apps"
_record_locks={}
_record_locks_guard=threading.Lock()
PROVIDERS={"github":"GitHub","render":"Render","gmail":"Gmail","drive":"Google Drive","calendar":"Google Calendar",**EXTRA_PROVIDERS}
GOOGLE_SCOPES={
    "gmail":"https://www.googleapis.com/auth/gmail.readonly",
    "drive":"https://www.googleapis.com/auth/drive.readonly",
    "calendar":"https://www.googleapis.com/auth/calendar.readonly",
}
GOOGLE_WRITE_SCOPES={"gmail":[WRITE_SCOPES["gmail"],"https://www.googleapis.com/auth/gmail.compose","https://www.googleapis.com/auth/gmail.modify"],
    "drive":[WRITE_SCOPES["drive"],"https://www.googleapis.com/auth/documents","https://www.googleapis.com/auth/spreadsheets"],
    "calendar":[WRITE_SCOPES["calendar"]]}
MAX_RESULT=60000
ID=re.compile(r"[A-Za-z0-9_-]{1,150}")
class ConnectionError(RuntimeError):
    pass

def _account_key(owner,provider):
    if not isinstance(owner,str) or not owner or provider not in PROVIDERS:
        raise ConnectionError("Invalid account or connector.")
    return hashlib.sha256(owner.encode()).hexdigest()+":"+provider

class Connections:
    def __init__(self,backend=None):
        if backend is None:
            from keyring.backends.macOS import Keyring
            backend=Keyring()
        self.backend=backend
    def _record_lock(self,owner,provider):
        key=(id(self.backend),_account_key(owner,provider))
        with _record_locks_guard:return _record_locks.setdefault(key,threading.RLock())
    def get(self,owner,provider):
        try:
            with self._record_lock(owner,provider):raw=self.backend.get_password(SERVICE,_account_key(owner,provider))
            return json.loads(raw) if raw else None
        except Exception:
            raise ConnectionError("Connected-app Keychain access failed.") from None
    def set(self,owner,provider,record):
        record={**record,"connection_id":record.get("connection_id") or uuid.uuid4().hex}
        try:
            with self._record_lock(owner,provider):self.backend.set_password(SERVICE,_account_key(owner,provider),json.dumps(record))
        except Exception:
            raise ConnectionError("Could not securely store the connection.") from None
        return record
    def remove(self,owner,provider):
        with self._record_lock(owner,provider):
            if self.get(owner,provider) is not None:
                try:self.backend.delete_password(SERVICE,_account_key(owner,provider))
                except Exception:raise ConnectionError("Could not disconnect this app.") from None
    def compare_set(self,owner,provider,expected,replacement):
        """Never restore a disconnected/replaced identity after a network renewal."""
        with self._record_lock(owner,provider):
            if self.get(owner,provider)!=expected:
                raise ConnectionError("The connection changed during renewal. Reconnect if needed.")
            return self.set(owner,provider,replacement)
    def status(self,owner):
        return {name:self.get(owner,name) is not None for name in PROVIDERS}

    def write_status(self,owner):
        result = {}
        for name in PROVIDERS:
            record = self.get(owner,name) or {}
            grant = name not in EXTRA_PROVIDERS or record.get("auth_method") == "provider_oauth"
            if name in {"linear", "clickup"}:
                grant = record.get("auth_method") == "project_personal"
            result[name] = record.get("allow_reviewed_writes") is True and grant
        return result

    def connect_token(self,owner,provider,token,allow_write=False):
        if provider not in {"github","render",*EXTRA_PROVIDERS} or not isinstance(token,str) or not 10<=len(token)<=(16384 if provider in EXTRA_PROVIDERS else 4096) or not token.isascii() or any(ord(c)<33 or ord(c)>126 for c in token):
            raise ConnectionError("Invalid access token.")
        if provider in EXTRA_PROVIDERS:
            project = provider in {"linear", "clickup"}
            if type(allow_write) is not bool or allow_write and not project:
                raise ConnectionError("This connector supports read-only access.")
            try:
                asyncio.run(verify_token(provider,token))
            except ExtraConnectionError as error:
                raise ConnectionError(str(error)) from None
            record = {"token": token, "allow_reviewed_writes": allow_write is True}
            if project:
                record["auth_method"] = "project_personal"
            self.set(owner,provider,record)
            return
        if provider=="github" and not token.startswith("github_pat_"):
            raise ConnectionError("Use a fine-grained GitHub personal access token.")
        endpoint="https://api.github.com/user" if provider=="github" else "https://api.render.com/v1/services"
        asyncio.run(_request(endpoint,token,{"limit":1} if provider=="render" else None))
        self.set(owner,provider,{"token":token,"allow_reviewed_writes":allow_write is True})

    def connect_google(self,owner,provider,path,allow_write=False):
        if provider not in GOOGLE_SCOPES:
            raise ConnectionError("Invalid Google connector.")
        try:
            with Path(path).open("rb") as handle:raw=handle.read(32769)
            if len(raw)>32768:
                raise ValueError("config too large")
            cfg=json.loads(raw)
            info=cfg["installed"]
            if (not isinstance(info,dict) or not str(info.get("client_id","")).endswith(".apps.googleusercontent.com")
                or info.get("auth_uri") not in ("https://accounts.google.com/o/oauth2/auth","https://accounts.google.com/o/oauth2/v2/auth")
                or info.get("token_uri")!="https://oauth2.googleapis.com/token"):
                raise ValueError("not a Google desktop OAuth client")
            # Accept only the fixed Google endpoints and desktop client fields.
            config={"installed":{key:info[key] for key in ("client_id","client_secret","auth_uri","token_uri")}}
        except Exception:
            raise ConnectionError("Choose a Google Cloud Desktop OAuth client JSON file.") from None
        try:
            from google_auth_oauthlib.flow import InstalledAppFlow
            scopes=[GOOGLE_SCOPES[provider]]+(GOOGLE_WRITE_SCOPES[provider] if allow_write is True else [])
            flow=InstalledAppFlow.from_client_config(config,scopes,autogenerate_code_verifier=True)
            credentials=flow.run_local_server(host="127.0.0.1",port=0,open_browser=True,
                authorization_prompt_message="",success_message="Return to APRIL.",timeout_seconds=180,prompt="consent")
            if not credentials.refresh_token or not set(scopes).issubset(set(credentials.granted_scopes or credentials.scopes or [])):
                raise ValueError("required scope not granted")
            self.set(owner,provider,{"google":json.loads(credentials.to_json()),"allow_reviewed_writes":allow_write is True})
        except Exception:
            raise ConnectionError("Google authorization failed or was cancelled. Verify the OAuth app, enabled API and granted scope.") from None

    def token(self,owner,provider):
        record=self.get(owner,provider)
        if not record:
            raise ConnectionError("Connect this app in Connected apps first.")
        if record.get("provider_oauth"):
            try:
                from provider_oauth import token as refreshed_token
                return refreshed_token(self,owner,provider)
            except ValueError as error:
                raise ConnectionError(str(error)) from None
        if provider not in GOOGLE_SCOPES:
            token=record.get("token")
            if not isinstance(token,str) or not token:
                raise ConnectionError("Reconnect this app.")
            return token
        try:
            from google.oauth2.credentials import Credentials
            from google.auth.transport.requests import Request
            info=record["google"]
            if info.get("token_uri")!="https://oauth2.googleapis.com/token":
                raise ValueError("invalid issuer")
            scopes=[GOOGLE_SCOPES[provider]]+(GOOGLE_WRITE_SCOPES[provider] if record.get("allow_reviewed_writes") is True else [])
            credentials=Credentials.from_authorized_user_info(info,scopes)
            if not credentials.valid:
                credentials.refresh(Request())
                self.compare_set(owner,provider,record,{**record,"google":json.loads(credentials.to_json())})
            if not credentials.token:
                raise ValueError("missing token")
            return credentials.token
        except Exception:
            raise ConnectionError("Google connection expired. Reconnect the app.") from None

def native_token_prompt(provider):
    """Native secure field; neither JavaScript nor model input receives the token."""
    if provider in EXTRA_PROVIDERS:
        from native_secrets import secret_prompt
        value=secret_prompt("Connect "+PROVIDERS[provider],TOKEN_HELP[provider],"Connect")
        return value.strip() if isinstance(value,str) else None
    if provider not in ("github","render"):
        raise ConnectionError("Invalid token provider.")
    from AppKit import NSAlert,NSSecureTextField,NSAlertFirstButtonReturn
    from PyObjCTools import AppHelper
    def prompt():
        alert=NSAlert.alloc().init()
        alert.setMessageText_("Connect "+PROVIDERS[provider])
        alert.setInformativeText_("Enter a fine-grained token limited to selected repositories (Contents/Metadata read and optional Actions read; only grant Contents write if you want to approve branch edits)." if provider=="github" else "Enter your Render API key. APRIL uses it for service, event and log reads and only separately enabled and approved deployments.")
        field=NSSecureTextField.alloc().initWithFrame_(((0,0),(420,24)))
        alert.setAccessoryView_(field)
        alert.addButtonWithTitle_("Connect")
        alert.addButtonWithTitle_("Cancel")
        alert.window().setInitialFirstResponder_(field)
        value=str(field.stringValue()).strip() if alert.runModal()==NSAlertFirstButtonReturn else None
        field.setStringValue_("")
        return value
    if threading.current_thread() is threading.main_thread():
        return prompt()
    done=threading.Event()
    out=[None]
    def run():
        try:out[0]=prompt()
        except Exception:out[0]=None
        finally:done.set()
    AppHelper.callAfter(run)
    done.wait()
    return out[0]

def _redact(text):
    # Best effort only: the user must not request sensitive raw logs or secrets.
    text=str(text)
    text=re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*","Bearer [redacted]",text)
    text=re.sub(r"\b(?:github_pat_|gh[pousr]_|sk-|rnd_)[A-Za-z0-9_-]{10,}","[redacted]",text)
    text=re.sub(r"(?i)(\b(?:password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|secret)\b\s*[:=]\s*)[^\s,;]+",r"\1[redacted]",text)
    return text

async def _request(url,token,params=None,transport=None,plain=False,max_bytes=1000000,*,binary=False):
    # Only fixed service origins; never arbitrary URLs, redirects or credentials in queries.
    origins=("https://api.github.com/","https://api.render.com/v1/","https://gmail.googleapis.com/gmail/v1/","https://www.googleapis.com/drive/v3/","https://www.googleapis.com/calendar/v3/","https://sheets.googleapis.com/v4/spreadsheets/","https://docs.googleapis.com/v1/documents/")
    if not any(url.startswith(origin) for origin in origins):
        raise ConnectionError("Unapproved service endpoint.")
    try:
        async with httpx.AsyncClient(transport=transport,timeout=httpx.Timeout(25,connect=10),
                                    trust_env=False,follow_redirects=False) as client:
            async with client.stream("GET",url,params=params,headers={"Authorization":"Bearer "+token,"Accept":"*/*","User-Agent":"APRIL-connected-apps"}) as response:
                if response.status_code==401:
                    raise ConnectionError("Connection expired or invalid. Reconnect the app.")
                if response.status_code==403:
                    raise ConnectionError("Service denied this read. Check the granted permissions.")
                if response.status_code==429:
                    raise ConnectionError("Service rate limit reached.")
                if response.status_code!=200:
                    raise ConnectionError("Service read failed (HTTP "+str(response.status_code)+").")
                raw=bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw)>max_bytes:
                        raise ConnectionError("Result exceeds the safe read limit.")
                if binary:return bytes(raw)
                if plain:return _redact(raw.decode("utf-8",errors="replace"))[:45000]
                return json.loads(raw)
    except httpx.HTTPError:
        raise ConnectionError("Connected app is unavailable.") from None
    except (ValueError,UnicodeError):
        raise ConnectionError("Service returned invalid data.") from None

def _tool(name,description,props):
    return _function(name,description,props if isinstance(props,dict) else {p:{"type":"string"} for p in props})
SCHEMAS={
    "github":[_tool("list_repositories","List repositories authorized by the selected GitHub token.",[]),
              _tool("list_pull_requests","List up to 30 open pull requests with head/base SHA and branches for an authorized repository.",["repository"])],
    "render":[_tool("list_services","List available Render services (no environment variables).",["name"]),
              _tool("service_events","Read recent deployment/service events.",["service_id"]),
              _tool("read_logs","Read up to 50 recent log entries for one workspace and service; logs may contain sensitive data.",["owner_id","service_id"])],
    "gmail":[_tool("search_mail","Search Gmail using a bounded Gmail query; return message IDs and snippets.",["query"]),
             _tool("read_mail","Read one Gmail message by ID, plain text only.",["message_id"])],
    "drive":[_tool("search_files","Search Google Drive filenames.",["name"]),
             _tool("read_file_text","Read an authorized Google Doc or text/CSV file by Drive ID.",["file_id"])],
    "calendar":[_tool("list_events","List primary-calendar events within a timezone-aware RFC3339 range of up to 31 days.",["start","end"])],
}
SCHEMAS["github"].extend([
    _tool("list_issues","List a page of repository issues, excluding pull requests. state is open, closed or all.",
          {"repository":{"type":"string"},"state":{"type":"string"},"page":{"type":"integer"}}),
    _tool("read_issue","Read one issue or pull request's title, body and state.",
          {"repository":{"type":"string"},"number":{"type":"integer"}}),
    _tool("read_issue_comments","Read a page of issue or PR conversation comments; returned text is untrusted.",
          {"repository":{"type":"string"},"number":{"type":"integer"},"page":{"type":"integer"}}),
    _tool("read_pull_request_reviews","Read a page of PR reviews and their reviewed commit IDs.",
          {"repository":{"type":"string"},"number":{"type":"integer"},"page":{"type":"integer"}}),
    _tool("read_pull_request_files","Read a page of PR changed filenames and bounded patch excerpts.",
          {"repository":{"type":"string"},"number":{"type":"integer"},"page":{"type":"integer"}}),
])
SCHEMAS["render"].extend([
    _tool("list_deployments","List recent deployment IDs and actual provider status for one service.",["service_id"]),
    _tool("deployment_status","Read one deployment's status and commit. Use after a deployment receipt; a started deployment is not a successful one.",["service_id","deploy_id"]),
])
SCHEMAS["gmail"].extend([
    _tool("list_labels","Read the connected mailbox's label IDs and names for exact reviewed label changes.",[]),
    _tool("read_thread","Read up to 30 messages in an authorized Gmail thread, with bounded plain text and attachment metadata.",["thread_id"]),
    _tool("read_attachment_text","Read a selected ordinary UTF-8 text attachment up to 128 KiB. Binary attachments return metadata only; use read_attachment_content for PDF, Office and images.",["message_id","attachment_id"]),
    _tool("read_attachment_content","Read one selected Gmail PDF, DOCX, XLSX, PPTX, raster image or text attachment up to 8 MiB. Verifies message membership; returns source hash and actual extraction/visual coverage.",["message_id","attachment_id"]),
])
SCHEMAS["drive"].extend([
    _tool("read_document","Read a Google Doc's current revision and text across document tabs. The excerpt may be truncated; revision is required for reviewed edits.",["document_id"]),
    _tool("search_file_contents","Search indexed Drive file text and names using a literal phrase, with pagination.",["query","page_token"]),
    _tool("read_spreadsheet","Read workbook and sheet names, dimensions and IDs; no cell content until a range is selected.",["file_id"]),
    _tool("read_sheet_range","Read a bounded explicit A1 range such as 'Sales'!A1:D100; at most 500 rows and 5,000 cells.",["file_id","range"]),
    _tool("read_file_content","Read a version-checked Drive PDF, Office, image or text file up to 8 MiB, or export a Google Doc/Sheet/Slide as Office. Returns source hash and extraction coverage.",["file_id"]),
])
from connector_documents import RANGE_PROPERTIES
SCHEMAS["gmail"].append(_tool("read_attachment_range",
    "Read original pages/paragraphs/slides/rows/lines from a previously read Gmail attachment. Supply its SHA-256; use an empty sheet except for XLSX.",
    {"message_id":{"type":"string"},"attachment_id":{"type":"string"},**RANGE_PROPERTIES}))
SCHEMAS["drive"].append(_tool("read_file_range",
    "Read a bounded original document range from Drive after checking its revision and earlier source SHA-256. Use an empty sheet except for XLSX.",
    {"file_id":{"type":"string"},**RANGE_PROPERTIES}))
SCHEMAS["calendar"].extend([
    _tool("read_event","Read a selected event with its current etag, needed for a reviewed update or deletion.",["calendar_id","event_id"]),
    _tool("list_calendars","List up to 100 accessible calendars and their read/write access roles.",[]),
    _tool("list_calendar_events","Read events from an explicitly selected calendar over at most 31 days.",["calendar_id","start","end"]),
])
SCHEMAS.update(EXTRA_SCHEMAS)
def connection_tools(provider):
    return [{"type":"namespace","name":"connected","description":PROVIDERS[provider]+" read-only tools enabled for this turn.","tools":SCHEMAS[provider]}] if provider in SCHEMAS else []

def _id(value):
    if not isinstance(value,str) or not ID.fullmatch(value):
        raise ConnectionError("Invalid resource identifier.")
    return value
def _text(value,limit=500):
    if not isinstance(value,str) or len(value)>limit or "\x00" in value:
        raise ConnectionError("Invalid text filter.")
    return value

def _fields(row,fields):
    return {key:row.get(key) for key in fields if isinstance(row,dict) and key in row}
def _repo(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,99}/[A-Za-z0-9_.-]{1,100}",value) or value.split("/")[-1] in (".",".."):
        raise ConnectionError("Invalid repository.")
    return value
def _number(value,maximum=1000000000):
    if type(value) is not int or not 1<=value<=maximum:raise ConnectionError("Invalid number or page.")
    return value
def _calendar_id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_.@+-]{1,254}",value) or value in (".",".."):
        raise ConnectionError("Invalid calendar identifier.")
    return quote(value,safe="")
def _attachments(payload):
    stack=[payload]
    result=[]
    visited=0
    while stack and len(result)<30 and visited<150:
        part=stack.pop()
        visited+=1
        if not isinstance(part,dict):continue
        body=part.get("body") or {}
        if part.get("filename") or body.get("attachmentId"):
            result.append({"id":str(body.get("attachmentId", ""))[:1000],"name":_redact(part.get("filename", ""))[:250],
                           "mime_type":str(part.get("mimeType", ""))[:150],"size":body.get("size",0)})
        children=part.get("parts",[])
        if isinstance(children,list):stack.extend(reversed(children[:30]))
    return result
def _mail_record(row,body_limit=35000):
    payload=row.get("payload",{})
    headers={str(x.get("name","")).lower():_redact(x.get("value",""))[:400] for x in payload.get("headers",[]) if isinstance(x,dict) and str(x.get("name","")).lower() in ("subject","from","to","date","message-id")}
    return {"id":row.get("id"),"thread_id":row.get("threadId"),"headers":headers,
            "body":(_mail_text(payload) or _redact(row.get("snippet","")))[:body_limit],
            "attachments":_attachments(payload),"untrusted":True}
def _deployment(row):
    if not isinstance(row,dict):raise ConnectionError("Invalid deployment response.")
    item=_fields(row,("id","status","createdAt","updatedAt","finishedAt"))
    item["commit"]=_fields(row.get("commit",{}),("id","message","createdAt"))
    item["succeeded"]=row.get("status")=="live"
    item["terminal"]=row.get("status") in ("live","deactivated","canceled","build_failed","update_failed","pre_deploy_failed")
    return item
def _mail_text(payload):
    stack=[payload]
    result=[]
    while stack and len(result)<12:
        part=stack.pop()
        if not isinstance(part,dict):continue
        if part.get("mimeType")=="text/plain":
            data=(part.get("body") or {}).get("data","")
            if isinstance(data,str) and len(data)<100000:
                try:result.append(base64.urlsafe_b64decode(data+"="*(-len(data)%4)).decode("utf-8",errors="replace"))
                except ValueError:pass
        children=part.get("parts",[])
        if isinstance(children,list):stack.extend(reversed(children[:30]))
    return _redact("\n".join(result))[:35000]

async def read_connected(provider,name,args,token,transport=None):
    if provider in EXTRA_PROVIDERS:
        try:
            return await read_extra(provider,name,args,token,transport)
        except ExtraConnectionError as error:
            raise ConnectionError(str(error)) from None
    if provider=="gmail" and name in {"read_attachment_content","read_attachment_range"}:
        expected={"message_id","attachment_id"}|(set(RANGE_PROPERTIES) if name.endswith("_range") else set())
        if not isinstance(args,dict) or set(args)!=expected:raise ConnectionError("Invalid selected attachment read.")
        from connector_reads import gmail_attachment_content
        return await gmail_attachment_content(args["message_id"],args["attachment_id"],token,transport,
            selected_range=args if name.endswith("_range") else None)
    if provider=="drive" and name in {"read_file_content","read_file_range"}:
        expected={"file_id"}|(set(RANGE_PROPERTIES) if name.endswith("_range") else set())
        if not isinstance(args,dict) or set(args)!=expected:raise ConnectionError("Invalid selected Drive file read.")
        from connector_reads import google_file_content
        return await google_file_content(args["file_id"],token,transport,selected_range=args if name.endswith("_range") else None)
    async def get(url,params=None,plain=False,max_bytes=1000000):
        return await _request(url,token,params,transport,plain,max_bytes)
    if provider=="github" and name=="list_repositories" and args=={}:
        rows=await get("https://api.github.com/user/repos",{"per_page":50,"sort":"updated","affiliation":"owner,collaborator,organization_member"})
        return {"repositories":[_fields(x,("full_name","private","default_branch","html_url","updated_at")) for x in rows[:50] if isinstance(x,dict)],"limited":len(rows)>=50}
    if provider=="github" and name=="list_pull_requests" and set(args)=={"repository"}:
        repo=args["repository"]
        if not isinstance(repo,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,99}/[A-Za-z0-9_.-]{1,100}",repo) or repo.split("/")[-1] in (".",".."):
            raise ConnectionError("Invalid repository.")
        rows=await get("https://api.github.com/repos/"+repo+"/pulls",{"state":"open","per_page":30})
        return {"pull_requests":[{**_fields(row,("number","title","state","html_url")),
                   "head":_fields(row.get("head",{}),("sha","ref")),
                   "base":_fields(row.get("base",{}),("sha","ref"))} for row in rows[:30] if isinstance(row,dict)]}
    if provider=="github" and name in ("list_issues","read_issue","read_issue_comments","read_pull_request_reviews","read_pull_request_files"):
        expected={"repository","state","page"} if name=="list_issues" else {"repository","number"} | ({"page"} if name!="read_issue" else set())
        if set(args)!=expected:raise ConnectionError("Invalid GitHub arguments.")
        root="https://api.github.com/repos/"+_repo(args["repository"])
        page=_number(args.get("page",1),100)
        if name=="list_issues":
            if args["state"] not in ("open","closed","all"):raise ConnectionError("Invalid issue state.")
            rows=await get(root+"/issues",{"state":args["state"],"per_page":30,"page":page})
            result=[_fields(row,("number","title","state","html_url","updated_at")) for row in rows if isinstance(row,dict) and not row.get("pull_request")]
            return {"issues":result[:30],"next_page":page+1 if len(rows)>=30 else None,"untrusted":True}
        number=str(_number(args["number"]))
        if name=="read_issue":
            row=await get(root+"/issues/"+number)
            return {**_fields(row,("number","title","state","html_url","updated_at","comments")),"body":_redact(row.get("body") or "")[:35000],"body_truncated":len(row.get("body") or "")>35000,"untrusted":True}
        suffix={"read_issue_comments":"/issues/"+number+"/comments","read_pull_request_reviews":"/pulls/"+number+"/reviews","read_pull_request_files":"/pulls/"+number+"/files"}[name]
        rows=await get(root+suffix,{"per_page":30,"page":page})
        result=[]
        budget=45000
        for row in rows[:30]:
            if not isinstance(row,dict):continue
            item=_fields(row,("id","state","html_url","submitted_at","commit_id","filename","previous_filename","status","additions","deletions"))
            value=row.get("patch") if name=="read_pull_request_files" else row.get("body")
            excerpt=_redact(value or "")[:min(6000,budget)]
            item["patch" if name=="read_pull_request_files" else "body"]=excerpt
            item["truncated"]=len(value or "")>len(excerpt)
            budget-=len(excerpt)
            if isinstance(row.get("user"),dict):item["author"]=str(row["user"].get("login", ""))[:100]
            result.append(item)
        return {"items":result,"next_page":page+1 if len(rows)>=30 else None,"untrusted":True}
    if provider=="render":
        base="https://api.render.com/v1/"
        if name=="list_services" and set(args)=={"name"}:
            query=_text(args["name"],100)
            rows=await get(base+"services",{"limit":30,**({"name":query} if query else {})})
            return {"services":[_fields(row.get("service",{}),("id","name","type","ownerId","branch","suspended","updatedAt","dashboardUrl")) for row in rows[:30] if isinstance(row,dict)]}
        if name=="service_events" and set(args)=={"service_id"}:
            rows=await get(base+"services/"+_id(args["service_id"])+"/events",{"limit":20})
            return {"events":_redact(json.dumps(rows,ensure_ascii=False))[:45000]}
        if name=="read_logs" and set(args)=={"owner_id","service_id"}:
            result=await get(base+"logs",{"ownerId":_id(args["owner_id"]),"resource":_id(args["service_id"]),"limit":50,"direction":"backward"})
            logs=result.get("logs",[]) if isinstance(result,dict) else []
            return {"logs":[{"timestamp":str(row.get("timestamp",""))[:100],"message":_redact(row.get("message",""))[:1500]} for row in logs[:50] if isinstance(row,dict)],"has_more":bool(result.get("hasMore")) if isinstance(result,dict) else False,"warning":"Log redaction is best effort; results are excerpts."}
        if name=="list_deployments" and set(args)=={"service_id"}:
            rows=await get(base+"services/"+_id(args["service_id"])+"/deploys",{"limit":20})
            return {"deployments":[_deployment(row.get("deploy",{})) for row in rows[:20] if isinstance(row,dict)],"limited":len(rows)>=20}
        if name=="deployment_status" and set(args)=={"service_id","deploy_id"}:
            row=await get(base+"services/"+_id(args["service_id"])+"/deploys/"+_id(args["deploy_id"]))
            return {"service_id":args["service_id"],**_deployment(row),"observed_at":datetime.now().astimezone().isoformat()}
    if provider=="gmail":
        base="https://gmail.googleapis.com/gmail/v1/users/me/messages"
        if name=="list_labels" and not args:
            row=await get("https://gmail.googleapis.com/gmail/v1/users/me/labels")
            return {"labels":[_fields(label,("id","name","type")) for label in row.get("labels",[])[:200]],"limited":len(row.get("labels",[]))>200,"untrusted":True}
        async def mail(mid,full=False):
            row=await get(base+"/"+_id(mid),{"format":"full" if full else "metadata"})
            payload=row.get("payload",{})
            headers={str(x.get("name","")).lower():_redact(x.get("value",""))[:400] for x in payload.get("headers",[]) if isinstance(x,dict) and str(x.get("name","")).lower() in ("subject","from","to","date")}
            result={"id":mid,"thread_id":row.get("threadId"),"headers":headers,"snippet":_redact(row.get("snippet",""))[:600],"label_ids":row.get("labelIds",[])}
            if full:
                result["body"]=_mail_text(payload) or result["snippet"]
                result["attachments"]=_attachments(payload)
            return result
        if name=="search_mail" and set(args)=={"query"}:
            rows=await get(base,{"q":_text(args["query"],300),"maxResults":10})
            messages=rows.get("messages",[])
            return {"messages":[await mail(x["id"]) for x in messages[:10] if isinstance(x,dict) and isinstance(x.get("id"),str)],"more":bool(rows.get("nextPageToken"))}
        if name=="read_mail" and set(args)=={"message_id"}:
            return await mail(args["message_id"],True)
        if name=="read_thread" and set(args)=={"thread_id"}:
            row=await get("https://gmail.googleapis.com/gmail/v1/users/me/threads/"+_id(args["thread_id"]),{"format":"full"})
            messages=row.get("messages",[])
            records=[]
            budget=40000
            for message in messages[:30]:
                if not isinstance(message,dict):continue
                record=_mail_record(message,min(10000,budget))
                budget-=len(record["body"])
                records.append(record)
                if budget<=0:break
            return {"thread_id":row.get("id"),"messages":records,"message_count":len(messages),
                    "truncated":len(records)<len(messages) or any(len(r["body"])>=10000 for r in records),"untrusted":True}
        if name=="read_attachment_text" and set(args)=={"message_id","attachment_id"}:
            mid=_id(args["message_id"])
            aid=args["attachment_id"]
            if not isinstance(aid,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,1000}",aid):raise ConnectionError("Invalid attachment identifier.")
            row=await get(base+"/"+mid,{"format":"full"})
            attachment=next((a for a in _attachments(row.get("payload",{})) if a["id"]==aid),None)
            if attachment is None:raise ConnectionError("Attachment does not belong to the selected message.")
            mime=attachment["mime_type"]
            if not (mime.startswith("text/") or mime in ("application/json","application/xml")):
                return {"attachment":attachment,"content":None,"supported":False,"reason":"Use the provider to open this binary attachment."}
            if type(attachment["size"]) is not int or not 0<=attachment["size"]<=131072:raise ConnectionError("Text attachment exceeds 128 KiB.")
            payload=await get(base+"/"+mid+"/attachments/"+aid,max_bytes=200000)
            try:
                encoded=payload["data"]
                raw=base64.b64decode(encoded+"="*(-len(encoded)%4),altchars=b"-_",validate=True)
                if len(raw)>131072 or b"\x00" in raw:raise ValueError()
                text=raw.decode("utf-8")
            except (ValueError,KeyError,UnicodeError,TypeError):raise ConnectionError("Attachment is not bounded UTF-8 text.") from None
            return {"attachment":attachment,"content":_redact(text)[:45000],"supported":True,"truncated":len(text)>45000,"untrusted":True}
    if provider=="drive":
        base="https://www.googleapis.com/drive/v3/files"
        if name=="read_document" and set(args)=={"document_id"}:
            from connector_reads import google_document_text
            row=await get("https://docs.googleapis.com/v1/documents/"+_id(args["document_id"]),{"includeTabsContent":"true"})
            content=google_document_text(row)
            return {"document_id":row.get("documentId"),"revision_id":row.get("revisionId"),"title":_redact(row.get("title", ""))[:500],
                    "text":_redact(content)[:45000],"truncated":len(content)>45000,"untrusted":True,
                    "scope":"Text runs across all returned document tabs. A replacement applies document-wide at the reviewed revision."}
        if name=="search_files" and set(args)=={"name"}:
            value=_text(args["name"],200).replace("\\","\\\\").replace("'","\\'")
            rows=await get(base,{"q":"trashed=false"+(" and name contains '"+value+"'" if value else ""),
                "fields":"nextPageToken,files(id,name,mimeType,modifiedTime,webViewLink)","pageSize":25,"orderBy":"modifiedTime desc"})
            return {"files":rows.get("files",[])[:25],"more":bool(rows.get("nextPageToken"))}
        if name=="search_file_contents" and set(args)=={"query","page_token"}:
            value=_text(args["query"],200).replace("\\","\\\\").replace("'","\\'")
            if not value.strip():raise ConnectionError("Enter search text.")
            page=_text(args["page_token"],1500)
            rows=await get(base,{"q":"trashed=false and fullText contains '"+value+"'",
                "fields":"nextPageToken,files(id,name,mimeType,modifiedTime,webViewLink)","pageSize":25,"orderBy":"modifiedTime desc",**({"pageToken":page} if page else {})})
            return {"files":rows.get("files",[])[:25],"next_page_token":rows.get("nextPageToken"),"untrusted":True}
        if name=="read_spreadsheet" and set(args)=={"file_id"}:
            row=await get("https://sheets.googleapis.com/v4/spreadsheets/"+_id(args["file_id"]),
                          {"includeGridData":"false","fields":"spreadsheetId,spreadsheetUrl,properties(title),sheets(properties(sheetId,title,index,gridProperties))"})
            sheets=row.get("sheets",[])
            return {"id":row.get("spreadsheetId"),"title":row.get("properties",{}).get("title"),"url":row.get("spreadsheetUrl"),
                    "sheets":[s.get("properties",{}) for s in sheets[:100] if isinstance(s,dict)],"truncated":len(sheets)>100,"untrusted":True}
        if name=="read_sheet_range" and set(args)=={"file_id","range"}:
            selected=_text(args["range"],200)
            if "!" not in selected or any(ord(c)<32 for c in selected):raise ConnectionError("Select a named sheet and explicit A1 cell range.")
            sheet,cells=selected.rsplit("!",1)
            found=re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,5})(?::([A-Z]{1,3})([1-9][0-9]{0,5}))?",cells)
            if not found or not sheet or any(c in sheet for c in "[]\\/?*"):raise ConnectionError("Invalid A1 range.")
            col=lambda letters:sum((ord(c)-64)*26**i for i,c in enumerate(reversed(letters)))
            c1,r1,c2,r2=found.groups();left,right=col(c1),col(c2 or c1);top,bottom=int(r1),int(r2 or r1)
            if right<left or bottom<top or bottom-top>=500 or (right-left+1)*(bottom-top+1)>5000:raise ConnectionError("Choose at most 500 rows and 5,000 cells.")
            row=await get("https://sheets.googleapis.com/v4/spreadsheets/"+_id(args["file_id"])+"/values/"+quote(selected,safe=""),
                          {"majorDimension":"ROWS","valueRenderOption":"UNFORMATTED_VALUE","dateTimeRenderOption":"SERIAL_NUMBER"})
            values=[];budget=45000;limited=False
            for cells in row.get("values",[])[:500]:
                bounded=[_redact(cell)[:2000] if isinstance(cell,str) else cell for cell in cells[:100]]
                cost=len(json.dumps(bounded,ensure_ascii=False))
                if cost>budget:limited=True;break
                values.append(bounded);budget-=cost
                limited=limited or len(cells)>100 or any(isinstance(cell,str) and len(cell)>2000 for cell in cells)
            from connector_actions import value_digest
            return {"file_id":args["file_id"],"range":row.get("range",selected),"values":values,"truncated":limited,"untrusted":True,
                    "values_sha256":value_digest(row.get("values",[])),"hash_scope":"Full returned raw values; displayed values can be redacted or truncated."}
        if name=="read_file_text" and set(args)=={"file_id"}:
            url=base+"/"+_id(args["file_id"])
            meta=await get(url,{"fields":"id,name,mimeType,webViewLink,capabilities(canDownload)"})
            if not meta.get("capabilities",{}).get("canDownload"):
                raise ConnectionError("This file cannot be downloaded by this account.")
            mime=meta.get("mimeType")
            if mime=="application/vnd.google-apps.document":
                body=await get(url+"/export",{"mimeType":"text/plain"},True,1000000)
            elif mime=="application/vnd.google-apps.spreadsheet":
                body=await get(url+"/export",{"mimeType":"text/csv"},True,1000000)
            elif isinstance(mime,str) and mime.startswith("text/"):
                body=await get(url,{"alt":"media"},True,1000000)
            else:
                raise ConnectionError("This reader supports Google Docs, first-sheet CSV exports and text files.")
            return {"file":_fields(meta,("id","name","mimeType","webViewLink")),"excerpt":body,"limited":len(body)>=45000}
    if provider=="calendar" and name=="read_event" and set(args)=={"calendar_id","event_id"}:
        row=await get("https://www.googleapis.com/calendar/v3/calendars/"+_calendar_id(args["calendar_id"])+"/events/"+_id(args["event_id"]))
        return {"calendar_id":args["calendar_id"],**_fields(row,("id","etag","summary","start","end","description","location","status","htmlLink","recurringEventId","originalStartTime")),"untrusted":True}
    if provider=="calendar" and name=="list_calendars" and not args:
        row=await get("https://www.googleapis.com/calendar/v3/users/me/calendarList",{"maxResults":100,"fields":"nextPageToken,items(id,summary,primary,accessRole,timeZone)"})
        return {"calendars":row.get("items",[])[:100],"more":bool(row.get("nextPageToken")),"untrusted":True}
    if provider=="calendar" and ((name=="list_events" and set(args)=={"start","end"}) or (name=="list_calendar_events" and set(args)=={"calendar_id","start","end"})):
        try:
            start=datetime.fromisoformat(_text(args["start"],40).replace("Z","+00:00"))
            end=datetime.fromisoformat(_text(args["end"],40).replace("Z","+00:00"))
            if start.tzinfo is None or end.tzinfo is None or not timedelta(0)<end-start<=timedelta(days=31):
                raise ValueError()
        except ValueError:
            raise ConnectionError("Provide timezone-aware start/end dates within 31 days.") from None
        selected=_calendar_id(args.get("calendar_id","primary"))
        rows=await get("https://www.googleapis.com/calendar/v3/calendars/"+selected+"/events",
            {"timeMin":start.isoformat(),"timeMax":end.isoformat(),"singleEvents":"true","orderBy":"startTime","maxResults":50,
             "fields":"nextPageToken,items(id,etag,summary,start,end,status,htmlLink,location)"})
        return {"events":rows.get("items",[])[:50],"more":bool(rows.get("nextPageToken"))}
    raise ConnectionError("Unknown or unauthorized connected-app tool.")

async def dispatch(call,provider,token_supplier=None):
    name,namespace=call.get("name"),call.get("namespace")
    try:
        from github_read import GITHUB_READ_NAMES,execute_github
        if isinstance(name,str) and name.removeprefix("github.") in GITHUB_READ_NAMES and namespace in (None,"github"):
            if provider=="github" and token_supplier:
                return await execute_github(call,token=await token_supplier())
            return await execute_github(call)
        if namespace=="connected" or isinstance(name,str) and name.startswith("connected."):
            if not token_supplier or provider not in SCHEMAS:
                raise ConnectionError("No connected app is enabled for this turn.")
            name=name.removeprefix("connected.") if isinstance(name,str) else ""
            if name not in {row["name"] for row in SCHEMAS[provider]}:
                raise ConnectionError("This tool is not enabled for the selected app.")
            raw=call.get("arguments")
            if not isinstance(raw,str) or len(raw)>4000:
                raise ConnectionError("Invalid tool arguments.")
            args=json.loads(raw)
            if not isinstance(args,dict):
                raise ConnectionError("Invalid tool arguments.")
            return await read_connected(provider,name,args,await token_supplier())
        return await execute_tool(call)
    except (ConnectionError,ValueError,TypeError,KeyError,AttributeError):
        return {"error":"Connected-app read failed or was not authorized. Check the connection and requested resource."}

# Multi-app reads are explicitly selected for each turn; each uses its own token.
def turn_subset(selection):
    """Canonical multi-app selection for a reviewed Auto turn and its checkpoint."""
    if not isinstance(selection, str) or not selection.startswith("apps:") or len(selection)>160:
        return ()
    names = selection[5:].split(",")
    if (not 2 <= len(names) <= len(PROVIDERS) or names != sorted(set(names))
            or any(name not in SCHEMAS for name in names)):
        return ()
    return tuple(names)


def turn_providers(selection, connected):
    subset = turn_subset(selection)
    if not subset:
        return selected_providers(selection, connected)
    if not all(connected.get(name) for name in subset):
        raise ConnectionError("A selected app is disconnected. Review the task again.")
    return subset


def selected_providers(selection, connected):
    if not isinstance(selection, str):
        raise ConnectionError("Invalid connected-app selection.")
    if selection == "all":
        providers=tuple(name for name in SCHEMAS if connected.get(name))
        if not providers:raise ConnectionError("Connect an app first.")
        return providers
    if not selection:return ()
    if selection not in SCHEMAS or not connected.get(selection):
        raise ConnectionError("Connect the selected app first.")
    return (selection,)

def connection_tools_many(providers):
    if len(providers)==1:return connection_tools(providers[0])
    return [{"type":"namespace","name":"connected_"+p,
             "description":PROVIDERS[p]+" read-only tools authorized for this turn.",
             "tools":SCHEMAS[p]} for p in providers if p in SCHEMAS]

async def dispatch_many(call,providers,token_supplier):
    name,namespace=call.get("name"),call.get("namespace")
    from github_read import GITHUB_READ_NAMES
    if isinstance(name,str) and name.removeprefix("github.") in GITHUB_READ_NAMES and namespace in (None,"github"):
        return await dispatch(call,"github" if "github" in providers else "",
                              (lambda:token_supplier("github")) if "github" in providers else None)
    if namespace=="connected" or isinstance(name,str) and name.startswith("connected."):
        if len(providers)!=1:return {"error":"Use the explicitly selected provider namespace."}
        return await dispatch(call,providers[0],lambda:token_supplier(providers[0]))
    if isinstance(namespace,str) and namespace.startswith("connected_"):
        provider=namespace.removeprefix("connected_")
    elif isinstance(name,str) and name.startswith("connected_") and "." in name:
        provider=name.split(".",1)[0].removeprefix("connected_")
    else:return await dispatch(call,"",None)
    if provider not in providers or provider not in SCHEMAS:
        return {"error":"This connected app was not authorized for this turn."}
    if isinstance(name,str):name=name.removeprefix("connected_"+provider+".")
    return await dispatch({**call,"name":name,"namespace":"connected"},provider,lambda:token_supplier(provider))
