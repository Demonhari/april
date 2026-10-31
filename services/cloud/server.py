from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from services.cloud.config import CloudConfig, load_cloud_config
from services.cloud.protocol import Action, CommandSigner
from services.cloud.secrets import EncryptedSecretStore
from services.cloud.store import ControlStore


class Enrollment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invitation: str = Field(min_length=30, max_length=200)
    name: str = Field(min_length=1, max_length=80)


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def create_app(
    config: CloudConfig | None = None,
    secret_store: Any = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    cfg = config or load_cloud_config()
    cfg.require_enabled()
    vault = secret_store or EncryptedSecretStore.from_environment()
    store = ControlStore(cfg.database)
    signer = CommandSigner(base64.b64decode(vault.require("command-signing-key"), validate=True))
    app = FastAPI(
        title="APRIL private cloud gateway", docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.store = store
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[
            urlparse(cfg.public_origin).hostname or "localhost",
            "127.0.0.1",
            "localhost",
        ],
    )
    failures: dict[str, deque[float]] = defaultdict(deque)
    chat_slots = asyncio.Semaphore(1)

    @app.exception_handler(PermissionError)
    async def permission_error(request: Request, exc: PermissionError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=403)

    @app.exception_handler(ValueError)
    async def value_error(request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.middleware("http")
    async def boundaries(request: Request, call_next: Any) -> Response:
        origin = request.headers.get("origin")
        if origin and origin.rstrip("/") != cfg.public_origin.rstrip("/"):
            return JSONResponse({"error": "Cross-origin requests are denied"}, status_code=403)
        # Read the actual stream, not merely Content-Length. No unbounded chunked uploads.
        maximum = 1_000_000 if request.url.path == "/v1/voice/transcribe" else 131072
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > maximum:
                return JSONResponse({"error": "Request too large"}, status_code=413)
        request._body = bytes(body)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; connect-"
            "src 'self'; img-src 'self' data:; media-src 'self' blob:; frame-a"
            "ncestors 'none'; base-uri 'none'; form-action 'self'"
        )
        return response

    def throttle(request: Request) -> None:
        # Tailscale Serve is a loopback reverse proxy; intentionally conservative
        # shared enrollment limit rather than trusting spoofable forwarded IPs.
        key = request.client.host if request.client else "unknown"
        now = time.monotonic()
        q = failures[key]
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= 10:
            raise HTTPException(429, "Too many attempts; retry in one minute")
        q.append(now)

    async def authenticated(request: Request, role: str) -> dict[str, Any]:
        value = request.headers.get("authorization", "")
        if not value.startswith("Bearer ") or len(value) > 256:
            throttle(request)
            raise HTTPException(401, "Pair this device first")
        try:
            return store.authenticate(value[7:], role)
        except PermissionError:
            throttle(request)
            raise

    async def controller(request: Request) -> dict[str, Any]:
        return await authenticated(request, "controller")

    async def worker(request: Request) -> dict[str, Any]:
        return await authenticated(request, "worker")

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"service": "APRIL cloud gateway", "status": "alive", "production_verified": False}

    @app.post("/v1/enroll")
    async def enroll(payload: Enrollment, request: Request) -> dict[str, Any]:
        throttle(request)
        result = store.enroll(payload.invitation, payload.name)
        result["server_public_key"] = signer.public_key
        return result

    @app.get("/v1/devices")
    async def devices(identity: dict[str, Any] = Depends(controller)) -> dict[str, Any]:
        return {"devices": store.devices()}

    @app.post("/v1/devices/{device_id}/revoke")
    async def revoke(
        device_id: str, identity: dict[str, Any] = Depends(controller)
    ) -> dict[str, bool]:
        store.revoke(device_id)
        return {"revoked": True}

    @app.get("/v1/tasks")
    async def tasks(identity: dict[str, Any] = Depends(controller)) -> dict[str, Any]:
        return {"tasks": store.tasks()}

    @app.post("/v1/tasks")
    async def propose(
        action: Action, identity: dict[str, Any] = Depends(controller)
    ) -> dict[str, Any]:
        return store.propose(action, identity["id"], cfg.max_task_seconds)

    @app.post("/v1/tasks/{task_id}/approve")
    async def approve(
        task_id: str, payload: Approval, identity: dict[str, Any] = Depends(controller)
    ) -> dict[str, str]:
        store.approve(task_id, payload.action_digest, identity["id"])
        return {"state": "ready"}

    @app.post("/v1/tasks/{task_id}/cancel")
    async def cancel(
        task_id: str, identity: dict[str, Any] = Depends(controller)
    ) -> dict[str, str]:
        store.cancel(task_id)
        return {
            "state": "cancellation_requested",
            "note": "An already executed action cannot be undone",
        }

    @app.post("/v1/emergency-stop")
    async def emergency_stop(identity: dict[str, Any] = Depends(controller)) -> dict[str, str]:
        store.stop()
        return {"state": "dispatch_stopped", "note": "Already executing OS actions may finish"}

    @app.get("/v1/usage")
    async def usage(identity: dict[str, Any] = Depends(controller)) -> dict[str, Any]:
        return {
            "usage": store.usage(),
            "provider_plan": "operator-confirmed Free",
            "hard_budget": 9000,
            "paid_fallback": False,
        }

    @app.get("/v1/notifications")
    async def notifications(identity: dict[str, Any] = Depends(controller)) -> dict[str, Any]:
        with store.tx() as db:
            rows = db.execute(
                "SELECT id,at,kind FROM notifications ORDER BY at DESC LIMIT 100"
            ).fetchall()
            return {"notifications": [dict(r) for r in rows]}

    @app.post("/v1/worker/claim")
    async def claim(identity: dict[str, Any] = Depends(worker)) -> dict[str, Any]:
        return {"envelope": store.claim(identity["id"], signer)}

    @app.post("/v1/worker/{task_id}/start")
    async def start(
        task_id: str, payload: Approval, identity: dict[str, Any] = Depends(worker)
    ) -> dict[str, bool]:
        store.start(task_id, identity["id"], payload.action_digest)
        return {"authorised": True}

    @app.post("/v1/worker/{task_id}/result")
    async def result(
        task_id: str, request: Request, identity: dict[str, Any] = Depends(worker)
    ) -> dict[str, bool]:
        store.finish(task_id, identity["id"], await request.json())
        return {"recorded": True}

    @app.post("/v1/voice/transcribe")
    async def transcribe(
        request: Request, identity: dict[str, Any] = Depends(controller)
    ) -> Response:
        # Model access always goes through April Runtime, never directly from the gateway.
        async with httpx.AsyncClient(timeout=90, trust_env=False, transport=transport) as client:
            try:
                response = await client.post(
                    cfg.runtime_url + "/runtime/cloud/transcribe",
                    content=await request.body(),
                    headers={
                        "Authorization": "Bearer " + vault.require("runtime-auth-token"),
                        "Content-Type": "audio/wav",
                    },
                )
            except httpx.HTTPError:
                raise HTTPException(503, "April Runtime speech service is unavailable") from None
        return Response(
            response.content, status_code=response.status_code, media_type="application/json"
        )

    safe_paths = {
        "GET": re.compile(
            "^(health|readiness|memory/(search|inspect|export)|reminders|tasks"
            "|scheduler/briefing/preview|sessions|projects)$"
        ),
        "POST": re.compile(r"^(chat|chat/stream|memory|reminders)$"),
        "DELETE": re.compile(r"^(memory|reminders)/[A-Za-z0-9_-]+$"),
    }

    @app.api_route("/core/{path:path}", methods=["GET", "POST", "DELETE"])
    async def proxy(
        path: str, request: Request, identity: dict[str, Any] = Depends(controller)
    ) -> Response:
        if not safe_paths[request.method].fullmatch(path):
            raise HTTPException(403, "Core endpoint is not exposed to remote clients")
        body = await request.body()
        if path.startswith("chat"):
            payload = json.loads(body)
            if payload.get("mode", "standard") != "standard":
                raise HTTPException(400, "Deep/council mode is disabled in the free cloud profile")
        headers = {
            "Authorization": "Bearer " + vault.require("core-api-token"),
            "Content-Type": "application/json",
        }
        if path == "chat/stream":

            async def events() -> Any:
                async with (
                    chat_slots,
                    httpx.AsyncClient(timeout=150, trust_env=False, transport=transport) as client,
                    client.stream(
                        "POST", cfg.core_url + "/" + path, content=body, headers=headers
                    ) as response,
                ):
                    if response.status_code != 200:
                        yield 'event: error\ndata: {"error":"Core chat unavailable"}\n\n'
                        return
                    async for chunk in response.aiter_bytes():
                        yield chunk

            return StreamingResponse(events(), media_type="text/event-stream")
        try:
            async with (
                chat_slots,
                httpx.AsyncClient(timeout=150, trust_env=False, transport=transport) as client,
            ):
                response = await client.request(
                    request.method,
                    cfg.core_url + "/" + path,
                    params=request.query_params,
                    content=body,
                    headers=headers,
                )
        except httpx.HTTPError:
            raise HTTPException(
                503, "APRIL Core is unavailable; inspect server readiness"
            ) from None
        return Response(
            response.content, status_code=response.status_code, media_type="application/json"
        )

    web = Path(__file__).resolve().parents[2] / "apps" / "cloud_web"
    if web.is_dir():
        app.mount("/", StaticFiles(directory=web, html=True), name="phone-web-app")
    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host="127.0.0.1", port=8780, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
