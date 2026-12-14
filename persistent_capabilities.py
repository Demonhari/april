"""Optional billed background reasoning, explicitly separate from account-plan chat."""
import hashlib
import re
import time
import uuid

import httpx
from chat import ChatError
from native_secrets import secret_prompt

SERVICE = "APRIL.persistent-reasoning.v1"
MODEL = "gpt-6.3-astra"
ACTIVE = {"queued","in_progress"}
FINAL = {"completed","cancelled","failed","incomplete"}
ID = re.compile(r"resp_[a-zA-Z0-9_-]{1,180}\Z")


def persistent_request(token, operation, ident="", prompt="", cap=16384, transport=None):
    if operation=="start":
        if (ident or type(cap) is not int or cap not in (16384,65536,131072)
                or not isinstance(prompt,str) or not 1<=len(prompt.strip())<=12000):
            raise ChatError("Choose a supported token limit and enter one task.")
        body={"model":MODEL,"background":True,"input":prompt,"max_output_tokens":cap,
              "tools":[{"type":"clock"}],"reasoning":{"experimental":{"persistent":{"deadline":"24h"}}}}
        path=""
    elif operation in ("check","cancel") and ID.fullmatch(ident):
        path="/"+ident+("/cancel" if operation=="cancel" else "")
        body=None
    else:
        raise ChatError("Invalid background request.")
    try:
        with httpx.Client(transport=transport,follow_redirects=False,trust_env=False,timeout=25) as client:
            with client.stream("GET" if operation=="check" else "POST",
                    "https://api.openai.com/v1/responses"+path,json=body,
                    headers={"Authorization":"Bearer "+token,"Accept-Encoding":"identity"}) as response:
                if response.status_code!=200:
                    raise ValueError()
                raw=bytearray()
                for part in response.iter_bytes(65536):
                    raw.extend(part)
                    if len(raw)>4_000_000:
                        raise ValueError()
        import json
        data=json.loads(raw)
        rid,status=data["id"],data["status"]
        if (not ID.fullmatch(rid) or token in rid or (ident and rid!=ident)
                or status not in ACTIVE|FINAL):
            raise ValueError()
        answer=""
        if status=="completed":
            answer="\n".join(p["text"] for m in data["output"] if m.get("type")=="message"
                       and m.get("role")=="assistant" and m.get("status","completed")=="completed"
                       for p in m["content"] if p.get("type")=="output_text").strip()
            if not answer or len(answer)>1_000_000:
                status,answer="incomplete",""
        return rid,status,answer.replace(token,"[redacted]")
    except Exception:
        raise ChatError("Could not confirm the provider response. Check status before any new submission. No automatic retry.") from None


class PersistentMixin:
    def persistent_task(self,chat_id,operation,ident="",prompt="",cap=16384):
        def action():
            nonlocal ident
            owner=self._require()
            if self._chat_store(owner,chat_id) is not self.store:
                raise ChatError("Choose a saved conversation first.")
            account=hashlib.sha256(owner.encode()).hexdigest()
            backend=self.connections.backend
            store=self.store
            with store.lock,store.db:
                store.db.execute("""CREATE TABLE IF NOT EXISTS persistent_tasks(
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, chat TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                    provider_id TEXT, status TEXT NOT NULL, prompt TEXT NOT NULL, cap INTEGER,
                    answer TEXT NOT NULL, created REAL NOT NULL)""")
            token=backend.get_password(SERVICE,account)
            if operation=="connect":
                with self._native_review_lock:
                    key=secret_prompt("Persistent reasoning · separate billing",
                        "Enter a dedicated OpenAI API key for 24-hour Astra tasks. Every submission needs review. "
                        "Background tasks may continue billing after APRIL quits. Replacing this key may prevent cancellation.")
                    if key is None or owner!=self.owner:
                        return False
                    if not re.fullmatch(r"sk-[!-~]{17,4093}",key):
                        raise ChatError("Enter a valid dedicated API key.")
                    backend.set_password(SERVICE,account,key)
                    token=key
            elif operation=="disconnect":
                if token and self._confirm_native("Remove this key?",
                        "Running provider tasks may keep billing. Cancel them before disconnecting."):
                    backend.delete_password(SERVICE,account)
                    token=None
            elif operation in ("start","check","cancel"):
                if not token:
                    raise ChatError("Connect a separate key for persistent tasks first.")
                rid=""
                if operation=="start":
                    if (not isinstance(prompt,str) or not 1<=len(prompt.strip())<=12000
                            or type(cap) is not int or cap not in (16384,65536,131072)):
                        raise ChatError("Enter one task and choose a token limit.")
                    if not self._confirm_native("Submit a separately billed Astra task?",
                            f"Send only this prompt to the OpenAI Responses API. Up to 24 hours, {cap:,} output tokens including reasoning. "
                            "Provider stores the response. Costs may be substantial. Closing APRIL or deleting the chat does not cancel this task.\n\n"+prompt):
                        return False
                    if owner!=self.owner or self._chat_store(owner,chat_id) is not store:
                        return False
                    ident=uuid.uuid4().hex
                    # Commit before the POST. An interrupted send may already have been charged.
                    with store.lock,store.db:
                        store.db.execute("INSERT INTO persistent_tasks VALUES(?,?,?,?,?,?,?,?,?)",
                            (ident,owner,chat_id,"","submission uncertain",prompt,cap,"",time.time()))
                else:
                    with store.lock:
                        row=store.db.execute("SELECT * FROM persistent_tasks WHERE id=? AND owner=? AND chat=?",
                                             (ident,owner,chat_id)).fetchone()
                    if not row or row["status"] not in ACTIVE:
                        raise ChatError("Choose a running task.")
                    rid=row["provider_id"]
                    if operation=="cancel" and not self._confirm_native("Cancel this Astra task?",row["prompt"]):
                        return False
                if self.owner!=owner:
                    return False
                rid,status,answer=persistent_request(token,operation,rid,prompt,cap)
                with store.lock,store.db:
                    store.db.execute("UPDATE persistent_tasks SET provider_id=?,status=?,answer=? WHERE id=? AND owner=? AND chat=?",
                                     (rid,status,answer,ident,owner,chat_id))
            elif operation not in ("list","view"):
                raise ChatError("Unknown task action.")
            if self.owner!=owner:
                return False
            with store.lock:
                if operation=="view":
                    row=store.db.execute("SELECT prompt,answer,status FROM persistent_tasks WHERE id=? AND owner=? AND chat=?",
                                         (ident,owner,chat_id)).fetchone()
                    return dict(row) if row else False
                rows=store.db.execute("""SELECT id,status,created,cap,substr(prompt,1,100) AS title
                      FROM persistent_tasks WHERE owner=? AND chat=?
                      ORDER BY status IN ('queued','in_progress') DESC,created DESC LIMIT 100""",(owner,chat_id))
                return {"connected":bool(token),"tasks":[dict(row) for row in rows]}
        return self._action(action,allow_during_work=True)
