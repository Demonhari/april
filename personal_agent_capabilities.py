"""Native bridge for persistent, local responsibility reviews and queued work."""
from chat import ChatError
from personal_agent import PersonalAgent
from daily_briefing_capabilities import DailyBriefingCapabilitiesMixin
import json
import time


class PersonalAgentCapabilitiesMixin(DailyBriefingCapabilitiesMixin):
    def _responsibility_summary(self):
        if not self.owner:
            return {"total": 0, "due": 0}
        self._personal_agent_store()
        with self.store.lock:
            row = self.store.db.execute("""SELECT COUNT(*) AS total,
                COALESCE(SUM(state='active' AND next_review<=?),0) AS due
                FROM responsibilities WHERE owner=?""", (time.time(), self.owner)).fetchone()
            return dict(row)

    def _personal_agent_store(self):
        value = getattr(self, "_personal_agent", None)
        if value is None:
            value = self._personal_agent = PersonalAgent(self.store)
        return value

    def personal_agent_state(self):
        def action():
            from responsibility_monitors import ResponsibilityMonitors
            owner = self._require()
            monitors = ResponsibilityMonitors(self.store)
            value = self._personal_agent_store().state(owner)
            for row in value["items"]:
                timer=getattr(self,"_checkins",{}).get((owner,row["id"],row["revision"]))
                row["timed_checks"]={k:timer[k] for k in ("remaining","due","last","phase","team") if k in timer} if timer else None
                row["monitors"] = monitors.status(owner, row["id"])
                row["runs_remaining"] = getattr(self,"_follow_permissions",{}).get((owner,row["id"],row["revision"]),(None,0))[1]
                row["run_next"] = (owner,row["id"],row["revision"]) in getattr(self,"_follow_permissions",{})
            return value
        return self._action(action, allow_during_work=True)

    def responsibility_timer(self,ident,revision,digest,model,minutes,count):
        def action():
            owner=self._require()
            if type(revision) is not int or not isinstance(ident,str) or type(count) is not int:
                raise ChatError("Review this responsibility first.")
            key=(owner,ident,revision)
            if not hasattr(self,"_checkins"):
                self._checkins={}
            if count==0:
                self._checkins.pop(key,None)
                return True
            if (type(minutes) is not int or minutes not in (0,15,60,240,1440) or not 1<=count<=20
                    or model not in {m["slug"] for m in self.models}):
                raise ChatError("Choose a model and 1–20 check-ins.")
            agent=self._personal_agent_store()
            plan=agent.prepare(owner,ident,revision,digest)
            notice=(f"Run up to {count} adaptive cycles with {model}. Each uses 2 parallel analysis chats and one synthesis, "
                    f"up to {count*3} chats. Begin at the next check. A completed synthesis can stop or choose 15 minutes to 24 hours until the next cycle. "
                    if not minutes else f"Start {count} independent Work chats with {model}, every {minutes} minutes, even without changes. ")
            if not self._confirm_native("Schedule proactive check-ins?", notice+
                    "Uses plan allowance, ordinary chat context and then-current linked evidence. No connected apps, "
                    "execution or composer attachments. Requires this session and an awake Mac. Missed intervals "
                    "are coalesced. Changing this objective ends permission.\n\n"+plan["prompt"]):
                return False
            if owner!=self.owner or agent.prepare(owner,ident,revision,digest)!=plan:
                raise ChatError("Review the changed objective.")
            self._checkins[key]={"remaining":count,"model":model,"interval":minutes*60,
                                 "due":time.time()+minutes*60,"last":""}
            return True
        return self._action(action,allow_during_work=True)

    def _tick_checkins(self):
        now=time.time()
        for key,timer in list(self._checkins.items()):
            owner,ident,revision=key
            if owner!=self.owner:
                self._checkins.pop(key,None)
                continue
            if timer["due"]>now or not timer["remaining"]:
                continue
            if timer["last"] and self._chat_busy(timer["last"]):
                continue
            if timer["interval"]:
                self._checkins.pop(key)
            agent=self._personal_agent_store()
            row=agent.detail(owner,ident)
            if row["revision"]!=revision or row["state"]!="active" or timer["model"] not in {m["slug"] for m in self.models}:
                self._checkins.pop(key,None)
                continue
            prompt=agent.prepare(owner,ident,revision,row["review_digest"])["prompt"]
            if not timer["interval"]:
                from adaptive_checks import advance
                try:
                    if advance(self,key,timer,row,prompt):
                        return True
                except Exception:
                    self._checkins.pop(key,None)
                    self.error="Adaptive checks stopped. Review incomplete or changed work."
                continue
            chat=self.store.create(owner)
            result=self._start(chat,prompt,timer["model"],{"mode":"work","auto_continue":False},
                               _turn_materials=([],None))
            if result.get("value") and self.owner==owner:
                timer.update(last=chat,remaining=timer["remaining"]-1,due=now+timer["interval"])
                self._checkins[key]=timer
                return True
            self.error="Check-in stopped. Review the latest saved work before scheduling again."
        return False

    def set_responsibility_monitor(self, ident, control_digest, enabled):
        def action():
            from responsibility_monitors import ResponsibilityMonitors
            owner = self._require()
            monitors = ResponsibilityMonitors(self.store)
            if enabled:
                with self.store.lock:
                    row = monitors._control(owner, ident)
                if row["model"] not in {model["slug"] for model in self.models}:
                    raise ChatError("The monitor's model is unavailable. Review a new check with an available model.")
                if any(not self.connection_state.get(provider) for provider in row["providers"]):
                    raise ChatError("Reconnect every selected app before resuming this check.")
            return monitors.set_enabled(owner, ident, control_digest, enabled, self._confirm_native, lambda: self.owner)
        return self._action(action, allow_during_work=True)

    def save_responsibility(self, spec, ident=None, revision=None):
        return self._action(lambda: self._personal_agent_store().save(self._require(), spec, ident, revision), allow_during_work=True)

    def review_responsibility(self, ident, revision, review_digest, note=""):
        return self._action(lambda: self._personal_agent_store().review(self._require(), ident, revision, review_digest, note), allow_during_work=True)

    def change_responsibility(self, ident, revision, active):
        return self._action(lambda: self._personal_agent_store().change_state(self._require(), ident, revision, active), allow_during_work=True)

    def remove_responsibility(self, ident, revision):
        def action():
            owner = self._require()
            row = self._personal_agent_store().detail(owner, ident)
            if row["revision"] != revision:
                raise ChatError("This responsibility changed. Refresh it first.")
            if not self._confirm_native("Remove responsibility?", row["title"] + "\n\nLinked work, schedules and chats are kept. This removes only the responsibility and its local review history."):
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Review the responsibility again.")
            return self._personal_agent_store().remove(owner, ident, revision)
        return self._action(action, allow_during_work=True)

    def responsibility_activity(self, ident):
        return self._action(lambda: self._personal_agent_store().activity(self._require(), ident), allow_during_work=True)

    def prepare_responsibility_action(self, ident, revision, review_digest):
        return self._action(lambda: self._personal_agent_store().prepare(self._require(), ident, revision, review_digest), allow_during_work=True)

    def queue_responsibility_action(self, ident, revision, review_digest):
        return self._action(lambda: self._personal_agent_store().queue(self._require(), ident, revision, review_digest), allow_during_work=True)

    def authorize_followup(self,ident,revision,digest,model,enabled,count=1):
        def action():
            owner=self._require()
            row=self._personal_agent_store().detail(owner,ident)
            if type(count) is not int or not 1<=count<=20 or type(enabled) is not bool or row["revision"]!=revision or row["review_digest"]!=digest:
                raise ChatError("Refresh this responsibility before continuing.")
            key=(owner,ident,revision)
            if not enabled:
                self._follow_permissions.pop(key,None)
                return True
            if not row["auto_queue"]["enabled"] or model not in {m["slug"] for m in self.models}:
                raise ChatError("Enable follow-up preparation and select a model first.")
            if not self._confirm_native("Approve up to "+str(count)+" follow-up runs?",
                    row["title"]+"\n"+row["objective"]+"\n\nFor each new change in linked evidence, start one Work chat "
                    "using the updated checkpoint, ordinary chat context and "+model+". This uses plan allowance. "
                    "While approved, check local evidence as often as every five minutes around scheduled runs or running work. "
                    "No private apps, external actions, execution, or composer files. You review completion. "
                    "Permission ends after the reviewed number of attempts or when the session or objective changes."):
                return False
            if self._require()!=owner or self._personal_agent_store().detail(owner,ident)["review_digest"]!=digest:
                raise ChatError("Responsibility changed during review.")
            self._follow_permissions[key]=(model,count)
            return True
        return self._action(action)

    def _start_authorized_followup(self,work_ids):
        owner=self.owner
        started=0
        for work_id in work_ids:
            if started>=2 or self.owner!=owner or len(self.tasks.active())>=self.tasks.maximum:
                break
            with self.store.lock:
                row=self.store.db.execute("""SELECT a.responsibility_id,a.revision,w.prompt FROM responsibility_actions a
                    JOIN responsibilities r ON a.responsibility_id=r.id AND a.revision=r.revision AND a.owner=r.owner
                    JOIN responsibility_auto_queue q ON q.owner=r.owner AND q.responsibility_id=r.id AND q.revision=r.revision
                    JOIN work_items w ON w.id=a.work_id AND w.owner=a.owner
                    WHERE a.owner=? AND a.work_id=? AND r.state='active' AND w.status='queued'""",(owner,work_id)).fetchone()
            if not row:
                continue
            key=(owner,row[0],row[1])
            model,remaining=getattr(self,"_follow_permissions",{}).pop(key,(None,0))
            if not model or model not in {m["slug"] for m in self.models}:
                continue
            chat=self.store.create(owner)
            self.store.work_begin(owner,work_id,chat)
            try:
                outcome=self._start(chat,row[2],model,{"mode":"work","auto_continue":True,
                    "max_segments":3,"max_minutes":15},work_id=work_id,_turn_materials=([],None))
                if not outcome.get("error"):
                    started+=1
                    if remaining>1 and self.owner==owner:
                        self._follow_permissions[key]=(model,remaining-1)
                    continue
            except Exception:
                self.store.work_finish(owner,work_id,"failed")
                raise
            self.store.work_finish(owner,work_id,"failed")
        return bool(started)

    def set_responsibility_auto_queue(self, ident, revision, review_digest, enabled):
        def action():
            owner = self._require()
            if type(enabled) is not bool:
                raise ChatError("Choose whether to enable local follow-up preparation.")
            agent = self._personal_agent_store()
            view = agent.detail(owner, ident)
            if view["revision"] != revision or view["review_digest"] != review_digest:
                raise ChatError("The responsibility or its linked evidence changed. Refresh first.")
            if enabled and not self._confirm_native("Prepare local follow-ups automatically?",
                    view["title"] + "\n\nAt each saved review interval, APRIL may queue one new local Work item if the linked saved evidence changed and there is no unresolved earlier action. It never runs a model or tool, contacts a provider, or sends a message. Editing, pausing or reviewing this responsibility invalidates the opt-in. Open Work items to review and start any prepared action."):
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Review the responsibility again.")
            result=agent.configure_auto_queue(owner, ident, revision, review_digest, enabled)
            getattr(self,"_follow_permissions",{}).pop((owner,ident,revision),None)
            return result
        return self._action(action, allow_during_work=True)

    def monitor_responsibility(self, ident, revision, review_digest, model, connector, web, when):
        def action():
            owner = self._require()
            if model not in {row["slug"] for row in self.models}:
                raise ChatError("Choose an available model.")
            from connections import selected_providers
            from responsibility_monitors import ResponsibilityMonitors
            monitors = ResponsibilityMonitors(self.store)
            prepared = monitors.prepare(owner, ident, revision, review_digest, model,
                selected_providers(connector, self.connection_state), web, when)
            if not self._confirm_native("Schedule this responsibility check?", json.dumps(prepared["schedule"], ensure_ascii=False, indent=2) +
                    "\n\nEach run can use the selected read-only apps, web setting and fresh saved evidence from " +
                    str(prepared["source_counts"]["work"]) + " work item(s) and " + str(prepared["source_counts"]["schedules"]) +
                    " schedule(s). This consumes ChatGPT plan allowance. Changes to the objective, cadence or linked sources pause it. "
                    "Your Mac must be awake, connected and signed in; running while APRIL is closed needs the separately enabled background agent."):
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Review the responsibility again.")
            return monitors.create(owner, prepared)
        return self._action(action)

    def set_responsibility_rule(self, ident, control_digest, spec):
        def action():
            from responsibility_monitors import ResponsibilityMonitors
            from responsibility_rules import configure
            owner = self._require()
            return configure(ResponsibilityMonitors(self.store), owner, ident, control_digest,
                             spec, self._confirm_native, lambda: self.owner, self.connections)
        return self._action(action, allow_during_work=True)

    def schedule_template(self, operation, value):
        def action():
            import schedule_templates
            owner = self._require()
            if operation == "export":
                return schedule_templates.export(self.store, owner, value)
            if operation == "import":
                return schedule_templates.parse(value)
            raise ChatError("Choose whether to review or prepare a schedule template.")
        return self._action(action)
