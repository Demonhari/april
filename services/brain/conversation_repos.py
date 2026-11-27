"""Owner-private memory of which repository each conversation works in.

Lets follow-ups ("now make the drawer wider", "go ahead") continue in the repo
the conversation already chose, like a coding chat. Stored as a bounded,
0600 JSON map under ``data/brain/conversation_repos.json``. The last read-only
look into a repo is kept (bounded) so "go ahead" can hand its findings to the
coder.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from services.brain.repo_intent import RepoRef

_MAX_CONVERSATIONS = 500
_MAX_FINDINGS = 6000
_CONVERSATION_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


class ConversationRepoStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()

    def _read(self) -> dict[str, dict[str, Any]]:
        try:
            info = self.path.stat(follow_symlinks=False)
            if self.path.is_symlink() or not self.path.is_file() or info.st_mode & 0o077:
                return {}
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {key: value for key, value in raw.items() if isinstance(value, dict)}

    def _write(self, data: dict[str, dict[str, Any]]) -> None:
        if len(data) > _MAX_CONVERSATIONS:
            newest = sorted(data.items(), key=lambda item: float(item[1].get("at", 0)))
            data = dict(newest[-_MAX_CONVERSATIONS:])
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, separators=(",", ":"))
            os.replace(temporary, self.path)
            os.chmod(self.path, 0o600)
        finally:
            temporary.unlink(missing_ok=True)

    def get(self, conversation_id: str | None) -> RepoRef | None:
        if not isinstance(conversation_id, str) or not _CONVERSATION_ID.fullmatch(conversation_id):
            return None
        with self._lock:
            entry = self._read().get(conversation_id)
        return RepoRef.from_dict(entry.get("repo")) if entry else None

    def set(self, conversation_id: str, repo: RepoRef | None) -> None:
        if not _CONVERSATION_ID.fullmatch(conversation_id):
            return
        with self._lock:
            data = self._read()
            if repo is None:
                data.pop(conversation_id, None)
            else:
                previous = data.get(conversation_id, {})
                same = RepoRef.from_dict(previous.get("repo")) == repo
                data[conversation_id] = {
                    "repo": repo.as_dict(),
                    "at": time.time(),
                    **(
                        {"findings": previous["findings"]}
                        if same and "findings" in previous
                        else {}
                    ),
                }
            self._write(data)

    def remember_findings(self, conversation_id: str, question: str, answer: str) -> None:
        """Keep the last read-only look so a later "go ahead" can act on it."""
        if not _CONVERSATION_ID.fullmatch(conversation_id):
            return
        with self._lock:
            data = self._read()
            entry = data.get(conversation_id)
            if entry is None:
                return
            entry["findings"] = {
                "question": question[:2000],
                "answer": answer[:_MAX_FINDINGS],
                "at": time.time(),
            }
            entry["at"] = time.time()
            self._write(data)

    def findings(self, conversation_id: str | None) -> dict[str, str] | None:
        if not isinstance(conversation_id, str):
            return None
        with self._lock:
            entry = self._read().get(conversation_id)
        found = entry.get("findings") if isinstance(entry, dict) else None
        if not isinstance(found, dict):
            return None
        question, answer = found.get("question"), found.get("answer")
        if not isinstance(question, str) or not isinstance(answer, str):
            return None
        return {"question": question, "answer": answer}
