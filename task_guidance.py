"""Local task suggestions and bounded workflow guidance, without inferred grants."""
import re

from chat import ChatError

CAPABILITY_LABELS = {"web": "Web search", "github": "GitHub", "datasets": "Selected datasets", "execution": "Local coding runtime",
                     "browser": "Browser", "desktop": "Desktop apps", "images": "Images", "connected_apps": "Connected apps",
                     "project_knowledge": "Project knowledge"}


def selected_capabilities(options):
    value = set()
    for field, label in (("web", "web"), ("execute", "execution"), ("browser", "browser"),
                         ("desktop", "desktop"), ("images", "images"), ("datasets", "datasets")):
        if options.get(field):
            value.add(label)
    providers = options.get("providers", ())
    if providers:
        value.add("connected_apps")
    if "github" in providers:
        value.add("github")
    return value


def task_kind(query):
    # This classification suggests a workflow; it cannot choose permissions or
    # diagnose intent. Unrecognized languages retain the general workflow.
    text = query.casefold()
    if re.search(r"\b(debug|repository|repo|refactor|bug|unit test|pull request|coding|commit)\b", text):
        return "code"
    if re.search(r"\b(research|sources?|compare|latest|current|today|verify|fact.check|evidence)\b", text):
        return "research"
    if re.search(r"\b(csv|xlsx|spreadsheet|dataset|histogram|correlation|statistics|analy[sz]e)\b", text):
        return "data"
    if re.search(r"\b(teach|quiz|learn|study|flashcards?|explain)\b", text):
        return "learn"
    if re.search(r"\b(draft|rewrite|revise|write|presentation|document|email)\b", text):
        return "write"
    return "general"


def workflow_guidance(query, options):
    kind = task_kind(query)
    if options.get("mode") == "research":
        kind = "research"
    elif options.get("mode") == "code":
        kind = "code"
    authorized = selected_capabilities(options)
    modes = {
        "code": "Ground changes in actual source, identify the acceptance condition, inspect dependencies, implement a complete change, and use relevant available tests. Preserve user edits. Report actual commands and outcomes; a proposed test is not a passing test.",
        "research": "Resolve the question through dated sources where available. Plan useful independent searches, compare primary evidence, check material contradictions and identify unanswered parts. Distinguish page retrieval from source verification. Deliver the synthesis with citations close to the supported claims.",
        "data": "Check column types, missing values and the true row coverage before computing. Use selected dataset tools for full-table calculations where available. Label units, assumptions and sample limits. Connect each chart to the computation and actual source.",
        "learn": "Explain at the learner's level, use a concrete example and check understanding. Correct misconceptions directly. Respect requests for a direct answer or a different learning format.",
        "write": "Produce the requested writing or revision in the user's language and format. Preserve stated facts, audience and tone. Use an editable artifact when useful and available; verify the actual output before claiming it exists.",
        "general": "Answer the current question directly. Use tools only when their evidence or action is needed. For a multi-part request, resolve its important parts before finishing, with explicit limits where evidence is unavailable.",
    }
    result = "\nTask guidance (a local suggestion; the actual request takes precedence): " + modes[kind]
    result += "\nSelected optional capabilities: " + (", ".join(CAPABILITY_LABELS[key] for key in sorted(authorized)) or "none") + ". This list does not add tool access. Follow the actual available tool schemas and current grants."
    result += "\nChoose the minimum useful tool calls, batch independent reads where supported, and replan when fresh evidence changes the task. Retain corrections across follow-ups. Before completion, distinguish completed actions, partial results, blocked prerequisites and unverified claims. Do not invent capabilities or receipts."
    if options.get("study"):
        result += ("\nThe owner enabled Study mode for this turn. Start with one concise diagnostic question when level or goal is unknown, "
                   "then teach in small steps with active recall and feedback. Adapt to the learner's answers; offer a hint before the solution when appropriate. "
                   "Give a direct answer if requested. If asked for saved flashcards, provide a JSON array of objects with front, back and optional source fields, "
                   "suitable for the Study cards editor; explain that the learner must review and save the cards. Do not claim cards were saved or learning was mastered.")
    return result


def tool_inventory_guidance(schemas, web=False):
    """Describe the actual registered tool surface; never infer or add a grant."""
    names = []
    for schema in schemas:
        if not isinstance(schema, dict):
            continue
        namespace = schema.get("name", "") if schema.get("type") == "namespace" else ""
        if not isinstance(namespace, str):
            continue
        for tool in schema.get("tools", []) if namespace else [schema]:
            if not isinstance(tool, dict):
                continue
            name = tool.get("name", "")
            if not isinstance(name, str):
                continue
            full = namespace + "." + name if namespace else name
            if isinstance(full, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,159}", full):
                names.append(full)
    if web:
        names.append("web_search")
    inventory = ", ".join(dict.fromkeys(names)) or "none"
    return ("\nRegistered tools for this turn: " + inventory + ". "
            "Choose a plan that these actual tools can execute. Tool availability does not establish source truth, "
            "a completed action or permission to perform a write. If a required capability is absent, finish the useful "
            "supported parts and identify the concrete prerequisite. Never imitate an unavailable tool or claim it ran.")


def composer_suggestions(query, available=(), selected=(), recommended=()):
    if not isinstance(query, str) or len(query) > 16000:
        raise ChatError("Keep the local composer preview within 16,000 characters.")
    kind = task_kind(query)
    needed = {"research": ("web",), "code": ("github", "execution"), "data": ("datasets",),
              "write": (), "learn": (), "general": ()}[kind]
    available, selected = set(available), set(selected)
    suggestions = []
    for key in dict.fromkeys([*needed, *recommended]):
        if key not in CAPABILITY_LABELS or key in selected:
            continue
        suggestions.append({"capability": key, "label": CAPABILITY_LABELS[key], "ready": key in available,
                            "reason": "Recommended by the selected assistant" if key in recommended else "May help with this request",
                            "action": "Review turn options" if key in available else "Open setup"})
    followups = {
        "research": ["Compare the strongest evidence and explain any disagreements.", "Check the claims against current primary sources."],
        "code": ["Show the smallest complete fix and how to verify it.", "Explain the remaining risks in this change."],
        "data": ["Check missing values and summarize the full dataset.", "Create a chart and explain what it shows."],
        "write": ["Revise this for clarity while keeping my meaning.", "Make this more concise and keep the key details."],
        "learn": ["Give me a concrete example, then check my understanding.", "Create five flashcards with questions and answers."],
        "general": ["Explain the reasoning with a concrete example.", "What should I do next based on this result?"],
    }
    return {"kind": kind, "suggestions": suggestions[:5], "followups": followups[kind], "local_only": True,
            "note": "Suggestions stay local. Choosing one prepares a draft or opens settings; it does not send a request or enable a tool."}
