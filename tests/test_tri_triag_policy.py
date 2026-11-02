"""Small pure-policy tests; live OAuth, CLI and provider calls are out of scope."""

# This module intentionally uses unittest.TestCase/subTest on Python 3.11+.
# ruff: noqa: PT009, PT027

from __future__ import annotations

import unittest

from services.tri_triag.policy import (
    ConnectionLane,
    ConnectionUnavailable,
    Provider,
    Role,
    WorkKind,
    assign_tri_triag,
    choose_connection,
)


class TriTriagPolicyTests(unittest.TestCase):
    def test_claude_is_brain_for_every_task(self) -> None:
        for kind in WorkKind:
            with self.subTest(kind=kind):
                self.assertEqual(assign_tri_triag(kind).brain, Provider.CLAUDE)

    def test_frontend_and_backend_ownership(self) -> None:
        for kind in WorkKind:
            plan = assign_tri_triag(kind)
            self.assertEqual(
                plan.frontend,
                Provider.CLAUDE if kind in (WorkKind.FRONTEND, WorkKind.FULLSTACK) else None,
            )
            self.assertEqual(
                plan.backend,
                Provider.OPENAI if kind in (WorkKind.BACKEND, WorkKind.FULLSTACK) else None,
            )
            self.assertEqual(plan.deterministic_verification, kind is not WorkKind.CHAT)

    def test_second_opinion_is_opt_in_and_cannot_claim_independence_from_self(self) -> None:
        self.assertIsNone(assign_tri_triag(WorkKind.CHAT).second_opinion)
        self.assertEqual(
            assign_tri_triag(WorkKind.RESEARCH, second_opinion=True).second_opinion,
            Provider.OPENAI,
        )
        self.assertEqual(
            assign_tri_triag(WorkKind.BACKEND, second_opinion=True).second_opinion,
            Provider.CLAUDE,
        )

    def test_eligibility_is_required_and_paid_fallback_is_never_implicit(self) -> None:
        with self.assertRaises(ConnectionUnavailable):
            choose_connection(Role.BRAIN, {ConnectionLane.CLAUDE_API})
        with self.assertRaises(ConnectionUnavailable):
            choose_connection(Role.BACKEND, {ConnectionLane.OPENAI_API})
        with self.assertRaises(ConnectionUnavailable):
            choose_connection(Role.BACKEND, set())
        self.assertEqual(
            choose_connection(Role.BACKEND, {ConnectionLane.OPENAI_CHATGPT_PLAN}),
            ConnectionLane.OPENAI_CHATGPT_PLAN,
        )
        self.assertEqual(
            choose_connection(Role.BACKEND, {ConnectionLane.OPENAI_API}, paid_api_authorized=True),
            ConnectionLane.OPENAI_API,
        )

    def test_dev_clis_are_explicit_and_not_used_for_general_chat(self) -> None:
        with self.assertRaises(ConnectionUnavailable):
            choose_connection(Role.BRAIN, {ConnectionLane.CLAUDE_CODE_CLI})
        self.assertEqual(
            choose_connection(Role.BRAIN, {ConnectionLane.CLAUDE_CODE_CLI}, development_task=True),
            ConnectionLane.CLAUDE_CODE_CLI,
        )
        self.assertEqual(
            choose_connection(Role.BACKEND, {ConnectionLane.CODEX_CLI}, development_task=True),
            ConnectionLane.CODEX_CLI,
        )
        with self.assertRaises(ConnectionUnavailable):
            choose_connection(Role.BACKEND, {ConnectionLane.CODEX_CLI})

    def test_claude_review_for_openai_backend_is_routed_to_claude(self) -> None:
        self.assertEqual(
            choose_connection(
                Role.SECOND_OPINION,
                {ConnectionLane.CLAUDE_CODE_CLI, ConnectionLane.OPENAI_CHATGPT_PLAN},
                development_task=True,
                second_opinion_provider=Provider.CLAUDE,
            ),
            ConnectionLane.CLAUDE_CODE_CLI,
        )
        with self.assertRaises(ConnectionUnavailable):
            choose_connection(
                Role.SECOND_OPINION,
                {ConnectionLane.OPENAI_CHATGPT_PLAN},
                development_task=True,
                second_opinion_provider=Provider.CLAUDE,
            )

    def test_unknown_input_rejected(self) -> None:
        with self.assertRaises(TypeError):
            assign_tri_triag("backend")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            choose_connection(Role.BACKEND, {"browser_chat"})  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            choose_connection("backend", [])  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
