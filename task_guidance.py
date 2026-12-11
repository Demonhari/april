"""Local task suggestions and bounded workflow guidance, without inferred grants."""
import re

from chat import ChatError
from assistant_quality import contract_guidance
from task_intelligence import PATTERNS as _INTENT_PATTERNS, classify_task

CAPABILITY_LABELS = {"web": "Web search", "github": "GitHub", "datasets": "Selected datasets", "execution": "Local coding runtime",
                     "browser": "Browser", "desktop": "Desktop apps", "images": "Images", "connected_apps": "Connected apps",
                     "project_knowledge": "Project knowledge", "analytics": "Sandboxed Python analysis",
                     "code_projects": "Selected coding projects"}


def selected_capabilities(options):
    value = set()
    for field, label in (("web", "web"), ("execute", "execution"), ("browser", "browser"),
                         ("desktop", "desktop"), ("images", "images"), ("datasets", "datasets"),
                         ("analytics", "analytics"), ("code_projects", "code_projects")):
        if options.get(field):
            value.add(label)
    providers = options.get("providers", ())
    if providers:
        value.add("connected_apps")
    if "github" in providers:
        value.add("github")
    return value


def task_intents(query, *, semantic=False, embedder=None):
    # This classification suggests a workflow; it cannot choose permissions or
    # diagnose intent. Keep every detected branch of a compound request instead
    # of losing data or writing work to the first regex match.
    return classify_task(query, semantic=semantic, embedder=embedder)["intents"]


def task_kind(query):
    return task_intents(query)[0]


def presentation_guidance(query):
    """Response-form hints only, never additional tools or grants."""
    text = query[:16000] if isinstance(query, str) else ""
    hints = []
    if re.search(r"\b(?:plain text|no (?:charts?|tables?|images?|visuals?)|text only|just (?:the )?answer)\b", text, re.I):
        hints.append("Honor the explicit plain or limited output request; do not add decorative components.")
    else:
        if re.search(r"\b(?:compare|comparison|versus|pros and cons)\b", text, re.I):
            hints.append("For comparable attributes use a compact table when useful; explain decisive differences in prose.")
        if re.search(r"\b(?:chart|graph|plot|visuali[sz]e|trend|distribution|breakdown)\b", text, re.I):
            hints.append("Use supported charts or diagrams only for actual supplied or computed data; label units and assumptions.")
        if re.search(r"\b(?:draft|write|rewrite|polish|revise)\b.{0,100}\b(?:email|message|letter|memo|proposal|post)\b", text, re.I):
            hints.append("Produce the complete copyable draft in an editable draft block when useful.")
        if re.search(r"\b(?:create|generate|export|save|make|deliver)\b.{0,100}\b(?:pdf|docx|word document|xlsx|excel|spreadsheet|pptx|powerpoint|slide deck|presentation)\b", text, re.I):
            hints.append("Prepare the actual requested artifact in a supported editable format, check available validation evidence, and never claim a file was saved before native export.")
    if re.search(r"\b(?:today|latest|current|right now|live|as of|this week)\b", text, re.I):
        hints.append("Treat recency as material; compare dates using authorized sources. If current evidence is unavailable, state a dated limitation rather than inventing a current result.")
    if re.search(r"\b(?:implement|push|deploy|publish|send|book|delete|run)\b", text, re.I):
        hints.append("Separate requested actions from prose: use actual approved routes and receipts. A draft, local edit or accepted request is not proof of publication or completion.")
    return ("\nResponse presentation hints (heuristic; actual request and permissions take precedence): " + " ".join(hints)) if hints else ""


