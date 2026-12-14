"""Native owner-reviewed controls for an optional independently hosted worker."""
import asyncio
import remote_threads
import json
import threading
import time

from chat import ChatError
from native_secrets import secret_prompt
from remote_client import RemoteClient,worker_endpoint
from remote_worker import RemoteError,validate_job
from remote_poll import RemoteResultImporter


def project_notice(spec):
    scope=spec.get("code",{}).get("project")
    if not scope:
        return ""
    return ("\nThe worker downloads the repository archive and stages all eligible source in the chosen directory "
            "(up to 4,000 files and 64 MB). Listed paths must be new output files within that directory. Code may run in a restricted copy. "
            + ("Stage public npm packages from verified cache entries or registry.npmjs.org using the pinned lockfile. " if scope["packages"] else "")
            + ("Stage pure Python wheels from your worker's private cache using april-wheels.json. Contents will be readable by the coding agent. " if scope.get("wheels") else "")
            + ("Each attempt authorizes the newest commit on this branch, including future code. " if scope["track_branch"] else "")
            + ("Restore proposed edits from the selected prior job. " if scope["previous"] else ""))


class RemoteWorkCapabilitiesMixin:
    def _init_remote_work(self):
        self.remote_work=RemoteClient(self.store,self.connections.backend)
        self.remote_importer = RemoteResultImporter(self.store)
        self._remote_poll_generation = 0
        self._remote_poll_running = False

    def _reset_remote_work(self):
        self._remote_poll_generation = getattr(self, "_remote_poll_generation", 0) + 1
        self._remote_poll_running = False
        if hasattr(self,"remote_work"):self.remote_work.cache.clear()

    def _remote_work_state(self):
        return {"remote_worker":{**self.remote_work.state(self.owner),
                "auto_import":{**self.remote_importer.state(self.owner, self.remote_work), "running":self._remote_poll_running}}}

    def _remote_action(self,fn,allow_during_work=False):
        def action():
            try:return fn()
            except RemoteError as exc:raise ChatError(str(exc)) from None
        return self._action(action,allow_during_work=allow_during_work)

    def connect_remote_worker(self,endpoint):
        def action():
            owner=self._require();url=worker_endpoint(endpoint)
            if not self._confirm_native("Connect your hosted worker?",url+"\n\nThis independently hosted service will receive jobs you submit and store their results. Configure its ChatGPT-plan and read-only provider credentials separately on the server. Its API key stays in this Mac's Keychain. Hosting and plan usage may incur costs. Nothing is deployed by connecting."):
                return False
            if self.owner!=owner:return False
            token=secret_prompt("Worker API key","Enter the API key provisioned for this APRIL account's namespace on "+url)
            if not token or self.owner!=owner:return False
            result = asyncio.run(self.remote_work.connect(owner,url,token))
            self._remote_poll_generation += 1
            self._remote_poll_running = False
            return result
        return self._remote_action(action)

    def disconnect_remote_worker(self):
        def action():
            owner=self._require()
            if not self._confirm_native("Disconnect this worker?","Remove its API key from this Mac. Already submitted remote jobs and schedules continue on the server; pause or cancel them first if desired."):return False
            self.remote_importer.disable(owner)
            self._remote_poll_generation += 1
            self._remote_poll_running = False
            return self.remote_work.disconnect(owner)
        return self._remote_action(action)

    def remote_worker_jobs(self):return self._remote_action(lambda:asyncio.run(self.remote_work.jobs(self._require())),allow_during_work=True)
    def remote_worker_schedules(self):return self._remote_action(lambda:asyncio.run(self.remote_work.schedules(self._require())),allow_during_work=True)
    def remote_worker_health(self):return self._remote_action(lambda:asyncio.run(self.remote_work.health(self._require())),allow_during_work=True)
    def remote_email_receipts(self):return self._remote_action(lambda:asyncio.run(self.remote_work.email_receipts(self._require())),allow_during_work=True)

    def prepare_remote_email_reply(self,receipt_id):
        def action():
            owner=self._require()
            connection=self.remote_work.connection_identity(owner)
            draft=asyncio.run(self.remote_work.prepare_email_reply(owner,receipt_id))
            if self._require()!=owner or self.remote_work.connection_identity(owner)!=connection:
                raise ChatError("The account or worker connection changed. Select the receipt again.")
            return draft
        return self._remote_action(action,allow_during_work=True)

    def prepare_remote_email_action(self, receipt_id, provider, body):
        """Turn an explicitly edited verified receipt into the normal mail review.

        The hosted worker remains read-only. Only the Mac's separately granted
        mail connector can execute the resulting one-use native review.
        """
        def action():
            from reviewed_actions import validate_action
            owner = self._require()
            if provider not in ("gmail", "microsoft"):
                raise ChatError("Choose Gmail or Microsoft with reviewed mail actions enabled.")
            if not isinstance(body, str) or not 1 <= len(body) <= 16000 or not body.strip():
                raise ChatError("Review a nonempty reply of at most 16,000 characters.")
            connection = self.remote_work.connection_identity(owner)
            mail_connection = self._external_action_identity(owner, provider)
            draft = asyncio.run(self.remote_work.prepare_email_reply(owner, receipt_id))
            if (self._require() != owner or self.remote_work.connection_identity(owner) != connection
                    or self._external_action_identity(owner, provider) != mail_connection):
                raise ChatError("The account, mail app or worker connection changed. Select the receipt again.")
            # Email ingestion has no provider mailbox message ID, so this is a
            # new plain-text message, not a fabricated provider thread reply.
            spec = validate_action({"provider": provider, "action": "send_mail", "arguments": {
                "to": [draft["to"]], "subject": draft["subject"][:250], "body": body}})
            chat_id = self.store.create(owner)
            self.store.rename(owner, chat_id, "Email reply review · " + draft["subject"][:120])
            prepared = self.prepare_external_action(spec, chat_id)
            if prepared.get("error") or not isinstance(prepared.get("value"), dict):
                raise ChatError(prepared.get("error") or "The mail action could not be prepared. Nothing was sent.")
            return {**prepared["value"], "chat_id": chat_id, "source_receipt_id": receipt_id,
                "subject_shortened": len(draft["subject"]) > 250, "sent": False,
                "note": "Review the exact recipient, subject and body below. This sends a new plain-text email through your selected local mail connection, without attachments. "
                        "Native confirmation is still required; the server cannot send it. Delivery is not guaranteed by an accepted provider request."}
        return self._remote_action(action)

    def resume_remote_job(self,ident):
        def action():
            owner=self._require()
            connection=self.remote_work.connection_identity(owner)
            plan=asyncio.run(self.remote_work.recovery(owner,ident))
            if self.owner!=owner or self.remote_work.connection_identity(owner)!=connection:
                raise ChatError("The account or worker connection changed.")
            if plan.get("continuation"):
                raise ChatError("This job already has a continuation. Refresh and review that receipt.")
            review={key:plan.get(key) for key in ("id","state","spec","checkpoint","evidence_count","evidence_omitted")}
            if plan.get("evidence_omission_count_known") is False:
                review["evidence_omitted"]="at least "+str(plan.get("evidence_omitted",1))+" (legacy record coverage is unknown)"
            if not self._confirm_native("Continue this incomplete remote job?",
                json.dumps(review,ensure_ascii=False,indent=2)+
                "\n\nA new read-only run uses this saved evidence and the same selected permissions. It consumes plan allowance. No pending call is replayed; the original result remains incomplete."):
                return False
            if self.owner!=owner or self.remote_work.connection_identity(owner)!=connection:
                raise ChatError("The account or worker connection changed.")
            return asyncio.run(self.remote_work.resume(owner,ident,plan["digest"]))
        return self._remote_action(action)

    def unlink_remote_chat(self,chat_id):
        def action():
            owner=self._require()
            with self.store.lock,self.store.db:
                self.store._require(owner,chat_id)
                self.store.db.execute("DELETE FROM remote_thread_links WHERE owner=? AND chat_id=?",(owner,chat_id))
            return True
        return self._remote_action(action)

    def submit_remote_job(self,spec,linked_chat_id=None,reference_id=None):
        def action():
            owner=self._require();checked=validate_job(spec);endpoint=self.remote_work.config(owner)["endpoint"]
            connection=self.remote_work.connection_identity(owner)
            if "reference" in checked:
                raise ChatError("Select a saved file on this Mac for the handoff.")
            if reference_id is not None:
                if not linked_chat_id or not isinstance(reference_id,str) or "dialogue" not in checked:
                    raise ChatError("File excerpts require a linked, ordinary saved conversation.")
                def excerpt():
                    saved=self.store.library_file(owner,reference_id)
                    text=(saved.get("index") or {}).get("text") or (saved.get("part") or {}).get("text")
                    if not isinstance(text,str) or not text[:4000].strip():
                        raise ChatError("Choose a saved file with readable text.")
                    return {"name":saved["name"],"text":text[:4000].strip()}
                checked=validate_job(checked|{"reference":excerpt()})
            notice=("The server reads the selected GitHub paths at the pinned commit and sends their text "
                    "to the selected model using plan allowance. Only a draft returns. No command or write runs."
                    if "code" in checked else "The server runs with its configured credentials and plan allowance even when this Mac is asleep.")
            if "dialogue" in checked:
                notice=("Send these exact plain-text exchanges and the new request to your worker and paired devices. "
                        "They remain in hosted job receipts. No original files or app permissions transfer. Uses worker plan allowance.")
                if reference_id is not None:
                    notice+=(" The saved file name and text excerpt shown here are included in this request and subsequent "
                             "phone replies. Each receipt stores its own copy, even after unlinking or deleting the file.")
            linked=None
            if linked_chat_id is not None:
                if not isinstance(linked_chat_id,str) or self._chat_store(owner,linked_chat_id) is not self.store:
                    raise ChatError("Only saved conversations can be linked.")
                linked=remote_threads.prepare(self.store,owner,linked_chat_id,checked)
                notice+=(" Append the completed response and future paired-device replies to this chat on import. "
                         "Automatic import follows your worker settings. Concurrent edits create separate copies. "
                         "Later Mac messages stay local until you share them again. Unlink to stop appending.")
            if "check" in checked.get("code",{}):
                session=checked.get("session")
                limit=(f"{session['attempts']} restricted Codex turns within {session['minutes']} minutes"
                       if session else "two restricted Codex turns")
                notice=("Use server plan allowance for up to "+limit+" on a disposable copy of these GitHub paths. "
                        "Builds and tests may run in that copy. No external writes, network from commands, publication or extra approvals. "
                        "Only proposed changes to selected paths can return. Inspect the check receipts and verify the final patch.")
                if session:
                    notice+=" The worker will keep bounded command output and a diff excerpt in the job evidence."
                    if session["phone"]:
                        notice+=(" Share these instructions, check output and changes with the device key holder. "
                                 "They have 24 hours to start this approved task once or cancel it. No automatic start.")
                        if session.get("followups"):
                            count=session["followups"]
                            runs="run" if count==1 else "runs"
                            notice+=(f" They may also give new instructions for {count} further project {runs}, each within "
                                f"24 hours of the previous completion. Each uses the same model, commit, scope and check. "
                                f"The whole chain allows up to {(count+1)*session['attempts']} coding turns "
                                f"and {(count+1)*session['minutes']} minutes of execution. GitHub publication needs a separate Mac review.")
            if not self._confirm_native("Submit this read-only remote job?",endpoint+"\n\n"+json.dumps(checked,ensure_ascii=False,indent=2)+"\n\n"+notice+project_notice(checked)):return False
            if self.owner!=owner or connection!=self.remote_work.connection_identity(owner):
                raise ChatError("The account or worker changed. Review the task again.")
            if reference_id is not None and excerpt()!=checked["reference"]:
                raise ChatError("The file excerpt changed. Review the latest copy.")
            if "project" in checked.get("code",{}):
                self._environment_table()
            result=asyncio.run(self.remote_work.submit(owner,checked,**({"linked":linked} if linked else {})))
            if "project" in checked.get("code",{}):
                with self.store.lock,self.store.db:
                    self.store.db.execute("""UPDATE worker_environments SET pending=?
                        WHERE owner=? AND worker=? AND config=?""",
                        (result["id"],owner,connection,json.dumps(self._environment_config(checked["code"]))))
            return result
        return self._remote_action(action)

    def submit_remote_schedule(self,spec,first_run,interval_seconds):
        def action():
            owner=self._require();checked=validate_job(spec);schedule={"first_run":first_run,"interval_seconds":interval_seconds}
            endpoint=self.remote_work.config(owner)["endpoint"]
            connection=self.remote_work.connection_identity(owner)
            watch=checked.get("watch")
            notice=("Stop after "+str(watch["limit"])+" attempts or the reviewed condition. "+
                    (f"Include up to 4,000 characters across the previous {watch['history']} completed results on each check. "
                     if "history" in watch else "Include up to 4,000 characters of the previous completed result on each check. " if watch["carry"] else "")
                    if watch else "This repeats on the server until paused. ")
            if watch and watch.get("adaptive"):
                notice+=("The worker can stop or wait 1, 2, 4 or 8 times the interval after each completed check. "
                         "A selected authenticated trigger may advance a later check to the minimum interval. ")
            if "code" in checked:
                if not watch or type(interval_seconds) is not int or interval_seconds<900:
                    raise ChatError("Choose a finite isolated check every 15 minutes or more.")
                notice+=( "Each run uses up to two restricted Codex turns and can execute code in a disposable copy of the "
                    "same pinned files. No command network, publication or extra approvals. A patch or unconfirmed check ends the schedule. ")
            if watch and watch.get("extended"):
                if type(interval_seconds) is not int or not 900<=interval_seconds<=86400:
                    raise ChatError("Choose an interval between 15 minutes and one day.")
                if not self._confirm_native("Approve extended background work?",
                    f"Allow up to {watch['limit']} attempts on {endpoint}, beyond the ordinary limit of 20 adaptive checks. "
                    f"Each can consume plan allowance and read selected sources while this Mac sleeps. "
                    f"The minimum wait is {interval_seconds/60:g} minutes. Review exact permissions next."):
                    return False
                if self.owner!=owner or connection!=self.remote_work.connection_identity(owner):
                    raise ChatError("The account or worker changed. Review the schedule again.")
            if not self._confirm_native("Schedule this read-only remote job?",endpoint+"\n\n"+json.dumps({"job":checked,**schedule},ensure_ascii=False,indent=2)+"\n\n"+notice+project_notice(checked)+"Each run uses the server account's plan allowance. Failed or interrupted runs pause the schedule."):return False
            if self.owner!=owner or connection!=self.remote_work.connection_identity(owner):
                raise ChatError("The account or worker changed. Review the schedule again.")
            return asyncio.run(self.remote_work.submit(owner,checked,schedule=schedule))
        return self._remote_action(action)

    def set_remote_schedule(self,ident,enabled):
        def action():
            owner=self._require()
            if type(enabled) is not bool:raise ChatError("Choose whether the remote schedule is enabled.")
            if not self._confirm_native("Change remote schedule?",("Enable" if enabled else "Pause")+" schedule "+str(ident)+" on the connected worker?"):return False
            return asyncio.run(self.remote_work.change_schedule(owner,ident,enabled))
        return self._remote_action(action)

    def cancel_remote_job(self,ident):
        def action():
            owner=self._require()
            if not self._confirm_native("Cancel remote job?","Cancel job "+str(ident)+"? Completed results remain available."):return False
            return asyncio.run(self.remote_work.cancel(owner,ident))
        return self._remote_action(action)

    def remove_remote_job(self,ident):
        def action():
            owner=self._require()
            if not self._confirm_native("Remove remote job receipt?","Delete completed job "+str(ident)+" and its result from the connected worker? Any conversation already imported into APRIL remains. Minimal delivery and continuation identifiers remain on the server to prevent duplicate runs."):return False
            return asyncio.run(self.remote_work.remove(owner,ident))
        return self._remote_action(action)

    def remove_remote_schedule(self,ident):
        def action():
            owner=self._require()
            if not self._confirm_native("Remove remote schedule?","Remove schedule "+str(ident)+" and stop future runs? Jobs already queued or running keep their separate cancellation controls."):return False
            return asyncio.run(self.remote_work.remove_schedule(owner,ident))
        return self._remote_action(action)

    def remote_pull_draft(self, ident):
        def action():
            import re
            if not isinstance(ident,str) or not re.fullmatch("[a-f0-9]{32}",ident):
                raise RemoteError("Select a review job.")
            owner=self._require()
            generation=self._remote_poll_generation
            job=asyncio.run(self.remote_work.request(owner,"GET","/v1/jobs/"+ident))
            target=job.get("review_target")
            if (job.get("source")!="event" or job.get("state")!="completed" or job.get("id")!=ident
                or not isinstance(target,dict) or set(target)!={"repository","number","head_sha"}
                or not isinstance(job.get("result"),str) or self._require()!=owner or generation!=self._remote_poll_generation):
                raise RemoteError("This job has no completed review for the current worker.")
            from reviewed_actions import validate_action
            return validate_action({"provider":"github","action":"submit_review","arguments":{
                **target,"event":"COMMENT","body":job["result"][:12000]}})
        return self._remote_action(action)

    def import_remote_result(self,ident):
        def action():
            owner = self._require(); generation = self._remote_poll_generation
            def check():
                if self.owner != owner or self._remote_poll_generation != generation:
                    raise RemoteError("The account or worker connection changed.")
            value=asyncio.run(self.remote_work.import_result(owner, ident, ensure_current=check, commit_lock=self.guard))
            if value.get("imported"):
                self._remote_completion(owner,value)
            return value
        return self._remote_action(action,allow_during_work=True)

    def configure_remote_result_import(self, enabled, interval_seconds=300):
        def action():
            owner = self._require()
            if type(enabled) is not bool or type(interval_seconds) is not int or not 60 <= interval_seconds <= 3600:
                raise ChatError("Choose an interval between one minute and one hour.")
            if enabled:
                endpoint = self.remote_work.config(owner)["endpoint"]
                if not self._confirm_native("Collect completed remote results automatically?",
                        endpoint + "\n\nWhile APRIL is open and this account is signed in, check up to 1,000 jobs every "
                        + str(interval_seconds) + " seconds and import up to five completed results per check. "
                        "Linked device replies append to unchanged chats. Other results create local conversations for this account. Failed or partial results still need manual review. "
                        "This does not submit new jobs, retry remote work or upload credentials. The existing worker API key authorizes only these reads."):
                    return False
            self._remote_poll_generation += 1
            self._remote_poll_running = False
            return self.remote_importer.configure(owner, self.remote_work, enabled, interval_seconds)
        return self._remote_action(action)

    def check_remote_results_now(self):
        return self._remote_action(lambda:self._tick_remote_imports(force=True),allow_during_work=True)

    def _remote_completion(self, owner, value):
        if not hasattr(self,"_record_completion") or not value.get("chat_id"):
            return
        try:
            status={"completed":"complete","failed":"failed","interrupted":"stopped","cancelled":"stopped","paused":"paused"}.get(value.get("state"),"failed")
            self._record_completion(owner,"remote:"+value["chat_id"],"remote",status,value["chat_id"])
        except Exception:
            pass  # Completion delivery never changes the imported result.

    def _tick_remote_imports(self, force=False):
        """Start at most one bounded poll; never hold the UI guard over network."""
        with self.guard:
            if not self.owner or self._remote_poll_running or self._exclusive_busy():
                return False
            owner, generation = self.owner, self._remote_poll_generation
            value = self.remote_importer.state(owner, self.remote_work)
            if not value["enabled"] or not force and time.time() < value.get("next_check", 0):
                return False
            self._remote_poll_running = True
        def check():
            if self.owner != owner or self._remote_poll_generation != generation:
                raise RemoteError("Automatic result collection stopped because the account or connection changed.")
        def run():
            try:
                asyncio.run(self.remote_importer.poll(owner, self.remote_work, check, commit_lock=self.guard,
                    on_import=lambda value:self._remote_completion(owner,value)))
            except Exception:
                # Token/provider content is intentionally not logged. A changed
                # account, stopped grant or closed database owns no late result.
                with self.guard:
                    if self.owner == owner and self._remote_poll_generation == generation:
                        try:self.remote_importer.record_failure(owner, self.remote_work)
                        except Exception:pass
            finally:
                with self.guard:
                    if self._remote_poll_generation == generation:
                        self._remote_poll_running = False
        try:
            threading.Thread(target=run, daemon=True, name="april-remote-result-check").start()
        except Exception:
            with self.guard:
                if self._remote_poll_generation == generation:
                    self._remote_poll_running = False
            return False
        return True

    def _environment_table(self):
        with self.store.lock,self.store.db:
            self.store.db.execute("""CREATE TABLE IF NOT EXISTS worker_environments(
                owner TEXT,worker TEXT,name TEXT,config TEXT,pending TEXT,completed TEXT,
                PRIMARY KEY(owner,worker,name))""")

    def worker_environment(self,operation,name="",code=None):
        def action():
            import re
            from remote_coding import validate_target
            owner=self._require()
            worker=self.remote_work.connection_identity(owner)
            if operation not in ("list","hostList") and (not isinstance(name,str) or not re.fullmatch(r"[\w .-]{1,60}",name) or not name.strip()):
                raise ChatError("Give this environment a short name.")
            if operation=="endPhone":
                if not re.fullmatch("[a-f0-9]{32}",name):
                    raise ChatError("Choose a project receipt.")
                if not self._confirm_native("End remaining phone runs?",self.remote_work.config(owner)["endpoint"]+
                        "\nJob "+name+"\nKeep the completed proposal. Block additional project requests from this job. "
                        "This does not cancel queued work or revoke other device access."):
                    return False
                if owner!=self.owner or worker!=self.remote_work.connection_identity(owner):
                    raise ChatError("The account or worker changed. Refresh the job list.")
                result=asyncio.run(self.remote_work.request(owner,"POST","/v1/jobs/"+name+"/end-phone",{}))
                if result.get("ended") is not True or result.get("id")!=name:
                    raise ChatError("Ending phone runs was not confirmed. Refresh the job list.")
                return True
            if operation=="inspect":
                if not re.fullmatch("[a-f0-9]{32}",name):
                    raise ChatError("Choose a project receipt.")
                row=asyncio.run(self.remote_work.request(owner,"GET","/v1/jobs/"+name))
                if owner!=self.owner or worker!=self.remote_work.connection_identity(owner) or row.get("id")!=name:
                    raise ChatError("The worker or account changed. Refresh the job list.")
                job=validate_job(row.get("spec"))
                if "project" not in job.get("code",{}) or "watch" in job:
                    raise ChatError("Choose a one-time project receipt.")
                evidence=row.get("evidence",[])
                if not isinstance(evidence,list) or len(evidence)>100:
                    raise ChatError("This worker returned an invalid receipt.")
                events=[e["result"] for e in evidence if isinstance(e,dict) and e.get("namespace")=="worker"
                        and e.get("tool") in ("project_progress","isolated_check") and isinstance(e.get("result"),dict)]
                result={"events":events,"omitted":bool(row.get("evidence_omitted"))}
                if row.get("state")=="completed":
                    result["code"]={**job["code"],"project":{**job["code"]["project"],"previous":name}}
                return result
            if operation in ("hostList","hostLoad","hostSave","hostRemove"):
                from worker_environments import validate
                config=self.remote_work.config(owner)
                payload=None
                detail="Read the pinned setups for this worker account."
                if operation=="hostSave":
                    payload={"name":name,"code":validate(code)}
                    detail="Save a reusable setup · "+name+"\n"+json.dumps(payload["code"],ensure_ascii=False)
                if operation=="hostRemove":
                    payload={"name":name,"code":None}
                    detail="Remove the saved setup · "+name+". Existing jobs and verified package cache entries are retained."
                if not self._confirm_native("Worker environments",config["endpoint"]+"\n"+detail+"\nNo build is started."):
                    return False
                if owner!=self.owner or worker!=self.remote_work.connection_identity(owner):
                    raise ChatError("Worker connection changed.")
                response=asyncio.run(self.remote_work.request(owner,"POST" if payload else "GET","/v1/environments",payload))
                entries=response.get("setups")
                if (owner!=self.owner or worker!=self.remote_work.connection_identity(owner) or
                        not isinstance(entries,list) or len(entries)>30 or any(not isinstance(i,dict)
                        or not isinstance(i.get("name"),str) or not re.fullmatch(r"[\w .-]{1,60}",i["name"]) for i in entries)):
                    raise ChatError("Check the hosted configurations.")
                if operation=="hostLoad":
                    match=next((r for r in entries if r["name"]==name),None)
                    if not match:
                        raise ChatError("Refresh the saved setups on this worker.")
                    return {"code":validate(match.get("code")),"pending":False}
                return [r["name"] for r in entries]
            self._environment_table()
            db=self.store.db
            args=(owner,worker,name)
            where=" WHERE owner=? AND worker=? AND name=?"
            with self.store.lock:
                row=db.execute("SELECT * FROM worker_environments"+where,args).fetchone()
            if operation=="load" and row:
                saved=json.loads(row["config"])
                prior=row["completed"]
                pending=row["pending"]
                if pending:
                    if not self._confirm_native("Check the previous worker job?",
                            f"{name} · {pending}\nRead its job record to check whether it can be continued."):
                        return False
                    latest=asyncio.run(self.remote_work.request(owner,"GET","/v1/jobs/"+pending))
                    target=latest.get("spec",{}).get("code",{})
                    if (self.owner!=owner or worker!=self.remote_work.connection_identity(owner)
                            or latest.get("id")!=pending or self._environment_config(target)!=saved):
                        raise ChatError("Worker or job scope changed. Check the previous task.")
                    if latest.get("state")=="completed":
                        prior=pending
                        with self.store.lock,db:
                            db.execute("UPDATE worker_environments SET completed=?,pending=''"+where+" AND pending=?",
                                       (prior,*args,pending))
                        pending=""
                saved["project"]["previous"]=prior
                return {"code":saved,"pending":bool(pending)}
            if operation=="save":
                checked=validate_target(code)
                if "project" not in checked or checked["project"]["track_branch"]:
                    raise ChatError("Select a pinned project and an isolated check first.")
                config=self._environment_config(checked)
                if row and not self._confirm_native("Replace environment?",name+"\nThis resets the local continuation link."):
                    return False
                with self.store.lock,db:
                    db.execute("INSERT OR REPLACE INTO worker_environments VALUES(?,?,?,?,?,?)",
                               (*args,json.dumps(config),"",""))
            elif operation=="remove" and row:
                if not self._confirm_native("Remove local environment?",name+"\nRemote jobs stay on the worker."):
                    return False
                with self.store.lock,db:
                    db.execute("DELETE FROM worker_environments"+where,args)
            elif operation!="list":
                raise ChatError("Refresh your saved environments.")
            with self.store.lock:
                return [r[0] for r in db.execute("SELECT name FROM worker_environments WHERE owner=? AND worker=? ORDER BY name",
                                                (owner,worker))]
        return self._remote_action(action)

    @staticmethod
    def _environment_config(code):
        return {**code,"project":{**code["project"],"previous":""}}
