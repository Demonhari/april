"""Saved coding goals and a lifecycle derived from actual source/CI evidence."""
import json
import time

from chat import ChatError
from git_changes import BRANCH
from github_read import _validate, GitHubReadError


def repository_target(repository, branch):
    if not isinstance(branch, str) or len(branch) > 120 or not BRANCH.fullmatch(branch) or ".." in branch or branch.endswith(".lock"):
        raise ChatError("Enter an ordinary Git branch name of at most 120 characters.")
    try:
        repository, _, _ = _validate({"repository": repository, "path": "README.md", "ref": branch})
    except GitHubReadError as exc:
        raise ChatError(str(exc)) from None
    return repository, branch


class CodingLifecycle:
    def __init__(self, store):
        self.store = store
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS coding_goals(
                owner TEXT NOT NULL, folder TEXT NOT NULL,
                chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                updated REAL NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(owner,folder))""")
            store.db.execute("""CREATE TABLE IF NOT EXISTS coding_ci_receipts(
                owner TEXT NOT NULL, publication_id TEXT NOT NULL,
                checked_at REAL NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(owner,publication_id))""")

    def save(self, owner, workspace, chat_id, goal, verification, repository="", branch="main"):
        folder = str(workspace._require(owner))
        if not isinstance(goal, str) or not 1 <= len(goal.strip()) <= 4000 or "\x00" in goal:
            raise ChatError("Describe the project goal in one to 4,000 characters.")
        if not isinstance(verification, str) or not 1 <= len(verification.strip()) <= 2000 or "\x00" in verification:
            raise ChatError("Describe the required verification in one to 2,000 characters.")
        if repository:
            repository, branch = repository_target(repository, branch)
        else:
            repository, branch = "", "main"
        payload = {"goal": goal.strip(), "verification": verification.strip(), "repository": repository, "branch": branch}
        with self.store.lock, self.store.db:
            self.store._require(owner, chat_id)
            self.store.db.execute("INSERT INTO coding_goals VALUES(?,?,?,?,?) ON CONFLICT(owner,folder) DO UPDATE SET chat_id=excluded.chat_id,updated=excluded.updated,payload=excluded.payload",
                (owner, folder, chat_id, time.time(), json.dumps(payload, ensure_ascii=False)))
        return self.get(owner, workspace)

    def get(self, owner, workspace):
        folder = str(workspace._require(owner))
        with self.store.lock:
            row = self.store.db.execute("SELECT chat_id,updated,payload FROM coding_goals WHERE owner=? AND folder=?", (owner, folder)).fetchone()
            if row is None:
                return None
            self.store._require(owner, row["chat_id"])
            return {"chat_id": row["chat_id"], "updated": row["updated"], **json.loads(row["payload"])}

    def record_ci(self, owner, receipt, result):
        if result.get("commit") != receipt.get("commit") or result.get("publication_id") != receipt.get("id"):
            raise ChatError("The check result does not match the recorded publication.")
        with self.store.lock, self.store.db:
            self.store._require(owner, receipt["chat_id"])
            self.store.db.execute("INSERT INTO coding_ci_receipts VALUES(?,?,?,?) ON CONFLICT(owner,publication_id) DO UPDATE SET checked_at=excluded.checked_at,payload=excluded.payload",
                (owner, receipt["id"], result["checked_at"], json.dumps(result, ensure_ascii=False)))
            self.store.db.execute("DELETE FROM coding_ci_receipts WHERE owner=? AND publication_id NOT IN (SELECT publication_id FROM coding_ci_receipts WHERE owner=? ORDER BY checked_at DESC LIMIT 100)", (owner, owner))

    def status(self, owner, workspace, workflow, source, runtime):
        goal = self.get(owner, workspace)
        proof = workflow.evidence(owner, workspace, source)
        publications = workflow.publications(owner, workspace.folder)
        publication = None
        for summary in publications:
            candidate = workflow.publication(owner, summary["id"])
            if goal and goal.get("repository") and (candidate.get("repository", "").lower() != goal["repository"].lower() or candidate.get("base_branch") != goal["branch"]):
                continue
            if candidate.get("source_digest") == source["digest"]:
                publication = candidate
                break
        ci = None
        if publication:
            with self.store.lock:
                row = self.store.db.execute("SELECT payload FROM coding_ci_receipts WHERE owner=? AND publication_id=?", (owner, publication["id"])).fetchone()
            if row:
                candidate = json.loads(row["payload"])
                if candidate.get("commit") == publication["commit"]:
                    ci = candidate
        same = runtime.get("workspace") == str(workspace.folder)
        acceptance = proof.get("acceptance", {})
        return {"goal": goal, "source": {key: source[key] for key in ("head", "digest", "file_count", "scope_note", "excluded")},
            "changed_files": len(source["changes"]), "verification": proof,
            "runtime": {"enabled": bool(runtime.get("enabled") and same), "running": bool(runtime.get("running") and same)},
            "publication": {key: publication.get(key) for key in ("id", "repository", "branch", "base_branch", "commit", "url")} if publication else None,
            "ci": ci, "older_publications": len(publications) - bool(publication),
            "acceptance": acceptance,
            "next_step": "Complete or repair the defined acceptance checks for the current source." if acceptance.get("status") in {"pending", "failed"} else
                "Check the published commit's CI." if publication and ci is None else
                "Inspect the reported CI failures or missing evidence." if ci and ci.get("ci_state") != "passed" else
                "Review the exact publication and PR before merging." if publication else
                "Enable Local work for this same folder, then check environment readiness." if not runtime.get("enabled") or not same else
                "Inspect failed commands and rerun the required verification." if proof["failed_commands"] else
                "Review the changed files and matching command receipts, then prepare publication." if proof["commands"] and source["changes"] else
                "Run the saved goal and its required verification in the coding sandbox.",
            "note": "This view uses current local source and recorded execution/publication evidence. A successful command alone does not certify the requested tests. Saved CI is dated; use Check reported CI now to refresh it. Nothing resumes automatically."}


def goal_prompt(goal):
    return ("Complete this saved project goal using the selected coding workspace. Inspect relevant source and available dependencies, "
        "implement the requested change, run the specified verification, repair concrete failures within scope, and report real command output and changed files. "
        "If dependency installation requires network access, report the precise setup prerequisite for the reviewed setup phase. "
        "Keep the runtime sandbox and permissions unchanged. Do not claim execution or test success without evidence. "
        "Once finished, leave the source ready for the separate native publication review.\n\nGoal:\n" + goal["goal"] +
        "\n\nRequired verification:\n" + goal["verification"])