def workflow_guidance(query, options):
    kinds = task_intents(query, semantic=options.get("semantic_planning", False))
    mode = options.get("mode")
    if mode in {"research", "code"}:
        kinds = [mode, *(kind for kind in kinds if kind not in {mode, "general"})]
    authorized = selected_capabilities(options)
    modes = {
        "code": "Ground findings in actual source and inspect dependencies. If implementation was requested, identify the acceptance condition, implement a complete change and use relevant available tests. For an inspection or comparison, report findings without treating the review as authorization to edit or publish. Preserve user edits. Report actual commands and outcomes; a proposed test is not a passing test.",
        "research": "Resolve the question through dated sources where available. Plan useful independent searches, compare primary evidence, check material contradictions and identify unanswered parts. Distinguish page retrieval from source verification. For each important claim keep its actual source, relevant passage, date, coverage and any conflicting source. Read originals rather than relying on discovery snippets. Revisit the plan when sources disagree or leave a decisive question unanswered. Deliver the synthesis with citations close to the supported claims.",
        "data": "Check column types, missing values and the true row coverage before computing. Use selected dataset tools for full-table calculations where available. Label units, assumptions and sample limits. Connect each chart to the computation and actual source.",
        "learn": "Explain at the learner's level, use a concrete example and check understanding. Correct misconceptions directly. Respect requests for a direct answer or a different learning format.",
        "write": "Produce the requested writing or revision in the user's language and format. Preserve stated facts, audience and tone. Use an editable artifact when useful and available; verify the actual output before claiming it exists.",
        "general": "Answer the current question directly. Use tools only when their evidence or action is needed. For a multi-part request, resolve its important parts before finishing, with explicit limits where evidence is unavailable.",
    }
    result = "\nTask guidance (a local suggestion; the actual request takes precedence): " + " ".join(modes[kind] for kind in kinds)
    if len(kinds) > 1:
        result += " Cover all requested parts (" + ", ".join(kinds) + ") in one coherent result. Reuse relevant evidence across parts; do not complete only the first recognized task."
    result += "\nSelected optional capabilities: " + (", ".join(CAPABILITY_LABELS[key] for key in sorted(authorized)) or "none") + ". This list does not add tool access. Follow the actual available tool schemas and current grants."
    result += "\nChoose the minimum useful tool calls, batch independent reads where supported, and replan when fresh evidence changes the task. Retain corrections across follow-ups. Before completion, distinguish completed actions, partial results, blocked prerequisites and unverified claims. Do not invent capabilities or receipts."
    if options.get("study"):
        result += ("\nThe owner enabled Study mode for this turn. Start with one concise diagnostic question when level or goal is unknown, "
                   "then teach in small steps with active recall and feedback. Adapt to the learner's answers; offer a hint before the solution when appropriate. "
                   "Give a direct answer if requested. If asked for saved flashcards, provide a JSON array of objects with front, back and optional source fields, "
                   "suitable for the Study cards editor; explain that the learner must review and save the cards. Do not claim cards were saved or learning was mastered.")
    return result + presentation_guidance(query) + contract_guidance(query)


def registered_tools(schemas, web=False):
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
    return list(dict.fromkeys(names))


def tool_inventory_guidance(schemas, web=False):
    """Describe the actual registered tool surface; never infer or add a grant."""
    inventory = ", ".join(registered_tools(schemas, web)) or "none"
    return ("\nRegistered tools for this turn: " + inventory + ". "
            "Choose a plan that these actual tools can execute. Tool availability does not establish source truth, "
            "a completed action or permission to perform a write. If a required capability is absent, finish the useful "
            "supported parts and identify the concrete prerequisite. Never imitate an unavailable tool or claim it ran.")


# Source hints affect recommendations/ranking only, never registration or grants.
_SOURCE_NAMES = {
    "github": r"\b(?:github|pull requests?|repository|repo|commits?)\b",
    "render": r"\b(?:render|deployments?|deploy logs?)\b",
    "gmail": r"\b(?:gmail|inbox|e-?mails?|mail thread)\b",
    "calendar": r"\b(?:calendar|meetings?|appointments?|availability)\b",
    "drive": r"\b(?:google drive|google docs|google sheets|drive files?)\b",
    "slack": r"\b(?:slack|channels?)\b",
    "notion": r"\bnotion\b",
    "dropbox": r"\bdropbox\b",
    "microsoft": r"\b(?:microsoft 365|outlook|onedrive|sharepoint)\b",
    "linear": r"\blinear\b",
    "clickup": r"\bclick\s?up\b",
}


def source_hints(query):
    text = query[:16000]
    if not re.search(r"\b(?:check|find|search|look|read|review|summari[sz]e|show|list|what|when|compare|inspect|fetch|verify|monitor)\b", text, re.I):
        return []
    return [provider for provider, pattern in _SOURCE_NAMES.items() if re.search(pattern, text, re.I)]


