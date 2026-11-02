"""Authenticated Core SSE for structural UI refreshes; no prompts or secret data."""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.responses import StreamingResponse

from april_common.time import utc_now_iso
from services.api.dependencies import ApiContainer
from services.tri_triag.hosted_tasks import HostedTaskStore

def _frame(name: str,payload:dict[str,Any])->str:
    return f"event: {name}\ndata: {json.dumps(payload,separators=(',',':'))}\n\n"


async def _event_stream(active: ApiContainer) -> AsyncIterator[str]:
    previous_approvals: set[str] = set()
    previous_work: dict[str,str] = {}
    previous_reminders: set[str] = set()
    previous_connection: dict[str,str] = {}
    first=True
    while True:
        try:
            pending=await active.approvals.list_pending()
            approved={record.id for record in pending}
            if not first:
                for item in sorted(previous_approvals ^ approved):
                    yield _frame("approval_changed",{"id":item})
            previous_approvals=approved
            try:
                store=HostedTaskStore(active.settings.home/"data"/"hosted"/"tasks.db")
                current={t["id"]:t["state"] for t in store.list()}
                if not first:
                    for key in sorted(set(current) | set(previous_work)):
                        if current.get(key) != previous_work.get(key):
                            yield _frame("work_changed",{
                                "id":"hosted:"+key,
                                "state":current.get(key,"cancelled"),
                            })
                previous_work=current
            except (OSError,ValueError):
                pass
            due=await active.memory.list_due_reminders(utc_now_iso())
            due_ids={reminder.id for reminder in due}
            if not first:
                for item in sorted(due_ids-previous_reminders):
                    yield _frame("reminder_due",{"id":item})
            previous_reminders=due_ids
            rows=await active.database.fetchall(
                "SELECT key,value FROM scheduler_state WHERE "
                "key LIKE 'assistant.connection.verified.%'"
            )
            connection={str(row["key"]).rsplit(".",1)[-1]:str(row["value"]) for row in rows}
            if not first:
                for lane in sorted(set(previous_connection) | set(connection)):
                    if previous_connection.get(lane)!=connection.get(lane):
                        yield _frame("connection_changed",{
                            "lane":lane,
                            "state":"connected" if connection.get(lane) else "not_connected",
                        })
            previous_connection=connection
            first=False
        except asyncio.CancelledError:
            raise
        except Exception:
            # A diagnostics failure cannot publish sensitive exception text.
            pass
        yield _frame("heartbeat",{})
        await asyncio.sleep(25)


def register_event_routes(app:FastAPI,authorized:Callable[...,Any])->None:
    @app.get("/events")
    async def events(active:ApiContainer=Depends(authorized))->StreamingResponse:
        return StreamingResponse(
            _event_stream(active),
            media_type="text/event-stream",
            headers={"Cache-Control":"no-store","X-Accel-Buffering":"no"},
        )
