#!/usr/bin/env python3
"""Interactive, loopback-only setup on the machine that will run APRIL jobs."""
import argparse
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from remote_worker import validate_accounts, RemoteError


def private_file(path, body):
    with path.open("x",encoding="utf8") as handle:
        os.fchmod(handle.fileno(),0o600)
        handle.write(body)


def unit(directory, python, path, root=ROOT):
    # No shell or user supplied ExecStart arguments. Avoid systemd expansion.
    values=[str(directory),str(python),str(root),path]
    if any(not re.fullmatch(r"[a-zA-Z0-9._/:+-]+",value) for value in values):
        raise ValueError("Use ordinary paths without spaces or expansion characters.")
    return f"""[Unit]
Description=APRIL private worker
After=network-online.target

[Service]
Type=simple
UMask=0077
WorkingDirectory={root}
Environment=APRIL_REMOTE_CONFIG={directory}/config.json
Environment=APRIL_REMOTE_DB={directory}/jobs.sqlite3
Environment=APRIL_DEPENDENCY_CACHE={directory}/verified-npm
Environment=APRIL_WHEELHOUSE={directory}/wheels
Environment=PATH={path}
ExecStart={python} {root}/remote_worker.py --host 127.0.0.1 --port 8769
Restart=on-failure
RestartSec=15
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
"""


def configure(directory, start, owner=None, model=None):
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("Run in a private interactive terminal.")
    if start and (sys.platform!="linux" or os.geteuid()==0 or not shutil.which("systemctl")):
        raise ValueError("Start the service under a regular Linux user with systemd.")
    directory=directory.absolute()
    if directory.is_relative_to(ROOT) or directory.resolve()!=directory:
        raise ValueError("Use a private directory outside the checkout without symlinks.")
    if (directory/"config.json").exists():
        raise ValueError("Existing worker configuration preserved. Edit it on the server.")
    where=Path.home()/".config/systemd/user/april-worker.service"
    if start and where.exists():
        raise ValueError("An existing user service is already installed.")
    owner=owner or input("Owner namespace shown in APRIL > Hosted read-only work > ").strip()
    models=[model] if model else input("Enabled model IDs, separated by spaces > ").split()
    key=getpass.getpass("New independent worker API key (32–256 random URL-safe characters) > ")
    token=getpass.getpass("Authorized server-side ChatGPT plan token > ")
    github=getpass.getpass("Read-only GitHub token (empty to skip) > ")
    web=input("Allow reviewed web searches? [y/N] ").strip().lower()=="y"
    checks=bool(github) and input("Enable isolated project checks with the restricted Codex runtime? [y/N] ").lower()=="y"
    if checks and not shutil.which("codex"):
        raise ValueError("Install the compatible Codex runtime on this host before enabling checks.")
    if len({key,token,github})<3:
        raise ValueError("Do not reuse credentials.")
    config={"accounts":[{"owner_namespace":owner,"api_key":key,"models":models,
             "chatgpt_access_token":token,"providers":{"github":github} if github else {},
             "allow_web":web,"allow_isolated_checks":checks}],"email_routes":[],"triggers":[]}
    validate_accounts(config)
    if start:
        service=unit(directory,sys.executable,os.environ["PATH"])
    print("The worker stores local jobs and results in",directory)
    if start:
        print("Install and start a loopback-only service for this user on port 8769.")
    if input("Type SETUP to proceed > ")!="SETUP":
        return
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    if directory.stat().st_uid!=os.geteuid() or directory.stat().st_mode&0o077:
        raise ValueError("Use a private directory with mode 700.")
    private_file(directory/"config.json",json.dumps(config,indent=2)+"\n")
    if start:
        where.parent.mkdir(parents=True,exist_ok=True)
        private_file(where,service)
        subprocess.run(["systemctl","--user","daemon-reload"],check=True)
        subprocess.run(["systemctl","--user","enable","--now",where.name],check=True)
        subprocess.run(["systemctl","--user","is-active",where.name],check=True)
        print("In APRIL connect via ssh://user@hostname after verifying the SSH host key.")
    else:
        print("Configuration prepared. Set APRIL_REMOTE_CONFIG to",directory/"config.json")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory",type=Path,default=Path.home()/".local/share/april-worker")
    parser.add_argument("--start",action="store_true",help="Install and start a Linux systemd user service")
    parser.add_argument("--owner",help="Reviewed owner namespace from APRIL")
    parser.add_argument("--model",help="Reviewed model ID")
    args=parser.parse_args()
    os.umask(0o077)
    try:
        configure(args.directory,args.start,args.owner,args.model)
    except (ValueError,OSError,RemoteError,subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc)) from None
