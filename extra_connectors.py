"""Bounded read-only Slack, Notion, Dropbox and Microsoft Graph connectors.

Some providers use POST for search/list RPCs. Only the fixed read routes below
are reachable; no model-chosen URL, mutation, redirect or credential forwarding.
"""
import base64
from datetime import datetime, timedelta
import json
from pathlib import PurePosixPath
import re
from urllib.parse import parse_qs, quote, unquote, urlsplit

import httpx

from local_tools import _function
from work_engine import bounded
from connector_documents import RANGE_PROPERTIES
from project_connectors import (PROVIDERS as PROJECT_PROVIDERS, SCHEMAS as PROJECT_SCHEMAS,
    TOKEN_HELP as PROJECT_TOKEN_HELP, ProjectReadError, read_project, verify_project)

PROVIDERS = {"slack":"Slack", "notion":"Notion", "dropbox":"Dropbox", "microsoft":"Microsoft 365"}
TOKEN_HELP = {
    "slack":"Enter a Slack user OAuth token (xoxp- or xoxe.xoxp-). Grant search:read for search, channels:read/groups:read/im:read/mpim:read for lists, and the corresponding *:history scopes for message history. APRIL only reads; do not grant write scopes. Access depends on workspace membership and app policy.",
    "notion":"Enter a Notion internal integration token with Read content capability. Share only the pages you want this integration to access. APRIL uses Notion-Version 2025-09-03 and only reads pages and blocks.",
    "dropbox":"Enter a Dropbox scoped access token with account_info.read, files.metadata.read and files.content.read. Choose App Folder access when possible. APRIL reads selected bounded text, PDF, Office and raster image files. Expired tokens must be reconnected.",
    "microsoft":"Enter a Microsoft Graph delegated access token for graph.microsoft.com with User.Read and only the reads you need: Mail.Read, Calendars.Read, Files.Read. APRIL accesses /me only. This manual-token connection does not refresh tokens; reconnect when they expire. No application secrets or write permissions are needed.",
}
PROVIDERS.update(PROJECT_PROVIDERS)
TOKEN_HELP.update(PROJECT_TOKEN_HELP)
NOTION_VERSION = "2025-09-03"
S = {"type":"string"}
SCHEMAS = {
    "slack":[
        _function("search_messages","Search messages visible to the connected Slack user. A bounded page of up to 20 results; page starts at 1.",{"query":S,"page":{"type":"integer"}}),
        _function("list_channels","List up to 50 conversations visible to the connected user. Empty cursor starts a list.",{"cursor":S}),
        _function("read_history","Read up to 15 messages in a selected Slack conversation. Empty cursor starts history.",{"channel_id":S,"cursor":S}),
        _function("read_thread","Read up to 15 replies for a selected Slack message timestamp, with a continuation cursor.",{"channel_id":S,"timestamp":S,"cursor":S}),
    ],
    "notion":[
        _function("search_pages","Search shared Notion pages by title; not full-text search. Empty cursor starts a search.",{"query":S,"cursor":S}),
        _function("read_page","Read one authorized Notion page's metadata and properties. Use block children to read its body.",{"page_id":S}),
        _function("read_block_children","Read a page or block's first-level children, up to 50 per call. Follow child IDs explicitly; empty cursor starts.",{"block_id":S,"cursor":S}),
    ],
    "dropbox":[
        _function("list_folder","List up to 50 entries in an authorized Dropbox folder, non-recursively. Empty path means root; empty cursor starts.",{"path":S,"cursor":S}),
        _function("search_files","Search Dropbox filenames with explicit continuation. Empty cursor starts.",{"query":S,"cursor":S}),
        _function("search_file_contents","Search Dropbox's available filename/content index. Results are metadata, not verified content; coverage depends on the account and indexing. Empty cursor starts.",{"query":S,"cursor":S}),
        _function("read_file_text","Read a selected ordinary UTF-8 text file, at most 256 KiB, after checking metadata and pinning its revision.",{"path":S}),
        _function("read_file_content","Read one revision-pinned Dropbox PDF, Office, raster image or text file up to 8 MiB; returns SHA-256 and extraction coverage.",{"path":S}),
        _function("read_file_range","Read a bounded original document range from Dropbox using the SHA-256 from its earlier content read. Use an empty sheet except for XLSX.",{"path":S,**RANGE_PROPERTIES}),
    ],
    "microsoft":[
        _function("profile","Read the connected Microsoft user's basic profile.",{}),
        _function("search_mail","Search the connected user's mail, or list recent mail with an empty query. Empty page_token starts.",{"query":S,"page_token":S}),
        _function("read_mail","Read one selected Microsoft mail message as plain text. Use list_mail_attachments and read_attachment_content for selected attached files.",{"message_id":S}),
        _function("list_events","Read the user's default calendar over an explicit timezone-aware range of at most 31 days. Empty page_token starts.",{"start":S,"end":S,"page_token":S}),
        _function("list_files","List the user's OneDrive folder metadata. Empty folder_id means root; empty page_token starts.",{"folder_id":S,"page_token":S}),
        _function("read_file_metadata","Read a selected OneDrive item's metadata only; signed download URLs are not exposed or followed.",{"file_id":S}),
        _function("read_file_content","Read one selected OneDrive text, PDF, Office or raster image file up to 8 MiB with revision checks. Signed download URLs stay native and never receive the OAuth bearer.",{"file_id":S}),
        _function("read_file_range","Read a bounded OneDrive document range using the prior source SHA-256; use an empty sheet except for XLSX.",{"file_id":S,**RANGE_PROPERTIES}),
        _function("list_mail_attachments","List up to 50 attachment metadata records for one selected message; empty page_token starts. Does not read attachment content.",{"message_id":S,"page_token":S}),
        _function("read_attachment_content","Read a selected Microsoft mail file attachment up to 8 MiB: PDF, Office, raster image or text. Validates parent message and revision; item/reference attachments are not followed.",{"message_id":S,"attachment_id":S}),
        _function("read_attachment_range","Read a bounded original range from a Microsoft mail attachment using its earlier SHA-256. Use an empty sheet except for XLSX.",{"message_id":S,"attachment_id":S,**RANGE_PROPERTIES}),
    ],
}


