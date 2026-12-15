"""Run one explicitly scheduled, account-scoped read-only task. No automatic writes."""
import asyncio
from contextlib import ExitStack
import threading
import time

from chat import ModelUnavailable, chat_with_tools, stream as text_stream
from connections import SCHEMAS, dispatch_many
from github_read import GITHUB_READ_NAMES
from local_tools import LOCAL_TOOLS
from schedules import ScheduleError, notify_finished
from work_engine import proposal_status


MAX_RUN_SECONDS = 15*60
_LOCAL_READS = frozenset(tool["name"] for group in LOCAL_TOOLS for tool in group["tools"])


async def stream(account, model, prompt, delta, *, options, on_activity):
    """Only local reporting callbacks may accompany a scheduled text-only request."""
    if options != {"web": False}:
        raise ScheduleError("The text-only scheduled step cannot use tools or web search.")
    await text_stream(account, model, prompt, delta, on_activity=on_activity,
                      options={"web": False, **account.usage_callbacks()})


def _read_authorized(call, providers):
    """Only the fixed read/computation schemas can reach the shared dispatcher."""
    if not isinstance(call, dict):
        return False
    name, namespace = call.get("name"), call.get("namespace")
    if not isinstance(name, str) or not name or namespace is not None and not isinstance(namespace, str):
        return False
    if "." in name:
        prefix, name = name.split(".", 1)
        if namespace is not None and namespace != prefix:
            return False
        namespace = prefix
    if namespace in (None, "github") and name in GITHUB_READ_NAMES:
        return True
    if namespace in (None, "april") and name in _LOCAL_READS:
        return True
    if namespace == "connected" and len(providers) == 1:
        provider = providers[0]
    elif isinstance(namespace, str) and namespace.startswith("connected_"):
        provider = namespace.removeprefix("connected_")
    else:
        return False
    return provider in providers and name in {row["name"] for row in SCHEMAS.get(provider, ())}


def _clear_busy(bridge, error, running=None, status="failed"):
    with bridge.guard:
        if running is not None:
            running.loop=running.task=None
            bridge.tasks.finish(running,status,error)
            remaining=bridge.tasks.active()
            bridge.busy=bool(remaining)
            bridge.loop=remaining[0].loop if remaining else None
            bridge.task=remaining[0].task if remaining else None
            bridge.activity=remaining[0].activity if remaining else ""
            bridge.error=error
            bridge._error_chat_id=running.chat_id
            return
        bridge.busy = False
        bridge.loop = bridge.task = None
        bridge.activity = ""
        bridge.error = error


