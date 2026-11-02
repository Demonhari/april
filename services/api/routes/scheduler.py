from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from april_common.time import utc_now
from services.api.dependencies import ApiContainer
from services.api.schemas import ReminderCreateRequest
from services.evolution.dreamer import latest_report
from services.scheduler import compose_briefing, compute_repo_activity


class ReminderPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str | None = Field(default=None, min_length=1, max_length=500)
    due_at: str | None = Field(default=None, max_length=80)


def _valid_due(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.utcoffset() is None:
            raise ValueError("offset required")
        return date.isoformat()
    except ValueError as exc:
        raise HTTPException(400, "invalid_due_at") from exc



def register_scheduler_routes(
    app: FastAPI,
    authorized: Callable[..., Any],
) -> None:
    @app.get("/reminders")
    async def reminders(active: ApiContainer = Depends(authorized)) -> object:
        return {
            "reminders": [
                reminder.model_dump() for reminder in await active.memory.list_reminders()
            ]
        }

    @app.post("/reminders")
    async def reminder_create(
        request: ReminderCreateRequest, active: ApiContainer = Depends(authorized)
    ) -> object:
        reminder = await active.memory.create_reminder(request.content, due_at=request.due_at)
        return {"reminder": reminder.model_dump()}

    @app.delete("/reminders/{reminder_id}")
    async def reminder_delete(
        reminder_id: str, active: ApiContainer = Depends(authorized)
    ) -> object:
        return {"deleted": await active.memory.delete_reminder(reminder_id)}

    @app.patch("/reminders/{reminder_id}")
    async def reminder_update(
        reminder_id: str,
        request: ReminderPatch,
        active: ApiContainer = Depends(authorized),
    ) -> object:
        if not request.model_fields_set:
            raise HTTPException(400, "empty_reminder_update")
        record = next(
            (row for row in await active.memory.list_reminders() if row.id == reminder_id),
            None,
        )
        if record is None:
            raise HTTPException(404, "reminder_not_found")
        if "content" in request.model_fields_set and (
            request.content is None or not request.content.strip()
        ):
            raise HTTPException(400, "invalid_reminder_content")
        due = (
            _valid_due(request.due_at)
            if "due_at" in request.model_fields_set else record.due_at
        )
        content = (
            request.content.strip()
            if "content" in request.model_fields_set and request.content
            else record.content
        )
        await active.database.execute(
            "UPDATE reminders SET content=?,due_at=?,fired_at=NULL WHERE id=?",
            (content, due, reminder_id),
        )
        active.approvals.audit.write({
            "event_type": "reminder_changed",
            "actor": "local-user", "reminder_id": reminder_id,
        })
        return {
            "reminder": {
                **record.model_dump(),
                "content": content, "due_at": due, "fired_at": None,
            }
        }

    @app.get("/tasks")
    async def tasks(active: ApiContainer = Depends(authorized)) -> object:
        return {"tasks": [task.model_dump() for task in await active.memory.list_tasks()]}

    @app.get("/scheduler/briefing/preview")
    async def scheduler_briefing_preview(
        active: ApiContainer = Depends(authorized),
    ) -> object:
        now = utc_now()
        until = now + timedelta(hours=24)
        repo_activity = None
        if active.settings.scheduler.repo_monitor_enabled:
            # Preview must not advance the baseline (persist=False, idempotent).
            repo_activity = await compute_repo_activity(active.memory, persist=False)
        notification = await compose_briefing(
            active.memory,
            now_iso=now.isoformat().replace("+00:00", "Z"),
            until_iso=until.isoformat().replace("+00:00", "Z"),
            repo_activity=repo_activity,
            evolution_report=latest_report(active.settings),
        )
        return notification.model_dump()
