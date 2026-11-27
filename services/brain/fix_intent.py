"""Deterministic detection of plain-language Fix-code requests.

Fix code used to start only for messages beginning with "fix" or "build".
Owners naturally say things like "look into april git repo, there's an issue
when starting a new chat, let's use april to fix april". This module
recognises such requests without a model call, so routing stays
deterministic, cheap and testable. It is deliberately conservative:
"april" is also a month, so a bare "in April" never counts as a reference to
APRIL itself.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_MAX_SCAN = 4000
_CURLY_APOSTROPHE = chr(0x2019)

# Something is wrong, or the owner asks for a fix.
_PROBLEM = re.compile(
    r"\b(?:fix|fixing|repair|debug|bugs?|issues?|broken|crash(?:es|ed|ing)?|"
    r"errors?|fail(?:s|ed|ing|ure|ures)?|regressions?|glitch(?:es|y)?|"
    r"not\s+working|doesn'?t\s+work|does\s+not\s+work|isn'?t\s+working|stopped\s+working)\b"
)
# The owner refers to APRIL's own code, not to the month or to April as a name.
_SELF = re.compile(
    r"\bapril(?:'s)?\s+(?:git\s+)?(?:repo|repository|code|codebase|source(?:\s+code)?)\b"
    r"|\bfix\s+(?:april|yourself|herself|itself)\b"
    r"|\b(?:your|ur)\s+(?:own\s+)?(?:code|codebase|repo|repository|source(?:\s+code)?)\b"
    r"|\b(?:use|let|get|have)\s+april\s+(?:to\s+)?fix\b"
    r"|\bapril\s+(?:should|can|must|will|to)\s+fix\s+(?:april|herself|itself|yourself)\b"
)
# For other registered projects: an explicit action plus a code noun.
_ACTION = re.compile(r"\b(?:fix|repair|debug|investigate|look\s+into|check|resolve|solve)\b")
_CODE_NOUN = re.compile(r"\b(?:repo|repository|code|codebase|project|app|website|site)\b")


@dataclass(frozen=True, slots=True)
class FixIntent:
    """A plain-language Fix-code request and the project it is about."""

    is_self: bool
    project_id: str | None


def _self_project_id(projects: Sequence[Mapping[str, Any]]) -> str | None:
    for project in projects:
        if project.get("is_self") is True and isinstance(project.get("id"), str):
            return str(project["id"])
    return None


def _project_names(project: Mapping[str, Any]) -> list[str]:
    names: list[str] = []
    for value in (project.get("name"), project.get("id")):
        if isinstance(value, str):
            names.append(value)
    source = project.get("source")
    if isinstance(source, Mapping) and isinstance(source.get("full_name"), str):
        full_name = str(source["full_name"])
        names.extend([full_name, full_name.split("/")[-1]])
    repo_path = project.get("repo_path")
    if isinstance(repo_path, str) and repo_path:
        names.append(Path(repo_path).name)
    # Short or generic names would match ordinary words.
    return [name for name in dict.fromkeys(names) if len(name) >= 4 and name.casefold() != "april"]


def detect_fix_intent(text: str, projects: Sequence[Mapping[str, Any]]) -> FixIntent | None:
    """Return a Fix-code intent for ``text``, or ``None`` for ordinary chat."""
    if not isinstance(text, str):
        return None
    folded = text[:_MAX_SCAN].casefold().replace(_CURLY_APOSTROPHE, "'")
    if not _PROBLEM.search(folded):
        return None
    if _SELF.search(folded):
        return FixIntent(is_self=True, project_id=_self_project_id(projects))
    if not _ACTION.search(folded) or not _CODE_NOUN.search(folded):
        return None
    matches: list[str] = []
    for project in projects:
        if project.get("is_scratch") is True or not isinstance(project.get("id"), str):
            continue
        for name in _project_names(project):
            if re.search(r"(?<![\w-])" + re.escape(name.casefold()) + r"(?![\w-])", folded):
                matches.append(str(project["id"]))
                break
    unique = list(dict.fromkeys(matches))
    if len(unique) == 1:
        return FixIntent(is_self=False, project_id=unique[0])
    return None
