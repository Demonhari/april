"""Session-only scheduling grants with durable, owner-scoped outcomes."""
import asyncio
import json
import threading
import time
import uuid

from chat import ChatError
from git_workspace import capture_source
from isolated_checks import CHECKS, patch_text, read_snapshot, run_copy
from work_engine import _redact_text


class BuildMixin:
    def _init_builds(self):
        self._queued_build=None
        with self.store.lock,self.store.db:
            self.store.db.execute("""CREATE TABLE IF NOT EXISTS build_results(
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, created REAL NOT NULL,
                source TEXT NOT NULL, label TEXT NOT NULL, state TEXT NOT NULL,
                report TEXT NOT NULL, patch TEXT NOT NULL)""")

    def _stop_build(self):
        job=getattr(self,"_queued_build",None)
        if job:
            job["stop"].set()
            if job.get("task") and not job["loop"].is_closed():
                try:
                    job["loop"].call_soon_threadsafe(job["task"].cancel)
                except RuntimeError:
                    pass
            self._queued_build=None
            with self.store.lock,self.store.db:
                self.store.db.execute("UPDATE build_results SET state='stopped' WHERE id=? AND owner=? AND state IN ('waiting','running')",
                                      (job["id"],job["owner"]))

    def cancel_build(self):
        def action():
            owner=self._require()
            session=getattr(self,"_pair",None)
            removed=False
            if session and session.owner==owner and session.pending:
                session.pending=None
                session.status="Cancelled on Mac"
                removed=True
            if self._queued_build and self._queued_build["owner"]==owner:
                self._stop_build()
                removed=True
            return removed
        return self._action(action,allow_during_work=True)

    def build_receipts(self,ident=None):
        def action():
            owner=self._require()
            def present(row):
                result=dict(row)
                active=self._queued_build
                if result["state"] in ("waiting","running") and (not active or result["id"]!=active["id"]):
                    result["state"]="interrupted"
                return result
            with self.store.lock:
                if ident is None:
                    return [present(r) for r in self.store.db.execute(
                        "SELECT id,label,state,source,created FROM build_results WHERE owner=? ORDER BY created DESC LIMIT 30",(owner,))]
                row=self.store.db.execute("SELECT * FROM build_results WHERE id=? AND owner=?",(ident,owner)).fetchone()
                if not row:
                    raise ChatError("That build receipt is unavailable.")
                return present(row)
        return self._action(action,allow_during_work=True)

    def schedule_build(self,request,model,check,delay,interval,count,paired=False):
        def action():
            owner=self._require()
            if type(paired) is not bool or paired and (delay!=0 or count!=1):
                raise ChatError("Device review requires a single immediate run.")
            if self._queued_build:
                raise ChatError("Stop the current isolated schedule first.")
            if (not isinstance(request,str) or not 1<=len(request.strip())<=8000 or check not in CHECKS
                or model not in {m["slug"] for m in self.models} or any(type(x) is not int for x in (delay,interval,count))
                or not 0<=delay<=1440 or not 15<=interval<=1440 or not 1<=count<=32):
                raise ChatError("Choose a task, model, check, delay of 0–1440 minutes, interval of 15–1440 minutes and 1–32 runs.")
            grant=self.execution._require(owner)
            if grant.workspace!=self.code_workspace._require(owner):
                raise ChatError("Enable Local work and Coding workspace for the same folder.")
            source=capture_source(self.code_workspace,owner)
            snapshot=read_snapshot(self.code_workspace,owner,source)
            note=(f"{request}\n\n{grant.workspace}\n{model} · {check}\n{len(snapshot)} files · {source['bytes']} bytes\n"
                  f"SHA-256 {source['digest']}\nStart in {delay} min. Up to {count} runs every {interval} min, "
                  "while signed in with this Mac awake and APRIL open. Each uses the same approved files including "
                  "eligible local edits, in a fresh disposable copy. Up to two restricted Codex turns and 15 minutes per run. "
                  "Code, including tests, may run. No command network, extra permissions or publication. "
                  "Check for sensitive data before sending. Stops on source change, error or unconfirmed check. "
                  "Patches cover existing selected files only.\n\n"+source["scope_note"])
            if paired:
                note+="\n\nShare this task, path and source digest with the paired device. Run once only if it confirms."
            if not self._confirm_native("Authorize isolated coding schedule?",note):
                return False
            if owner!=self.owner or self.execution._require(owner)!=grant:
                raise ChatError("Workspace grant changed during review.")
            job={"owner":owner,"grant":grant,"request":request,"check":check,"model":model,
                 "digest":source["digest"],"stop":threading.Event(),"interval":interval,"remaining":count}
            if paired:
                self._hold_build(job,snapshot,note)
                return True
            self._insert_build(job,delay)
            self._queued_build=job
            threading.Thread(target=self._build_loop,args=(job,snapshot),daemon=True).start()
            return True
        return self._action(action)

    def _insert_build(self,job,delay):
        job["id"]=uuid.uuid4().hex
        job["due"]=time.time()+60*delay
        with self.store.lock,self.store.db:
            self.store.db.execute("INSERT INTO build_results VALUES(?,?,?,?,?,?,?,?)",
                (job["id"],job["owner"],time.time(),job["digest"],job["check"],"waiting",
                 "Next run: "+time.strftime("%Y-%m-%d %H:%M %Z",time.localtime(job["due"]))+"\n"+job["request"],""))

    def _build_loop(self,job,snapshot):
        owner=job["owner"]
        def valid():
            if (job is not self._queued_build or owner!=self.owner or job["stop"].is_set()
                    or self.execution._require(owner)!=job["grant"]
                    or self.code_workspace._require(owner)!=job["grant"].workspace):
                raise ChatError("The schedule expired.")
            return True

        async def token():
            with self.guard:
                valid()
            value=await self.account.access_token()
            with self.guard:
                valid()
            return value

        async def run():
            with self.guard:
                valid()
                job.update(loop=asyncio.get_running_loop(),task=asyncio.current_task())
            async with asyncio.timeout(900):
                return await run_copy(owner,job["model"],job["request"],job["check"],snapshot,token,
                                      lambda _:valid(),executable=job["grant"].executable)
        try:
            while not job["stop"].wait(max(0,job["due"]-time.time())):
                patch=""
                try:
                    with self.guard:
                        valid()
                        if capture_source(self.code_workspace,owner)["digest"]!=job["digest"]:
                            raise ChatError("Source changed.")
                        with self.store.lock,self.store.db:
                            self.store.db.execute("UPDATE build_results SET state='running' WHERE id=? AND owner=?",
                                                  (job["id"],owner))
                    result=asyncio.run(run())
                    files=result.pop("files")
                    patch=patch_text(snapshot,files)
                    if _redact_text(patch)!=patch:
                        raise ChatError("Patch needs redaction.")
                    state="observed zero exit" if result["observed_zero_exit"] else "unverified"
                    report=json.dumps(result,ensure_ascii=False,indent=2)
                except (Exception,asyncio.CancelledError):
                    state,report,patch="stopped","Check the source, runtime, permissions, time limit and account before rescheduling.",""
                with self.guard:
                    if job is not self._queued_build or owner!=self.owner:
                        return
                    job.pop("task",None)
                    with self.store.lock,self.store.db:
                        self.store.db.execute("UPDATE build_results SET state=?,report=?,patch=? WHERE owner=? AND id=?",
                            (state,report,patch,owner,job["id"]))
                    job["remaining"]-=1
                    if not job["remaining"] or state!="observed zero exit" or patch:
                        break
                    self._insert_build(job,job["interval"])
        finally:
            with self.guard:
                if job is self._queued_build:
                    self._queued_build=None
