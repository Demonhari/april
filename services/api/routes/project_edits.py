"""Scoped project settings without changing repository files or user data."""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import PurePosixPath
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from services.api.dependencies import ApiContainer


class ProjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    frontend_dir: str | None = Field(default=None, max_length=256)
    backend_dir: str | None = Field(default=None, max_length=256)
    default_branch: str | None = Field(default=None, max_length=128)


def project_metadata_key(project_id: str) -> str:
    return "assistant.project.settings." + project_id


def parse_project_metadata(raw: str | None) -> dict[str, str | None]:
    if raw is None:
        return {"frontend_dir": None, "backend_dir": None, "default_branch": None}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {
        key: data.get(key) if isinstance(data.get(key), str) else None
        for key in ("frontend_dir", "backend_dir", "default_branch")
    }


def _safe_dir(value: str | None) -> str | None:
    if value is None:
        return None
    if not value or "\\" in value:
        raise HTTPException(400, "invalid_project_directory")
    path = PurePosixPath(value)
    if path.is_absolute() or any(
        segment in {"", ".", "..", ".git", ".env"} for segment in value.split("/")
    ):
        raise HTTPException(400, "invalid_project_directory")
    return path.as_posix()


def register_project_edit_routes(
    app: FastAPI, authorized: Callable[..., Any],
) -> None:
    @app.patch("/projects/{project_id}")
    async def edit_project(
        project_id: str,
        request: ProjectPatch,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        old = await active.memory.get_project(project_id)
        if old is None:
            raise HTTPException(404, "project_not_found")
        if not request.model_fields_set:
            raise HTTPException(400, "empty_project_update")
        metadata = parse_project_metadata(
            await active.memory.get_scheduler_state(project_metadata_key(project_id))
        )
        for key in ("frontend_dir", "backend_dir"):
            if key in request.model_fields_set:
                metadata[key] = _safe_dir(getattr(request, key))
        if "default_branch" in request.model_fields_set:
            branch = request.default_branch
            if branch is not None and (
                not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9./_-]{0,127}", branch)
                or ".." in branch or "//" in branch or branch.endswith("/")
            ):
                raise HTTPException(400, "invalid_default_branch")
            metadata["default_branch"] = branch
        if "name" in request.model_fields_set:
            if request.name is None or not request.name.strip():
                raise HTTPException(400, "invalid_project_name")
            await active.database.execute(
                "UPDATE projects SET name=? WHERE id=?", (request.name.strip(), project_id),
            )
        await active.memory.set_scheduler_state(
            project_metadata_key(project_id), json.dumps(metadata, sort_keys=True),
        )
        active.approvals.audit.write({
            "event_type": "project_preferences_changed",
            "actor": "local-user", "project_id": project_id,
        })
        updated = await active.memory.get_project(project_id)
        assert updated is not None
        return {**updated.model_dump(), **metadata}