def run_job(bridge, job):
    from app import safe_error
    owner, ident = job["owner"], job["id"]
    chat_id = None
    run_id = None
    mid = None
    chunks = []
    observations = []
    should_notify = True
    reaction = rule = None
    pause = False
    error = ""
    status = "failed"
    account, store, ledger, schedules = bridge.account, bridge.store, bridge.ledger, bridge.schedules
    providers = tuple(job["providers"])
    running=job.get("_task_state")
    monitors = None
    monitor_scope = None
    briefings = None
    briefing_scope = None
    profiles = None
    profile_scope = None

    def current_owner():
        with bridge.guard:
            if bridge.owner != owner:
                raise ScheduleError("The scheduled account changed. Review the task before enabling it again.")
            if running.cancelled if running is not None else bridge.cancel:
                raise asyncio.CancelledError()
            if monitors is not None and monitor_scope is not None:
                monitors.current(owner, ident, monitor_scope)
                if rule:
                    with store.lock:
                        rules.check(monitors, owner, ident, rule)
            if briefings is not None and briefing_scope is not None:
                briefings.current(owner, ident, briefing_scope)
            if profiles is not None and profile_scope is not None:
                profiles.scheduled_context(owner, ident, profile_scope)

    class ScopedAccount:
        @staticmethod
        def usage_callbacks():
            from smart_work_capabilities import record_usage
            from usage_signals import observe, observe_rates
            model = job["model"]
            return {
                "_on_usage": lambda usage: record_usage(store, owner, model, usage),
                "_on_rate_windows": lambda windows: observe_rates(store, owner, model, windows),
                "_on_plan_signal": lambda event, retry: observe(store, owner, model, event, retry),
            }

        async def access_token(self):
            current_owner()
            token = await account.access_token()
            current_owner()
            if rule:
                rules.check_connections(rule, owner, providers, bridge.connections)
            return token

    try:
        current_owner()
        import responsibility_rules as rules
        from responsibility_monitors import ResponsibilityMonitors
        monitors = ResponsibilityMonitors(store)
        monitor_context = monitors.context(owner, ident)
        monitor_scope = monitor_context["scope_digest"] if monitor_context else None
        if monitor_context:
            with store.lock:
                rule = rules.get(store.db, owner, ident)
                rules.check(monitors, owner, ident, rule)
                if rule:
                    approved = monitors._control(owner, ident)
                    if (approved["state"] != "running" or approved["last_run"] != job["last_run"]
                            or any(approved[k] != job[k] for k in ("model", "providers", "web", "prompt"))):
                        raise ScheduleError("The claimed check differs from the reviewed schedule.")
            if rule:
                rules.check_connections(rule, owner, providers, bridge.connections)
        if monitor_context and monitor_context.get("observation"):
            # Locally linked saved evidence is a real read source even when no
            # provider tool is needed. Its digest excludes clock/event churn.
            observations.append(monitor_context["observation"])
        task_prompt = job["prompt"] + (monitor_context["prompt"] if monitor_context else "")
        from daily_briefings import DailyBriefings
        briefings = DailyBriefings(store)
        briefing_context = briefings.context(owner, ident)
        briefing_scope = briefing_context["scope_digest"] if briefing_context else None
        if briefing_context:
            observations.append(briefing_context["observation"])
            task_prompt += briefing_context["prompt"]
        from memory_profiles import MemoryProfiles
        profiles = MemoryProfiles(store)
        profile_context = profiles.scheduled_context(owner, ident)
        profile_scope = profile_context["scope_digest"] if profile_context else None
        if profile_context:
            if providers or job["web"]:
                raise ScheduleError("Profile refreshes use only selected approved memories. Review a new profile schedule.")
            observations.append(profile_context["observation"])
            task_prompt += profile_context["prompt"]
        def start_chat(text):
            nonlocal chat_id, mid, run_id
            current_owner()
            chat_id = store.create(owner, profile_context["sources"]["scope_project"] if profile_context else "")
            if running is not None:
                with bridge.guard:running.chat_id=chat_id
            store.rename(owner, chat_id, "Scheduled · "+job["title"][:140])
            schedules.attach_result(owner, ident, chat_id)
            if profile_context:
                profiles.register_scheduled(owner, ident, chat_id, job["model"], text, profile_scope)
            mid, prompt, _ = store.begin_turn(owner, chat_id, text)
            run_id = ledger.begin(owner, chat_id)
            return prompt

        options = {**ScopedAccount.usage_callbacks(),
                   "mode": "research" if job["web"] else "work", "web": bool(job["web"]),
                   "providers": providers, "write_providers": (),
                   "personalization": "This is explicitly scheduled read-only work. Report evidence and uncertainties. No external actions, code execution, browser, images or extension calls are authorized. Do not promise future work beyond this run."}
        def delta(value):
            current_owner()
            if profile_scope is not None and (not isinstance(value, str) or sum(map(len, chunks)) + len(value) > 40000):
                raise ScheduleError("The profile draft exceeded its output limit. Review the result before enabling the schedule again.")
            chunks.append(value)
            store.save(owner, chat_id, mid, "".join(chunks), "streaming")
        def activity(value):
            current_owner()
            with bridge.guard:
                bridge.activity = "Scheduled · "+str(value)[:200]
                if running is not None:running.activity=bridge.activity
        async def token(provider):
            current_owner()
            if provider not in providers:
                raise ScheduleError("This app was not authorized for the scheduled task.")
            value = await asyncio.to_thread(bridge.connections.token, owner, provider)
            current_owner()
            if rule:
                rules.check_connections(rule, owner, providers, bridge.connections)
            return value
        async def execute(call):
            current_owner()
            if not _read_authorized(call, providers):
                return {"error": "This scheduled task can only use its selected read-only tools."}
            return await dispatch_many(call, providers, token)
        def tool_result(call, result):
            ledger.step(owner, run_id, str(call.get("name", "tool")), result,
                               "failed" if isinstance(result, dict) and "error" in result else "complete")
            if len(observations)<100:
                from work_engine import bounded
                import json
                # Keep only bounded, redacted read evidence; never hash raw secrets.
                observations.append(json.loads(bounded({"tool":str(call.get("namespace") or "")+"."+str(call.get("name","")),
                    "arguments":call.get("arguments",""),"result":result},12000)))
        options["_on_tool_result"] = tool_result
        async def monitored_work():
            nonlocal reaction, pause
            arrival_context = ""
            if rule and rule["event"] == "gmail":
                import responsibility_arrivals as arrivals
                activity("Checking for new Gmail inbox messages")
                cursor, messages = await arrivals.poll(rule["mail_cursor"], token)
                rules.check_connections(rule, owner, providers, bridge.connections)
                with bridge.guard, store.lock:
                    current_owner()
                    if messages:
                        arrival_context = arrivals.arrival_prompt(messages)
                        prompt = start_chat(task_prompt + arrival_context)
                    reaction = arrivals.save(monitors, owner, ident, rule, cursor, messages, chat_id)
                if not messages:
                    return
                ledger.step(owner, run_id, "New Gmail inbox messages",
                            {"count": len(messages), "ids_in_prompt": min(30, len(messages))}, kind="configuration")
            else:
                prompt = start_chat(task_prompt)
            await chat_with_tools(ScopedAccount(), job["model"], prompt, delta,
                                  execute=execute, on_activity=activity, options=options)
            if not rule:
                return
            rules.check_connections(rule, owner, providers, bridge.connections)
            with bridge.guard, store.lock:
                current_owner()
                reaction = reaction or schedules.observe(owner, ident, observations, chat_id)
                action = rules.consume(monitors, owner, ident, rule, reaction, chat_id, "".join(chunks))
                if not action:
                    return
                pause = not action["remaining"]
                request = action.pop("prompt", None)
                ledger.step(owner, run_id, "Responsibility rule triggered", action, kind="configuration")
            if request and action["effect"] == "investigate":
                from responsibility_investigation import investigate

                def validate():
                    current_owner()
                    rules.check_connections(rule, owner, providers, bridge.connections)

                def record(phase, state, evidence):
                    ledger.step(owner, run_id, "Follow-up · " + phase, evidence, state, "configuration")

                await investigate(chat=chat_with_tools, account=ScopedAccount(), model=job["model"],
                                  instruction=rule["instruction"], report=request + arrival_context, providers=providers,
                                  web=bool(job["web"]), execute=execute, activity=activity, delta=delta,
                                  tool_result=tool_result, record=record, check=validate)
            elif request:
                activity("Preparing reviewed follow-up analysis")
                delta("\n\n### Follow-up analysis\n\n")
                await stream(ScopedAccount(), job["model"],
                             [{"role": "user", "content": request}], delta,
                             options={"web": False}, on_activity=activity)
                current_owner()
                ledger.step(owner, run_id, "Follow-up analysis completed", action, kind="configuration")

        async def work():
            with bridge.guard:
                bridge.loop = asyncio.get_running_loop()
                bridge.task = asyncio.current_task()
                if running is not None:running.loop,running.task=bridge.loop,bridge.task
                current_owner()
            try:
                if profile_scope is not None:
                    prompt = start_chat(task_prompt)
                    await asyncio.wait_for(stream(ScopedAccount(), job["model"], prompt, delta,
                        options={"web": False}, on_activity=activity), min(MAX_RUN_SECONDS, 180))
                else:
                    await asyncio.wait_for(monitored_work(), MAX_RUN_SECONDS)
            except TimeoutError:
                duration = "three-minute" if profile_scope is not None else "15-minute"
                raise ScheduleError("The scheduled run reached its " + duration + " limit. Review its result before enabling it again.") from None
        asyncio.run(work())
        current_owner()
        status = "complete"
    except asyncio.CancelledError:
        status, error = "stopped", "Scheduled run stopped. Review its result before enabling it again."
    except ModelUnavailable as exc:
        bridge._reject_model(owner, job["model"])
        error = safe_error(exc)
    except Exception as exc:
        error = safe_error(exc)
    finally:
        # Persistence errors must not strand the UI or silently requeue paid work.
        try:
            with ExitStack() as finishing:
                if briefing_scope is not None or monitor_scope is not None or profile_scope is not None:
                    # Keep the established guard -> store lock order. A profile
                    # edit must either invalidate this completion or pause the
                    # next run after it; finish() cannot undo a concurrent pause.
                    finishing.enter_context(bridge.guard)
                    finishing.enter_context(store.lock)
                    if status == "complete" and not error:
                        try:
                            current_owner()
                        except asyncio.CancelledError:
                            status, error = "stopped", "Scheduled run stopped. Review its result before enabling it again."
                        except Exception as exc:
                            status, error = "failed", safe_error(exc)
                if chat_id and mid:
                    try:
                        store.save(owner, chat_id, mid, "".join(chunks), status)
                    except Exception:
                        status = "failed"
                        error = "Could not save the scheduled result. Review the conversation before retrying."
                if run_id:
                    try:
                        ledger.finish(owner, run_id, proposal_status("".join(chunks)) if status == "complete" else status)
                    except Exception:
                        error = error or "Could not save the scheduled work record. Review its chat before enabling it again."
                try:
                    if not error:
                        should_notify = (reaction or schedules.observe(owner, ident, observations, chat_id))["notify"]
                    if pause:
                        schedules.finish(owner, ident, chat_id, error, pause=True)
                    elif reaction and not chat_id and not error:
                        schedules.finish(owner, ident, None, keep_previous_chat=True)
                    else:
                        schedules.finish(owner, ident, chat_id, error)
                except Exception:
                    error = error or "Could not save the schedule's completion. The run will not be retried automatically; reopen APRIL to review it."
            if not error and status == "complete" and chat_id and mid:
                try:
                    from space_updates import capture
                    capture(bridge, owner, ident, chat_id, mid)
                except Exception:
                    # A local draft issue must never retry a completed model request.
                    error = "The scheduled task completed. Check its conversation because the Space update was unavailable."
        finally:
            _clear_busy(bridge, error, running, status)
        if error or should_notify:
            if hasattr(bridge, "_record_completion"):
                try:
                    bridge._record_completion(owner, "schedule:"+ident+":"+str(run_id or job.get("last_run", "")),
                        "schedule", "failed" if error else status, chat_id)
                except Exception:
                    pass  # Notification failure never retries or alters scheduled work.
            elif not error:
                notify_finished(job["title"])


