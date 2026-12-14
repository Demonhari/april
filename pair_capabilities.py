"""Pair only the reviewed ordinary chats. Approving a build consumes the exact staged job."""
import threading
import time
import uuid

from chat import ChatError
from paired_access import Session, code


class PairMixin:
    def _end_pair(self):
        session=getattr(self,"_pair",None)
        self._pair=None
        if session:
            session.end()

    def pair_session(self,operation,chat_id=None,model="",all_chats=False,turns=0,hours=1):
        def action():
            owner=self._require()
            if operation=="stop":
                self._end_pair()
                return True
            if operation=="status":
                current=getattr(self,"_pair",None)
                if not current or current.until<=time.monotonic() or current.owner!=owner:
                    return {"active":False}
                return {"active":True,"port":current.server_port,"status":current.status,"remaining":current.remaining}
            if (type(hours) is not int or hours not in (1,4,12,24) or operation!="start" or type(all_chats) is not bool or type(turns) is not int
                    or not 0<=turns<=20 or model not in {m["slug"] for m in self.models}
                    or self._chat_store(owner,chat_id) is not self.store):
                raise ChatError("Choose a saved chat, model and 0–20 paired messages.")
            ids=[chat_id]
            if all_chats:
                ids.extend(c["id"] for c in self.store.list(owner) if c["id"]!=chat_id)
            key=code()
            session=Session(self._pair_request,key,owner,ids,model,turns)
            try:
                session.until=time.monotonic()+hours*3600
                notice=(f"Allow your paired device to read the full text of {len(ids)} saved conversation(s) "
                        f"including previous replies, and send up to {turns} chat turns using {model} and ordinary chat context. "
                        "This can spend plan allowance. Any coding task requires separate Mac approval. "
                        "The device can stop tasks it started. "
                        f"Access ends after {hours} hour(s), sign-out, app exit or Stop. Keep this code private.\n\n"
                        f"Use your own SSH tunnel with the same local and remote port {session.server_port}.\n"
                        f"Open http://{session.address} on the other device.\nSession code   {key}\n\n"
                        "Copy the code before continuing. Do not expose this service publicly.")
                if not self._confirm_native("Allow a second screen?",notice) or self.owner!=owner:
                    return False
                self._end_pair()
                session.start()
                self._pair=session
                return {"port":session.server_port}
            finally:
                if getattr(self,"_pair",None) is not session:
                    session.end()
        return self._action(action,allow_during_work=True)

    def _hold_build(self,job,snapshot,note):
        session=getattr(self,"_pair",None)
        if not session or session.owner!=job["owner"] or time.monotonic()>=session.until or session.pending:
            raise ChatError("Pair a device first and resolve any pending approval.")
        session.pending=({"id":uuid.uuid4().hex,"note":note},job,snapshot)
        session.status="Waiting for the paired device"

    def _pair_request(self,session,value):
        from git_workspace import capture_source
        with self.guard:
            if (session is not getattr(self,"_pair",None) or session.owner!=self.owner or
                    time.monotonic()>=session.until or not isinstance(value,dict)):
                raise PermissionError()
            owner=session.owner
            chats=[c for c in self.store.list(owner) if c["id"] in session.ids]
            chat=value["chat"] or session.ids[0]
            if not any(c["id"]==chat for c in chats) or self._chat_store(owner,chat) is not self.store:
                raise PermissionError()
            op=value["op"]
            if op=="send" and set(value)=={"op","chat","text"}:
                body=value["text"]
                if (not isinstance(body,str) or not 1<=len(body.strip())<=8000 or not session.remaining
                        or self._chat_busy(chat) or self._exclusive_busy()):
                    raise ValueError()
                session.remaining-=1
                result=self._start(chat,body,session.model,{"mode":"chat","effort":"auto"},_turn_materials=([],None))
                if result.get("error"):
                    raise ValueError()
                tasks=self.tasks.active(owner,chat)
                if tasks:
                    session.started[chat]=tasks[0].id
            elif op=="stop" and set(value)=={"op","chat","id"}:
                active=self.tasks.active(owner,chat)
                if not active or active[0].id!=value["id"] or session.started.get(chat)!=active[0].id:
                    raise PermissionError()
                session.started.pop(chat)
                self.stop(chat)
            elif op in ("approve","decline") and set(value)=={"op","chat","id"}:
                if not session.pending or value["id"]!=session.pending[0]["id"]:
                    raise ValueError()
                _,job,snapshot=session.pending
                session.pending=None
                session.status="Declined"
                if op=="approve":
                    session.status="Approval expired. Review on Mac."
                    if (self._queued_build or self.execution._require(owner)!=job["grant"]
                            or self.code_workspace._require(owner)!=job["grant"].workspace
                            or capture_source(self.code_workspace,owner)["digest"]!=job["digest"]
                            or session.until<=time.monotonic()):
                        raise ValueError()
                    self._insert_build(job,0)
                    self._queued_build=job
                    threading.Thread(target=self._build_loop,args=(job,snapshot),daemon=True).start()
                    session.status="Build approved. Check results on Mac."
            elif op!="read" or set(value)!={"op","chat"}:
                raise ValueError()
            running=next((r for r in self.tasks.list(owner) if r["chat_id"]==chat
                          and r["id"]==session.started.get(chat)),None)
            return {"task":running,"expires_in":max(0,int(session.until-time.monotonic())),"chats":[{"id":c["id"],"title":c["title"]} for c in chats],"chat":chat,
                    "messages":self.store.messages(owner,chat),"remaining":session.remaining,
                    "pending":session.pending[0] if session.pending else None,"status":session.status}
