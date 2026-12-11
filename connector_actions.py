"""Additional fixed provider actions; reachable only through one-use native review."""
import base64
import copy
import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from email.policy import SMTP
from urllib.parse import quote

import httpx


SCHEMAS = {
    ("gmail", "create_draft"): ("to", "subject", "body"),
    ("gmail", "modify_labels"): ("message_id", "add_labels", "remove_labels"),
    ("drive", "replace_document_text"): ("document_id", "revision_id", "find", "replace", "expected_occurrences"),
    ("drive", "update_sheet_range"): ("spreadsheet_id", "range", "expected_sha256", "values"),
    ("calendar", "update_event"): ("calendar_id", "event_id", "etag", "title", "start", "end", "description", "location"),
    ("calendar", "delete_event"): ("calendar_id", "event_id", "etag"),
    ("slack", "send_message"): ("channel_id", "text", "thread_ts"),
    ("notion", "append_paragraphs"): ("page_id", "expected_last_edited_time", "paragraphs"),
    ("dropbox", "write_text_file"): ("path", "expected_revision", "text"),
    ("microsoft", "send_mail"): ("to", "subject", "body"),
    ("microsoft", "create_event"): ("title", "start", "end", "description", "location"),
}
LABELS = {
    ("gmail", "create_draft"): "Create email draft", ("gmail", "modify_labels"): "Change message labels",
    ("drive", "replace_document_text"): "Edit existing Google Doc", ("drive", "update_sheet_range"): "Update spreadsheet range",
    ("calendar", "update_event"): "Update calendar event", ("calendar", "delete_event"): "Delete calendar event",
    ("slack", "send_message"): "Send Slack message", ("notion", "append_paragraphs"): "Append Notion paragraphs",
    ("dropbox", "write_text_file"): "Write Dropbox text file", ("microsoft", "send_mail"): "Send Microsoft email",
    ("microsoft", "create_event"): "Create Microsoft calendar event",
}
from project_actions import SCHEMAS as PROJECT_ACTIONS, LABELS as PROJECT_LABELS
SCHEMAS.update(PROJECT_ACTIONS)
LABELS.update(PROJECT_LABELS)


def value_digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()).hexdigest()


def validate_extra(spec):
    from reviewed_actions import ActionError, text, match, recipients, instant
    if (spec["provider"], spec["action"]) in PROJECT_ACTIONS:
        from project_actions import validate_project_action
        return validate_project_action(spec)
    provider, action, args = spec["provider"], spec["action"], copy.deepcopy(spec["arguments"])
    if set(args) != set(SCHEMAS[provider, action]):
        raise ActionError("Invalid reviewed action arguments.")
    for key in ("document_id", "spreadsheet_id", "event_id", "message_id"):
        if key in args:
            match(r"[A-Za-z0-9_!=.-]{1,512}", args[key])
            if args[key] in {".", ".."}: raise ActionError("Invalid resource ID.")
    for key in ("revision_id", "etag", "expected_last_edited_time"):
        if key in args: text(args[key], 512, single=True)
    if "calendar_id" in args:
        match(r"[A-Za-z0-9_.@+-]{1,254}", args["calendar_id"])
        if args["calendar_id"] in {".", ".."}: raise ActionError("Invalid calendar ID.")
    if action in {"send_mail", "create_draft"}:
        recipients(args["to"]); text(args["subject"], 250, single=True); text(args["body"], 20000, blank=True)
    elif action == "modify_labels":
        for key in ("add_labels", "remove_labels"):
            if not isinstance(args[key], list) or len(args[key]) > 20 or any(not isinstance(ident,str) for ident in args[key]) or len(set(args[key])) != len(args[key]):
                raise ActionError("Use at most twenty distinct label IDs.")
            for ident in args[key]: match(r"[A-Za-z0-9_-]{1,150}", ident)
        if not args["add_labels"] and not args["remove_labels"] or set(args["add_labels"]) & set(args["remove_labels"]):
            raise ActionError("Choose nonconflicting label changes.")
    elif action == "replace_document_text":
        text(args["find"], 4000); text(args["replace"], 12000, blank=True)
        if type(args["expected_occurrences"]) is not int or not 1 <= args["expected_occurrences"] <= 1000:
            raise ActionError("Provide the observed occurrence count.")
    elif action == "update_sheet_range":
        text(args["range"], 300, single=True); match(r"[a-f0-9]{64}", args["expected_sha256"])
        values = args["values"]
        if not isinstance(values, list) or not 1 <= len(values) <= 200 or any(not isinstance(row, list) or not 1 <= len(row) <= 50 for row in values):
            raise ActionError("Use at most 200 rows and 50 columns.")
        try:encoded=json.dumps(values, allow_nan=False)
        except (ValueError,TypeError):raise ActionError("Use finite scalar spreadsheet values.") from None
        if len(encoded) > 100000:
            raise ActionError("Spreadsheet update exceeds the content limit.")
        for row in values:
            for cell in row:
                if cell is not None and type(cell) not in (str, int, float, bool): raise ActionError("Use scalar spreadsheet values.")
                if isinstance(cell, str): text(cell, 4000, blank=True)
    elif action in {"create_event", "update_event"}:
        text(args["title"], 250, single=True); text(args["description"], 8000, blank=True); text(args["location"], 500, blank=True, single=True)
        start, end = instant(args["start"]), instant(args["end"])
        if not 0 < (end - start).total_seconds() <= 31 * 86400: raise ActionError("Invalid event duration.")
    elif action == "send_message":
        match(r"[CGD][A-Z0-9]{5,40}", args["channel_id"]); text(args["text"], 12000)
        if not isinstance(args["thread_ts"],str):raise ActionError("Use an empty string or a Slack thread timestamp.")
        if args["thread_ts"]: match(r"[0-9]{1,16}\.[0-9]{1,8}", args["thread_ts"])
    elif action == "append_paragraphs":
        match(r"[A-Fa-f0-9-]{32,36}", args["page_id"])
        if not isinstance(args["paragraphs"], list) or not 1 <= len(args["paragraphs"]) <= 30: raise ActionError("Use one to thirty paragraphs.")
        for paragraph in args["paragraphs"]: text(paragraph, 2000)
    elif action == "write_text_file":
        path = args["path"]
        if not isinstance(path, str) or not path.startswith("/") or len(path) > 1000 or "\\" in path or any(part in {".", ".."} or part.startswith(".") for part in path.split("/") if part):
            raise ActionError("Choose an ordinary Dropbox file path.")
        if not re.search(r"\.(?:txt|md|csv|json|ya?ml|xml)$", path, re.I): raise ActionError("Write an ordinary text or data file.")
        text(args["text"], 120000, blank=True)
        if not isinstance(args["expected_revision"],str):raise ActionError("Use an empty string or the observed Dropbox revision.")
        if args["expected_revision"]: match(r"[A-Za-z0-9]{1,100}", args["expected_revision"])
    return {"provider": provider, "action": action, "arguments": args}


