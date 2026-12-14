"""Validate only user-set generation choices; internal callbacks never come from UI."""
import re
from chat import ChatError
from model_capabilities import EFFORTS, validate_effort


def generation_options(value, model=None):
    if value is None:
        value = {}
    allowed = {"web", "effort", "connector", "mode", "speak", "execute", "browser", "images",
               "extensions", "skills", "desktop", "parallel", "research_domains", "research_plan",
               "auto_continue", "long_session", "max_segments", "max_minutes", "datasets", "assistant", "study",
               "semantic_planning", "adaptive_effort", "auto_route", "guided_auto", "smart_web", "route_skills", "repair_attempts", "code_projects", "analytics"}
    if not isinstance(value, dict) or set(value)-allowed:
        raise ChatError("Invalid generation settings.")
    for name in ("web", "speak", "execute", "browser", "desktop", "images", "parallel", "auto_continue", "long_session", "study", "semantic_planning", "adaptive_effort", "auto_route", "guided_auto", "smart_web", "route_skills"):
        if not isinstance(value.get(name, False), bool):
            raise ChatError("Invalid generation setting: "+name)
    effort = value.get("effort", "auto")
    if not isinstance(effort, str) or effort not in {"auto", *EFFORTS}:
        raise ChatError("Invalid thinking effort.")
    if model is not None:
        try:validate_effort(model,effort)
        except ValueError as exc:raise ChatError(str(exc)) from None
    mode = value.get("mode", "chat")
    if not isinstance(mode, str) or mode not in {"chat", "work", "code", "research"}:
        raise ChatError("Invalid experience.")
    from connections import PROVIDERS, turn_subset
    connector = value.get("connector", "")
    if not isinstance(connector, str) or (connector not in {"", "all", *PROVIDERS} and not turn_subset(connector)):
        raise ChatError("Invalid connected-app selection.")
    extensions = value.get("extensions", [])
    if (not isinstance(extensions, list) or len(extensions) > 12
            or any(not isinstance(e, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", e) for e in extensions)):
        raise ChatError("Select at most twelve extensions.")
    skills = value.get("skills", [])
    from assistant_profiles import validate_assistant_selection
    assistant = validate_assistant_selection(value.get("assistant"))
    datasets = value.get("datasets", [])
    projects = value.get("code_projects", [])
    analytics = value.get("analytics", "")
    if not isinstance(analytics, str) or analytics and not re.fullmatch(r"[a-f0-9]{48}", analytics):
        raise ChatError("Select a live Python session for this conversation.")
    if (not isinstance(projects, list) or len(projects) > 3 or any(not isinstance(item, str) or not re.fullmatch(r"[a-f0-9]{32}", item) for item in projects)):
        raise ChatError("Select at most three repository grants.")
    if (not isinstance(datasets,list) or len(datasets)>3 or any(not isinstance(item,str) or not re.fullmatch(r"[a-f0-9]{32}",item) for item in datasets)):
        raise ChatError("Select at most three open dataset snapshots.")
    if (not isinstance(skills, list) or len(skills) > 6 or
            any(not isinstance(s, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", s) for s in skills)):
        raise ChatError("Select at most six instruction skills.")
    domains = value.get("research_domains", [])
    if not isinstance(domains, list) or len(domains) > 20:
        raise ChatError("Use at most twenty research domains.")
    label = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    if any(not isinstance(d, str) or len(d) > 253
            or not re.fullmatch(r"(?:"+label+r"\.)+[a-zA-Z]{2,63}", d) for d in domains):
        raise ChatError("Use website domains without a scheme, path or wildcard.")
    plan = value.get("research_plan", "")
    if not isinstance(plan, str) or len(plan) > 8000:
        raise ChatError("Keep the research plan under 8,000 characters.")
    extended = value.get("long_session") and value.get("auto_continue") and value.get("mode") in ("work","code","research")
    for name, default, minimum, maximum in (("repair_attempts", 0, 0, 5), ("max_segments", 4, 1, 96 if extended else 12), ("max_minutes", 20, 1, 1440 if extended else 120)):
        selected = value.get(name, default)
        if type(selected) is not int or not minimum <= selected <= maximum:
            raise ChatError("Choose " + name.replace("_", " ") + " between " + str(minimum) + " and " + str(maximum) + ".")
    return {**value, "assistant": assistant, "study": value.get("study", False), "extensions": list(dict.fromkeys(extensions)), "skills": list(dict.fromkeys(skills)), "datasets":list(dict.fromkeys(datasets)), "code_projects":list(dict.fromkeys(projects)), "analytics":analytics,
            "research_domains": list(dict.fromkeys(d.lower() for d in domains)), "research_plan": plan}
