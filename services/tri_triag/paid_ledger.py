"""Durable pre-request spending permission and provider usage evidence.

This ledger never treats missing pricing as zero. Paid calls reserve the full
owner-configured worst-case request allowance before network I/O; reservations
remain charged against the spending guard on ambiguous failures. Quota is an
APRIL dispatch guard, not proof of an external provider billing ceiling.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from services.memory.database import connect_sqlite, sqlite_write_transaction


class SpendCapReached(RuntimeError):
    pass


class PaidUsageLedger:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with connect_sqlite(self.path) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS april_paid_policy (
                  id INTEGER PRIMARY KEY CHECK(id=1),
                  allowed INTEGER NOT NULL DEFAULT 0,
                  daily_usd REAL NOT NULL DEFAULT 0,
                  monthly_usd REAL NOT NULL DEFAULT 0
                );
                INSERT OR IGNORE INTO april_paid_policy
                  (id,allowed,daily_usd,monthly_usd) VALUES (1,0,0,0);
                CREATE TABLE IF NOT EXISTS april_provider_usage (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  created_at TEXT NOT NULL,
                  lane TEXT NOT NULL,
                  paid INTEGER NOT NULL,
                  input_tokens INTEGER,
                  output_tokens INTEGER,
                  cost_usd REAL,
                  reserved_usd REAL NOT NULL DEFAULT 0,
                  outcome TEXT NOT NULL
                );
            """)
            conn.commit()
        self.path.chmod(0o600)

    def policy(self) -> dict[str, Any]:
        with connect_sqlite(self.path) as conn:
            row = conn.execute(
                "SELECT allowed,daily_usd,monthly_usd FROM april_paid_policy WHERE id=1"
            ).fetchone()
        assert row is not None
        return {
            "allowed": bool(row[0]),
            "daily_usd": float(row[1]),
            "monthly_usd": float(row[2]),
        }

    def consent(self, allowed: bool) -> dict[str, Any]:
        with sqlite_write_transaction(self.path) as conn:
            conn.execute("UPDATE april_paid_policy SET allowed=? WHERE id=1", (int(allowed),))
        return self.policy()

    def limits(self, daily_usd: float, monthly_usd: float) -> dict[str, Any]:
        if not all(
            isinstance(v, (int, float))
            and not isinstance(v, bool)
            and 0 <= float(v) <= 100000
            and float(v) != float("inf")
            and float(v) == float(v)
            for v in (daily_usd, monthly_usd)
        ):
            raise ValueError("Spending limits must be finite, nonnegative USD amounts.")
        with sqlite_write_transaction(self.path) as conn:
            conn.execute(
                "UPDATE april_paid_policy SET daily_usd=?, monthly_usd=? WHERE id=1",
                (float(daily_usd), float(monthly_usd)),
            )
        return self.policy()

    def reserve(self, lane: str, amount: float) -> int:
        if not isinstance(amount, (float, int)) or amount <= 0 or amount > 1000:
            raise SpendCapReached("paid_consent_required")
        now = datetime.now(UTC).isoformat()
        today = now[:10]
        month = now[:7]
        with sqlite_write_transaction(self.path) as conn:
            row = conn.execute(
                "SELECT allowed,daily_usd,monthly_usd FROM april_paid_policy WHERE id=1"
            ).fetchone()
            if row is None or not bool(row[0]):
                raise SpendCapReached("paid_consent_required")
            daily, monthly = float(row[1]), float(row[2])
            sums = conn.execute(
                """
                SELECT
                  COALESCE(SUM(CASE WHEN substr(created_at,1,10)=?
                    THEN MAX(reserved_usd,COALESCE(cost_usd,0)) ELSE 0 END),0),
                  COALESCE(SUM(CASE WHEN substr(created_at,1,7)=?
                    THEN MAX(reserved_usd,COALESCE(cost_usd,0)) ELSE 0 END),0)
                FROM april_provider_usage WHERE paid=1
            """,
                (today, month),
            ).fetchone()
            assert sums is not None
            if not daily or not monthly or sums[0] + amount > daily or sums[1] + amount > monthly:
                raise SpendCapReached("spend_cap_reached")
            cursor = conn.execute(
                "INSERT INTO april_provider_usage(created_at,lane,paid,reserved_usd,outcome) "
                "VALUES(?,?,1,?,'reserved')",
                (now, lane, amount),
            )
            if cursor.lastrowid is None:
                raise RuntimeError("Provider usage reservation was not recorded.")
            return cursor.lastrowid

    def record(
        self,
        lane: str,
        *,
        paid: bool,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cost_usd: float | None = None,
        reservation_id: int | None = None,
        outcome: str = "completed",
    ) -> None:
        now = datetime.now(UTC).isoformat()
        # Unknown provider invoice costs remain NULL, never estimated as zero.
        with sqlite_write_transaction(self.path) as conn:
            if reservation_id is not None:
                conn.execute(
                    "UPDATE april_provider_usage SET input_tokens=?,output_tokens=?,"
                    "cost_usd=?,outcome=? WHERE id=? AND lane=?",
                    (input_tokens, output_tokens, cost_usd, outcome, reservation_id, lane),
                )
            else:
                conn.execute(
                    "INSERT INTO april_provider_usage(created_at,lane,paid,input_tokens,"
                    "output_tokens,cost_usd,outcome) VALUES(?,?,?,?,?,?,?)",
                    (now, lane, int(paid), input_tokens, output_tokens, cost_usd, outcome),
                )

    def report(self, period: str) -> dict[str, Any]:
        if period not in {"day", "week", "month"}:
            raise ValueError("Unsupported usage period.")
        from datetime import timedelta

        now = datetime.now(UTC)
        cutoff = (
            now - timedelta(days=1)
            if period == "day"
            else now - timedelta(days=7)
            if period == "week"
            else now - timedelta(days=30)
        ).isoformat()
        with connect_sqlite(self.path) as conn:
            rows = conn.execute(
                """
                SELECT lane,paid,COUNT(*) AS requests, SUM(input_tokens),
                       SUM(output_tokens),
                       SUM(cost_usd), SUM(CASE WHEN cost_usd IS NULL THEN 1 ELSE 0 END)
                FROM april_provider_usage WHERE created_at>=?
                GROUP BY lane,paid ORDER BY lane
            """,
                (cutoff,),
            ).fetchall()
        policy = self.policy()
        return {
            "period": period,
            "lanes": [
                {
                    "lane": row[0],
                    "label": str(row[0]).replace("_", " ").title(),
                    "paid": bool(row[1]),
                    "requests": row[2],
                    "input_tokens": row[3] or 0,
                    "output_tokens": row[4] or 0,
                    "cost_usd": None if row[6] else row[5],
                }
                for row in rows
            ],
            "limits": {"daily_usd": policy["daily_usd"], "monthly_usd": policy["monthly_usd"]},
        }


def ledger_for_home(home: Path) -> PaidUsageLedger:
    return PaidUsageLedger(home / "data" / "hosted" / "usage.db")


def paid_policy_allows(home: Path) -> bool:
    """The env flag is a test/CI override ONLY, not a production consent source."""
    if (
        os.getenv("APRIL_ENV") in {"test", "development"}
        and os.getenv("APRIL_ALLOW_PAID_AI") == "1"
    ):
        return True
    policy = ledger_for_home(home).policy()
    return bool(policy["allowed"] and policy["daily_usd"] > 0 and policy["monthly_usd"] > 0)