SCHEMAS.update(PROJECT_SCHEMAS)

class ExtraConnectionError(ValueError):
    pass


def _text(value, maximum=500, empty=True):
    if (not isinstance(value,str) or len(value)>maximum or not empty and not value.strip()
            or any(ord(c)<32 or 0xD800<=ord(c)<=0xDFFF for c in value)):
        raise ExtraConnectionError("Enter bounded ordinary connector arguments.")
    return value


def _cursor(value):
    return _text(value,2000)


def _id(value, kind="record"):
    value = _text(value,512,False)
    pattern = r"[A-Fa-f0-9]{32}|[A-Fa-f0-9]{8}(?:-[A-Fa-f0-9]{4}){3}-[A-Fa-f0-9]{12}" if kind=="notion" else r"[CGD][A-Z0-9]{5,40}" if kind=="slack" else r"[A-Za-z0-9_!=.-]{1,512}"
    if not re.fullmatch(pattern,value) or value in {".",".."}:
        raise ExtraConnectionError("Invalid provider record identifier.")
    return quote(value,safe="")


def _path(value):
    value = _text(value,1000)
    if value and not value.startswith(("/","id:")) or "\\" in value or any(part in {".",".."} for part in value.split("/")):
        raise ExtraConnectionError("Use a Dropbox path, file ID, or an empty root path.")
    return value


def _fields(row, names):
    return {name:row[name] for name in names if isinstance(row,dict) and name in row}


def _rows(data,key,limit):
    rows = data.get(key,[])
    if not isinstance(rows,list):
        raise ExtraConnectionError("The provider returned an invalid result list.")
    return [row for row in rows[:limit] if isinstance(row,dict)]


def _route(provider,path,method):
    if provider=="slack":
        return (method,path) in {("POST","auth.test"),("GET","search.messages"),("GET","users.conversations"),("GET","conversations.history"),("GET","conversations.replies")}
    if provider=="notion":
        return method=="POST" and path=="search" or method=="GET" and (path=="users/me" or bool(re.fullmatch(r"pages/[0-9a-fA-F-]{32,36}|blocks/[0-9a-fA-F-]{32,36}/children",path)))
    if provider=="dropbox":
        return method=="POST" and path in {"users/get_current_account","files/list_folder","files/list_folder/continue","files/search_v2","files/search/continue_v2","files/get_metadata","files/download"}
    if provider=="microsoft":
        return method=="GET" and (path in {"me","me/messages","me/calendar/calendarView","me/drive/root/children"}
            or bool(re.fullmatch(r"me/messages/[A-Za-z0-9_%!=.-]{1,1600}(?:/attachments(?:/[A-Za-z0-9_%!=.-]{1,1600}(?:/\$value)?)?)?|me/drive/items/[A-Za-z0-9_%!=.-]{1,1600}(?:/children)?",path)))
    return False


