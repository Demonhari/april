"""Revision-bound task plans whose evidence comes from the work ledger.

Planning is local bookkeeping. A linked tool receipt proves only that the
recorded operation returned that result; the model cannot certify its own work.
No command, permission or external action is stored for automatic replay.
"""
import json
import re
import time

from chat import ChatError


MAX_ITEMS = 16
MAX_REVISIONS = 80
_ID = re.compile(r"[a-z][a-z0-9_-]{0,39}")
_STATES = {"pending", "running", "blocked", "ready_for_review"}
_FIELDS = {"id", "title", "depends_on", "acceptance", "evidence_required"}


def validate_items(items):
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise ChatError("A work plan needs one to sixteen steps.")
    result = []
    for item in items:
        if not isinstance(item, dict) or set(item) != _FIELDS:
            raise ChatError("Use only the documented work-plan fields.")
        if not isinstance(item["id"], str) or not _ID.fullmatch(item["id"]):
            raise ChatError("Use a short lowercase identifier for each plan step.")
        for key, limit in (("title", 240), ("acceptance", 1200)):
            if not isinstance(item[key], str) or not 1 <= len(item[key].strip()) <= limit or "\0" in item[key]:
                raise ChatError("Each plan step needs a bounded title and acceptance condition.")
        dependencies = item["depends_on"]
        if (not isinstance(dependencies, list) or len(dependencies) > MAX_ITEMS or
                any(not isinstance(value, str) or not _ID.fullmatch(value) for value in dependencies) or
                len(set(dependencies)) != len(dependencies) or type(item["evidence_required"]) is not bool):
            raise ChatError("Use distinct step identifiers for dependencies and an evidence requirement.")
        result.append({**item, "title": item["title"].strip(), "acceptance": item["acceptance"].strip(),
                       "depends_on": list(dependencies)})
    ids = {item["id"] for item in result}
    if len(ids) != len(result) or any(set(item["depends_on"]) - ids for item in result):
        raise ChatError("Plan identifiers must be unique and every dependency must exist.")
    graph = {item["id"]: item["depends_on"] for item in result}
    seen, path = set(), set()

    def visit(ident):
        if ident in path:
            raise ChatError("Plan dependencies cannot form a cycle.")
        if ident in seen:
            return
        path.add(ident)
        for dependency in graph[ident]:
            visit(dependency)
        path.remove(ident)
        seen.add(ident)

    for ident in graph:
        visit(ident)
    return result


