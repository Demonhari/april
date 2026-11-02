"""Model-free, anchored UI intent recognition for April's assistant shell.

UI navigation never becomes a privileged tool action. Ambiguous free text is
sent to the usual brain router instead of guessing an effect.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class NavigationCommand:
    target: str
    project_name: str | None = None


_NAV_PHRASES: tuple[tuple[str, str], ...] = (
    (r"(?:open|show|go to|display)(?: my)? settings", "settings"),
    (r"(?:open|show|display)(?: my)? (?:ai )?connections", "settings/connections"),
    (r"(?:open|show|display)(?: my)? (?:usage|token usage|spending)", "settings/usage"),
    (r"(?:open|show|display)(?: my)? (?:memory|memories)", "settings/memory"),
    (r"(?:open|show|display)(?: my)? reminders", "settings/reminders"),
    (r"(?:open|show|display)(?: my)? (?:status|readiness|diagnostics)", "settings/diagnostics"),
    (r"(?:open|show|display)(?: my)? (?:conversations|history|chats)", "drawer/conversations"),
    (r"(?:open|show|display)(?: my)? projects", "drawer/projects"),
    (r"(?:open|show|display)(?: my)? (?:approvals|inbox|pending approvals)", "drawer/inbox"),
    (r"(?:open|show|display)(?: my)? (?:tasks|work|ongoing work)", "drawer/inbox"),
)


def resolve_navigation(message: str) -> NavigationCommand | None:
    if not isinstance(message, str) or not 1 <= len(message) <= 160:
        return None
    value = " ".join(message.strip().casefold().split()).rstrip("!?. ")
    value = re.sub(r"^(?:april[, ]+|please\s+)", "", value)
    for pattern, target in _NAV_PHRASES:
        if re.fullmatch(pattern, value):
            return NavigationCommand(target)
    match = re.fullmatch(
        r"(?:open|switch to|go to)(?: my)? (?P<name>[a-z0-9][\w .-]{0,60}) project",
        value,
    )
    if match is None:
        match = re.fullmatch(r"(?:open|switch to) project (?P<name>[a-z0-9][\w .-]{0,60})", value)
    if match is not None:
        return NavigationCommand("drawer/projects", project_name=match.group("name").strip())
    return None