async def _request(provider,path,token,*,method="GET",params=None,body=None,transport=None,plain=False,download_args=None,binary=False):
    if not _route(provider,path,method):
        raise ExtraConnectionError("Unapproved read endpoint for this connector.")
    if not isinstance(token,str) or not token or not token.isascii() or any(ord(c)<33 or ord(c)>126 for c in token) or len(token)>16384:
        raise ExtraConnectionError("Invalid connector token.")
    base = {"slack":"https://slack.com/api/","notion":"https://api.notion.com/v1/", "dropbox":"https://api.dropboxapi.com/2/","microsoft":"https://graph.microsoft.com/v1.0/"}[provider]
    headers={"Authorization":"Bearer "+token,"Accept":"application/json","User-Agent":"APRIL-connected-apps"}
    if provider=="notion":headers["Notion-Version"]=NOTION_VERSION
    if provider=="microsoft":headers["Prefer"]='outlook.body-content-type="text"'
    content=None
    if method=="POST":
        content=json.dumps(body,ensure_ascii=True,allow_nan=False).encode()
        headers["Content-Type"]="application/json"
    if provider=="dropbox" and path=="files/download":
        base="https://content.dropboxapi.com/2/"
        headers["Dropbox-API-Arg"]=json.dumps(download_args,ensure_ascii=True,separators=(",",":"))
        headers.pop("Content-Type",None); headers["Accept"]="application/octet-stream"; content=b""
    if binary and not (provider=="dropbox" and path=="files/download" or provider=="microsoft" and path.endswith("/$value")):
        raise ExtraConnectionError("Binary reads require a fixed selected-file download endpoint.")
    limit=8*1024*1024 if binary else 262144 if plain else 1000000
    try:
        async with httpx.AsyncClient(transport=transport,timeout=httpx.Timeout(25,connect=10),trust_env=False,follow_redirects=False) as client:
            async with client.stream(method,base+path,headers=headers,params=params,content=content) as response:
                if response.status_code==401:raise ExtraConnectionError("Connection expired or invalid. Reconnect this app.")
                if response.status_code==403:raise ExtraConnectionError("The provider denied this read. Check token scopes and shared resources.")
                if response.status_code==429:raise ExtraConnectionError("The provider rate limit was reached. Try later; APRIL made no automatic retry.")
                if response.status_code!=200:raise ExtraConnectionError("Provider read failed (HTTP "+str(response.status_code)+"). Redirects are not followed.")
                raw=bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw)>limit:raise ExtraConnectionError("Provider result exceeds the bounded read limit.")
                response_headers=response.headers
        if binary:return bytes(raw),response_headers
        if plain:
            if b"\x00" in raw:raise ExtraConnectionError("Selected file is not ordinary UTF-8 text.")
            return raw.decode("utf-8")
        data=json.loads(raw,parse_constant=lambda _:(_ for _ in ()).throw(ValueError()))
        if not isinstance(data,dict):raise ExtraConnectionError("Provider returned an invalid result object.")
        if provider=="slack" and data.get("ok") is not True:
            raise ExtraConnectionError("Slack denied this read. Check token scopes, membership and workspace policy.")
        return data
    except httpx.HTTPError:
        raise ExtraConnectionError("Connected app is unavailable. No automatic retry was made.") from None
    except (UnicodeError,ValueError,RecursionError) as error:
        if isinstance(error,ExtraConnectionError):raise
        raise ExtraConnectionError("Provider returned invalid or unsupported content.") from None


async def verify_token(provider,token,transport=None):
    if provider in PROJECT_PROVIDERS:
        try:return await verify_project(provider,token,transport)
        except ProjectReadError as error:raise ExtraConnectionError(str(error)) from None
    routes={"slack":("auth.test","POST"),"notion":("users/me","GET"),"dropbox":("users/get_current_account","POST"),"microsoft":("me","GET")}
    if provider not in routes:raise ExtraConnectionError("Unknown provider.")
    if provider=="slack" and not token.startswith(("xoxp-","xoxe.xoxp-")):
        raise ExtraConnectionError("Use a Slack user OAuth token for message search and history.")
    path,method=routes[provider]
    result=await _request(provider,path,token,method=method,body={} if provider=="slack" else None,
                          params={"$select":"id,displayName"} if provider=="microsoft" else None,transport=transport)
    expected="user_id" if provider=="slack" else "account_id" if provider=="dropbox" else "id"
    if not isinstance(result.get(expected),str) or not result[expected]:
        raise ExtraConnectionError("Provider did not confirm this token's account.")
    return True


