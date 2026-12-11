"""Source-bound profile drafting with the existing signed-in text inference path."""
import asyncio
import json
import threading

from chat import ChatError, stream
from generation import generation_options
from memory_profiles import MemoryProfiles


class MemoryProfileCapabilitiesMixin:
    def _profiles_store(self):
        value = getattr(self, "_memory_profiles", None)
        if value is None or value.store is not self.store:
            value = self._memory_profiles = MemoryProfiles(self.store)
        return value

    def memory_profile_state(self):
        return self._action(lambda: self._profiles_store().state(self._require()), allow_during_work=True)

    def start_memory_profile(self, revisions, model):
        def action():
            owner = self._require()
            selected = next((row for row in self.models if row.get("slug") == model), None)
            if selected is None:
                raise ChatError("Choose an available signed-in model.")
            profiles = self._profiles_store()
            with self.store.lock:
                sources = profiles.sources(owner, revisions)
            if not self._confirm_native("Draft a personal context profile?", "Model: " + model +
                    "\n\n" + json.dumps(sources["sources"], ensure_ascii=False, indent=2) +
                    "\n\nSend only these selected approved memories to the model using your ChatGPT plan. "
                    "No other history, files, apps, web or execution tools are submitted. The result stays a draft until separately approved."):
                return False
            if self._require() != owner or profiles.sources(owner, revisions)["digest"] != sources["digest"]:
                raise ChatError("The account or selected memories changed. Review a new draft.")
            draft = profiles.begin(owner, revisions, model)
            options = generation_options({"effort": "auto", "web": False}, model=selected)
            running = self.tasks.start(owner, draft["chat_id"], {})
            running.accepting_input = False
            running.activity = "Drafting personal context profile"
            self.busy = True
            try:
                threading.Thread(target=self._run_memory_profile, args=(profiles, owner, draft, running, model, options),
                                 daemon=True, name="april-profile-draft").start()
            except Exception:
                self.tasks.finish(running, "failed", "The profile worker could not start. Review its draft chat before retrying.")
                self.busy = bool(self.tasks.active())
                raise
            return {key: draft[key] for key in ("id", "chat_id", "scope_project", "source_count")}
        return self._action(action)

    def _run_memory_profile(self, profiles, owner, draft, running, model, options):
        from app import safe_error
        account = self.account
        mid, pieces, status, error = None, [], "failed", ""
        def current():
            if self.owner != owner or running.cancelled:
                raise asyncio.CancelledError()
            with profiles.store.lock:
                profiles._current_sources(owner, profiles._draft(owner, draft["id"]))
        class ScopedAccount:
            async def access_token(inner):
                current()
                value = await account.access_token()
                current()
                return value
        try:
            with self.guard:
                current()
                mid, prompt, _ = profiles.store.begin_turn(owner, draft["chat_id"], draft["prompt"])
            def delta(value):
                with self.guard:
                    current()
                    if not isinstance(value, str) or sum(map(len, pieces)) + len(value) > 40000:
                        raise ChatError("The profile draft exceeded its output limit. Request a shorter profile.")
                    pieces.append(value)
                    profiles.store.save(owner, draft["chat_id"], mid, "".join(pieces), "streaming")
            async def run():
                with self.guard:
                    current()
                    running.loop, running.task = asyncio.get_running_loop(), asyncio.current_task()
                await asyncio.wait_for(stream(ScopedAccount(), model, prompt, delta, options=options), 180)
            asyncio.run(run())
            with self.guard:
                current()
                status = "complete"
        except asyncio.CancelledError:
            status, error = "stopped", "Profile drafting stopped. The partial response remains unapproved."
        except TimeoutError:
            error = "The profile draft reached its three-minute limit. Review its chat before retrying."
        except Exception as exc:
            error = safe_error(exc)
        finally:
            with self.guard:
                try:
                    if status == "complete":
                        current()
                    if mid is not None:
                        profiles.store.save(owner, draft["chat_id"], mid, "".join(pieces), status)
                except asyncio.CancelledError:
                    status, error = "stopped", "The profile account or source changed before completion."
                    if mid is not None:
                        try:
                            profiles.store.save(owner, draft["chat_id"], mid, "".join(pieces), status)
                        except Exception:
                            error = "Profile drafting stopped, but its partial result could not be saved. Review the chat before retrying."
                except Exception as exc:
                    status, error = "failed", safe_error(exc)
                    if mid is not None:
                        try:
                            profiles.store.save(owner, draft["chat_id"], mid, "".join(pieces), status)
                        except Exception:
                            pass
                running.loop = running.task = None
                self.tasks.finish(running, status, error)
                self.busy = bool(self.tasks.active())
                if self.owner == owner:
                    self.error, self._error_chat_id = error, draft["chat_id"]

    def prepare_memory_profile(self, ident):
        return self._action(lambda: self._profiles_store().prepare_review(self._require(), ident), allow_during_work=True)

    def approve_memory_profile(self, review_id):
        return self._action(lambda: self._profiles_store().approve(self._require(), review_id, self._confirm_native, lambda: self.owner))

    def disable_memory_profile(self, scope_project, revision):
        return self._action(lambda: self._profiles_store().disable(self._require(), scope_project, revision), allow_during_work=True)

    def discard_memory_profile_draft(self, ident):
        return self._action(lambda: self._profiles_store().discard(self._require(), ident), allow_during_work=True)

    def schedule_memory_profile(self, revisions, model, when, interval_seconds):
        def action():
            owner = self._require()
            if model not in {row["slug"] for row in self.models}:
                raise ChatError("Choose an available signed-in model.")
            return self._profiles_store().schedule(owner, revisions, model, when, interval_seconds,
                                                   self._confirm_native, lambda: self.owner)
        return self._action(action)
