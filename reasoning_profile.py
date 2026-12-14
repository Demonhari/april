"""Transparent local effort recommendations within the account's model catalog."""
from model_capabilities import reasoning_levels


def choose_effort(model, request, options):
    requested=options.get("effort","auto")
    if requested!="auto":
        return {"effort":requested,"source":"owner","reason":"Using the thinking effort you selected."}
    if not options.get("adaptive_effort"):
        return {"effort":"auto","source":"model_default","reason":"Using the provider's default thinking effort."}
    supported=reasoning_levels(model)
    if not supported:
        return {"effort":"auto","source":"model_default","reason":"No supported thinking levels are advertised; using Auto."}
    from task_intelligence import classify_task
    classified=classify_task(request,semantic=options.get("semantic_planning",False))
    kinds=classified["intents"]
    guided_work=options.get("auto_route") and options.get("mode")=="work"
    demanding=options.get("mode") in {"code","research"} or "code" in kinds or "research" in kinds or (
        options.get("mode")=="work" and (not guided_work or len(options.get("providers",()))>1))
    if demanding or len(kinds)>=3:
        target="high"
    elif guided_work or len(kinds)>1 or "data" in kinds or len(request)>1500:
        target="medium"
    else:
        target="low"
    order=("none","minimal","low","medium","high","xhigh","max")
    # Never silently escalate beyond the bounded recommendation. Unsupported
    # levels fall back to the closest available lower level, or provider Auto.
    usable=[level for level in order[:order.index(target)+1] if level in supported]
    effort=usable[-1] if usable else "auto"
    return {"effort":effort,"source":"local_recommendation",
            "reason":("Extra thinking for a task that needs investigation or several dependent parts." if target=="high" else
                       "Moderate thinking for calculations or a request with several parts." if target=="medium" else
                       "A lighter setting for a short, direct request."),
            "matching":classified["method"],"requested":"auto",
            "note":"A local task hint, not a measure of difficulty or answer quality. Manual effort takes precedence."}


def adapt_after_evidence(options, round_index, calls, characters, failed):
    """Step up only when observed tool use warrants it, within the approved budget."""
    if (options.get("effort", "auto") != "auto" or not options.get("adaptive_effort")
            or not options.get("auto_route") or options.get("_delegation_child")
            or options.get("_private_chat") or not calls):
        return
    current = options.get("_effective_effort")
    levels = ("none", "minimal", "low", "medium", "high")
    if current not in levels:
        return
    supported = reasoning_levels(options.get("_model_capabilities") or {})
    target = "high" if failed or calls>=4 or characters>=16000 or round_index>=3 else "medium"
    candidates = [level for level in levels[levels.index(current)+1:levels.index(target)+1] if level in supported]
    if not candidates:
        return
    new = candidates[-1]
    options["_effective_effort"] = new
    callback=options.get("_on_effort_change")
    if callback:
        callback({"round":round_index+1, "previous":current, "effort":new,
                  "tool_calls":calls, "evidence_characters":characters, "failed_tool":bool(failed)})


def adapt_to_followup(options, query):
    """Reevaluate reasoning on a real user correction without rerouting any tools."""
    if (not options.get("auto_route") or not options.get("adaptive_effort")
            or options.get("effort","auto")!="auto" or options.get("_delegation_child")
            or options.get("_private_chat")):
        return
    from workflow_router import resolve_workflow
    mode=resolve_workflow(query,options)["mode"]
    choice=choose_effort(options.get("_model_capabilities") or {},query,{**options,"mode":mode})
    effort=choice["effort"]
    previous=options.get("_effective_effort","auto")
    if effort=="auto" or effort==previous:
        return
    options["_effective_effort"]=effort
    callback=options.get("_on_effort_change")
    if callback:
        callback({"previous":previous,"effort":effort,"reason":"Follow-up message","workflow":mode})
