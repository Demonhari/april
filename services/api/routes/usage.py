"""Core-owned provider usage and spending limits."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from services.api.dependencies import ApiContainer
from services.tri_triag.paid_ledger import PaidUsageLedger


class LimitUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    daily_usd: float = Field(ge=0, le=10000, allow_inf_nan=False)
    monthly_usd: float = Field(ge=0, le=100000, allow_inf_nan=False)


def register_usage_routes(app: FastAPI, authorized: Callable[..., Any]) -> None:
    @app.get("/usage")
    async def usage(
        period: Literal["day", "week", "month"] = "week",
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        return PaidUsageLedger(
            active.settings.home / "data" / "hosted" / "usage.db"
        ).report(period)

    @app.put("/usage/limits")
    async def update_limits(
        payload: LimitUpdate,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, float]:
        ledger = PaidUsageLedger(active.settings.home / "data" / "hosted" / "usage.db")
        try:
            policy = ledger.limits(payload.daily_usd, payload.monthly_usd)
        except ValueError as exc:
            raise HTTPException(400, "invalid_spend_limit") from exc
        # Reserve conservatively per call. No usable paid lane until both
        # limits and durable consent are explicitly configured by the owner.
        per_request = (
            min(payload.daily_usd, payload.monthly_usd, 1.0) / 4
            if payload.daily_usd > 0 and payload.monthly_usd > 0 else 0
        )
        await active.memory.set_scheduler_state(
            "assistant.usage.max_single_paid_request_usd", str(per_request)
        )
        active.approvals.audit.write({
            "event_type": "paid_spend_limit_changed",
            "actor": "local-user",
            "daily_usd": payload.daily_usd,
            "monthly_usd": payload.monthly_usd,
        })
        return {
            "daily_usd": float(policy["daily_usd"]),
            "monthly_usd": float(policy["monthly_usd"]),
        }