async def execute_extra(spec, token, transport=None):
    from reviewed_actions import ActionError
    if (spec["provider"], spec["action"]) in PROJECT_ACTIONS:
        from project_actions import execute_project_action
        return await execute_project_action(spec, token, transport)
    from extra_connectors import NOTION_VERSION
    spec = validate_extra(spec)
    provider, action, v = spec["provider"], spec["action"], spec["arguments"]
    async with httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False, timeout=30,
                                headers={"Authorization": "Bearer " + token, "Accept": "application/json"}) as client:
        async def request(method, url, payload=None, **kwargs):
            try:
                async with client.stream(method, url, json=payload, **kwargs) as response:
                    if not 200 <= response.status_code < 300:
                        raise ActionError("Provider rejected this reviewed operation (HTTP " + str(response.status_code) + "). Check its current state before retrying.")
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 2000000: raise ActionError("Provider result too large; inspect the outcome before retrying.")
                    if not raw: return {}
                    result = json.loads(raw)
                    if not isinstance(result, dict) or result.get("ok") is False: raise ActionError("Provider did not confirm success. Inspect the outcome before retrying.")
                    return result
            except (httpx.HTTPError, ValueError, UnicodeError):
                raise ActionError("The provider outcome is uncertain. No automatic retry was made.") from None

        receipt = {"provider": provider, "operation": action, "observed_at": datetime.now(timezone.utc).isoformat()}
        if action == "create_draft":
            message = EmailMessage(policy=SMTP); message["To"] = ", ".join(v["to"]); message["Subject"] = v["subject"]; message.set_content(v["body"])
            result = await request("POST", "https://gmail.googleapis.com/gmail/v1/users/me/drafts", {"message": {"raw": base64.urlsafe_b64encode(message.as_bytes()).decode()}})
            receipt.update(id=result.get("id"), sent=False)
        elif action == "modify_labels":
            result = await request("POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages/" + v["message_id"] + "/modify",
                                   {"addLabelIds": v["add_labels"], "removeLabelIds": v["remove_labels"]})
            receipt.update(id=result.get("id"))
        elif action == "replace_document_text":
            url = "https://docs.googleapis.com/v1/documents/" + v["document_id"]
            current = await request("GET", url, params={"includeTabsContent":"true"})
            if current.get("revisionId") != v["revision_id"]: raise ActionError("The document changed. Read it and prepare another review.")
            from connector_reads import google_document_text
            if google_document_text(current).count(v["find"]) != v["expected_occurrences"]: raise ActionError("The expected text occurrences do not match.")
            result = await request("POST", url + ":batchUpdate", {"writeControl": {"requiredRevisionId": v["revision_id"]},
                "requests": [{"replaceAllText": {"containsText": {"text": v["find"], "matchCase": True}, "replaceText": v["replace"]}}]})
            replies=result.get("replies",[])
            changed=replies[0].get("replaceAllText",{}).get("occurrencesChanged") if isinstance(replies,list) and len(replies)==1 and isinstance(replies[0],dict) else None
            if type(changed) is not int or changed!=v["expected_occurrences"]:
                raise ActionError("The document response did not confirm the exact replacement count. Read its current revision before another action; this edit was not retried.")
            receipt.update(id=result.get("documentId"), revision_pinned=True, occurrences_changed=changed)
        elif action == "update_sheet_range":
            url = "https://sheets.googleapis.com/v4/spreadsheets/" + v["spreadsheet_id"] + "/values/" + quote(v["range"], safe="")
            current = await request("GET", url, params={"valueRenderOption": "UNFORMATTED_VALUE"})
            if value_digest(current.get("values", [])) != v["expected_sha256"]: raise ActionError("The spreadsheet range changed. Read it and prepare another review.")
            result = await request("PUT", url, {"range": v["range"], "majorDimension": "ROWS", "values": v["values"]}, params={"valueInputOption": "RAW", "includeValuesInResponse": "true"})
            receipt.update(id=result.get("spreadsheetId"), updated_range=result.get("updatedRange"),
                concurrency="Compared immediately before writing; this API does not offer an atomic revision condition.")
        elif provider == "calendar":
            url = "https://www.googleapis.com/calendar/v3/calendars/" + quote(v["calendar_id"], safe="") + "/events/" + quote(v["event_id"], safe="")
            current = await request("GET", url)
            if current.get("etag") != v["etag"]: raise ActionError("The event changed. Read it before another review.")
            payload = None if action == "delete_event" else {"summary": v["title"], "start": {"dateTime": v["start"]}, "end": {"dateTime": v["end"]}, "description": v["description"], "location": v["location"]}
            result = await request("DELETE" if action == "delete_event" else "PATCH", url, payload, headers={"If-Match": v["etag"]}, params={"sendUpdates": "none"})
            receipt.update(id=v["event_id"], deleted=action == "delete_event", notifications_sent=False)
        elif provider == "slack":
            payload = {"channel": v["channel_id"], "text": v["text"], "unfurl_links": False, "unfurl_media": False}
            if v["thread_ts"]: payload["thread_ts"] = v["thread_ts"]
            result = await request("POST", "https://slack.com/api/chat.postMessage", payload)
            receipt.update(id=result.get("ts"), channel=result.get("channel"))
        elif provider == "notion":
            headers = {"Notion-Version": NOTION_VERSION}
            current = await request("GET", "https://api.notion.com/v1/pages/" + v["page_id"], headers=headers)
            if current.get("last_edited_time") != v["expected_last_edited_time"]: raise ActionError("The page changed. Read it before another review.")
            result = await request("PATCH", "https://api.notion.com/v1/blocks/" + v["page_id"] + "/children", {"children": [
                {"object": "block", "type": "paragraph", "paragraph": {"rich_text": [{"type": "text", "text": {"content": paragraph}}]}}
                for paragraph in v["paragraphs"]]}, headers=headers)
            if not isinstance(result.get("results"), list) or len(result["results"]) != len(v["paragraphs"]): raise ActionError("Check the page before retrying; append result was incomplete.")
            receipt.update(id=v["page_id"], appended=len(result["results"]), concurrency="Checked before append; no provider atomic revision condition.")
        elif provider == "dropbox":
            mode = {".tag": "update", "update": v["expected_revision"]} if v["expected_revision"] else "add"
            result = await request("POST", "https://content.dropboxapi.com/2/files/upload", content=v["text"].encode(), headers={
                "Content-Type": "application/octet-stream", "Dropbox-API-Arg": json.dumps({"path": v["path"], "mode": mode, "autorename": False, "mute": False, "strict_conflict": True})})
            receipt.update(id=result.get("id"), revision=result.get("rev"))
        elif provider == "microsoft" and action == "send_mail":
            await request("POST", "https://graph.microsoft.com/v1.0/me/sendMail", {"message": {"subject": v["subject"], "body": {"contentType": "Text", "content": v["body"]},
                "toRecipients": [{"emailAddress": {"address": address}} for address in v["to"]]}, "saveToSentItems": True})
            receipt.update(accepted=True, delivered=False, next_step="Check Sent Items; HTTP acceptance does not prove delivery.")
        elif provider == "microsoft":
            def utc(value): return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None).isoformat()
            result = await request("POST", "https://graph.microsoft.com/v1.0/me/events", {"subject": v["title"], "body": {"contentType": "Text", "content": v["description"]},
                "start": {"dateTime": utc(v["start"]), "timeZone": "UTC"}, "end": {"dateTime": utc(v["end"]), "timeZone": "UTC"},
                "location": {"displayName": v["location"]}, "transactionId": str(uuid.uuid4())})
            receipt.update(id=result.get("id"))
        if not receipt.get("id") and not receipt.get("accepted"):
            raise ActionError("Provider did not confirm the result. Inspect it before another attempt.")
        receipt["verified"] = True
        return receipt
