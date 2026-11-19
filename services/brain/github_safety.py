"""Shared repository path rules used by GitHub reads and commit checks."""

_BLOCKED_COMMIT_PARTS = frozenset(
    {
        ".env",
        ".ssh",
        ".aws",
        ".azure",
        "credentials",
        "keychains",
        ".claude",
        ".codex",
        ".venv",
        "venv",
        "node_modules",
        "data",
    }
)