def tick(bridge, immediate=False):
    with bridge.guard:
        now = time.monotonic()
        registry=getattr(bridge,"tasks",None)
        active=registry.active() if registry is not None else []
        exclusive=bridge.busy and not active
        if (not bridge.owner or exclusive or bridge._voice_context or
                registry is not None and (len(active)>=registry.maximum or any("scheduled" in row.resources for row in active)) or
                not immediate and now-bridge._last_schedule_check < 30):
            return False
        bridge._last_schedule_check = now
        # Local evidence-only preparation is separate from scheduled inference.
        # Separate bounded grants may start independent prepared tasks.
        if hasattr(bridge, "_personal_agent_store") and not getattr(bridge, "_private_view_chat", None):
            try:
                grants=getattr(bridge,"_follow_permissions",{})
                ready=bridge._personal_agent_store().auto_queue_due(bridge.owner,adaptive=grants) if grants else bridge._personal_agent_store().auto_queue_due(bridge.owner)
                if ready and getattr(bridge,"_follow_permissions",None) and bridge._start_authorized_followup(ready):
                    return True
            except Exception:
                bridge.error = "Could not prepare a local follow-up. Review your responsibilities; no follow-up was started."
        try:
            if (getattr(bridge,"_checkins",None) and not getattr(bridge,"_private_view_chat",None)
                    and bridge._tick_checkins()):
                return True
            job = bridge.schedules.claim(bridge.owner)
        except Exception:
            bridge.error = "Could not read scheduled work. No scheduled request was started."
            return False
        if not job:
            return False
        if registry is not None:
            running=registry.start(bridge.owner,"scheduled:"+job["id"],{"_scheduled":True})
            running.activity="Scheduled · "+job["title"]
            job["_task_state"]=running
        bridge.busy, bridge.cancel = True, False
        bridge.activity = "Scheduled · "+job["title"]
    if immediate:
        run_job(bridge, job)
    else:
        try:
            threading.Thread(target=run_job, args=(bridge, job), daemon=True, name="april-scheduled-work").start()
        except Exception:
            error = "The scheduled worker could not start. Review the task before enabling it again."
            try:
                bridge.schedules.finish(job["owner"], job["id"], None, error)
            except Exception:
                error += " Reopen APRIL to recover its paused state."
            finally:
                _clear_busy(bridge, error,job.get("_task_state"))
            return False
    return True
