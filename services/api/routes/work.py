"""Unified Work read model over hosted, developer and background job records.

APRIL owns durable state. The optional hosted proposal runner is mounted
inside Core and never starts a second inference application server.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from services.api.dependencies import ApiContainer
from services.api.routes.connections import _oauth, _provider_env
from services.tri_triag.hosted_providers import HostedProviders
from services.tri_triag.hosted_tasks import HostedTaskRunner, HostedTaskStore
from services.tri_triag.policy import WorkKind

_STATES = {"pending_approval":"waiting_for_you", "review":"completed",
           "succeeded":"completed","cancelling":"running"}


class WorkRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    kind: WorkKind
    brief: str=Field(min_length=1,max_length=12000)
    developer: bool=False
    ask_second_opinion: bool=False
    use_free_helper: bool=False
    project_id: str | None=None


def _to_iso(value: object) -> str | None:
    if isinstance(value, (int,float)):
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
    return value if isinstance(value,str) else None


def _work_item(source: str, task: dict[str,Any]) -> dict[str,Any]:
    state=_STATES.get(str(task.get("state") or task.get("status")), str(task.get("state") or task.get("status") or "queued"))
    task_id=str(task["id"])
    brief=str(task.get("brief") or (task.get("payload") or {}).get("brief")
              or task.get("job_type") or "APRIL task")
    result=task.get("result") if isinstance(task.get("result"),dict) else {}
    error=task.get("error") or task.get("error_code")
    trace=task.get("trace") or task.get("events") or []
    if not isinstance(trace,list):
        trace=[]
    evidence: list[dict[str,str]]=[]
    if isinstance(result,dict) and isinstance(result.get("patch_sha256"),str):
        evidence.append({"kind":"patch_sha256","id":result["patch_sha256"]})
    if source=="job":
        evidence.append({"kind":"job","id":task_id})
    recovery=[{"capability":"work.resume","label":"Resume","params":{"id":f"{source}:{task_id}"}}] if state in {"failed","interrupted","waiting_for_provider"} else []
    return {
        "id":f"{source}:{task_id}",
        "source":source,"source_id":task_id,"title":brief[:100],
        "state":state,"stages":[],
        "created_at":_to_iso(task.get("created") or task.get("created_at")),
        "updated_at":_to_iso(task.get("updated") or task.get("updated_at")),
        "error":({"code":"connection_required" if state=="waiting_for_provider" else "task_failed",
                  "message":str(error)[:300]} if error else None),
        "evidence":evidence,"recovery":recovery,
        "review_id":task_id if source=="developer" and task.get("state")=="review" else None,
        "trace":[{"stage":str(e.get("stage") or e.get("event") or "progress")[:80],
                  "outcome":str(e.get("outcome") or "recorded")[:40],
                  "detail":str(e.get("detail") or "")[:240]} for e in trace if isinstance(e,dict)][:100],
    }


def _hosted(app: FastAPI, active: ApiContainer) -> tuple[HostedTaskStore,HostedTaskRunner]:
    store: HostedTaskStore | None=getattr(app.state,"assistant_hosted_store",None)
    if store is None:
        store=HostedTaskStore(active.settings.home/"data"/"hosted"/"tasks.db")
        app.state.assistant_hosted_store=store
    runner: HostedTaskRunner | None=getattr(app.state,"assistant_hosted_runner",None)
    if runner is None:
        # The gateway is provisioned lazily, so stale credentials are not
        # retained after a user changes a connection.
        runner=HostedTaskRunner(store, HostedProviders(account=_oauth(app,active)))
        app.state.assistant_hosted_runner=runner
    return store,runner


async def _runner(app: FastAPI, active: ApiContainer) -> tuple[HostedTaskStore,HostedTaskRunner]:
    store,runner=_hosted(app,active)
    runner.providers=HostedProviders(
        account=_oauth(app,active),env=await _provider_env(app,active),
    )
    return store,runner


async def _developer(app: FastAPI, active: ApiContainer) -> list[dict[str,Any]]:
    flow=getattr(app.state,"developer_workflow",None)
    if flow is not None:
        return [dict(task) for task in await asyncio.to_thread(flow.store.list)]
    try:
        from pathlib import Path

        from services.developer.store import Store

        directory = active.settings.resolve_path(Path("data/developer-preview"))
        store = Store(directory)
        return [dict(task) for task in await asyncio.to_thread(store.list)]
    except Exception:
        # Developer Preview remains unavailable until explicitly enabled.
        return []


async def _jobs(active: ApiContainer,limit: int) -> list[dict[str,Any]]:
    if active.job_store is None:
        return []
    jobs=await active.job_store.list(owner="local-user",limit=limit,offset=0)
    return [job.model_dump(mode="json") for job in jobs]


def _filter(items: list[dict[str,Any]],name: str,limit:int) -> list[dict[str,Any]]:
    if name=="active":
        items=[i for i in items if i["state"] in {"queued","running","waiting_for_you","waiting_for_provider"}]
    elif name=="attention":
        items=[i for i in items if i["state"] in {"waiting_for_you","waiting_for_provider","failed","interrupted"}]
    return sorted(items,key=lambda x:str(x["updated_at"] or ""),reverse=True)[:limit]


def register_work_routes(app:FastAPI,authorized:Callable[...,Any])->None:
    @app.get("/work")
    async def list_work(
        filter:Literal["active","attention","recent"]="recent",
        limit:int=50,active:ApiContainer=Depends(authorized),
    )->dict[str,Any]:
        if not 1<=limit<=100:
            raise HTTPException(400,"invalid_limit")
        store,_=_hosted(app,active)
        items=[_work_item("hosted",t) for t in store.list()]
        items.extend(_work_item("developer",t) for t in await _developer(app,active))
        items.extend(_work_item("job",j) for j in await _jobs(active,limit))
        return {"items":_filter(items,filter,limit)}

    @app.get("/work/{work_id:path}")
    async def read_work(work_id:str,active:ApiContainer=Depends(authorized))->dict[str,Any]:
        if ":" not in work_id:
            raise HTTPException(404,"work_not_found")
        source,task_id=work_id.split(":",1)
        if source=="hosted":
            try:
                return _work_item(source,_hosted(app,active)[0].get(task_id))
            except KeyError as exc:
                raise HTTPException(404,"work_not_found") from exc
        if source=="developer":
            for task in await _developer(app,active):
                if task.get("id")==task_id:
                    return _work_item(source,task)
        if source=="job":
            for job in await _jobs(active,100):
                if job.get("id")==task_id:
                    return _work_item(source,job)
        raise HTTPException(404,"work_not_found")

    @app.post("/work",status_code=202)
    async def create_work(request:WorkRequest,active:ApiContainer=Depends(authorized))->dict[str,Any]:
        if request.project_id is not None:
            if await active.memory.get_project(request.project_id) is None:
                raise HTTPException(404,"project_not_found")
        if request.developer and not active.settings.environment in {"development","test"}:
            raise HTTPException(403,"developer_cli_unavailable")
        store,runner=await _runner(app,active)
        record=store.create(
            kind=request.kind,brief=request.brief,developer=request.developer,
            ask_second=request.ask_second_opinion,free_helper=request.use_free_helper,
        )
        runner.launch(record["id"])
        return _work_item("hosted",store.get(record["id"]))

    @app.post("/work/{work_id:path}/cancel")
    async def cancel_work(work_id:str,active:ApiContainer=Depends(authorized))->dict[str,Any]:
        if ":" not in work_id:
            raise HTTPException(404,"work_not_found")
        source,task_id=work_id.split(":",1)
        if source=="hosted":
            try:
                return _work_item("hosted",_hosted(app,active)[1].cancel(task_id))
            except KeyError as exc:
                raise HTTPException(404,"work_not_found") from exc
        if source=="job" and active.job_store is not None:
            try:
                job,_=await active.job_store.request_cancel(task_id)
                return _work_item("job",job.model_dump(mode="json"))
            except Exception as exc:
                raise HTTPException(409,"work_not_cancellable") from exc
        raise HTTPException(409,"work_not_cancellable")

    @app.post("/work/{work_id:path}/resume")
    async def resume_work(work_id:str,active:ApiContainer=Depends(authorized))->dict[str,Any]:
        if ":" not in work_id:
            raise HTTPException(404,"work_not_found")
        source,task_id=work_id.split(":",1)
        if source=="hosted":
            store,runner=await _runner(app,active)
            try:
                store.resume(task_id)
                runner.launch(task_id)
                return _work_item("hosted",store.get(task_id))
            except KeyError as exc:
                raise HTTPException(404,"work_not_found") from exc
            except ValueError as exc:
                raise HTTPException(409,"work_not_resumable") from exc
        if source=="job" and active.job_store is not None:
            try:
                job,_=await active.job_store.retry(task_id)
                return _work_item("job",job.model_dump(mode="json"))
            except Exception as exc:
                raise HTTPException(409,"work_not_resumable") from exc
        raise HTTPException(409,"work_not_resumable")