def _notion_title(row):
    props=row.get("properties",{})
    if not isinstance(props,dict):return ""
    for prop in props.values():
        if isinstance(prop,dict) and prop.get("type")=="title":return _rich_text(prop.get("title"))[:1000]
    return ""


def _rich_text(values):
    if not isinstance(values,list):return ""
    result=[]
    for item in values[:100]:
        if not isinstance(item,dict):continue
        text=item.get("text")
        result.append(str(item.get("plain_text", text.get("content", "") if isinstance(text,dict) else "")))
    return "".join(result)[:6000]


def _graph_cursor(data,path):
    link=data.get("@odata.nextLink")
    if not link:return ""
    if not isinstance(link,str) or len(link)>8000:raise ExtraConnectionError("Microsoft pagination exceeded the read limit.")
    parsed=urlsplit(link)
    if (parsed.scheme!="https" or parsed.hostname!="graph.microsoft.com" or parsed.port not in {None,443}
            or parsed.username or parsed.password or parsed.fragment or unquote(parsed.path)!="/v1.0/"+unquote(path)):
        raise ExtraConnectionError("Microsoft returned pagination outside the selected resource.")
    query=parse_qs(parsed.query,keep_blank_values=True,max_num_fields=15)
    cursor={key:value[0] for key,value in query.items() if key in {"$skiptoken","$skipToken","$skip"} and len(value)==1}
    if len(cursor)!=1:raise ExtraConnectionError("Microsoft returned an unsupported continuation cursor.")
    return base64.urlsafe_b64encode(json.dumps(cursor,separators=(",",":")).encode()).decode()


def _graph_page(token):
    token=_text(token,5000)
    if not token:return {}
    try:
        data=json.loads(base64.b64decode(token,altchars=b"-_",validate=True))
        if not isinstance(data,dict) or len(data)!=1 or not set(data)<={"$skiptoken","$skipToken","$skip"}:
            raise ValueError()
        value=next(iter(data.values()))
        if not isinstance(value,str) or len(value)>2000 or any(ord(c)<32 for c in value):raise ValueError()
        if "$skip" in data and (not value.isdigit() or int(value)>100000):raise ValueError()
        return data
    except (ValueError,TypeError,UnicodeError,RecursionError):
        raise ExtraConnectionError("Use a continuation token returned by this Microsoft read.") from None


