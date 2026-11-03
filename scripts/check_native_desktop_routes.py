"""Pre-publication check for APRIL's bundled in-process Core routes.

The Mac DMG builder calls this with the just-installed bundled Python runtime.
No API listener, provider credentials, model, user database or worker starts.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from services.api.application import create_application


def check_routes() -> int:
    """Force all FastAPI decorators to compile without entering app lifespan."""
    # Only the CORS flag is consulted while the routes are being registered.
    # Do not load APRIL_HOME, .env, owner credentials, or user storage here.
    settings = SimpleNamespace(api=SimpleNamespace(cors_enabled=False))
    container = SimpleNamespace(settings=settings)

    async def never_build() -> Any:
        raise AssertionError("Bundled route check must not start APRIL Core")

    async def unused_readiness(_active: Any) -> dict[str, Any]:
        return {}

    app = create_application(
        container=container,
        container_builder=never_build,
        readiness_payload=unused_readiness,
    )
    available = {
        (method, route.path)
        for route in app.routes
        for method in getattr(route, "methods", ())
    }
    expected = {
        ("GET", "/capabilities"),
        ("POST", "/chat/stream"),
        ("POST", "/voice/transcribe"),
        ("GET", "/connections"),
        ("GET", "/work"),
    }
    missing = expected - available
    if missing:
        raise RuntimeError("Bundled APRIL Core has missing desktop routes.")

    speech = next(
        route for route in app.routes if route.path == "/voice/transcribe"
    )
    if speech.response_model is not None:
        raise RuntimeError("Bundled speech route has an invalid response model.")

    return len(available)


if __name__ == "__main__":
    print(f"APRIL embedded Core route registration OK ({check_routes()} routes)")
