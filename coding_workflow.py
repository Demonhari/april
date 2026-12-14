"""Bind real local source and command receipts to reviewed GitHub publication."""
import copy
import hashlib
import json
import secrets
import time
import uuid

from chat import ChatError
from code_workspace import CodingWorkspace
from git_workspace import capture_source
from git_changes import ChangeError, prepare_source_change, apply_change
from work_engine import bounded


class CodingWorkflow:
    def __init__(self, store, directory):
        self.store, self.directory = store, directory
        self.pending, self.running = {}, {}
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS code_verifications(
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, folder TEXT NOT NULL,
                chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                created REAL NOT NULL, source_digest TEXT NOT NULL, payload TEXT NOT NULL)""")
            store.db.execute("""CREATE TABLE IF NOT EXISTS code_publications(
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, folder TEXT NOT NULL,
                chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                created REAL NOT NULL, payload TEXT NOT NULL)""")

    def clear(self):
        self.pending.clear()
        for ticket in self.running.values():ticket["workspace"].disable()
        self.running.clear()

    def begin(self, owner, folder, chat_id):
        """Called by the trusted execution adapter, never by a model/tool argument."""
        self.store._require(owner, chat_id)
        workspace=CodingWorkspace(self.store,self.directory)
        workspace.enable(owner,folder,lambda _:True)
        ticket={"id":uuid.uuid4().hex,"owner":owner,"workspace":workspace,
            "chat_id":chat_id,"commands":[],"started":{},"limited":False,"snapshot_error":""}
        self.running[ticket["id"]]=ticket
        return ticket["id"]

    def event(self, ident, event):
        ticket=self.running.get(ident)
        if not ticket or not isinstance(event,dict) or event.get("kind")!="tool":return
        item=event.get("item",{})
        if not isinstance(item,dict) or item.get("type")!="commandExecution":return
        item_id=item.get("id")
        if not isinstance(item_id,str) or len(item_id)>200:return
        key=(str(event.get("thread_id",""))[:200],item_id)
        phase=event.get("phase")
        if phase not in {"started","completed"}:return
        if len(ticket["commands"])>=100 or len(ticket["started"])>=100:
            ticket["limited"]=True
            return
        digest=None
        try:digest=capture_source(ticket["workspace"],ticket["owner"])["digest"]
        except (ChatError,OSError,ValueError):ticket["snapshot_error"]="Some command source snapshots were unavailable. Only matching completed receipts can be associated with a publication."
        if phase=="started":
            ticket["started"][key]=digest
            return
        before=ticket["started"].pop(key,None)
        exit_code=item.get("exitCode")
        if type(exit_code) is not int:exit_code=None
        evidence={"item_id":item_id,"command":item.get("command", ""),
            "cwd":item.get("cwd", ""),"status":item.get("status", "unknown"),
            "exit_code":exit_code,"output":item.get("aggregatedOutput", ""),
            "source_before":before,"source_after":digest,
            "stable_source":bool(before and digest and before==digest)}
        ticket["commands"].append(json.loads(bounded(evidence,24000)))

    def finish(self, ident, result=None):
        ticket=self.running.pop(ident,None)
        if not ticket:return None
        workspace=ticket["workspace"]
        try:
            if not isinstance(result,dict) or result.get("status")!="completed":return None
            try:source=capture_source(workspace,ticket["owner"])
            except (ChatError,OSError,ValueError):return None
            commands=[]
            for command in ticket["commands"]:
                matches=bool(command.get("stable_source") and command.get("source_after")==source["digest"])
                commands.append({**command,"matches_final_source":matches})
            payload={"status":result["status"],"head":source["head"],"source_digest":source["digest"],
                "file_count":source["file_count"],"excluded":source["excluded"],"scope_note":source["scope_note"],
                "commands":commands,"limited":ticket["limited"] or bool(ticket["started"]),"note":ticket["snapshot_error"],
                "interpretation":"Command exit codes are execution evidence. APRIL does not infer that an arbitrary successful command is a test suite."}
            with self.store.lock,self.store.db:
                self.store._require(ticket["owner"],ticket["chat_id"])
                self.store.db.execute("INSERT INTO code_verifications VALUES(?,?,?,?,?,?,?)",
                    (ticket["id"],ticket["owner"],str(workspace.folder),ticket["chat_id"],time.time(),source["digest"],json.dumps(payload)))
                self.store.db.execute("DELETE FROM code_verifications WHERE owner=? AND id NOT IN (SELECT id FROM code_verifications WHERE owner=? ORDER BY created DESC LIMIT 100)",(ticket["owner"],ticket["owner"]))
            return payload
        finally:workspace.disable()

    def evidence(self, owner, workspace, source):
        with self.store.lock:
            rows=self.store.db.execute("SELECT id,created,payload FROM code_verifications WHERE owner=? AND folder=? AND source_digest=? ORDER BY created DESC LIMIT 5",
                (owner,str(workspace.folder),source["digest"])).fetchall()
        commands=[]
        coverage_limited_since = None
        for row in reversed(rows):
            payload=json.loads(row["payload"])
            if payload.get("limited") or payload.get("note"):
                coverage_limited_since = row["created"]
            for command in payload.get("commands",[]):
                if command.get("matches_final_source"):
                    commands.append({**command,"verification_id":row["id"],"recorded_at":row["created"]})
        proof = {"source_digest":source["digest"],"head":source["head"],"file_count":source["file_count"],
            "scope_note":source["scope_note"],"excluded":source["excluded"],"commands":commands[-100:],
            "successful_commands":sum(command.get("exit_code")==0 for command in commands[-100:]),
            "failed_commands":sum(command.get("exit_code") not in (None,0) for command in commands[-100:]),
            "coverage_limited": coverage_limited_since is not None,
            "coverage_limited_since": coverage_limited_since,
            "older_commands_omitted": max(0, len(commands) - 100),
            "note":"These commands completed with the same captured source digest before and after execution. Review which commands actually test the requested behavior." if commands else
                "No completed command receipts match this source snapshot. Publication does not certify that tests passed."}
        from coding_acceptance import AcceptanceChecks
        proof["acceptance"] = AcceptanceChecks(self.store).status(owner, workspace, source, proof)
        return proof

    async def prepare(self, owner, workspace, repository, branch, message, token, chat_id, transport=None, *, staged_only=False, direct=False):
        self.store._require(owner,chat_id)
        source=capture_source(workspace,owner,include_bodies=True,staged_only=staged_only)
        if not source["changes"]:raise ChangeError("There are no local source changes to publish.")
        # Input is generated from actual disk bytes, never supplied by the model.
        prepared=await prepare_source_change(source,repository,branch,message,token,transport)
        if type(direct) is not bool:
            raise ChangeError("Select a publication destination.")
        if direct:
            from direct_publication import commit_input
            prepared["new_branch"]=prepared["branch"]
            commit_input(prepared)
        current=capture_source(workspace,owner,staged_only=staged_only)
        if current["digest"]!=source["digest"]:raise ChangeError("The local workspace changed while preparing the diff. Prepare it again.")
        proof=self.evidence(owner,workspace,current)
        if proof["acceptance"]["status"] in {"failed", "pending"}:
            raise ChangeError("Complete the saved acceptance checks for this source before publishing, or explicitly revise those requirements in Coding workspace.")
        self.pending={key:value for key,value in self.pending.items() if value["expires"]>time.monotonic()}
        if len(self.pending)>=8:self.pending.pop(next(iter(self.pending)))
        ident=secrets.token_urlsafe(24)
        self.pending[ident]={"direct":direct,"credential":hashlib.sha256(token.encode()).digest(),"staged_only":staged_only,"owner":owner,"expires":time.monotonic()+600,"folder":str(workspace.folder),
            "identity":workspace.identity,"chat_id":chat_id,"source_digest":source["digest"],
            "prepared":copy.deepcopy(prepared),"evidence":proof}
        return {"direct":direct,"staged_only":staged_only,"id":ident,"repository":prepared["repository"],"base_sha":prepared["base_sha"],
            "branch":prepared["new_branch"],"message":prepared["message"],"diff":prepared["diff"],
            "files":[{key:value for key,value in row.items() if key in {"path","operation","mode","sha256","bytes","blob_sha","review_kind","base_sha256","base_bytes","base_blob_sha","base_mode"}} for row in prepared["files"]],
            "verification":proof,"source_digest":source["digest"],
            "note":"This updates the existing branch immediately and may trigger deployments." if direct else "The reviewed payload is frozen from the selected source. Binary and large files use explicit size/hash summaries instead of text diffs. Limits: 8 MiB per file, 32 MiB changed content. Publishing creates a new branch; merging and deployment use their own reviewed actions."}

    def take(self, owner, ident):
        if not isinstance(ident,str):raise ChangeError("Invalid source review.")
        row=self.pending.get(ident)
        if not row or row["owner"]!=owner or row["expires"]<=time.monotonic():
            raise ChangeError("This source review expired or belongs to another account. Prepare it again.")
        self.pending.pop(ident)
        return row

    async def publish(self, owner, workspace, row, token, transport=None):
        def validate():
            if row["owner"]!=owner or row["folder"]!=str(workspace._require(owner)) or row["identity"]!=workspace.identity:
                raise ChangeError("The selected workspace changed. Prepare a fresh publication review.")
            source = capture_source(workspace, owner, staged_only=row["staged_only"])
            if source["digest"]!=row["source_digest"]:
                raise ChangeError("The local source changed after review. No branch was published; prepare a new diff.")
            current_acceptance = self.evidence(owner, workspace, source)["acceptance"]
            reviewed_acceptance = row["evidence"].get("acceptance", {"checks": []})
            keys = ("id", "label", "kind", "command", "directory")
            definitions = lambda value: [{key: check.get(key) for key in keys} for check in value.get("checks", [])]
            if (current_acceptance["status"] in {"failed", "pending"} or
                    definitions(current_acceptance) != definitions(reviewed_acceptance)):
                raise ChangeError("The saved acceptance checks or their outcomes changed after review. Prepare a new publication review.")
        validate()
        if row.get("direct"):
            from direct_publication import publish_direct
            if row["credential"] != hashlib.sha256(token.encode()).digest():
                raise ChangeError("GitHub account changed. Prepare a new review.")
            result=await publish_direct(row["prepared"],token,transport,validate)
        else:
            result=await apply_change(row["prepared"],token,transport,validate_local=validate)
        return self.save_publication(owner,row["chat_id"],row["folder"],result,row["evidence"],
                                     row["source_digest"],row["staged_only"])

    def save_publication(self, owner, chat_id, folder, result, proof, digest, staged_only):
        ident=uuid.uuid4().hex
        result={**result,"staged_only":staged_only,"id":ident,"verification":proof,"source_digest":digest,
            "verification_binding":{"base_sha":result["base_sha"],"published_tree":result["tree"],"commit":result["commit"],"source_digest":digest}}
        with self.store.lock,self.store.db:
            self.store._require(owner,chat_id)
            self.store.db.execute("INSERT INTO code_publications VALUES(?,?,?,?,?,?)",
                (ident,owner,folder,chat_id,time.time(),json.dumps(result)))
        return result

    def publication(self, owner, ident):
        if not isinstance(ident,str):raise ChangeError("Invalid publication receipt.")
        with self.store.lock:
            row=self.store.db.execute("SELECT chat_id,payload FROM code_publications WHERE owner=? AND id=?",(owner,ident)).fetchone()
        if row is None:raise ChangeError("Publication receipt was not found for this account.")
        return {"chat_id":row["chat_id"],**json.loads(row["payload"])}

    def publications(self, owner, folder=None):
        with self.store.lock:
            if folder is None:
                rows = self.store.db.execute("SELECT created,chat_id,payload FROM code_publications WHERE owner=? ORDER BY created DESC LIMIT 30", (owner,)).fetchall()
            else:
                rows = self.store.db.execute("SELECT created,chat_id,payload FROM code_publications WHERE owner=? AND folder=? ORDER BY created DESC LIMIT 30", (owner, str(folder))).fetchall()
        output = []
        for row in rows:
            value = json.loads(row["payload"])
            output.append({key: value.get(key) for key in ("id", "repository", "branch", "base_branch", "commit", "url")} | {"created": row["created"], "chat_id": row["chat_id"]})
        return output
