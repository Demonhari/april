"""First-run setup shipped alongside the reviewed Compose files. Run on your host."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys


def issue(label):
    value = secrets.token_urlsafe(32)
    print(label, value)
    return hashlib.sha256(value.encode()).hexdigest()


def launch():
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("Use a private interactive terminal.")
    os.chdir(Path(__file__).resolve().parent)
    if os.path.lexists(".env"):
        raise SystemExit("Existing settings preserved. Use the commands in HOSTING.md.")
    server = Path("Caddyfile").read_text()
    host = server.split()[0]
    private = "basic_auth" in server
    members = Path("april-service/runtime.py").is_file()
    print("Site", host, "viewer password" if private else "public", "member storage" if members else "static")
    print("Inspect the export, configure DNS for the site and publish."+host+
          " and allow ports 80 and 443. Docker will download images and start the publisher.")
    if input("Type the exact domain to continue > ") != host:
        raise SystemExit("Cancelled.")
    config = {}
    if private:
        print("Generate a viewer password hash. Keep the password private.")
        subprocess.run(["docker","run","--rm","-it","caddy:2-alpine","caddy","hash-password"],check=True)
        digest = input("Paste the generated bcrypt hash > ").strip()
        if not re.fullmatch(r"\$2[aby]\$\d\d\$[./0-9A-Za-z]{53}", digest):
            raise SystemExit("Invalid hash.")
        config["SITE_PASSWORD_HASH"] = digest
    if members:
        names = input("Member names separated by spaces, administrator first > ").split()
        if (not 1<=len(names)<=50 or len(set(names))!=len(names) or
                any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", n) for n in names)):
            raise SystemExit("Enter 1–50 distinct names using letters, numbers, dots, underscores or dashes.")
        config["SITE_ADMIN"] = names[0]
        config["SITE_ACCOUNTS"] = json.dumps({name:issue("Member "+name) for name in names})
    config["RELEASE_KEY_HASH"] = issue("Publisher key")
    if input("Save each code privately now. Type START to create .env and launch > ") != "START":
        raise SystemExit("Cancelled.")
    fd = os.open(".env", os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as out:
        for key,value in config.items():
            out.write(f"{key}='{value}'\n")
    subprocess.run(["docker","compose","-f","compose.yaml","-f","compose.publish.yaml",
                    "up","-d","--build"],check=True)
    print("In APRIL read versions and review your first publication. Verify the live marker.")


if __name__=="__main__":
    launch()
