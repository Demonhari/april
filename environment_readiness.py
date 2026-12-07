"""Read-only prerequisite guidance; no installation, execution or new grants."""
import shutil


def inspect_environment(manifests, *, which=shutil.which):
    names = set(manifests)
    tools, warnings = [], []

    def require(command, reason):
        if not any(row["command"] == command for row in tools):
            tools.append({"command": command, "available": bool(which(command)), "reason": reason})

    locks = names & {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb"}
    if "package.json" in names:
        require("node", "JavaScript runtime")
        if len(locks) > 1:
            warnings.append("Multiple JavaScript lockfiles were found. Confirm the intended package manager before installation.")
        if "package-lock.json" in locks or not locks:
            require("npm", "npm dependency preparation")
        if "pnpm-lock.yaml" in locks:
            require("pnpm", "pnpm dependency preparation")
        if "yarn.lock" in locks:
            require("yarn", "Yarn dependency preparation")
        if locks & {"bun.lock", "bun.lockb"}:
            require("bun", "Bun dependency preparation")
        if not locks:
            warnings.append("No recognized JavaScript lockfile was found; an install may resolve different versions.")
    if names & {"requirements.txt", "pyproject.toml", "uv.lock", "poetry.lock"}:
        require("python3", "Python environment")
        if "uv.lock" in names:
            require("uv", "Locked Python environment")
        if "poetry.lock" in names:
            require("poetry", "Locked Poetry environment")
        if {"uv.lock", "poetry.lock"} <= names:
            warnings.append("Both uv and Poetry lockfiles exist. Confirm which environment the project uses.")
    if "Cargo.toml" in names:
        require("cargo", "Rust build and tests")
        require("rustc", "Rust compiler")
        if "Cargo.lock" not in names:
            warnings.append("Cargo.lock was not found; dependency versions are not pinned by that file.")
    if "go.mod" in names:
        require("go", "Go build and tests")
        if "go.sum" not in names:
            warnings.append("go.sum was not found; confirm dependencies before testing.")
    if "Dockerfile" in names or "compose.yaml" in names or "docker-compose.yml" in names:
        require("docker", "Optional container-based project setup")
    return {"tools": tools, "warnings": warnings,
            "note": "Availability means a command name is present on the application PATH, not that its version, dependencies or sandbox access were tested."}
