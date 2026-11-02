"""Hosted-only TRI-TRIAG role and connection policy for APRIL.

The policy module does not send inference requests, invoke CLIs or grant tool
permissions. Its decisions are advisory until consumed by APRIL's trusted
orchestrator and authorization layer.
"""

from services.tri_triag.policy import (
    ConnectionLane,
    ConnectionUnavailable,
    Provider,
    Role,
    TriagePlan,
    WorkKind,
    assign_tri_triag,
    choose_connection,
)

__all__ = [
    "ConnectionLane",
    "ConnectionUnavailable",
    "Provider",
    "Role",
    "TriagePlan",
    "WorkKind",
    "assign_tri_triag",
    "choose_connection",
]
