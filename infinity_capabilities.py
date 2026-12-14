"""Export an owner-reviewed installer. The Mac app never runs it."""
from pathlib import Path
import re

from chat import ChatError
from remote_worker import RemoteError, namespace
from worker_ssh import destination


def setup_program(endpoint, owner, model):
    try:
        host = destination(endpoint)
        scope = namespace(owner)
    except RemoteError as exc:
        raise ChatError(str(exc)) from None
    if host.startswith("root@"):
        raise ChatError("Use a dedicated, unprivileged Linux user.")
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", model):
        raise ChatError("Select an available model.")
    template = (Path(__file__).parent / "scripts/infinity_worker.py").read_text(encoding="utf8")
    if template.count("DEFAULTS = None") != 1:
        raise ChatError("The worker installer is unavailable. Rebuild APRIL.")
    return template.replace("DEFAULTS = None", "DEFAULTS = " + repr((endpoint, scope, model))).encode("utf8")


class InfinityCapabilitiesMixin:
    def export_infinity_setup(self, endpoint, model):
        def action():
            owner = self._require()
            if not isinstance(model, str) or model not in {item["slug"] for item in self.models}:
                raise ChatError("Select an available model.")
            data = setup_program(endpoint, owner, model)
            review = (f"Host {endpoint}\nOwner namespace {namespace(owner)}\nModel {model}\n\n"
                      "Save a program with these settings and no credentials. This does not contact the host. "
                      "When run with --install after approval, it uploads committed APRIL source, installs "
                      "dependencies and offers to start a private user service. Use a trusted server only. "
                      "The server stores credentials and jobs. Hosting and plan usage may incur costs.")
            if not self._confirm_native("Save private worker setup?", review) or owner != self.owner:
                return False
            path = self._pick("SAVE", save_filename="april-infinity.py")
            if path is None or owner != self.owner:
                return False
            return self._save_bytes(path, data)
        return self._action(action)
