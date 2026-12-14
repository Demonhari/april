"""Opt-in activity log. Record short categories, never AX values or window titles."""
from collections import Counter
import re
import time
import uuid
import threading
from work_observation import microphone_in_use, remember_flow, sample_clicks, summary

from chat import ChatError


def foreground():
    try:
        from AppKit import NSWorkspace
        return str(NSWorkspace.sharedWorkspace().frontmostApplication().localizedName() or "")
    except Exception:
        return ""


def patterns(rows):
    pairs=Counter()
    for a,b in zip(rows,rows[1:]):
        if a["session"]==b["session"] and 0<=b["at"]-a["at"]<=900 and a["step"]!=b["step"]:
            pairs[(a["step"],b["step"])]+=1
    return [" → ".join(pair)+f" ({n} times)" for pair,n in pairs.most_common(5) if n>=2]


class ActivityMixin:
    def _activity_event(self,owner,chat,step):
        state=getattr(self,"_activity",None)
        if not state or (owner,chat)!=(state["owner"],state["chat"]):
            return
        if time.monotonic()>=state["until"] or time.monotonic()-state["beat"]>30:
            self._activity=None
            return
        with self.store.lock,self.store.db:
            self.store.db.execute("INSERT INTO activity_events(owner,session,at,step) VALUES(?,?,?,?)",
                                  (owner,state["session"],time.time(),step))
            self.store.db.execute("""DELETE FROM activity_events WHERE owner=? AND id NOT IN
                (SELECT id FROM activity_events WHERE owner=? ORDER BY id DESC LIMIT 1000)""",(owner,owner))

    def _observed_action(self,owner,chat,desktop,receipt,name,args):
        if receipt.get("action_receipt",{}).get("outcome")!="applied":
            return
        with self.guard:
            state=getattr(self,"_activity",None)
            if not state or desktop is not self.desktop or state["chat"]!=chat:
                return
            app=desktop.status().get("application","")
            if app not in state["apps"]:
                return
            verb={"select_window":"Select the window","set_text":"Enter the reviewed text",
                  "act":"Use the reviewed control"}.get(name)
            if name=="act" and args.get("action") in ("press","increment","decrement","show_menu","confirm"):
                verb=args["action"].replace("_"," ").capitalize()+" the reviewed control"
            if verb:
                self._activity_event(owner,chat,verb+" in "+app)

    def activity_log(self,chat_id,op="list",value="",detailed=False,remember=False):
        def action():
            owner=self._require()
            if op=="stop":
                previous=getattr(self,"_activity",None)
                self._activity=None
                if (previous and previous.get("remember") and (owner,chat_id)==(previous["owner"],previous["chat"])
                        and self._chat_store(owner,chat_id) is self.store):
                    remember_flow(self.store,owner,previous)
                return True
            if self._chat_store(owner,chat_id) is not self.store:
                raise ChatError("Choose an ordinary saved chat.")
            with self.store.lock,self.store.db:
                self.store.db.execute("""CREATE TABLE IF NOT EXISTS activity_events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,owner TEXT NOT NULL,session TEXT NOT NULL,
                    at REAL NOT NULL,step TEXT NOT NULL)""")
            if op=="start":
                if (not isinstance(value,str) or len(value)>500 or not value.strip()
                        or any(not re.fullmatch(r"[\w +.()\-]{1,65}",p.strip()) for p in value.split(","))):
                    raise ChatError("List exact app names separated by commas.")
                apps=sorted(set(p.strip() for p in value.split(",")))
                if type(detailed) is not bool or type(remember) is not bool:
                    raise ChatError("Check the recording options.")
                detail=("\nSample left-click counts and nearby button roles and common command labels in supported editor apps using Accessibility. Clicks are estimates." if detailed else "")
                memory=("\nOn explicit Stop, remember the last 15 selected app switches (minimum 3) for seven days. Memory can be used in chats and is managed separately." if remember else "")
                if not self._confirm_native("Record a local workflow?",
                        ", ".join(apps)+"\n\nFor up to eight hours in this conversation, check the frontmost app every five seconds. "
                        "Keep selected app switches, categories of completed APRIL desktop actions and your manual steps. "
                        "No screen contents, typing or window titles. Keep up to 1,000 entries locally until cleared. "
                        "Selecting another conversation stops collection."+detail+memory) or self.owner!=owner:
                    return False
                now=time.monotonic()
                self._activity={"owner":owner,"chat":chat_id,"session":uuid.uuid4().hex,"apps":apps,
                                "until":now+28800,"beat":now,"last":"","remember":remember,"path":[],"call":False}
                if detailed:
                    threading.Thread(target=sample_clicks,args=(self,self._activity),daemon=True).start()
            state=getattr(self,"_activity",None)
            if state and ((owner,chat_id)!=(state["owner"],state["chat"]) or
                          time.monotonic()>=min(state["until"],state["beat"]+30)):
                self._activity=state=None
            meeting=call=False
            if op=="tick":
                if state:
                    state["beat"]=time.monotonic()
                    visible=foreground()
                    app=visible if visible in state["apps"] else ""
                    is_meeting=app.casefold() in {"zoom.us","zoom workplace","zoom","microsoft teams","facetime","webex"}
                    running=is_meeting and microphone_in_use() is True
                    call=running and not state["call"]
                    state["call"]=running
                    if app and app!=state["last"]:
                        state["path"]=(state["path"]+[app])[-15:]
                        self._activity_event(owner,chat_id,"Switch to "+app)
                        meeting=is_meeting
                    state["last"]=app
                return {"active":bool(state),"meeting":meeting,"call":call}
            if op=="note":
                if not state or not isinstance(value,str) or not 1<=len(value.strip())<=300 or not value.isprintable():
                    raise ChatError("Record an activity and enter one short step.")
                self._activity_event(owner,chat_id,value.strip())
            elif op=="clear":
                if not self._confirm_native("Clear activity?","Remove all your local workflow steps and stop recording. Saved skills remain."):
                    return False
                self._activity=None
                with self.store.lock,self.store.db:
                    self.store.db.execute("DELETE FROM activity_events WHERE owner=?",(owner,))
                return {"active":False,"steps":[],"patterns":[]}
            elif op not in ("start","list"):
                raise ChatError("Unsupported timeline action.")
            with self.store.lock:
                steps=[dict(r) for r in self.store.db.execute("SELECT * FROM activity_events WHERE owner=? ORDER BY id",(owner,))]
            return {"active":bool(state),"steps":[{k:r[k] for k in ("at","step","session")} for r in steps],
                    "patterns":patterns(steps),"summary":summary(steps),"sampling":bool(state and state.get("sampling"))}
        return self._action(action,allow_during_work=True)

    def workflow_skill(self,chat_id,title,steps):
        def action():
            owner=self._require()
            if (self._chat_store(owner,chat_id) is not self.store or not isinstance(title,str)
                    or not 1<=len(title.strip())<=100 or not isinstance(steps,str) or not 1<=len(steps.strip())<=20000):
                raise ChatError("Choose a short title and review the demonstrated steps.")
            body=("Walk through these demonstrated steps. Ask for missing inputs and inspect each current target. "
                  "Request fresh app access and confirm actions. Stop on ambiguity or an uncertain outcome.\n\n"+steps)
            if not self._confirm_native("Save this reusable skill?",title+"\n\n"+body) or owner!=self.owner:
                return False
            return self.skills.save(owner,title.strip(),body)
        return self._action(action)
