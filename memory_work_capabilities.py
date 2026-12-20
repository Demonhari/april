"""Native bridge methods for reviewed memory, work prerequisites and monitors."""
from chat import ChatError
import hashlib
import json
import uuid


class MemoryWorkCapabilitiesMixin:
    def _continuation_scope(self, owner, options):
        """Hash the actual selected grants, not only the visible tool toggles.

        Ephemeral browser/desktop session identities intentionally change after
        restart or reselection. A saved task cannot silently acquire a new app,
        workspace, extension endpoint or newly-connected provider.
        """
        value={"owner":owner,"providers":sorted(options.get("providers",())),
               "writes":sorted(options.get("write_providers",()))}
        if options.get("_intelligence_fingerprint"):
            value["intelligence"] = options["_intelligence_fingerprint"]
        if options.get("_code_projects"):
            self.code_projects.revalidate(owner, options["_code_projects"])
            value["code_projects"] = options["_code_projects"]
        if options.get("_analytics"):
            value["analytics"] = options["_analytics"]
        value["connections"]={provider:(self.connections.get(owner,provider) or {}).get("connection_id","legacy-connection")
                              for provider in options.get("providers",())}
        if options.get("execute"):
            status=self.execution.status()
            value["execution"]={"workspace":status.get("workspace"),"enabled":status.get("enabled"),
                                "generation":getattr(self.execution,"_generation",None)}
        for name in ("browser","desktop"):
            if options.get(name):
                session=getattr(self,name,None)
                if session is None or getattr(session,"owner",None)!=owner or getattr(session,"_closed",False) is True:
                    raise ChatError("The selected "+name+" session has ended. Enable it again before starting new work.")
                # Object memory addresses can be reused after a grant closes.
                # This identifier belongs only to this live instance and is
                # never restored from a checkpoint or supplied by the WebView.
                identity=vars(session).get("_continuation_grant_id")
                if not isinstance(identity,str):
                    identity=uuid.uuid4().hex
                    session._continuation_grant_id=identity
                value[name]={"session":identity,"owner":session.owner}
        if options.get("extensions"):
            selected=set(options["extensions"])
            value["extensions"]=[self.extensions.catalog(owner,row["id"]) for row in self.extensions.list(owner) if row.get("id") in selected]
        if options.get("skills"):
            value["skills"]=self.skills.context(owner,options["skills"])
        if options.get("workspace_snapshot"):
            value["workspace_snapshot"]=options["workspace_snapshot"]
        if options.get("_turn_files"):
            value["selected_files"]=options["_turn_files"]
        if options.get("_datasets"):
            value["datasets"]={ident:(item.get("sha256") if isinstance(item,dict) else item.sha256)
                               for ident,item in options["_datasets"].items()}
        return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=True,default=str).encode()).hexdigest()

    def _pause_work(self, owner, ledger, run_id, checkpoint, options):
        saved=ledger.pause(owner,run_id,checkpoint,options)
        # Authorized selections remain memory-only; no paths are reopened on a
        # later turn and no pending composer attachment is silently submitted.
        materials=getattr(self,"_work_resume_materials",{})
        materials={key:value for key,value in materials.items() if value["owner"]==owner}
        while len(materials)>=12:
            materials.pop(next(iter(materials)))
        if options.get("workspace_snapshot") or options.get("_turn_files") or options.get("_datasets"):
            materials[run_id]={"owner":owner,"workspace_snapshot":options.get("workspace_snapshot"),
                               "_turn_files":list(options.get("_turn_files",[])),
                               "_datasets":dict(options.get("_datasets",{}))}
        self._work_resume_materials=materials
        return saved

    def _resume_materials(self, owner, chat_id, run_id):
        store=self._chat_store(owner,chat_id)
        ledger=self._ledger_for(store)
        saved=ledger.continuation(owner,chat_id,run_id)
        if not saved["checkpoint"].get("requires_materials"):
            return {}
        material=getattr(self,"_work_resume_materials",{}).get(run_id)
        if not material or material.get("owner")!=owner:
            raise ChatError("The original file selection is no longer in memory. Start a new turn and select the files or folder again.")
        return {key:material[key] for key in ("workspace_snapshot","_turn_files","_datasets") if material.get(key)}

    def resume_work(self, chat_id, model):
        """Explicit user continuation; _start revalidates all original scopes."""
        from work_continuation import continuation_prompt
        with self.guard:
            if (self._exclusive_busy() if hasattr(self,"_exclusive_busy") else self.busy) or (hasattr(self,"_chat_busy") and self._chat_busy(chat_id)):
                return {"error":"Another action is running."}
            try:
                owner=self._require()
                if self.pending_files or self.pending_workspace:
                    raise ChatError("Submit or remove pending attachments before continuing saved work.")
                store=self._chat_store(owner,chat_id)
                from work_review import review_run
                ledger = self._ledger_for(store)
                saved=ledger.continuation(owner,chat_id)
                recovery = review_run(ledger, owner, saved["run_id"])["recovery"]
                return self._start(chat_id,continuation_prompt(saved["checkpoint"], recovery),model,saved["options"],
                                   work_id=saved.get("work_id"),resume_run_id=saved["run_id"])
            except Exception as exc:
                from app import safe_error
                return {"error":safe_error(exc)}

    def _memory_work_state(self):
        if not self.owner:
            return {"memory": {"auto": False, "active": 0, "suggested": 0}, "work_ready": [], "monitor_events": []}
        with self.store.lock:
            counts = {r["state"]: r["count"] for r in self.store.db.execute(
                "SELECT state,count(*) AS count FROM memories WHERE owner=? GROUP BY state", (self.owner,))}
        from work_continuation import tool_budget
        return {"memory": {"auto": self.store.settings(self.owner).get("auto_memory", False),
                           "active": counts.get("active", 0), "suggested": counts.get("suggested", 0)},
                "work_ready": self.store.work_plan(self.owner)["ready"],
                "monitor_events": self.schedules.monitor_events(self.owner)[:12],
                "work_limits":tool_budget("work")}

    def memory_state(self):
        def action():
            owner = self._require()
            from memory_overview import memory_overview
            from context_sources import enabled, expanded, history_enabled
            records = self.store.memory_list(owner)
            return {"auto": self.store.settings(owner).get("auto_memory", False),
                    "auto_save_preferences": self.store.memory_autosave_enabled(owner),
                    "combined_context": enabled(self.store,owner),
                    "expanded_context": expanded(self.store,owner),
                    "history_context": history_enabled(self.store,owner),
                    "records": records, "summary": memory_overview(records), "limit": 300,
                    "duplicates": self.store.memory_duplicates(owner), "projects": self.store.projects(owner),
                    "review_groups": self.store.memory_review_groups(owner),
                    "relationships": self.store.memory_relationships(owner),
                    "reconciliation_history": self.store.memory_reconciliation_history(owner),
                    "semantic_recall": self.store.settings(owner).get("semantic_recall", False),
                    "response_preferences":self.store.settings(owner)["response_preferences"],
                    "method": "Exact user statements retain provenance. Only separately enabled, conflict-free language, style, units and timezone preferences can save automatically; other suggestions require review. Context applies relevance, project scope and expiration."}
        return self._action(action)

    def set_context_sources(self, enabled):
        def action():
            from context_sources import configure
            owner=self._require()
            if type(enabled) is not bool:
                raise ChatError("Review the context setting.")
            if enabled and not self._confirm_native("Combine relevant project context?",
                    "With conversation recall enabled, use excerpts from prior user messages, linked files with retrieval enabled, "
                    "and up to 30 days of successful app reads recorded after this opt-in. Only selected, unchanged connected accounts "
                    "are eligible per message. Ordinary saved chats in the same project only, including unfiled chats together. "
                    "Turning this off clears the app index. Original work history stays local."):
                return False
            if self._require()!=owner:
                return False
            configure(self.store,owner,enabled)
            return True
        return self._action(action)

    def set_context_depth(self, enabled):
        def action():
            import context_sources
            owner=self._require()
            if type(enabled) is not bool or getattr(self,"_private_view_chat",None):
                raise ChatError("Use Memory in a regular conversation.")
            if enabled:
                if not context_sources.enabled(self.store,owner) or not self.store.settings(owner)["recall"]:
                    raise ChatError("Turn on conversation recall and combined context first.")
                if not self._confirm_native("Expand recall for saved chats?",
                    "For each draft and message, search up to 1,800 earlier user messages, linked files and "
                    "120 previously authorized reads of selected apps within the same project. A recap can "
                    "include recent goals, changes and deadlines. Send up to 16 excerpts with a message. "
                    "Ranking preferences apply only to combined context. Turning this off removes them."):
                    return False
            if owner!=self._require():
                return False
            context_sources.set_depth(self.store,owner,enabled)
            return True
        return self._action(action)

    def set_context_history(self, enabled):
        def action():
            import context_sources
            owner = self._require()
            if type(enabled) is not bool or getattr(self, "_private_view_chat", None):
                raise ChatError("Review your history setting in an ordinary saved conversation.")
            if enabled:
                if (not context_sources.enabled(self.store, owner) or not context_sources.expanded(self.store, owner)
                        or not self.store.settings(owner)["recall"]):
                    raise ChatError("Enable conversation recall, combined context and expanded recall first.")
                if not self._confirm_native("Search older messages and APRIL replies?",
                        "In combined context, search up to 10,000 saved messages in this account and the same project. "
                        "Unfiled chats are grouped together. Matching excerpts can be sent to the model with your "
                        "message. Replies may contain mistakes or private details from past work. This setting "
                        "does not connect to apps. Preview the sources in Memory before sending."):
                    return False
            if owner != self._require() or getattr(self, "_private_view_chat", None):
                return False
            return context_sources.set_history(self.store, owner, enabled)
        return self._action(action)

    def rank_context_source(self, chat_id, text, connector, digest, weight):
        def action():
            import context_sources
            owner=self._require()
            if type(weight) is not int or weight not in (-1,0,1) or not isinstance(digest,str) or len(digest)!=64:
                raise ChatError("Choose a source from the current preview.")
            # Repeat preview after edits rather than trusting caller-supplied data.
            result=self.preview_context_sources(chat_id,text,connector)
            sources=result.get("value",{}).get("sources",[])
            if owner!=self._require() or not any(s.get("digest")==digest for s in sources):
                raise ChatError("The preview has changed. Refresh the source list.")
            with self.store.lock:
                project=self.store._require(owner,chat_id)["project"]
                return context_sources.rank_source(self.store,owner,project,digest,weight)
        return self._action(action)

    def set_auto_memory(self, enabled):
        def action():
            owner = self._require()
            if not isinstance(enabled, bool):
                raise ChatError("Choose whether to suggest memories automatically.")
            settings = self.store.settings(owner)
            self.store.save_settings(owner, {**settings, "auto_memory": enabled})
            if not enabled:
                self.store.memory_set_autosave(owner, False)
            return True
        return self._action(action)

    def set_memory_autosave(self, enabled):
        def action():
            owner = self._require()
            if type(enabled) is not bool:
                raise ChatError("Choose whether to save clear preferences automatically.")
            if enabled and not self.store.memory_autosave_enabled(owner):
                if not self._confirm_native("Automatically save clear preferences?",
                    "APRIL may save your explicit reply language and style, date and time formats, comparison format, example code language, measurement units and timezone preferences from future ordinary chats. "
                    "It keeps the exact user quote and source. Existing or conflicting memories, facts, project details and model suggestions still need review. "
                    "Private and temporary chats are excluded. You can inspect, edit or delete these memories and turn this off in Memory."):
                    return False
                if self.owner != owner:
                    raise ChatError("The account changed during memory review. Start again.")
            if enabled:
                self.store.save_settings(owner, {**self.store.settings(owner), "auto_memory": True})
            return self.store.memory_set_autosave(owner, enabled)
        return self._action(action)

    def save_memory(self, key, content, category="fact", ident=None, expected_revision=None, replace_conflicts=False, policy=None):
        return self._action(lambda: self.store.memory_save(self._require(), key, content, category,
                                                           ident, expected_revision, replace_conflicts, policy))

    def configure_memory(self, ident, revision, policy):
        return self._action(lambda: self.store.memory_configure(self._require(), ident, revision, policy))

    def consolidate_memories(self, keep_id, revisions):
        return self._action(lambda: self.store.memory_consolidate(self._require(), keep_id, revisions))

    def reconcile_memories(self, revisions, key, content, category="fact", relation="consolidates"):
        return self._action(lambda: self.store.memory_reconcile(self._require(), revisions, key, content, category, relation))

    def _memory_consolidation_reviews(self):
        from memory_consolidation import MemoryConsolidationReviews
        reviews = getattr(self, "_prepared_memory_reviews", None)
        if reviews is None or reviews.store is not self.store:
            reviews = self._prepared_memory_reviews = MemoryConsolidationReviews(self.store)
        return reviews

    def prepare_memory_consolidation(self, revisions, keep_id, relation="consolidates"):
        return self._action(lambda: self._memory_consolidation_reviews().prepare(self._require(), revisions, keep_id, relation))

    def apply_memory_consolidation(self, review_id):
        return self._action(lambda: self._memory_consolidation_reviews().apply(
            self._require(), review_id, self._confirm_native, lambda: self.owner))

    def research_evidence_state(self, chat_id, before=None):
        def action():
            from research_evidence import saved_audits
            owner = self._require()
            return saved_audits(self._chat_store(owner, chat_id), owner, chat_id, before=before)
        return self._action(action, allow_during_work=True)

    def link_memories(self, revisions, relation, note):
        return self._action(lambda: self.store.memory_link(self._require(), revisions, relation, note))

    def remove_memory_relationship(self, ident, revision):
        return self._action(lambda: self.store.memory_unlink(self._require(), ident, revision))

    def save_response_preferences(self, preferences):
        def action():
            owner=self._require()
            self.store.save_settings(owner,{**self.store.settings(owner),"response_preferences":preferences})
            return True
        return self._action(action)

    def preview_context_sources(self, chat_id, text, connector=""):
        """Preview the current draft locally without creating a chat or invoking an app."""
        def action():
            import context_sources
            from connections import selected_providers
            from memory_autosave import memory_opted_out

            owner = self._require()
            if not isinstance(text,str) or not text.strip() or len(text)>12000:
                raise ChatError("Write a draft of up to 12,000 characters to preview sources.")
            if (not isinstance(chat_id,str) or not chat_id or getattr(self,"_private_view_chat",None)
                    or self._chat_store(owner,chat_id) is not self.store):
                return {"sources":[], "reason":"Use an ordinary saved chat for combined context."}
            if memory_opted_out(text):
                return {"sources":[], "reason":"This draft asks APRIL not to remember it."}
            if not context_sources.enabled(self.store,owner) or not self.store.settings(owner)["recall"]:
                return {"sources":[], "reason":"Enable conversation recall and combined context first."}
            providers = selected_providers(connector,self.connection_state)
            grants = context_sources.scope(self.store,owner,chat_id,self.connections,providers)
            if not grants:
                return {"sources":[], "reason":"Choose an active saved chat."}
            sources = context_sources.preview(self.store,grants,text)
            return {"sources":sources, "reason":"" if sources else "No matching sources in the current scope."}
        return self._action(action)

    def preview_memory_context(self, chat_id, query):
        def action():
            owner=self._require()
            if not isinstance(query,str) or len(query)>12000:
                raise ChatError("Preview memory for a request of at most 12,000 characters.")
            if chat_id:
                store=self._chat_store(owner,chat_id)
                with store.lock:
                    chat=store._require(owner,chat_id)
                    project=chat["project"]
            else:
                store,project=self.store,""
            return store.memory_context_details(owner,query,project)
        return self._action(action)

    def review_memory(self, ident, decision, revision, replace_conflicts=False):
        return self._action(lambda: self.store.memory_review(self._require(), ident, decision,
                                                             revision, replace_conflicts))

    def get_conversation_summary(self, chat_id, refresh=False):
        def action():
            owner = self._require()
            if not isinstance(refresh, bool):
                raise ChatError("Invalid summary refresh choice.")
            store = self._chat_store(owner, chat_id)
            value=store.conversation_summary(owner, chat_id, refresh)
            with store.lock:
                row=store.db.execute("SELECT data,updated FROM context_diagnostics WHERE owner=? AND chat_id=?",(owner,chat_id)).fetchone()
            if row:
                value={**(value or {"text":"","source_ids":[],"through_message":None}),
                       "diagnostics":{**json.loads(row["data"]),"updated":row["updated"]}}
            return value
        return self._action(action)

    def project_knowledge_sources(self, chat_id):
        def action():
            from knowledge_tools import run_tool
            owner=self._require()
            return run_tool(self._chat_store(owner,chat_id),owner,chat_id,"sources",{})
        return self._action(action)

    def search_project_knowledge(self, chat_id, query, cursor="", file_id=""):
        def action():
            from knowledge_tools import run_tool
            owner=self._require()
            return run_tool(self._chat_store(owner,chat_id),owner,chat_id,"search",{"query":query,"cursor":cursor,"file_id":file_id})
        return self._action(action)

    def read_project_range(self, chat_id, file_id, unit, start, end, sheet=""):
        def action():
            from knowledge_tools import run_tool
            owner=self._require()
            return run_tool(self._chat_store(owner,chat_id),owner,chat_id,"read_range",
                            {"file_id":file_id,"unit":unit,"start":start,"end":end,"sheet":sheet})
        return self._action(action)

    def start_artifact_review(self, chat_id, spec, message_id=None):
        def action():
            from artifact_quality import start_review,next_review
            owner=self._require();store=self._chat_store(owner,chat_id)
            rows=store.messages(owner,chat_id)
            if message_id is not None and (type(message_id) is not int or not any(r["id"]==message_id and r["status"]=="complete" for r in rows)):
                raise ChatError("Choose a completed response for file review.")
            candidates=[r for r in rows if r["role"]=="user" and (message_id is None or r["id"]<message_id)]
            assets=store._files(candidates[-1]["id"]) if candidates else []
            ident=start_review(owner,chat_id,spec,assets)
            return next_review(owner,chat_id,ident)
        return self._action(action)

    def next_artifact_review(self, chat_id, review_id):
        def action():
            from artifact_quality import next_review
            owner=self._require();self._chat_store(owner,chat_id)._require(owner,chat_id)
            return next_review(owner,chat_id,review_id)
        return self._action(action)

    def save_reviewed_artifact(self, chat_id, review_id):
        def action():
            from artifact_quality import reviewed_file
            from artifacts import suggested_name
            owner=self._require();self._chat_store(owner,chat_id)._require(owner,chat_id)
            row=reviewed_file(owner,chat_id,review_id)
            path=self._pick("SAVE",save_filename=suggested_name(row["spec"]))
            if path is None:return False
            if self._require()!=owner:raise ChatError("Account changed. Review the file again.")
            current=reviewed_file(owner,chat_id,review_id)
            if current["sha256"]!=row["sha256"]:raise ChatError("File review changed. Start again.")
            suffix="."+row["spec"]["format"]
            if path.suffix.lower()!=suffix:path=path.with_name(path.name+suffix)
            return self._save_bytes(path,current["data"])
        return self._action(action)

    def set_work_dependencies(self, ident, depends_on):
        return self._action(lambda: self.store.work_set_dependencies(self._require(), ident, depends_on))

    def get_work_plan(self):
        return self._action(lambda: self.store.work_plan(self._require()))

    def get_resume_plan(self, chat_id):
        def action():
            owner = self._require()
            store = self._chat_store(owner, chat_id)
            ledger = self.temporary_ledger if store is self.temporary else self.ledger
            return ledger.resume_plan(owner, chat_id)
        return self._action(action)

    def resume_ready_work(self, model, options):
        # Reuse the existing reviewed per-task execution entry point and limits.
        with self.guard:
            if self.busy:
                return {"error": "Another action is running."}
            try:
                owner = self._require()
                ready = self.store.work_plan(owner)["ready"]
                if not ready:
                    raise ChatError("No task is ready. Review completed prerequisites or add a task.")
            except ChatError as exc:
                return {"error": str(exc)}
            return self.run_work_item(ready[0], model, options)

    def configure_monitor(self, schedule_id, mode="change", match_text=""):
        return self._action(lambda: self.schedules.configure_monitor(self._require(), schedule_id, mode, match_text))

    def monitor_events(self, schedule_id=None):
        return self._action(lambda: self.schedules.monitor_events(self._require(), schedule_id))
