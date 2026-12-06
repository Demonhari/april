"""Owner-facing assistant profiles, composer guidance and study recall methods."""
import hashlib
from assistant_profiles import AssistantProfiles, StudyDecks, ASSISTANT_TEMPLATES, RECOMMENDED_TOOLS
from chat import ChatError
from task_guidance import selected_capabilities, composer_suggestions, workflow_guidance


class IntelligenceCapabilitiesMixin:
    def _assistant_profiles(self):
        value = getattr(self, "_assistant_profile_store", None)
        if value is None or value.store is not self.store:
            value = self._assistant_profile_store = AssistantProfiles(self.store)
        return value

    def _study_decks(self):
        value = getattr(self, "_study_deck_store", None)
        if value is None or value.store is not self.store:
            value = self._study_deck_store = StudyDecks(self.store)
        return value

    def _intelligence_state(self):
        if not self.owner:
            return {"assistants": [], "study_decks": []}
        return {"assistants": self._assistant_profiles().list(self.owner), "study_decks": self._study_decks().list(self.owner)}

    def _intelligence_guidance(self, owner, options, query=""):
        if owner != self.owner:
            raise ChatError("The account changed. Select your assistant again.")
        if not isinstance(query, str):
            raise ChatError("The current request is unavailable for task guidance.")
        if type(options.get("study", False)) is not bool:
            raise ChatError("Choose whether to use Study mode for this turn.")
        return self._assistant_profiles().context(owner, options.get("assistant")) + workflow_guidance(query, options)

    def _intelligence_fingerprint(self, owner, options):
        if owner != self.owner or type(options.get("study", False)) is not bool:
            raise ChatError("The account or Study mode selection changed. Review turn options again.")
        context = self._assistant_profiles().context(owner, options.get("assistant"))
        return hashlib.sha256((context + "\nstudy=" + str(options.get("study", False))).encode()).hexdigest()

    def list_assistants(self):
        return self._action(lambda: {"assistants": self._assistant_profiles().list(self._require()),
                                    "templates": list(ASSISTANT_TEMPLATES), "recommended_tools": list(RECOMMENDED_TOOLS)}, allow_during_work=True)

    def get_assistant(self, ident):
        return self._action(lambda: self._assistant_profiles().get(self._require(), ident), allow_during_work=True)

    def save_assistant(self, data, ident=None, expected_revision=None):
        return self._action(lambda: self._assistant_profiles().save(self._require(), data, ident, expected_revision))

    def delete_assistant(self, ident, expected_revision):
        return self._action(lambda: self._assistant_profiles().remove(self._require(), ident, expected_revision))

    def composer_guidance(self, text, options=None, chat_id=None):
        def action():
            from generation import generation_options
            owner = self._require()
            # Pure local readiness; no discovery, authentication or provider call.
            checked = generation_options(options)
            checked["providers"] = tuple(name for name, connected in self.connection_state.items()
                                         if connected and checked.get("connector") in (name, "all"))
            # Public GitHub reads are always registered; private repositories
            # still require a separately selected scoped connection.
            available = {"web", "github"}
            if any(self.connection_state.values()):
                available.add("connected_apps")
            if getattr(self, "execution", None) and self.execution.status().get("enabled"):
                available.add("execution")
            for name in ("browser", "desktop"):
                value = getattr(self, name, None)
                if value is not None and getattr(value, "owner", None) == owner and not getattr(value, "_closed", False):
                    available.add(name)
            if getattr(self, "_datasets", None) and self._datasets.list(owner):
                available.add("datasets")
            # Do not read Images credentials merely to preview typed text.
            cached_image_state = getattr(self, "_capability_cache", {}).get(("images", owner))
            if cached_image_state and cached_image_state[1] is True:
                available.add("images")
            selected = selected_capabilities(checked)
            if chat_id is not None:
                from knowledge_tools import tools_for
                store = self._chat_store(owner, chat_id)
                if store is self.store and tools_for(store, owner, chat_id):
                    available.add("project_knowledge")
                    selected.add("project_knowledge")
            recommended = ()
            if checked.get("assistant"):
                selection = checked["assistant"]
                self._assistant_profiles().context(owner, selection)
                recommended = self._assistant_profiles().get(owner, selection["id"])["recommended_tools"]
            return composer_suggestions(text, available, selected, recommended, semantic=checked.get("semantic_planning",False))
        return self._action(action, allow_during_work=True)

    def list_study_decks(self):
        return self._action(lambda: self._study_decks().list(self._require()), allow_during_work=True)

    def preview_task_settings(self,text,model,options=None):
        def action():
            from generation import generation_options
            from reasoning_profile import choose_effort
            from task_intelligence import classify_task
            self._require()
            if not isinstance(text,str) or len(text)>16000:
                raise ChatError("Preview a request of at most 16,000 characters.")
            selected=next((row for row in self.models if row["slug"]==model),None)
            if selected is None:raise ChatError("Choose an available model.")
            checked=generation_options(options,selected)
            value=classify_task(text,semantic=checked.get("semantic_planning",False))
            return {"intents":value["intents"],"matching":value["method"],"semantic":value["semantic"],
                    "reasoning":choose_effort(selected,text,checked),"local_only":True,"grants_changed":False}
        return self._action(action,allow_during_work=True)

    def get_study_deck(self, ident):
        return self._action(lambda: self._study_decks().get(self._require(), ident), allow_during_work=True)

    def save_study_deck(self, data, ident=None, expected_revision=None):
        return self._action(lambda: self._study_decks().save(self._require(), data, ident, expected_revision))

    def delete_study_deck(self, ident, expected_revision):
        return self._action(lambda: self._study_decks().remove(self._require(), ident, expected_revision))

    def review_study_card(self, ident, expected_revision, card_id, progress_revision, grade):
        return self._action(lambda: self._study_decks().review(self._require(), ident, expected_revision, card_id, progress_revision, grade))
