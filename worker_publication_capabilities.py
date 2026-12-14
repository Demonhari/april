"""Publish reviewed remote project edits via a Mac-only GitHub connection."""
import asyncio
import hashlib
import json
import re

from chat import ChatError
from git_changes import ChangeError, prepare_change, apply_change, validate_change
from isolated_checks import snapshot_digest
from remote_coding import _unique
from remote_worker import validate_job
from repo_snapshot import checkout, project_root
from work_engine import _redact_text


def checked_result(row, ident):
    """Accept only a completed, pinned, one-time run with matching final command evidence."""
    if not isinstance(row, dict) or row.get("id") != ident or row.get("state") != "completed":
        raise ChatError("Choose a completed project run on this worker.")
    spec = validate_job(row.get("spec"))
    target = spec.get("code", {})
    if "project" not in target or "watch" in spec or target["project"]["track_branch"]:
        raise ChatError("A one-time project run at a fixed commit is required.")
    evidence = row.get("evidence")
    if not isinstance(evidence, list) or len(evidence) > 100:
        raise ChatError("The project check record is missing.")
    checks = [item.get("result") for item in evidence if isinstance(item, dict)
              and item.get("namespace") == "worker" and item.get("tool") == "isolated_check"]
    last = checks[0] if len(checks) == 1 and isinstance(checks[0], dict) else {}
    digest = last.get("final")
    commands = last.get("receipts")
    if (last.get("observed_zero_exit") is not True or last.get("check") != target["check"]
            or last.get("commit") != target["base_sha"] or not isinstance(digest, str)
            or not re.fullmatch("[0-9a-f]{64}", digest) or not isinstance(commands, list)
            or not commands or not isinstance(commands[-1], dict)
            or type(commands[-1].get("exit")) is not int or commands[-1]["exit"] != 0
            or commands[-1].get("source") != digest):
        raise ChatError("The worker did not record a matching successful final check. Inspect the run before continuing.")
    text = row.get("result")
    marker = "\n\n```april-github-edit\n"
    if (not isinstance(text, str) or len(text) > 185000 or text.count(marker) != 1
            or not text.rstrip().endswith("\n```")):
        raise ChatError("This job has no single complete project change to review.")
    try:
        proposal = validate_change(json.loads(text.rstrip().split(marker)[1][:-4], object_pairs_hook=_unique))
    except (ValueError, RecursionError, TypeError, ChangeError):
        raise ChatError("The worker proposal could not be validated.") from None
    if (any(target[k] != proposal[k] for k in ("repository", "branch", "base_sha"))
            or type(last.get("changed_files")) is not int
            or len(proposal["files"]) != last.get("changed_files")):
        raise ChatError("The proposal and project receipt disagree.")
    return target, proposal, digest


def reconstruct(files, target, proposal, digest, token):
    """Bind full returned text and file modes to the worker's source hash."""
    prefix = project_root(target["project"]["root"])
    after = dict(files)
    for change in proposal["files"]:
        full = change["path"]
        path = full[len(prefix):]
        if (set(change) != {"path", "body", "operation"} or not full.startswith(prefix)
                or path not in files or change["operation"] != ("replace" if files[path] else "create")
                or _redact_text(change["body"], (token,)) != change["body"]):
            raise ChatError("A returned edit is outside the selected project or needs redaction.")
        after[path] = (change["body"].encode(), files[path][1] if files[path] else "100644")
        if after[path] == files[path]:
            raise ChatError("An edit no longer changes the pinned source.")
    if snapshot_digest(after) != digest:
        raise ChatError("The reconstructed project differs from the worker's final check.")


