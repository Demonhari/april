"""Install or remove a user-level native host for a specific unpacked extension."""
import argparse
import json
import os
from pathlib import Path
import re
import sys


def install(browser, ident, remove=False):
    if not re.fullmatch("[a-p]{32}", ident):
        raise ValueError("Use the exact 32-letter ID shown by the browser.")
    folder = {"chrome":"Google/Chrome","edge":"Microsoft Edge"}[browser]
    root = Path.home()/"Library/Application Support"/folder/"NativeMessagingHosts"
    name = "local.april.sidechat"
    manifest = root/(name+".json")
    host = root/(name+".py")
    if remove:
        if manifest.exists() and json.loads(manifest.read_text()).get("allowed_origins") != ["chrome-extension://"+ident+"/"]:
            raise ValueError("The installed extension ID differs.")
        manifest.unlink(missing_ok=True)
        host.unlink(missing_ok=True)
        return
    executable = os.path.realpath(sys.executable)
    if any(c.isspace() for c in executable):
        raise ValueError("Use an installed Python path without spaces.")
    root.mkdir(parents=True,exist_ok=True)
    if manifest.exists() or host.exists():
        raise ValueError("Remove the old APRIL side chat host before replacing it.")
    with host.open("x") as output:
        output.write("#!"+executable+" -I\n")
        output.write(Path(__file__).with_name("sidechat_host.py").read_text())
    host.chmod(0o700)
    with manifest.open("x") as output:
        json.dump({"name":name,"path":str(host),"type":"stdio","description":"APRIL Side Chat",
                   "allowed_origins":["chrome-extension://"+ident+"/"]},output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("browser", choices=["chrome","edge"])
    parser.add_argument("id")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args()
    install(args.browser,args.id,args.remove)
