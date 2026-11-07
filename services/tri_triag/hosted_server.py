"""APRIL hosted-only personal preview API; no model Runtime child.

Start with `python -m services.tri_triag.hosted_server` after configuring a
local owner token. All routes except liveness and the one-time OAuth callback
require a constant-time bearer-token check. Bind loopback only; continuous
remote access is a later authenticated deployment stage.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from apps.desktop.diagnostics import event, safe_error_type
from services.tri_triag.chatgpt_signin import ChatGPTAccount, ChatGPTConnectionError
from services.tri_triag.hosted_providers import HostedInferenceError, HostedProviders
from services.tri_triag.hosted_tasks import HostedTaskRunner, HostedTaskStore
from services.tri_triag.policy import WorkKind


@dataclass(frozen=True, slots=True)
class HostedSettings:
    home: Path
    owner_token: str
    port: int = 8792
    host: str = "127.0.0.1"

    @classmethod
    def from_env(cls) -> HostedSettings:
        root = Path(os.getenv("APRIL_HOME", str(Path.home() / ".april"))).expanduser()
        token = os.getenv("APRIL_HOSTED_OWNER_TOKEN", "")
        if len(token) < 32 or len(token) > 512:
            raise RuntimeError("Set APRIL_HOSTED_OWNER_TOKEN to a random 32+ character secret.")
        port = int(os.getenv("APRIL_HOSTED_PORT", "8792"))
        if not 1024 <= port <= 65535:
            raise RuntimeError("APRIL_HOSTED_PORT must be a non-privileged port.")
        if os.getenv("APRIL_HOSTED_BIND", "127.0.0.1") != "127.0.0.1":
            raise RuntimeError(
                "Hosted-only personal preview must bind 127.0.0.1, not a network interface."
            )
        return cls(home=root, owner_token=token, port=port)


class CreateTask(BaseModel):
    kind: WorkKind = WorkKind.CHAT
    brief: str = Field(min_length=1, max_length=12000)
    developer: bool = False
    ask_second_opinion: bool = False
    use_free_helper: bool = False


class ReviewNote(BaseModel):
    decision: str = Field(pattern="^(reviewed|needs_changes|rejected)$")
    notes: str = Field(default="", max_length=2000)


class OAuthStart(BaseModel):
    returning: bool = False


def create_hosted_application(
    settings: HostedSettings,
    *,
    store: HostedTaskStore | None = None,
    account: ChatGPTAccount | None = None,
    providers: HostedProviders | None = None,
) -> FastAPI:
    if settings.host != "127.0.0.1" or not 1024 <= settings.port <= 65535:
        raise ValueError("Hosted application must run on loopback.")
    if len(settings.owner_token) < 32:
        raise ValueError("Owner bearer token is too short.")
    home = settings.home
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    hosted_dir = home / "data" / "hosted"
    hosted_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    task_store = store or HostedTaskStore(hosted_dir / "tasks.db")
    chatgpt = account or ChatGPTAccount(hosted_dir / "oauth")
    gateway = providers or HostedProviders(account=chatgpt)
    runner = HostedTaskRunner(task_store, gateway)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await runner.stop()

    app = FastAPI(title="APRIL Hosted-only Personal Preview", lifespan=lifespan)
    app.state.hosted_tasks = task_store
    app.state.hosted_runner = runner
    app.state.hosted_account = chatgpt

    def owner(authorization: Annotated[str | None, Header()] = None) -> None:
        if (
            not authorization
            or not authorization.startswith("Bearer ")
            or not secrets.compare_digest(
                authorization.removeprefix("Bearer "), settings.owner_token
            )
        ):
            raise HTTPException(
                status_code=401,
                detail="Owner authentication required.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @app.middleware("http")
    async def local_only(request: Request, call_next: Any) -> Any:
        from starlette.responses import JSONResponse

        host = request.client.host if request.client is not None else ""
        if host not in {"127.0.0.1", "::1", "testclient"}:
            return JSONResponse({"detail": "Local preview only."}, status_code=403)
        if request.url.hostname not in {"127.0.0.1", "::1", "testserver"}:
            return JSONResponse({"detail": "Invalid local Host header."}, status_code=403)
        if (
            request.headers.get("content-length", "0").isdigit()
            and int(request.headers.get("content-length", "0")) > 100000
        ):
            return JSONResponse({"detail": "Request too large."}, status_code=413)
        if request.headers.get("origin"):
            return JSONResponse({"detail": "Cross-origin API access disabled."}, status_code=403)
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {"ok": True, "profile": "hosted_only", "local_inference": False}

    @app.get("/hosted/status", dependencies=[Depends(owner)])
    async def status() -> dict[str, object]:
        return {
            "profile": "hosted_only",
            "brain": "claude",
            "frontend": "claude",
            "backend": "openai",
            "local_model_runtime": False,
            "chatgpt": chatgpt.status(),
            "free_helper_configured": (
                os.getenv("APRIL_FREE_POOL_CONFIRMED") == "1"
                and bool(os.getenv("APRIL_FREE_ALLOWED_ROUTES"))
            ),
            "paid_api_enabled": os.getenv("APRIL_ALLOW_PAID_AI") == "1",
            "personal_cli_enabled": os.getenv("APRIL_PERSONAL_CLI_ENABLED") == "1",
            "tasks": len(task_store.list()),
            "execution": "proposal_only",
        }

    @app.get("/hosted/tasks", dependencies=[Depends(owner)])
    async def tasks() -> dict[str, Any]:
        return {"tasks": task_store.list()}

    @app.post("/hosted/tasks", dependencies=[Depends(owner)], status_code=202)
    async def create_task(payload: CreateTask) -> dict[str, Any]:
        if payload.developer and os.getenv("APRIL_PERSONAL_CLI_ENABLED") != "1":
            raise HTTPException(409, "Personal developer CLI usage is disabled.")
        try:
            created = task_store.create(
                kind=payload.kind,
                brief=payload.brief,
                developer=payload.developer,
                ask_second=payload.ask_second_opinion,
                free_helper=payload.use_free_helper,
            )
            runner.launch(created["id"])
            return task_store.get(created["id"])
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/hosted/tasks/{task_id}", dependencies=[Depends(owner)])
    async def get_task(task_id: str) -> dict[str, Any]:
        try:
            return task_store.get(task_id)
        except KeyError as exc:
            raise HTTPException(404, "Task not found.") from exc

    @app.post("/hosted/tasks/{task_id}/cancel", dependencies=[Depends(owner)])
    async def cancel(task_id: str) -> dict[str, Any]:
        try:
            return runner.cancel(task_id)
        except KeyError as exc:
            raise HTTPException(404, "Task not found.") from exc

    @app.post("/hosted/tasks/{task_id}/resume", dependencies=[Depends(owner)], status_code=202)
    async def resume(task_id: str) -> dict[str, Any]:
        try:
            task_store.resume(task_id)
            runner.launch(task_id)
            return task_store.get(task_id)
        except KeyError as exc:
            raise HTTPException(404, "Task not found.") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/hosted/tasks/{task_id}/review", dependencies=[Depends(owner)])
    async def review(task_id: str, note: ReviewNote) -> dict[str, object]:
        # Review metadata is distinct from execution approval.
        try:
            task_store.get(task_id)
        except KeyError as exc:
            raise HTTPException(404, "Task not found.") from exc
        # Separate review record avoids replacing model-created task evidence.
        from services.memory.database import connect_sqlite

        with connect_sqlite(task_store.path) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS hosted_reviews("
                "task_id TEXT PRIMARY KEY, decision TEXT, notes TEXT)"
            )
            connection.execute(
                "INSERT INTO hosted_reviews(task_id,decision,notes) VALUES(?,?,?) "
                "ON CONFLICT(task_id) DO UPDATE SET decision=excluded.decision,"
                "notes=excluded.notes",
                (task_id, note.decision, note.notes),
            )
            connection.commit()
        return {
            "task_id": task_id,
            "decision": note.decision,
            "execution_approved": False,
        }

    @app.get("/hosted/tasks/{task_id}/review", dependencies=[Depends(owner)])
    async def read_review(task_id: str) -> dict[str, object]:
        try:
            task_store.get(task_id)
        except KeyError as exc:
            raise HTTPException(404, "Task not found.") from exc
        from services.memory.database import connect_sqlite

        with connect_sqlite(task_store.path) as connection:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='hosted_reviews'"
            ).fetchone()
            row = (
                connection.execute(
                    "SELECT decision,notes FROM hosted_reviews WHERE task_id=?", (task_id,)
                ).fetchone()
                if exists
                else None
            )
        return {
            "task_id": task_id,
            "decision": row[0] if row else "unreviewed",
            "notes": row[1] if row else "",
            "execution_approved": False,
        }

    @app.post("/hosted/chatgpt/start", dependencies=[Depends(owner)])
    async def oauth_start(payload: OAuthStart) -> dict[str, str]:
        try:
            return {
                "authorization_url": chatgpt.begin(port=settings.port, returning=payload.returning)
            }
        except ChatGPTConnectionError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/auth/callback")
    async def oauth_callback(
        state: str = "",
        code: str | None = None,
        client_id: str | None = None,
        error: str | None = None,
    ) -> dict[str, object]:
        try:
            result = await chatgpt.finish(
                state=state, code=code, returned_client_id=client_id, error=error
            )
        except ChatGPTConnectionError as exc:
            event("chatgpt.signin", state="failed", reason=exc.reason)
            raise HTTPException(
                400,
                "connection_required",
                headers={"X-APRIL-Auth-Reason": exc.reason},
            ) from exc
        except Exception as exc:
            error_type = safe_error_type(type(exc).__name__)
            event(
                "chatgpt.signin",
                state="failed",
                reason="internal_error",
                error_type=error_type,
            )
            raise HTTPException(
                400,
                "connection_required",
                headers={
                    "X-APRIL-Auth-Reason": "internal_error",
                    "X-APRIL-Auth-Error-Type": error_type,
                },
            ) from exc
        event("chatgpt.signin", state="success")
        return result

    @app.get("/hosted/chatgpt/models", dependencies=[Depends(owner)])
    async def chatgpt_models() -> dict[str, Any]:
        try:
            return {"models": await gateway.chatgpt_models()}
        except (HostedInferenceError, ChatGPTConnectionError) as exc:
            raise HTTPException(409, str(exc)) from exc

    return app


def main() -> None:
    import uvicorn

    settings = HostedSettings.from_env()
    uvicorn.run(
        create_hosted_application(settings),
        host=settings.host,
        port=settings.port,
        log_level="info",
        access_log=False,
    )


if __name__ == "__main__":
    main()
