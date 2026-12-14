#!/usr/bin/env python3
"""Prepare a private APRIL worker on an existing Linux host, from a trusted APRIL Git checkout."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

DEFAULTS = None  # populated only when exported by APRIL
SSH = ["/usr/bin/ssh", "-F", "/dev/null", "-x", "-a", "-o", "BatchMode=yes",
       "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=10",
       "-o", "PermitLocalCommand=no", "-o", "ProxyCommand=none", "-o", "ControlMaster=no",
       "-o", "ControlPath=none", "-o", "ClearAllForwardings=yes"]
STATUS = ('loginctl show-user "$(id -un)" -p Linger && '
          'systemctl --user is-enabled april-worker.service && '
          'systemctl --user is-active april-worker.service')
PREFLIGHT = b"""
import importlib.util, os, pathlib, shutil, socket, subprocess, sys
if sys.platform != "linux" or os.geteuid() == 0 or sys.version_info < (3, 11):
    sys.exit("Use a regular Linux account with Python 3.11 or later.")
if not all(shutil.which(name) for name in ("tar", "systemctl", "loginctl")):
    sys.exit("Install tar and systemd with user services first.")
if not all(importlib.util.find_spec(name) for name in ("venv", "ensurepip")):
    sys.exit("Install Python venv support first.")
home = pathlib.Path.home()
if home != pathlib.Path.cwd() or home.resolve() != home or home.stat().st_uid != os.geteuid():
    sys.exit("SSH must start in the worker user's own home directory.")
for entry in ("april-private", ".local/share/april-worker", ".config/systemd/user/april-worker.service"):
    path = home / entry
    if os.path.lexists(path) or path.resolve() != path:
        sys.exit("Existing or linked path detected. Inspect ~/" + entry + " before proceeding.")
try:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 8769))
except OSError:
    sys.exit("The private worker port 8769 is unavailable.")
subprocess.run(["systemctl", "--user", "list-units", "--no-pager"], stdout=subprocess.DEVNULL, check=True)
"""
TRANSFER = "umask 077 && mkdir april-private && tar -xf - -C april-private"
INSTALL = ("umask 077 && cd april-private && python3 -m venv .venv && "
           ".venv/bin/python -m pip install -r requirements.txt && "
           ".venv/bin/python scripts/setup_worker.py --start")


def validate(endpoint, owner, model):
    if not re.fullmatch(r"ssh://[A-Za-z_][A-Za-z0-9_-]{0,62}@[a-zA-Z0-9][a-zA-Z0-9.-]{0,200}", endpoint):
        raise ValueError("Use ssh://user@hostname with a verified SSH host key.")
    if endpoint.startswith("ssh://root@"):
        raise ValueError("Use a dedicated, unprivileged Linux account.")
    if not re.fullmatch(r"[a-f0-9]{64}", owner) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", model):
        raise ValueError("Check the APRIL owner namespace and model ID.")


def files_at(revision):
    listing = subprocess.check_output(["git", "ls-tree", "-r", "-z", revision])
    paths = []
    for row in listing.decode().split("\0"):
        if not row:
            continue
        info, name = row.split("\t", 1)
        if (name in {"requirements.txt", "scripts/setup_worker.py", "services/__init__.py"} or
                re.fullmatch(r"(?:april_common/|services/tri_triag/)?[A-Za-z0-9_]+\.py", name) or
                re.fullmatch(r"deploy/remote-worker/(?:(?:phone|office)\.html|(?:app|office|excel|preview)\.js|style\.css)", name)):
            if info.split()[0] not in {"100644", "100755"}:
                raise ValueError("Only regular files are supported.")
            paths.append(name)
    if not {"requirements.txt", "scripts/setup_worker.py", "remote_worker.py", "infinity_capabilities.py"} <= set(paths):
        raise ValueError("Run from the root of an updated APRIL Git checkout.")
    return paths


def run(endpoint, owner, model, mode):
    validate(endpoint, owner, model)
    host = endpoint[6:]
    if mode == "status":
        subprocess.run([*SSH, "-T", host, STATUS], check=True)
        return
    revision = subprocess.check_output(["git", "rev-parse", "--verify", "HEAD^{commit}"], text=True).strip()
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
        raise ValueError("Invalid Git revision.")
    paths = files_at(revision)
    print("Source", revision, "in", repr(str(Path.cwd())), "\n" + ", ".join(paths))
    print("Destination", endpoint, "in ~/april-private\nOwner namespace", owner, "\nModel", model)
    print("Upload these committed files, install requirements.txt in a private virtual environment, "
          "then configure a user service on 127.0.0.1:8769. The server stores credentials and job data "
          "under ~/.local/share/april-worker. Hosting and plan usage may incur costs.")
    if mode == "plan":
        print("Dry run only. Review this revision before running with --install.")
        return
    if mode != "install" or not sys.stdin.isatty() or not sys.stdout.isatty() or not sys.stderr.isatty():
        raise ValueError("Install only from a private interactive terminal.")
    if input("Type INSTALL " + host + " to proceed > ") != "INSTALL " + host:
        return
    subprocess.run([*SSH, "-T", host, "python3 -I -"], input=PREFLIGHT, check=True)
    archive = subprocess.check_output(["git", "archive", "--format=tar", revision, "--", *paths])
    subprocess.run([*SSH, "-T", host, TRANSFER], input=archive, check=True)
    subprocess.run([*SSH, "-t", host, INSTALL + " --owner=" + owner + " --model=" + model], check=True)
    subprocess.run([*SSH, "-T", host, STATUS], check=True)
    print("Linger=yes keeps this user's services running after logout and starts them on boot.")
    if input("If needed, type LINGER to enable this for all services of " + host + " > ") == "LINGER":
        subprocess.run([*SSH, "-T", host, 'loginctl enable-linger "$(id -un)" && ' + STATUS], check=True)
    print("In Hosted read-only work connect to", endpoint, "with your independent worker key.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    if DEFAULTS is None:
        for name in ("endpoint", "owner", "model"):
            parser.add_argument("--" + name, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--install", action="store_true", help="Review and install over SSH")
    group.add_argument("--status", action="store_true", help="Read service and login persistence status over SSH")
    args = parser.parse_args()
    settings = DEFAULTS or (args.endpoint, args.owner, args.model)
    run(*settings, "install" if args.install else "status" if args.status else "plan")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
    except subprocess.CalledProcessError:
        raise SystemExit("Setup or status failed. Check SSH, systemd and any existing worker files before retrying.") from None
