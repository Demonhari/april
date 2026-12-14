"""Foreground SSHFS mounts for owner-operated Mac coding sessions."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys


def arguments(host,remote,mount,write=False):
    if (not re.fullmatch(r"(?:[a-zA-Z0-9_][\w.-]{0,62}@)?[a-zA-Z0-9][a-zA-Z0-9.-]{0,200}",host)
            or not re.fullmatch(r"/[a-zA-Z0-9_./-]{1,300}",remote)
            or any(x in ("",".","..") for x in remote[1:].split("/"))):
        raise ValueError("Use a known SSH alias and absolute project path without spaces.")
    if mount.is_symlink() or not mount.is_dir() or any(mount.iterdir()) or mount.stat().st_uid!=os.getuid():
        raise ValueError("Select your own empty local directory.")
    return [host+":"+remote,str(mount.resolve(strict=True)),"-f","-o",
            "reconnect,ServerAliveInterval=15,ServerAliveCountMax=3,StrictHostKeyChecking=yes,"
            "ForwardAgent=no,ClearAllForwardings=yes,nosuid,nodev,noexec,"+("rw" if write else "ro")]


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("host")
    cli.add_argument("remote")
    cli.add_argument("mount",type=Path)
    cli.add_argument("--write",action="store_true",help="Allow reviewed workspace edits on the remote host")
    args=cli.parse_args()
    if sys.platform!="darwin":
        cli.error("Run from Terminal on your Mac.")
    exe=next((p for p in ("/opt/homebrew/bin/sshfs","/usr/local/bin/sshfs") if os.access(p,os.X_OK)),None)
    if not exe:
        cli.error("Install a trusted SSHFS and macFUSE distribution first.")
    try:
        argv=arguments(args.host,args.remote,args.mount,args.write)
    except (ValueError,OSError) as exc:
        cli.error(str(exc))
    if args.write and input("Changes to this folder affect the remote project. Type WRITE to continue. ")!="WRITE":
        return 1
    print("Choose the mounted folder in APRIL. Eject it in Finder to disconnect.")
    return subprocess.run([exe,*argv],shell=False).returncode


if __name__=="__main__":
    sys.exit(main())
