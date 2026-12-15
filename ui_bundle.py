"""Bundle only fixed, trusted UI modules into the offline WebView."""
import json
import re
from pathlib import Path

from native_bridge import UI_METHODS

MODULES = (
    "extension_ui.js", "memory_work_ui.js", "artifact_workspace_ui.js", "desktop_ui.js", "native_voice_ui.js", "production_ui.js",
    "coding_workflow_ui.js", "integration_ui.js", "coding_lifecycle_ui.js", "remote_work_ui.js", "infinity_ui.js",
    "media_workflow_ui.js", "recording_analysis_ui.js", "memory_profile_ui.js", "preview_ui.js", "task_ui.js", "parallel_tasks_ui.js", "followup_ui.js", "reasoning_ui.js",
    "coding_acceptance_ui.js", "research_ui.js", "response_evaluation_ui.js", "experience_ui.js", "analytics_ui.js",
    "intelligence_ui.js", "workspace_hub_ui.js", "realtime_voice_ui.js", "information_ui.js", "task_assistance_ui.js",
    "output_workflows_ui.js", "space_ui.js", "scientific_ui.js",
    "intelligence_experience_ui.js", "plugin_panels_ui.js", "plugin_packages_ui.js", "personal_agent_ui.js", "responsibility_monitor_ui.js", "daily_briefing_ui.js",
    "coding_agent_ui.js", "code_projects_ui.js", "turn_assistance_ui.js", "smart_work_ui.js", "private_chats_ui.js", "assistant_desktop_ui.js", "build_ui.js", "capture_ui.js", "studio_ui.js", "persistent_ui.js", "activity_ui.js", "team_ui.js", "chat_shell_ui.js",
    "chat_design_ui.js", "project_intelligence_ui.js",
)
STYLESHEET = "chat_design.css"
ASSETS = (*MODULES, STYLESHEET)


def load_ui(root=None, *, channel=None):
    root = Path(root) if root is not None else Path(__file__).resolve().parent
    html = (root / "april.html").read_text(encoding="utf-8")
    if channel is not None:
        if not re.fullmatch(r"[0-9a-f]{64}", channel):
            raise ValueError("Invalid WebKit channel.")
        config = json.dumps([channel, sorted(UI_METHODS)])
        html = html.replace("/* APRIL_BRIDGE */null", config, 1)
    scripts = []
    for name in MODULES:
        source = (root / name).read_text(encoding="utf-8")
        # Code is a packaged application asset, never a model response or path
        # from the WebView. Avoid prematurely closing its HTML script element.
        source = source.replace("</script", "<\\/script")
        scripts.append("<script>\n"+source+"\n</script>")
    styles = (root / STYLESHEET).read_text(encoding="utf-8")
    # The shell installs base styles dynamically. Load the desktop theme before its controls measure layout.
    scripts.insert(MODULES.index("chat_design_ui.js"), "<style>\n"+styles+"\n</style>")
    return html.replace("<!-- APRIL_MODULES -->", "\n".join(scripts))