class WorkPlans:
    def __init__(self, ledger):
        self.ledger, self.store = ledger, ledger.store
        with self.store.lock, self.store.db:
            self.store.db.execute("""CREATE TABLE IF NOT EXISTS work_plans(
                run_id TEXT PRIMARY KEY REFERENCES work_runs(id) ON DELETE CASCADE,
                owner TEXT NOT NULL, project TEXT NOT NULL, revision INTEGER NOT NULL,
                goal TEXT NOT NULL, items TEXT NOT NULL, history TEXT NOT NULL,
                updated REAL NOT NULL)""")

    def _scope(self, owner, run_id, mutation=False):
        run = self.ledger._run(owner, run_id)
        chat = self.store._require(owner, run["chat_id"])
        if mutation and run["status"] != "running":
            raise ChatError("This work run is no longer active. Review its saved plan before continuing.")
        row = self.store.db.execute("SELECT * FROM work_plans WHERE owner=? AND run_id=?", (owner, run_id)).fetchone()
        if row and row["project"] != chat["project"]:
            raise ChatError("The conversation moved projects. Start a new plan for the current scope.")
        return run, chat, row

    def recover(self):
        """Make interrupted progress explicit without executing any plan item."""
        with self.store.lock, self.store.db:
            rows = self.store.db.execute("""SELECT p.* FROM work_plans p JOIN work_runs r
                ON r.id=p.run_id AND r.owner=p.owner WHERE r.status IN ('stopped','failed')""").fetchall()
            for row in rows:
                items = json.loads(row["items"])
                changed = False
                for item in items:
                    if item["status"] == "running":
                        item.update(status="blocked", observation="The run was interrupted. Review recorded evidence before continuing.")
                        changed = True
                if changed:
                    self.store.db.execute("UPDATE work_plans SET revision=revision+1,items=?,updated=? WHERE owner=? AND run_id=?",
                                          (json.dumps(items, ensure_ascii=False), time.time(), row["owner"], row["run_id"]))

    @staticmethod
    def _revision(row, revision):
        if type(revision) is not int or revision != (row["revision"] if row else 0):
            raise ChatError("The plan changed. Read the current plan before updating it.")
        if revision >= MAX_REVISIONS:
            raise ChatError("This run reached its plan revision limit. Review the saved work before starting another run.")

    def save(self, owner, run_id, goal, items, expected_revision):
        from work_engine import bounded
        if not isinstance(goal, str) or not 1 <= len(goal.strip()) <= 2000 or "\0" in goal:
            raise ChatError("Describe the plan goal in 1–2,000 characters.")
        items = validate_items(items)
        with self.store.lock, self.store.db:
            _, chat, row = self._scope(owner, run_id, True)
            self._revision(row, expected_revision)
            prior = json.loads(row["items"]) if row else []
            old = {item["id"]: item for item in prior}
            unchanged = {item["id"] for item in items if item["id"] in old and
                         all(old[item["id"]].get(field) == item[field] for field in _FIELDS)}
            if row and row["goal"] != goal.strip():
                unchanged.clear()
            # A changed upstream condition invalidates every downstream receipt
            # association, even when a dependent item's own text stayed the same.
            for _ in items:
                invalid = {item["id"] for item in items if item["id"] in unchanged and
                           set(item["depends_on"]) - unchanged}
                if not invalid:
                    break
                unchanged -= invalid
            for item in items:
                previous = old.get(item["id"], {}) if item["id"] in unchanged else {}
                item.update(status=previous.get("status", "pending"), evidence_ids=previous.get("evidence_ids", []),
                            observation=previous.get("observation", ""))
            history = json.loads(row["history"]) if row else []
            if row:
                history.append({"revision": row["revision"], "goal": row["goal"], "items": prior,
                                "updated": row["updated"]})
            # Retain the latest four exact prior revisions; no unlimited local
            # payload growth in a long work session.
            history = history[-4:]
            items = json.loads(bounded(items, 60000))
            history_json = bounded(history, 240000)
            if not isinstance(items, list) or isinstance(json.loads(history_json), dict):
                raise ChatError("The work plan exceeds its bounded storage limit.")
            now = time.time()
            self.store.db.execute("""INSERT INTO work_plans VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(run_id) DO UPDATE SET revision=excluded.revision,goal=excluded.goal,
                items=excluded.items,history=excluded.history,updated=excluded.updated""",
                (run_id, owner, chat["project"], expected_revision + 1, json.loads(bounded(goal.strip(), 10000)),
                 json.dumps(items, ensure_ascii=False), history_json, now))
            return self.get(owner, run_id)

    def get(self, owner, run_id):
        with self.store.lock:
            run, _, row = self._scope(owner, run_id)
            evidence = self.store.db.execute("""SELECT id,label,status,kind,created FROM work_steps
                WHERE owner=? AND run_id=? AND kind IN ('tool','execution','code_projects')
                AND label NOT LIKE 'work.%' ORDER BY id DESC LIMIT 80""", (owner, run_id)).fetchall()
            if row:
                result = {"revision": row["revision"], "goal": row["goal"], "items": json.loads(row["items"]),
                          "history": json.loads(row["history"]), "updated": row["updated"]}
            else:
                result = {"revision": 0, "goal": "", "items": [], "history": []}
            ready = {item["id"] for item in result["items"] if item["status"] == "ready_for_review"}
            result["next_steps"] = [item["id"] for item in result["items"] if
                                    item["status"] in {"pending", "running"} and set(item["depends_on"]) <= ready]
            result["evidence"] = [dict(value) for value in evidence]
            result["run_status"] = run["status"]
            result["verified_complete"] = False
            result["note"] = ("Plan observations are assistant claims. Evidence IDs refer to recorded results; "
                              "their presence does not prove the acceptance condition. Final work requires owner review.")
            return result

    def update(self, owner, run_id, item_id, expected_revision, status, observation, evidence_ids):
        from work_engine import bounded
        if (not isinstance(item_id, str) or not _ID.fullmatch(item_id) or not isinstance(status, str) or status not in _STATES or
                not isinstance(observation, str) or len(observation) > 1600 or "\0" in observation or
                not isinstance(evidence_ids, list) or len(evidence_ids) > 12 or
                any(type(ident) is not int or ident <= 0 for ident in evidence_ids) or
                len(set(evidence_ids)) != len(evidence_ids)):
            raise ChatError("Use a current plan step, a valid progress state and up to twelve recorded evidence IDs.")
        with self.store.lock, self.store.db:
            _, _, row = self._scope(owner, run_id, True)
            self._revision(row, expected_revision)
            if row is None:
                raise ChatError("Save a work plan before updating its steps.")
            items = json.loads(row["items"])
            target = next((item for item in items if item["id"] == item_id), None)
            if target is None:
                raise ChatError("This plan does not contain that step.")
            ready = {item["id"] for item in items if item["status"] == "ready_for_review"}
            if status in {"running", "ready_for_review"} and set(target["depends_on"]) - ready:
                raise ChatError("Resolve the prerequisite steps before advancing this step.")
            linked = []
            for ident in evidence_ids:
                evidence = self.store.db.execute("""SELECT status,label,kind,evidence FROM work_steps
                    WHERE owner=? AND run_id=? AND id=?""", (owner, run_id, ident)).fetchone()
                if not evidence or evidence["kind"] not in {"tool", "execution", "code_projects"} or evidence["label"].startswith("work."):
                    raise ChatError("Evidence must refer to this run's recorded tool or execution results.")
                linked.append(evidence)
                if status == "ready_for_review" and evidence["status"] != "complete":
                    raise ChatError("A failed or unfinished receipt cannot support readiness for review.")
            if status == "ready_for_review" and (not observation.strip() or target["evidence_required"] and not evidence_ids):
                raise ChatError("Describe the observed result and link required evidence before marking it ready for review.")
            if status == "ready_for_review":
                from repository_checks import missing_plan_checks
                missing = missing_plan_checks(target, linked)
                if missing:
                    raise ChatError("Link the completed command receipts for " + ", ".join(missing) + " before advancing.")
            previous_state = target["status"]
            target.update(status=status, evidence_ids=list(evidence_ids),
                          observation=json.loads(bounded(observation.strip(), 8000)))
            if previous_state == "ready_for_review" and status != "ready_for_review":
                invalid = {item_id}
                for _ in items:
                    added = {item["id"] for item in items if set(item["depends_on"]) & invalid} - invalid
                    if not added:
                        break
                    invalid |= added
                for item in items:
                    if item["id"] in invalid - {item_id}:
                        item.update(status="pending", evidence_ids=[], observation="Prerequisite changed; inspect this result again.")
            self.store.db.execute("UPDATE work_plans SET revision=revision+1,items=?,updated=? WHERE owner=? AND run_id=?",
                                  (json.dumps(items, ensure_ascii=False), time.time(), owner, run_id))
            return self.get(owner, run_id)


_STRING = {"type": "string"}
_ITEM = {"type": "object", "properties": {
    "id": _STRING, "title": _STRING, "depends_on": {"type": "array", "items": _STRING},
    "acceptance": _STRING, "evidence_required": {"type": "boolean"}},
    "required": sorted(_FIELDS), "additionalProperties": False}


def plan_tools():
    from local_tools import _function
    return [
        _function("plan", "Create or revise a bounded local task plan; use revision 0 for a new plan. This grants no tools or external actions.",
                  {"goal": _STRING, "steps": {"type": "array", "items": _ITEM}, "expected_revision": {"type": "integer"}}),
        _function("plan_status", "Read the current task plan, available evidence IDs and prerequisite-ready steps.", {}),
        _function("plan_progress", "Update one step against its current revision. Ready for review links actual receipts but never certifies completion.",
                  {"item_id": _STRING, "expected_revision": {"type": "integer"},
                   "status": {"type": "string", "enum": sorted(_STATES)}, "observation": _STRING,
                   "evidence_ids": {"type": "array", "items": {"type": "integer"}}}),
    ]