def execution_plan(query, options, schemas):
    """A bounded, inspectable routing hint built exclusively from actual tools."""
    classification = classify_task(query, semantic=options.get("semantic_planning", False))
    kinds = classification["intents"]
    if options.get("mode") in {"research", "code"}:
        kinds = list(dict.fromkeys([options["mode"], *(kind for kind in kinds if kind != "general")]))
    actual = registered_tools(schemas, options.get("web", False))
    select = lambda *prefixes: [name for name in actual if any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes)]
    # Connector tools are registered under connected or connected_<provider>,
    # not just the provider's display name. Use the real selected schema only.
    def read_route(name):
        leaf = name.rsplit(".", 1)[-1]
        return bool(re.match(r"^(?:search|list|get|read|fetch|inspect|describe|status|snapshot|open|navigate)(?:_|$)", leaf))
    connected_reads = [name for name in actual if
                       (name.startswith("connected.") or name.startswith("connected_")) and read_route(name)]
    steps = []
    hinted_sources = source_hints(query)
    if hinted_sources or any(kind in kinds for kind in ("research", "code", "data")) or re.search(r"\b(find|search|review|summari[sz]e)\b", query[:16000], re.I):
        discovery = select("web_search", "live_info", "github", "workspace", "knowledge", "connected_search", "browser", "desktop", "gmail", "drive", "render", "code_projects.list", "analytics.status", "datasets.describe", "datasets.list")
        candidates = list(dict.fromkeys([*[name for name in discovery if name == "web_search" or name.startswith("live_info.") or read_route(name)], *connected_reads]))
        # Rank already registered named-provider routes ahead of generic ones.
        # Preserve other authorized candidates for compound requests.
        selected_providers = options.get("providers", ())
        single_hint = len(selected_providers) == 1 and selected_providers[0] in hinted_sources
        preferred = [name for name in candidates if (single_hint and name.startswith("connected.")) or any(name.startswith((provider + ".", "connected_" + provider + ".")) for provider in hinted_sources)]
        steps.append({"phase": "gather", "tools": list(dict.fromkeys([*preferred, *candidates])),
                      "done_when": "The relevant actual sources, dates, revisions and coverage are known; unavailable sources are explicit."})
    if "data" in kinds:
        steps.append({"phase": "compute", "tools": select("datasets", "april", "analytics.run", "execution.run"),
                      "done_when": "Calculations use the intended rows and units, with concrete computation results and stated coverage."})
    # A prohibition or request to review a publication is not an edit request.
    # This only shapes guidance; authorization remains in the actual tools.
    edit_actions = re.finditer(r"\b(?:implement|fix|repair|patch|refactor|modify|change|update|build|create|write|run|test)\b", query[:16000], re.I)
    change_requested = any(not re.search(r"\b(?:do not|don't|never|without|no)\s+(?:\w+\s+){0,2}$",
                                         query[max(0, action.start() - 45):action.start()], re.I)
                           for action in edit_actions)
    inspection_only = bool(re.search(
        r"\b(?:read.only|review only|inspection only|do not (?:edit|change|modify)|no (?:edits|changes))\b",
        query[:16000], re.I))
    # An implementation can be requested without committing or publishing it.
    # Keep that distinct from a genuine read-only investigation.
    if "code" in kinds and change_requested and not inspection_only:
        steps.append({"phase": "change", "tools": select("execution.run", "code_projects.run"),
                      "done_when": "The requested change or exact reviewable proposal is complete, with available verification receipts."})
    if "write" in kinds or "learn" in kinds:
        steps.append({"phase": "compose", "tools": select("artifacts"),
                      "done_when": "The requested deliverable covers its audience, format and substantive requirements; an artifact has an actual receipt."})
    if steps and "work.review" in actual:
        steps.append({"phase": "review", "tools": ["work.review"],
                      "done_when": "Unfinished acceptance conditions, failed attempts and uncertain actions are disclosed using actual recorded evidence."})
    for index, step in enumerate(steps):
        step.update(id=step["phase"], depends_on=[steps[index - 1]["phase"]] if index else [],
                    status="ready" if not index else "pending")
        step["tool_support"] = "registered" if step["tools"] else "supplied evidence or response only"
        if step["phase"] == "change" and not step["tools"]:
            step.update(status="blocked", tool_support="unavailable", blocker=
                        "Applying source changes requires a selected coding runtime or coding project. A document preview tool cannot edit source files.")
    return {"intents": kinds, "classification": classification, "steps": steps[:5], "tool_names": actual,
            "parallel_read_limit": 4, "grants_changed": False,
            "verification": "Check the requested outcome against actual evidence and receipts; partial results and proposals are not completed actions."}


