"""Shared, explicit policy for ordinary project configuration paths."""
import re

SAFE_DOTFILES = frozenset({
    ".gitignore", ".gitattributes", ".gitmodules", ".editorconfig",
    ".dockerignore", ".prettierignore", ".prettierrc", ".prettierrc.json",
    ".prettierrc.yaml", ".prettierrc.yml", ".eslintrc", ".eslintrc.json",
    ".eslintrc.cjs", ".eslintignore", ".flake8", ".coveragerc",
    ".python-version", ".node-version", ".nvmrc", ".tool-versions",
})
SAFE_DOTDIRECTORIES = frozenset({".github"})
SECRET_NAME = re.compile(r"(?i)(?:^|[._-])(?:env|credentials?|secrets?|tokens?|passwords?|private[-_]?key|id_rsa|id_ed25519)(?:[._-]|$)")


def private_part(name):
    return (not isinstance(name, str) or not name or name in {".", ".."}
        or any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in name)
        or name.startswith(".") and name not in SAFE_DOTFILES | SAFE_DOTDIRECTORIES
        or SECRET_NAME.search(name) is not None
        or name.lower() in {"auth.json", "oauth.json"}
        or name.lower().endswith((".pem", ".key", ".p12", ".pfx", ".keystore")))


def reviewable_path(path):
    return (isinstance(path, str) and 0 < len(path) <= 300 and "\\" not in path
        and not path.startswith("/") and all(not private_part(part) for part in path.split("/")))
