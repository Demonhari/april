"""Reviewed exchange with a single HTTPS sharing invitation. No credential persistence."""
import asyncio
import json
import re
from urllib.parse import urlsplit

import httpx

from chat import ChatError
from native_secrets import secret_prompt
from plugin_packages import _unique_object
from remote_client import endpoint_url, public_host
from remote_worker import RemoteError
from space_workspace import validate_content


def invitation(value):
    if not isinstance(value,str) or len(value)>2100 or not re.fullmatch(r"https://[^/#?]+/#(?:team\.)?[A-Za-z0-9_-]{43}",value):
        raise ChatError("Use the full HTTPS invitation from your sharing host.")
    try:
        base,key=value.split("#")
        return endpoint_url(base),key
    except (RemoteError,ValueError):
        raise ChatError("Use a public HTTPS sharing origin.") from None


async def exchange(origin,key,op,data,transport=None,*,account_key=None):
    if op not in ("read","update","team","comment"):
        raise ChatError("Unknown sharing action.")
    headers={"Authorization":"Bearer "+key}
    if account_key is not None:
        if not re.fullmatch("[A-Za-z0-9_-]{43}",account_key):
            raise ChatError("Check the team account key.")
        headers["X-April-Account"]=account_key
    try:
        if transport is None:
            await public_host(urlsplit(origin).hostname)
        async with httpx.AsyncClient(timeout=15,transport=transport,trust_env=False,follow_redirects=False) as client:
            async with client.stream("POST",origin+"/"+op,json=data,headers=headers) as response:
                if response.status_code==409:
                    raise ChatError("A collaborator saved another revision. Load it before publishing again.")
                if response.status_code!=(201 if op=="comment" else 200):
                    raise ValueError()
                raw=bytearray()
                async for chunk in response.aiter_bytes():
                    if len(raw)+len(chunk)>1900000:
                        raise ValueError()
                    raw.extend(chunk)
                result=json.loads(raw,object_pairs_hook=_unique_object)
                if op=="comment":
                    if not isinstance(result,dict) or set(result)!={"saved"} or result["saved"] is not True:
                        raise ValueError()
                    return result
                if (not isinstance(result,dict) or type(result.get("version")) is not int or result["version"]<1
                        or key in str(result) or (account_key and account_key in str(result))):
                    raise ValueError()
                return result
    except ChatError:
        raise
    except (ValueError,RuntimeError,RecursionError,OSError,httpx.HTTPError,RemoteError):
        raise ChatError("Check the sharing link and latest server revision. No request was retried.") from None


def parse_copy(row,body):
    try:
        if not isinstance(body,str) or not 1<=len(body)<=120000 or "\0" in body:
            raise ValueError()
        content={"body":body} if set(row["content"])=={"body"} else json.loads(body,object_pairs_hook=_unique_object)
        if not isinstance(content,dict) or content.get("assets"):
            raise ValueError()
        return validate_content(row["kind"],row["title"],content)
    except (ValueError,RecursionError,TypeError):
        raise ChatError("The shared copy does not match this item.") from None


def sync_item(bridge,chat,ident,revision,direction):
    owner=bridge._require()
    def current():
        if bridge._require()!=owner or bridge._chat_store(owner,chat) is not bridge.store:
            raise ChatError("Use an ordinary chat in the same account.")
        row=bridge.space_workspace.get(owner,ident)
        bridge.space_workspace._context(owner,row,chat)
        if type(revision) is not int or revision!=row["revision"] or row["content"].get("assets"):
            raise ChatError("Select a current revision without embedded images.")
        return row
    row=current()
    if direction not in ("fetch","publish"):
        raise ChatError("Choose load or publish.")
    link=secret_prompt("Open a collaboration link","Enter the full HTTPS link. APRIL uses it once without saving it.")
    if not link:
        return False
    origin,key=invitation(link)
    if not bridge._confirm_native("Read shared revision?",origin+"\nFetch this invitation’s text and discussion. No local files are uploaded."):
        return False
    account_key=None
    if key.startswith("team."):
        key=key[5:]
        account_key=secret_prompt("Team invitation",origin+"\nOnly enter a team key issued by this host. It will be sent to this host for this exchange.")
        if not account_key:
            return False
    current()
    remote=asyncio.run(exchange(origin,key,"read",{},account_key=account_key))
    body=remote.get("body")
    incoming=parse_copy(row,body)
    version=remote["version"]
    current()
    if direction=="fetch":
        comments=remote.get("comments",[])
        notes=[str(c.get("name",""))[:64]+" · "+str(c.get("note",""))[:1000] for c in comments[:50] if isinstance(c,dict)] if isinstance(comments,list) else []
        return {"content":incoming,"version":version,"notes":notes}
    if remote.get("editable") is not True:
        raise ChatError("Publishing requires an edit link.")
    text=row["content"]["body"] if set(row["content"])=={"body"} else json.dumps(row["content"],ensure_ascii=False,indent=2)
    if not 1<=len(text)<=120000 or len(text.encode())>480000:
        raise ChatError("Choose an item within the sharing limit.")
    if text==body:
        return {"version":version,"unchanged":True}
    if not bridge._confirm_native("Replace shared revision "+str(version)+"?",
            origin+"\nShared readers will see this exact new text. Confirm the destination and both versions before publishing."
            "\n\nPrevious text\n"+body+"\n\nReplacement\n"+text):
        return False
    current()
    saved=asyncio.run(exchange(origin,key,"update",{"body":text,"version":version},account_key=account_key))
    if saved["version"]!=version+1:
        raise ChatError("The resulting revision was not confirmed. Inspect the server before another change.")
    return {"version":saved["version"]}
