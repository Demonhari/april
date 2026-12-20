"""Inspectable standalone setup program, also available in packaged APRIL."""

# This text is written only after native export review. APRIL never executes it.
# Keeping it as an asset constant works in a frozen application without reading
# source from the installation or trusting a project-provided helper script.
PROGRAM = r'''
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time


def read_manifest(root, name):
    if name not in {"package.json", "package-lock.json", "npm-shrinkwrap.json", "requirements.txt", "requirements-dev.txt"}:
        raise RuntimeError("Unsupported setup manifest.")
    fd = os.open(root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > 300000:
            raise RuntimeError("A setup manifest changed or exceeds 300 KB.")
        raw = stream.read(300001)
    if len(raw) > 300000:
        raise RuntimeError("A setup manifest exceeds 300 KB.")
    return raw


def checked_root(plan):
    if plan["kind"] == "runtime":
        root = Path.home() / ".local" / "share" / "april-tools"
        for parent in (root, *root.parents):
            if parent.is_symlink():
                raise RuntimeError("The runtime destination contains a symbolic link.")
        return root
    root = Path(plan["workspace"])
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise RuntimeError("The selected project is unavailable.")
    info = root.stat()
    if [info.st_dev, info.st_ino] != plan["identity"]:
        raise RuntimeError("The selected project was replaced. Export a new setup program.")
    for name, digest in plan["manifests"].items():
        if hashlib.sha256(read_manifest(root, name)).hexdigest() != digest:
            raise RuntimeError("Project dependencies changed. Export a new setup program.")
    if "npm" in plan["recipes"] and "npm-shrinkwrap.json" not in plan["manifests"] and os.path.lexists(root / "npm-shrinkwrap.json"):
        raise RuntimeError("A new npm shrinkwrap file could override the reviewed lock. Export a fresh program.")
    if "npm" in plan["recipes"] and ((root / ".npmrc").exists() or (root / ".npmrc").is_symlink()):
        raise RuntimeError("Project npm configuration needs separate review.")
    return root


def clean_environment(root, config):
    # No app credentials, shell hooks, proxy settings, npm tokens or Python paths
    # are inherited. This is owner-run host setup, not the Codex work sandbox.
    paths = []
    for item in [str(Path(sys.executable).parent), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]:
        path = Path(item)
        if path.is_absolute() and path.is_dir() and not path.resolve().is_relative_to(root.resolve()):
            if item not in paths:
                paths.append(item)
    return {"PATH": os.pathsep.join(paths), "HOME": str(Path.home()), "LANG": "en_US.UTF-8",
            "PIP_CONFIG_FILE": os.devnull, "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1",
            "NPM_CONFIG_USERCONFIG": str(config), "NPM_CONFIG_GLOBALCONFIG": str(config.with_name("global-npmrc")),
            "NPM_CONFIG_AUDIT": "false", "NPM_CONFIG_FUND": "false", "PYTHONNOUSERSITE": "1"}


def setup_commands(plan, root, env):
    commands = []
    def executable(name):
        found = shutil.which(name, path=env["PATH"])
        if not found:
            raise RuntimeError("Install " + name + " first, then run this setup program again.")
        return found
    if plan["kind"] == "runtime":
        commands.append([executable("npm"), "install", "--global", "--prefix", str(root),
                         "--registry=https://registry.npmjs.org", "--no-audit", "--no-fund", "@openai/codex@latest"])
        return commands
    if "npm" in plan["recipes"]:
        if (root / ".npmrc").exists() or (root / ".npmrc").is_symlink():
            raise RuntimeError("This project has .npmrc settings. Review and install its dependencies in your own terminal.")
        lock_name = "npm-shrinkwrap.json" if "npm-shrinkwrap.json" in plan["manifests"] else "package-lock.json"
        lock = json.loads(read_manifest(root, lock_name))
        if not isinstance(lock, dict) or not isinstance(lock.get("packages"), dict) or lock.get("lockfileVersion") not in (2, 3):
            raise RuntimeError("Use npm lockfile version 2 or 3.")
        pending = [lock]
        while pending:
            package = pending.pop()
            if isinstance(package, list):
                pending.extend(package)
                continue
            if not isinstance(package, dict):
                continue
            pending.extend(package.values())
            if package.get("link"):
                raise RuntimeError("Linked dependencies need separate project setup.")
            resolved = package.get("resolved", "")
            if resolved and (not isinstance(resolved, str) or not resolved.startswith("https://registry.npmjs.org/")):
                raise RuntimeError("This lockfile uses a non-public-npm source. Review it separately.")
        command = [executable("npm"), "ci", "--registry=https://registry.npmjs.org", "--no-audit", "--no-fund"]
        if not plan["allow_scripts"]:
            command.append("--ignore-scripts")
        commands.append(command)
    if "python" in plan["recipes"]:
        names = [name for name in ("requirements.txt", "requirements-dev.txt") if name in plan["manifests"]]
        for name in names:
            raw = read_manifest(root, name).decode("utf-8")
            for line in raw.splitlines():
                line = line.split("#", 1)[0].strip()
                if (name == "requirements-dev.txt" and line == "-r requirements.txt"
                        and "requirements.txt" in names):
                    continue
                if line and (not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9_,.-]+\])?(?:\s*(?:[<>=!~]|;).*)?$", line)
                             or any(part in line for part in ("://", "@", "\\", "/", "--"))):
                    raise RuntimeError("Requirements with local paths, includes or custom sources need separate review.")
        venv = root / ".venv"
        if venv.is_symlink() or venv.exists() and not venv.is_dir():
            raise RuntimeError("The virtual environment is not an ordinary project folder.")
        if not venv.exists():
            commands.append([sys.executable, "-I", "-m", "venv", str(venv)])
        else:
            # Reusing arbitrary executables from a project would run unreviewed
            # code before dependency setup. Existing environments are left alone.
            raise RuntimeError("A .venv already exists. Use your project's environment update procedure; this setup program only creates a new environment.")
        command = [str(venv / "bin" / "python"), "-I", "-m", "pip", "install", "--no-input",
                   "--disable-pip-version-check", "--index-url=https://pypi.org/simple"]
        for name in names:
            command.extend(["-r", name])
        if not plan["allow_scripts"]:
            command.append("--only-binary=:all:")
        commands.append(command)
    return commands


def prepare_dependencies(PLAN):
    if sys.version_info < (3, 11):
        raise RuntimeError("Run this setup program with Python 3.11 or newer.")
    if time.time() > PLAN["expires_at"]:
        raise RuntimeError("This setup review expired. Export a new program from APRIL.")
    root = checked_root(PLAN)
    with tempfile.TemporaryDirectory(prefix="april-setup-config-") as temp:
        config = Path(temp) / "empty-npmrc"
        config.write_text("")
        config.with_name("global-npmrc").write_text("")
        env = clean_environment(root, config)
        commands = setup_commands(PLAN, root, env)
        print("APRIL setup review")
        print("Destination:", root)
        print("Downloads packages over the network for the destination above using the commands below.")
        print("Package code can run with your account permissions." if PLAN["allow_scripts"] else
              "npm lifecycle scripts and Python source builds are disabled. Packages needing them may require separate setup.")
        print("This is a separate setup phase. APRIL's coding sandbox remains unchanged.")
        for command in commands:
            print(json.dumps(command))
        if not commands:
            raise RuntimeError("No supported dependencies were selected.")
        if input("Type SET UP to run exactly these commands, or anything else to cancel: ").strip() != "SET UP":
            print("Cancelled. No setup command ran.")
            return
        checked_root(PLAN)
        if PLAN["kind"] == "runtime":
            root.mkdir(parents=True, exist_ok=True)
        for command in commands:
            checked_root(PLAN)
            result = subprocess.run(command, cwd=root, env=env, stdin=subprocess.DEVNULL, shell=False)
            if result.returncode:
                raise RuntimeError("Setup stopped after exit " + str(result.returncode) + ". Earlier steps may have completed; inspect the project before retrying.")
        checked_root(PLAN)
        print("Setup commands finished. Return to APRIL, enable Local work for the project and check readiness.")
        print("Run a real project test before treating the environment as verified.")


def main():
    prepare_dependencies(PLAN)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, EOFError, KeyboardInterrupt) as error:
        print("Setup stopped:", str(error), file=sys.stderr)
        sys.exit(1)
'''