class WorkerPublicationMixin:
    def _worker_publication_identity(self, owner, chat_id):
        if (self._require() != owner or not self.connection_state.get("github")
                or not self.write_state.get("github")):
            raise ChangeError("Connect GitHub on this Mac and enable reviewed actions.")
        self.store._require(owner, chat_id)
        record = self.connections.get(owner, "github") or {}
        if not record.get("connection_id") or record.get("allow_reviewed_writes") is not True:
            raise ChangeError("Review GitHub write permissions on this Mac.")
        return (self.remote_work.connection_identity(owner), record["connection_id"],
                hashlib.sha256(self.connections.token(owner, "github").encode()).digest())

    def prepare_worker_publication(self, job_id, chat_id, message):
        def prepare():
            owner = self._require()
            if not isinstance(job_id, str) or not re.fullmatch("[a-f0-9]{32}", job_id):
                raise ChatError("Choose a project receipt.")
            if (not isinstance(message, str) or not message.strip() or len(message) > 180
                    or not message.isprintable() or _redact_text(message) != message):
                raise ChatError("Enter a short, single-line commit message without credentials.")
            scope = self._worker_publication_identity(owner, chat_id)
            row = asyncio.run(self.remote_work.request(owner, "GET", "/v1/jobs/"+job_id))
            target, proposal, digest = checked_result(row, job_id)
            if not self._confirm_native("Check worker edits against GitHub?",
                    target["repository"]+" · "+target["branch"]+"\n"+target["base_sha"]+
                    "\n\nDownload the pinned archive on this Mac to compare the worker’s files and prepare a diff. "
                    "No local files will be changed. Publication requires another approval."):
                return False
            if scope != self._worker_publication_identity(owner, chat_id):
                raise ChangeError("The worker or GitHub account changed.")
            token = self.connections.token(owner, "github")
            files, info = asyncio.run(checkout(target["repository"], target["branch"], token,
                expected=target["base_sha"], root=target["project"]["root"], additions=target["paths"]))
            reconstruct(files, target, proposal, digest, token)
            prepared = asyncio.run(prepare_change({**proposal, "message":message.strip()}, token))
            if scope != self._worker_publication_identity(owner, chat_id):
                raise ChangeError("The worker or GitHub account changed.")
            proof = {"job":job_id, "check":target["check"], "source_digest":digest, "exit":0,
                     "omitted":info["omitted"], "project":target["project"]["root"],
                     "note":"Worker-reported command for the reconstructed eligible files. No check ran on this Mac."}
            review = self.worker_reviews.add(owner, {**prepared, "_worker_scope":scope,
                                                     "_proof":proof, "_chat":chat_id})
            return {**review, "verification":proof}
        return self._remote_action(prepare)

    def approve_worker_publication(self, ident):
        def publish():
            owner = self._require()
            prepared = self.worker_reviews.take(owner, ident)
            proof, chat_id = prepared["_proof"], prepared["_chat"]

            def validate():
                if self._worker_publication_identity(owner, chat_id) != prepared["_worker_scope"]:
                    raise ChangeError("Connection changed. Prepare a new review.")

            validate()
            summary = (prepared["repository"]+" → "+prepared["new_branch"]+"\nBase: "+prepared["base_sha"]+
                       "\nCommit: "+prepared["message"]+"\nFiles: "+str(len(prepared["files"]))+
                       "\nWorker check: "+proof["check"]+"\nSource: "+proof["source_digest"]+
                       "\n\nPublish the reviewed diff on a new branch? GitHub automation may start.")
            if not self._confirm_native("Publish project changes from this Mac?", summary):
                return False
            validate()
            token = self.connections.token(owner, "github")
            receipt = self.ledger.receipt(owner, chat_id, "github", "publish_worker_project", "pending",
                {"repository":prepared["repository"], "branch":prepared["new_branch"], **proof},
                {"note":"Awaiting GitHub confirmation."}, ident)
            try:
                result = asyncio.run(apply_change(prepared, token, validate_local=validate))
                saved = self.code_workflow.save_publication(owner, chat_id, "worker:"+proof["job"],
                                                            result, proof, proof["source_digest"], False)
                self.ledger.receipt_update(owner, receipt, "succeeded", saved)
                return saved
            except Exception:
                self.ledger.receipt_update(owner, receipt, "uncertain",
                    {"note":"Check GitHub for the exact review branch before starting another publication."})
                raise ChangeError("Publication could not be confirmed. Check GitHub for "+prepared["new_branch"]+
                                  " before taking any further action.") from None
        return self._remote_action(publish)
