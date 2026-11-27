"""Conversation-first repository requests: which repo, and read or change.

APRIL should behave like a coding chat: "look into april git repo", "why does
the drawer flicker in ownit", "make the composer taller". This module decides,
deterministically and without a model call:

* the **action**: ``read`` (look into, explain, why/how/where) or ``change``
  (fix, make changes, add, update, ...). Explicit change verbs win over read
  verbs; a problem word alone ("there's a bug in ...") means change.
* the **target**: APRIL itself, an owner-registered project, or a repository
  from the owner's GitHub catalog, or the repository this conversation is
  already working in (``remembered``) for follow-ups like "now make the drawer
  wider".

It is conservative by design. "april" is a month, a name and the assistant's
wake word, so a bare "April" never selects a repository; the APRIL repo is only
selected through the self-reference rules in ``fix_intent``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from services.brain.fix_intent import _SELF

Action = Literal["read", "change"]
RepoKind = Literal["self", "project", "github"]

_MAX_SCAN = 4000
_CURLY_APOSTROPHE = chr(0x2019)

_CHANGE = re.compile(
    r"\b(?:fix(?:es|ing)?|repair|make\s+(?:the\s+|a\s+|some\s+)?changes?|change|update|"
    r"implement|add|remove|delete|rename|refactor|rewrite|redesign|improve|build|create|"
    r"migrate|upgrade|clean\s+up|make\s+(?:it|the|them|this|that|a|an)\b)"
)
_READ = re.compile(
    r"\b(?:look\s+(?:into|at|through)|explain|walk\s+me\s+through|tell\s+me\s+about|"
    r"how\s+(?:does|do|is|are)|what\s+(?:does|do|is|are)|why\s+(?:does|do|is|are)|"
    r"where\s+(?:is|are|does)|where's|find|show\s+me|review|check|summari[sz]e|"
    r"understand|analy[sz]e|investigate|audit)\b"
)
_PROBLEM = re.compile(
    r"\b(?:bugs?|issues?|broken|crash(?:es|ed|ing)?|errors?|regressions?|glitch(?:es|y)?|"
    r"not\s+working|doesn'?t\s+work|isn'?t\s+working|stopped\s+working)\b"
)
# Approval of a proposal APRIL just made after looking into a repo.
_GO_AHEAD = re.compile(
    r"^\s*(?:ok(?:ay)?[,.!]?\s+)?(?:yes[,.!]?\s+)?(?:please\s+)?(?:go\s+ahead|do\s+it|"
    r"make\s+(?:the\s+)?changes?|apply\s+(?:it|the\s+fix|that)|implement\s+(?:it|that)|"
    r"fix\s+(?:it|that|this))\b"
)
_CODE_NOUN = re.compile(
    r"\b(?:repos?|repositor(?:y|ies)|codebases?|code|source|projects?|apps?|websites?)\b"
)
# Follow-ups in a repo conversation must still talk about code or the product.
_CODE_TERM = re.compile(
    r"\b(?:code|file|files|function|class|method|module|component|button|screen|page|"
    r"ui|ux|layout|css|style|styles|test|tests|api|endpoint|route|drawer|sidebar|chat|"
    r"composer|card|modal|dialog|menu|header|footer|bug|bugs|error|crash|issue|feature|"
    r"repo|branch|commit|build|startup|settings|orb|voice|toolbar|theme|font|icon)s?\b"
)
_COMMON_WORDS = frozenset(
    {
        "app",
        "api",
        "web",
        "site",
        "code",
        "test",
        "tests",
        "docs",
        "main",
        "chat",
        "data",
        "demo",
        "home",
        "notes",
        "tools",
        "april",
    }
)


@dataclass(frozen=True, slots=True)
class RepoRef:
    """A repository the conversation can work in."""

    kind: RepoKind
    label: str
    project_id: str | None = None
    full_name: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "label": self.label,
            "project_id": self.project_id,
            "full_name": self.full_name,
        }

    @staticmethod
    def from_dict(raw: object) -> RepoRef | None:
        if not isinstance(raw, Mapping):
            return None
        kind = raw.get("kind")
        label = raw.get("label")
        project_id = raw.get("project_id")
        full_name = raw.get("full_name")
        if kind not in {"self", "project", "github"} or not isinstance(label, str):
            return None
        if project_id is not None and not (
            isinstance(project_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", project_id)
        ):
            return None
        if full_name is not None and not (
            isinstance(full_name, str)
            and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}", full_name)
        ):
            return None
        if kind == "github" and full_name is None:
            return None
        if kind == "project" and project_id is None:
            return None
        return RepoRef(kind, label[:100], project_id, full_name)


@dataclass(frozen=True, slots=True)
class RepoIntent:
    """What the owner asked for and where; ``candidates`` set when ambiguous."""

    action: Action
    target: RepoRef | None
    candidates: tuple[RepoRef, ...] = ()
    from_memory: bool = False
    go_ahead: bool = False


def _fold(text: str) -> str:
    return text[:_MAX_SCAN].casefold().replace(_CURLY_APOSTROPHE, "'")


def _word(folded: str, needle: str) -> bool:
    return bool(needle) and (
        re.search(r"(?<![\w-])" + re.escape(needle) + r"(?![\w-])", folded) is not None
    )


def classify_action(text: str) -> Action | None:
    """Read vs change for one message; ``None`` when it asks for neither."""
    folded = _fold(text)
    if _CHANGE.search(folded):
        return "change"
    if _READ.search(folded):
        return "read"
    if _PROBLEM.search(folded):
        return "change"
    return None


def self_ref(projects: Sequence[Mapping[str, Any]]) -> RepoRef:
    for project in projects:
        if project.get("is_self") is True and isinstance(project.get("id"), str):
            return RepoRef("self", "APRIL", str(project["id"]))
    return RepoRef("self", "APRIL")


def _project_refs(folded: str, projects: Sequence[Mapping[str, Any]]) -> list[RepoRef]:
    found: list[RepoRef] = []
    for project in projects:
        project_id = project.get("id")
        if (
            project.get("is_scratch") is True
            or project.get("is_self") is True
            or not isinstance(project_id, str)
        ):
            continue
        names: list[str] = []
        for value in (project.get("name"), project_id):
            if isinstance(value, str):
                names.append(value)
        source = project.get("source")
        full_name = (
            str(source["full_name"])
            if isinstance(source, Mapping) and isinstance(source.get("full_name"), str)
            else None
        )
        if full_name:
            names.extend([full_name, full_name.split("/")[-1]])
        repo_path = project.get("repo_path")
        if isinstance(repo_path, str) and repo_path:
            names.append(Path(repo_path).name)
        usable = [
            name
            for name in dict.fromkeys(names)
            if len(name) >= 4 and name.casefold() not in _COMMON_WORDS
        ]
        if any(_word(folded, name.casefold()) for name in usable):
            label = str(project.get("name") or project_id)
            found.append(RepoRef("project", label, project_id, full_name))
    return found


def _catalog_refs(folded: str, rows: Sequence[Mapping[str, Any]], known: set[str]) -> list[RepoRef]:
    exact: list[RepoRef] = []
    by_name: list[RepoRef] = []
    for row in rows:
        full_name = row.get("full_name")
        if not isinstance(full_name, str) or "/" not in full_name:
            continue
        if full_name.casefold() in known:
            continue
        name = str(row.get("name") or full_name.split("/", 1)[1])
        ref = RepoRef("github", name, None, full_name)
        if _word(folded, full_name.casefold()):
            exact.append(ref)
            continue
        if len(name) < 3 or name.casefold() in _COMMON_WORDS:
            continue
        variants = {name.casefold(), name.replace("-", " ").replace("_", " ").casefold()}
        if any(_word(folded, variant) for variant in variants):
            by_name.append(ref)
    return exact or by_name


def detect_repo_intent(
    text: str,
    *,
    projects: Sequence[Mapping[str, Any]],
    catalog_rows: Sequence[Mapping[str, Any]] = (),
    remembered: RepoRef | None = None,
) -> RepoIntent | None:
    """Return the repository request in ``text``, or ``None`` for ordinary chat."""
    if not isinstance(text, str) or not text.strip():
        return None
    folded = _fold(text)
    if remembered is not None and _GO_AHEAD.search(folded):
        return RepoIntent("change", remembered, from_memory=True, go_ahead=True)
    action = classify_action(text)
    if action is None:
        return None
    if _SELF.search(folded):
        return RepoIntent(action, self_ref(projects))
    code_context = _CODE_NOUN.search(folded) is not None
    targets: list[RepoRef] = []
    if code_context:
        targets.extend(_project_refs(folded, projects))
        known = {ref.full_name.casefold() for ref in targets if ref.full_name}
        for project in projects:
            source = project.get("source")
            if isinstance(source, Mapping) and isinstance(source.get("full_name"), str):
                known.add(str(source["full_name"]).casefold())
        targets.extend(_catalog_refs(folded, catalog_rows, known))
    unique = list(dict.fromkeys(targets))
    if len(unique) == 1:
        return RepoIntent(action, unique[0])
    if len(unique) > 1:
        return RepoIntent(action, None, candidates=tuple(unique[:5]))
    if remembered is not None and _CODE_TERM.search(folded):
        return RepoIntent(action, remembered, from_memory=True)
    return None