def execution_guidance(query, options, schemas):
    plan = execution_plan(query, options, schemas)
    if not plan["steps"]:
        return "\nAnswer directly when the current task does not need tools. Do not force a workflow onto a simple exchange."
    lines = ["\nAdaptive execution guidance (internal; the user's actual request takes precedence):"]
    if len(plan["intents"]) > 1:
        lines.append("Resolve the combined " + ", ".join(plan["intents"]) + " request without dropping its later parts.")
    for step in plan["steps"]:
        tools = ", ".join(step["tools"][:24]) or "no matching tools registered; use supplied evidence and state only concrete blockers"
        lines.append(step["phase"].title() + ": " + step["done_when"] + " Available routes: " + tools + ".")
        if step.get("blocker"):
            lines.append(step["blocker"])
    if "analytics.run" in plan["tool_names"] and "data" in plan["intents"]:
        lines.append("The selected analytics session supports bounded Python computation. Inspect its actual status and supplied inputs, run code there when useful, and cite the returned outputs and row coverage. A session or proposed script alone is not an executed calculation.")
    if "code_projects.run" in plan["tool_names"] and "code" in plan["intents"]:
        lines.append("Use code_projects.list to identify the selected project IDs when registered. code_projects.run can coordinate tasks across those projects with explicit dependencies. Independent changes may run together; integration or consumers must depend on their prerequisites. Report each project's actual diff, tests and failures.")
    if "connected_search.search" in plan["tool_names"]:
        lines.append("For a topic spanning selected connected apps, connected_search.search can discover relevant sources concurrently. Choose only relevant selected apps. Read promising originals before making content claims; retain each provider's search scope and failures.")
    if "work.plan" in plan["tool_names"]:
        lines.append("For substantial work with dependent deliverables, save a concise work.plan with concrete acceptance conditions. Read work.plan_status for current revision and actual evidence IDs; use work.plan_progress to keep blockers and readiness current. Revise the plan when the user changes direction. A ready-for-review step or linked receipt is not certified completion, and the plan grants no additional capabilities.")
    lines.append("Run independent reads together, then resolve dependent reads and computations in order. After a failed lookup, change the query or use a different permitted source; do not repeat an identical failed call without a concrete reason. Stop when the outcome is sufficiently verified.")
    if re.search(r"\b(?:do not|don't|never)\s+(?:commit|push|publish|deploy)\b|\bno (?:commits|pushes)\b", query[:16000], re.I):
        lines.append("Respect the explicit publication restriction. Prepare and verify requested edits without the prohibited commit, push, publication or deployment. A restriction on publication is not a restriction on local edits.")
    lines.append(plan["verification"] + " Present the result with source attribution close to factual claims, and include only the next steps that remain necessary.")
    return "\n".join(lines)


def composer_suggestions(query, available=(), selected=(), recommended=(), *, semantic=False):
    if not isinstance(query, str) or len(query) > 16000:
        raise ChatError("Keep the local composer preview within 16,000 characters.")
    classification = classify_task(query, semantic=semantic)
    intents = classification["intents"]
    kind = intents[0]
    needs = {"research": ("web",), "code": ("github", "execution"), "data": ("datasets",),
             "write": (), "learn": (), "general": ()}
    needed = list(dict.fromkeys(key for intent in intents for key in needs[intent]))
    available, selected = set(available), set(selected)
    hinted_sources = source_hints(query)
    if hinted_sources and any(provider != "github" for provider in hinted_sources):
        needed.insert(0, "connected_apps")
    if "github" in hinted_sources:
        needed.insert(0, "github")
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
    return {"kind": kind, "intents": intents, "classification": classification, "suggestions": suggestions[:5], "followups": followups[kind], "local_only": True,
            "note": "Suggestions stay local. Choosing one prepares a draft or opens settings; it does not send a request or enable a tool."}
