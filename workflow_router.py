"""Choose an execution workflow locally, without changing a capability grant.

Auto is a composer preference. The selected workflow is frozen in the saved
continuation; resuming a task must not reinterpret a checkpoint as a new task.
This is deliberately a transparent heuristic, not a model-quality assessment.
"""
import re

from task_intelligence import classify_task


_CODE_ACTION = re.compile(
    r"\b(?:debug|refactor|implement|patch|coding)\b|"
    r"\b(?:fix|change|edit|build|create|write|test|review|inspect|audit|update|run)\b"
    r".{0,100}\b(?:code|app|repository|repo|function|component|module|program|script|"
    r"python|javascript|typescript|rust|java|swift|sql|tests?|bug|pull request)\b|"
    r"\b(?:code|repository|repo|program|script)\b.{0,60}\b(?:fails?|broken|crash|bug)\b",
    re.I | re.S,
)
_EXPLANATION = re.compile(
    r"^\s*(?:(?:please|can you|could you)\s+)?(?:explain|what (?:is|are|does)|"
    r"define|teach me|help me understand|how does)\b", re.I,
)
_CODE_DELIVERY = re.compile(
    r"\b(?:push|merge|publish|commit|deploy|ship|revert|cherry[- ]pick)\b.{0,100}"
    r"\b(?:git(?:hub)?|branch|main|repo(?:sitory)?|pull request|PR|commit|changes?|implementation)\b", re.I)
_DELIVERABLE = re.compile(
    r"\b(?:create|make|generate|prepare|export|save|edit|revise|rewrite|draft|"
    r"calculate|compute|analy[sz]e|plot|visuali[sz]e)\b", re.I,
)


def resolve_workflow(request, options, *, resumed=False, has_materials=False):
    """Describe the effective workflow; the input options are never mutated."""
    selected = options.get("mode", "chat")
    automatic = options.get("auto_route", False)
    if resumed or not automatic:
        return {"mode": selected, "source": "continuation" if resumed else "owner",
                "reason": "Keeping the saved task workflow." if resumed else "Using the workflow you selected.",
                "automatic": bool(automatic), "grants_changed": False}

    text = request if isinstance(request, str) else ""
    # Preserve late corrections as well as the beginning of a long request.
    if len(text) > 16000:
        text = text[:8000] + "\n" + text[-7999:]
    classification = classify_task(text, semantic=options.get("semantic_planning", False))
    kinds = set(classification["intents"])
    code_action = bool(_CODE_ACTION.search(text) or
                       (_CODE_DELIVERY.search(text) and not _EXPLANATION.search(text)))
    explanation = bool(_EXPLANATION.search(text)) and not code_action
    code_selected = bool(options.get("execute") or options.get("code_projects"))
    optional_tools = any(options.get(key) for key in
                         ("browser", "desktop", "images", "connector", "extensions", "datasets", "analytics"))

    if text.strip() and (code_action or "code" in kinds and not explanation and
                         (code_selected or "learn" not in kinds)):
        mode, reason = "code", "This request involves inspecting, changing or testing software."
    elif "research" in kinds and not explanation:
        if options.get("web"):
            mode, reason = "research", "This request needs source comparison or investigation, and web research is selected."
        else:
            mode, reason = "work", "This request needs investigation. Web research remains off; only selected sources are available."
    elif text.strip() and (has_materials or optional_tools or
                           "data" in kinds and not explanation or
                           "write" in kinds and _DELIVERABLE.search(text) or
                           len(kinds - {"general", "learn"}) > 1 or len(text) > 1500):
        mode, reason = "work", "This request has a deliverable, selected material or several steps to track."
    else:
        mode, reason = "chat", "A direct conversation or explanation fits this request."
    if options.get("_private_chat") and mode not in {"chat", "research"}:
        mode, reason = "chat", "This private conversation keeps work inside its encrypted chat and selected research scope."
    return {"mode": mode, "source": "local_router", "reason": reason,
            "automatic": True, "intents": classification["intents"],
            "matching": classification["method"], "grants_changed": False,
            "note": "Auto selects the workflow only. Model, effort, tool selections, approvals and spending limits stay as selected."}


def route_options(request, options, *, resumed=False, has_materials=False, current_request=None):
    """Return a detached options mapping with the route receipt attached."""
    from turn_assistance import suggestions
    hint = suggestions(request if current_request is None else current_request)
    enabled = bool(not resumed and options.get("auto_route") and options.get("smart_web")
                   and not options.get("_private_chat") and not options.get("web") and hint["web"])
    if enabled:
        options = {**options, "web": True}
    route = resolve_workflow(request, options, resumed=resumed, has_materials=has_materials)
    if not resumed:
        route.update(web_automatically_selected=enabled, suggested_apps=hint["apps"])
        if enabled:
            route["note"] = "The chat's automatic search preference selected web access for this request. Other tool permissions remain unchanged."
        if enabled and route["mode"] != "code":
            route.update(mode="research", reason="Current information requested. Using the automatic web option you enabled.")
    return {**options, "mode": route["mode"], "_workflow_route": route}
