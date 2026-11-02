"""Safe conversation history and active project selection for the assistant UI."""

from __future__ import annotations

import base64
from collections.abc import Callable
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from services.api.dependencies import ApiContainer

_ACTIVE_PROJECT_KEY = "assistant_ui.active_project.local-user"


class ActiveProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str | None = Field(default=None, max_length=128)


def _decode_cursor(cursor: str | None) -> int:
    if cursor is None:
        return 0
    if len(cursor) > 32:
        raise HTTPException(400, "invalid_cursor")
    try:
        value = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        offset = int(value)
        if offset < 0 or offset > 100_000 or str(offset) != value:
            raise ValueError("offset")
        return offset
    except (ValueError, UnicodeError, TypeError) as exc:
        raise HTTPException(400, "invalid_cursor") from exc


def _cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(str(offset).encode()).decode().rstrip("=")


def register_conversation_routes(app: FastAPI, authorized: Callable[..., Any]) -> None:
    @app.get("/conversations")
    async def conversations(
        limit: int = 30,
        cursor: str | None = None,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise HTTPException(400, "invalid_limit")
        offset = _decode_cursor(cursor)
        rows = await active.database.fetchall(
            """
            SELECT c.id, c.project_id, c.updated_at,
              COALESCE(NULLIF(c.title, ''), (
                SELECT SUBSTR(m.content, 1, 60) FROM messages m
                WHERE m.conversation_id=c.id AND m.role='user'
                ORDER BY m.created_at, m.id LIMIT 1
              ), 'New conversation') AS title,
              (SELECT COUNT(*) FROM messages m
               WHERE m.conversation_id=c.id AND m.role IN ('user','assistant'))
               AS message_count
            FROM conversations c WHERE c.actor='local-user'
            ORDER BY c.updated_at DESC, c.id DESC
            LIMIT ? OFFSET ?
            """,
            (limit + 1, offset),
        )
        return {
            "conversations": [dict(row) for row in rows[:limit]],
            "next_cursor": _cursor(offset + limit) if len(rows) > limit else None,
        }

    @app.get("/conversations/{conversation_id}/messages")
    async def messages(
        conversation_id: str,
        limit: int = 200,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200:
            raise HTTPException(400, "invalid_limit")
        conversation = await active.memory.get_conversation(conversation_id)
        if conversation is None or conversation.actor != "local-user":
            raise HTTPException(404, "conversation_not_found")
        rows = await active.database.fetchall(
            """
            SELECT id, role, content, created_at FROM messages
            WHERE conversation_id=? AND role IN ('user','assistant')
            ORDER BY created_at ASC, id ASC LIMIT ?
            """,
            (conversation_id, limit),
        )
        title = conversation.title or next(
            (str(row["content"])[:60] for row in rows if row["role"] == "user"),
            "New conversation",
        )
        return {
            "conversation": {
                "id": conversation.id, "title": title,
                "project_id": conversation.project_id,
            },
            "messages": [
                {**dict(row), "origin": None}
                for row in rows
            ],
        }

    @app.delete("/conversations/{conversation_id}")
    async def delete_conversation(
        conversation_id: str,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        old = await active.memory.get_conversation(conversation_id)
        if old is None or old.actor != "local-user":
            raise HTTPException(404, "conversation_not_found")
        await active.database.execute(
            "DELETE FROM conversations WHERE id=? AND actor='local-user'",
            (conversation_id,),
        )
        active.approvals.audit.write({
            "event_type": "conversation_deleted",
            "actor": "local-user", "conversation_id": conversation_id,
        })
        return {"deleted": True, "id": conversation_id}

    @app.get("/session/active-project")
    async def active_project(active: ApiContainer = Depends(authorized)) -> dict[str, Any]:
        project_id = await active.memory.get_scheduler_state(_ACTIVE_PROJECT_KEY)
        if project_id and await active.memory.get_project(project_id) is None:
            return {"project_id": None}
        return {"project_id": project_id or None}

    @app.put("/session/active-project")
    async def set_active_project(
        payload: ActiveProjectUpdate,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        if payload.project_id is not None:
            project = await active.memory.get_project(payload.project_id)
            if project is None:
                raise HTTPException(404, "project_not_found")
        await active.memory.set_scheduler_state(_ACTIVE_PROJECT_KEY, payload.project_id or "")
        active.approvals.audit.write({
            "event_type": "active_project_changed",
            "actor": "local-user",
            "project_id": payload.project_id,
        })
        return {"project_id": payload.project_id}