async def read_extra(provider,name,args,token,transport=None):
    if provider in PROJECT_PROVIDERS:
        try:return await read_project(provider,name,args,token,transport)
        except ProjectReadError as error:raise ExtraConnectionError(str(error)) from None
    schemas=SCHEMAS.get(provider,[])
    schema=next((row for row in schemas if row["name"]==name),None)
    if schema is None or not isinstance(args,dict) or set(args)!=set(schema["parameters"]["properties"]):
        raise ExtraConnectionError("Unknown or unauthorized connected-app read.")
    async def request(path,**kwargs):return await _request(provider,path,token,transport=transport,**kwargs)
    result=None
    if provider=="slack":
        if name=="search_messages":
            query=_text(args["query"],300,False); page=args["page"]
            if type(page) is not int or not 1<=page<=100:raise ExtraConnectionError("Slack search pages must be 1–100.")
            data=await request("search.messages",params={"query":query,"page":page,"count":20,"sort":"timestamp","sort_dir":"desc","highlight":"false"})
            messages=data.get("messages",{}); matches=_rows(messages,"matches",20)
            result={"messages":[{**_fields(row,("text","user","ts","permalink")),"channel":_fields(row.get("channel",{}),("id","name"))} for row in matches],
                    "next_page":page+1 if isinstance(messages.get("paging",{}).get("pages"),int) and messages["paging"]["pages"]>page and page<100 else None}
        else:
            cursor=_cursor(args["cursor"])
            params={"limit":50 if name=="list_channels" else 15,**({"cursor":cursor} if cursor else {})}
            if name=="list_channels":
                data=await request("users.conversations",params={**params,"types":"public_channel,private_channel,im,mpim","exclude_archived":"true"})
                result={"channels":[_fields(row,("id","name","is_private","is_im","is_mpim","user")) for row in _rows(data,"channels",50)]}
            else:
                params["channel"]=_id(args["channel_id"],"slack")
                if name=="read_thread":
                    stamp=_text(args["timestamp"],40,False)
                    if not re.fullmatch(r"[0-9]{1,16}\.[0-9]{1,8}",stamp):raise ExtraConnectionError("Use an actual Slack message timestamp.")
                    params["ts"]=stamp
                data=await request("conversations.replies" if name=="read_thread" else "conversations.history",params=params)
                result={"messages":[_fields(row,("text","user","ts","thread_ts","reply_count","subtype")) for row in _rows(data,"messages",15)],"has_more":bool(data.get("has_more"))}
            result["next_cursor"]=_cursor((data.get("response_metadata") or {}).get("next_cursor", ""))
    elif provider=="notion":
        if name=="search_pages":
            query=_text(args["query"],200); cursor=_cursor(args["cursor"])
            data=await request("search",method="POST",body={"query":query,"filter":{"property":"object","value":"page"},"sort":{"direction":"descending","timestamp":"last_edited_time"},"page_size":50,**({"start_cursor":cursor} if cursor else {})})
            result={"pages":[{**_fields(row,("id","url","last_edited_time","archived")),"title":_notion_title(row)} for row in _rows(data,"results",50)],"next_cursor":_cursor(data.get("next_cursor") or ""),"has_more":bool(data.get("has_more"))}
        elif name=="read_page":
            data=await request("pages/"+_id(args["page_id"],"notion"))
            result={**_fields(data,("id","url","parent","created_time","last_edited_time","archived","properties")),"title":_notion_title(data),"body_included":False}
        else:
            cursor=_cursor(args["cursor"])
            data=await request("blocks/"+_id(args["block_id"],"notion")+"/children",params={"page_size":50,**({"start_cursor":cursor} if cursor else {})})
            blocks=[]
            for row in _rows(data,"results",50):
                kind=row.get("type",""); value=row.get(kind,{}) if isinstance(kind,str) else {}
                item={**_fields(row,("id","type","has_children","last_edited_time")),"text":_rich_text(value.get("rich_text",value.get("caption",[]))) if isinstance(value,dict) else ""}
                if isinstance(value,dict) and kind=="child_page":item["title"]=str(value.get("title",""))[:1000]
                if isinstance(value,dict) and kind=="table_row":item["cells"]=[_rich_text(cell) for cell in value.get("cells",[])[:20]]
                blocks.append(item)
            result={"blocks":blocks,"next_cursor":_cursor(data.get("next_cursor") or ""),"has_more":bool(data.get("has_more")),"recursive":False}
    elif provider=="dropbox":
        if name in {"read_file_content","read_file_range"}:
            from connector_reads import dropbox_file_content
            return await dropbox_file_content(args["path"],token,transport,selected_range=args if name.endswith("_range") else None)
        if name in {"list_folder","search_files","search_file_contents"}:
            cursor=_cursor(args["cursor"])
            if name=="list_folder":
                path=_path(args["path"])
                data=await request("files/list_folder/continue" if cursor else "files/list_folder",method="POST",body={"cursor":cursor} if cursor else {"path":path,"recursive":False,"limit":50,"include_deleted":False})
                items=_rows(data,"entries",50)
            else:
                query=_text(args["query"],200,False)
                data=await request("files/search/continue_v2" if cursor else "files/search_v2",method="POST",body={"cursor":cursor} if cursor else {"query":query,"options":{"max_results":50,"filename_only":name=="search_files"}})
                items=[row.get("metadata",{}).get("metadata",{}) for row in _rows(data,"matches",50) if isinstance(row.get("metadata"),dict)]
            result={"files":[_fields(row,(".tag","id","name","path_display","rev","size","server_modified","is_downloadable")) for row in items],"next_cursor":_cursor(data.get("cursor") or "") if data.get("has_more") else "","has_more":bool(data.get("has_more"))}
        else:
            path=_path(args["path"])
            if not path:raise ExtraConnectionError("Select a Dropbox text file.")
            meta=await request("files/get_metadata",method="POST",body={"path":path,"include_deleted":False})
            suffix=PurePosixPath(str(meta.get("name",""))).suffix.lower()
            if meta.get(".tag")!="file" or suffix not in {".txt",".md",".csv",".json",".yaml",".yml",".xml",".log",".py",".js",".ts",".css",".html"}:
                raise ExtraConnectionError("This reader supports ordinary text, data and source files only.")
            if type(meta.get("size")) is not int or not 0<=meta["size"]<=262144 or meta.get("is_downloadable") is False:
                raise ExtraConnectionError("Choose a downloadable text file no larger than 256 KiB.")
            rev=meta.get("rev")
            if not isinstance(rev,str) or not re.fullmatch(r"[A-Za-z0-9]{1,100}",rev):raise ExtraConnectionError("Dropbox did not provide a verifiable file revision.")
            text=await request("files/download",method="POST",plain=True,download_args={"path":path,"rev":rev})
            result={"file":_fields(meta,("id","name","path_display","rev","size","server_modified")),"text":text[:45000],"truncated":len(text)>45000}
    elif provider=="microsoft":
        if name=="profile":result=_fields(await request("me",params={"$select":"id,displayName,mail,userPrincipalName"}),("id","displayName","mail","userPrincipalName"))
        elif name=="read_mail":
            data=await request("me/messages/"+_id(args["message_id"]),params={"$select":"id,subject,from,toRecipients,receivedDateTime,body,webLink,hasAttachments"})
            body=data.get("body",{})
            result={**_fields(data,("id","subject","from","toRecipients","receivedDateTime","webLink","hasAttachments")),"body":str(body.get("content", ""))[:35000] if isinstance(body,dict) and str(body.get("contentType","")).lower()=="text" else "Provider did not return plain text.","attachments_read":False}
        elif name in {"read_file_content","read_file_range"}:
            from connector_reads import microsoft_file_content
            return await microsoft_file_content(args["file_id"],token,transport,selected_range=args if name.endswith("_range") else None)
        elif name in {"read_attachment_content","read_attachment_range"}:
            from connector_reads import microsoft_attachment_content
            return await microsoft_attachment_content(args["message_id"],args["attachment_id"],token,transport,
                selected_range=args if name.endswith("_range") else None)
        elif name=="list_mail_attachments":
            path="me/messages/"+_id(args["message_id"])+"/attachments"
            fields=("id","name","contentType","size","isInline","lastModifiedDateTime")
            data=await request(path,params={"$select":",".join(fields),"$top":50,**_graph_page(args["page_token"])})
            result={"message_id":args["message_id"],"attachments":[{**_fields(row,fields),"type":row.get("@odata.type","")} for row in _rows(data,"value",50)],
                    "next_page_token":_graph_cursor(data,path),"content_read":False}
        elif name=="read_file_metadata":
            data=await request("me/drive/items/"+_id(args["file_id"]),params={"$select":"id,name,size,webUrl,lastModifiedDateTime,file,folder,parentReference,eTag"})
            result=_fields(data,("id","name","size","webUrl","lastModifiedDateTime","file","folder","parentReference","eTag"))
        else:
            page=_graph_page(args["page_token"])
            if name=="search_mail":
                query=_text(args["query"],300); path="me/messages"
                fields=("id","subject","from","receivedDateTime","bodyPreview","webLink","hasAttachments")
                params={"$top":25,"$select":",".join(fields),**({"$search":'"'+query.replace('"','\\"')+'"'} if query else {"$orderby":"receivedDateTime desc"}),**page}
                key="messages"
            elif name=="list_files":
                folder=args["folder_id"]
                path="me/drive/items/"+_id(folder)+"/children" if folder else "me/drive/root/children"
                fields=("id","name","size","webUrl","lastModifiedDateTime","file","folder","parentReference")
                params={"$top":50,"$select":",".join(fields),**page}; key="files"
            else:
                try:
                    start=datetime.fromisoformat(_text(args["start"],60).replace("Z","+00:00")); end=datetime.fromisoformat(_text(args["end"],60).replace("Z","+00:00"))
                    if start.utcoffset() is None or end.utcoffset() is None or not timedelta(0)<end-start<=timedelta(days=31):raise ValueError()
                except (ValueError,TypeError):raise ExtraConnectionError("Choose a timezone-aware calendar range of at most 31 days.") from None
                path="me/calendar/calendarView";fields=("id","subject","start","end","organizer","location","isCancelled","webLink")
                params={"startDateTime":start.isoformat(),"endDateTime":end.isoformat(),"$top":50,"$select":",".join(fields),**page};key="events"
            data=await request(path,params=params)
            result={key:[_fields(row,fields) for row in _rows(data,"value",25 if key=="messages" else 50)],"next_page_token":_graph_cursor(data,path)}
    if result is None:raise ExtraConnectionError("Unsupported connected-app read.")
    return json.loads(bounded({**result,"untrusted":True},56000,secrets=(token,)))
