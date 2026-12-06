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
    demanding=options.get("mode") in {"code","research","work"} or "code" in kinds or "research" in kinds
    target="high" if demanding or len(kinds)>=3 else "medium" if len(kinds)>1 or "data" in kinds or len(request)>1500 else "low"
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
