"""A local catalog of real capabilities and setup boundaries; no discovery IO."""
from connections import PROVIDERS


def directory(capabilities, connections, writes, *, signed_in, checks=()):
    rows = []

    def add(ident, label, group, ready, detail, action, permission):
        rows.append({"id": ident, "label": label, "group": group,
                     "state": "ready" if signed_in and ready else "needs_setup",
                     "detail": detail, "action": action, "permission": permission})

    add("chat", "Chat and reasoning", "Create", signed_in,
        "Uses the models available through this ChatGPT sign-in. Model discovery alone does not verify a completed reply.", "chat",
        "Only submitted messages and selected context reach the model.")
    add("research", "Web research and weather", "Research", signed_in,
        "Source-backed web responses plus explicit place search and weather snapshots. Web availability follows model and account policy.", "research",
        "Enable Web for the submitted turn. Weather uses Open-Meteo with the requested location.")
    add("files", "Files, documents and data", "Create", signed_in,
        "Local file excerpts, saved document revisions, editable exports and bounded dataset queries.", "library",
        "Select files, datasets or project retrieval. Exports use a native save dialog.")
    add("space", "Space: pages, workbooks and slides", "Create", signed_in,
        "Versioned local editors, response imports, source revision checks and reviewed exports.", "space",
        "Local account/project items. Source refresh uses saved evidence; no remote provider read or sharing is implied.")
    add("responsibilities", "Ongoing responsibilities", "Automate", signed_in,
        "Persistent objectives, due reviews and evidence-bound next actions linked to work and schedules.", "responsibilities",
        "Queue a reviewed next action as saved work. Running it still uses the existing selected tools and permissions.")
    add("briefing", "Daily briefing", "Automate", signed_in,
        "Prioritized saved-work, reminder, responsibility and schedule metadata, with an editable focus and optional daily runs.", "briefing",
        "Preview locally, draft in chat or review a read-only schedule. Select source categories, apps and web access explicitly.")
    add("packages", "Versioned plugin packages", "Extensions", signed_in,
        "Import, review, update and restore data-only instruction packages with connection setup guidance.", "packages",
        "Packages never connect services or grant tools. Select the installed skill and allowed tools for each message.")
    add("assistants", "Custom assistants and study", "Create", signed_in,
        "Versioned instructions, reviewed flashcards and local recall practice.", "assistants",
        "Select an assistant or Study mode per turn. Instructions do not grant tools or app access.")
    execution = capabilities.get("execution") or {}
    add("coding", "Coding workspace", "Build", execution.get("enabled"),
        "Restricted local Codex execution, workspace edits, verification and reviewed publication.", "coding",
        "Choose a workspace and enable the supported runtime, then select Execute for the turn.")
    add("images", "Image generation and editing", "Create", capabilities.get("images"),
        "Uses the configured image provider. Image-provider access is separate from text sign-in.", "capabilities",
        "Connect in Capabilities, select Images for the turn, and review generation or editing requests.")
    voice = capabilities.get("voice") or {}
    add("voice", "Native speech and dictation", "Device", voice.get("available"),
        "On-device speech and native replies. Meeting notes on macOS 15 or later can capture microphone and system audio with your approval.", "voice",
        "Microphone and speech access start from your explicit action. No cloud recognition fallback.")
    realtime = capabilities.get("realtime_voice") or {}
    add("realtime-audio", "Real-time audio conversations", "Device", realtime.get("connected"),
        "Speech-to-speech audio uses a separately configured API connection, with optional reviewed conversation context and captions.", "voice",
        "Connect the audio service explicitly. Microphone permission, API billing and session scope are separate from text sign-in.")
    add("browser", "Browser interaction", "Device", capabilities.get("browser"),
        "A visible browser with bounded tools and reviewed actions.", "capabilities",
        "Enable a session and select Browser for the turn; each sensitive action remains reviewed.")
    desktop = capabilities.get("desktop") or {}
    add("desktop", "Desktop interaction", "Device", desktop.get("enabled"),
        "Read and interact with explicitly selected macOS applications.", "capabilities",
        "Select apps and grant accessibility access, then select Desktop for the turn.")
    add("memory", "Memory and knowledge", "Personalize", signed_in,
        "Approved memories, scoped retrieval, revision-bound corrections and linked local project documents.", "memory",
        "Review suggested memories and enable retrieval. Temporary chats do not create durable memories.")
    add("schedules", "Local goals and schedules", "Automate", signed_in,
        "Dependency-aware work, reminders, read-only schedules and change monitors. Local runs require an awake Mac.", "schedules",
        "Choose the task, timing, sources and notification policy. Interrupted work needs review.")
    remote = capabilities.get("remote_worker") or {}
    add("remote", "Remote read-only worker", "Automate", remote.get("connected"),
        "Independent worker with job receipts and optional result collection, phone access and isolated coding checks.", "remote",
        "Provision a worker and its own credentials, then connect explicitly. APRIL does not deploy hosting automatically.")
    checks = {row.get("provider"): row for row in checks if isinstance(row, dict)}
    for provider, label in PROVIDERS.items():
        connected = bool(connections.get(provider))
        check = checks.get(provider) or {}
        add("provider:" + provider, label, "Connected apps", connected,
            ("Connected locally. " if connected else "Requires a separate provider connection. ") +
            ("Reviewed actions are enabled." if writes.get(provider) else "Read-only access; reviewed writes are a separate choice."), "providers",
            "Select this app or All connected apps for the turn. A stored connection is not a live health check.")
        rows[-1].update(provider=provider, last_check=check or None)
        if connected and check and check.get("state") != "ready":
            rows[-1]["state"] = "needs_attention"
    for extension in capabilities.get("extensions") or []:
        enabled = extension.get("tools", 0)
        add("extension:" + extension["id"], extension["name"], "Extensions", bool(enabled),
            str(enabled) + " enabled tools of " + str(extension.get("discovered_tools", enabled)) + " discovered. " + extension.get("url", ""),
            "extensions", "Tool discovery, allowlisting, per-turn selection and native call review remain required.")
    return {"items": rows, "network_checked": False,
            "note": "Local readiness only. Opening this directory does not connect, install, grant access or test a provider.",
            "extension_note": "Connect a compatible HTTP MCP endpoint in Capabilities, then select its allowed tools. Optional marketplace packages are reviewed in Manage plugin packages."}
