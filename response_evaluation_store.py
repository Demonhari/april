"""Account-scoped captures from explicit evaluation runs or native file imports."""
import hashlib
import json
import time
import uuid

from chat import ChatError
from response_evaluation import evaluate, compare_baseline, validate_human_review


class ResponseRuns:
    def __init__(self, store):
        self.store = store
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS response_evaluations(
                id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                created REAL NOT NULL, updated REAL NOT NULL, status TEXT NOT NULL,
                source TEXT NOT NULL, cases TEXT NOT NULL, settings TEXT NOT NULL,
                captures TEXT NOT NULL, error TEXT NOT NULL DEFAULT '')""")
            store.db.execute("UPDATE response_evaluations SET status='stopped',error='The app closed before this evaluation finished. Completed captures were retained; no requests were replayed.' WHERE status='running'")

    def begin(self, owner, chat_id, rows, settings, *, source="live_text", records=None):
        records = records or []
        evaluate(rows, records)
        ident, now = uuid.uuid4().hex, time.time()
        with self.store.lock, self.store.db:
            self.store._require(owner, chat_id)
            self.store.db.execute("INSERT INTO response_evaluations VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (ident, owner, chat_id, now, now, "running" if source == "live_text" else "complete", source,
                 json.dumps(rows, ensure_ascii=False), json.dumps(settings, ensure_ascii=False), json.dumps(records, ensure_ascii=False), ""))
        return ident

    def get(self, owner, ident):
        if not isinstance(ident, str):
            raise ChatError("Invalid evaluation run.")
        with self.store.lock:
            row = self.store.db.execute("SELECT * FROM response_evaluations WHERE owner=? AND id=?", (owner, ident)).fetchone()
            if row is None:
                raise ChatError("Evaluation run not found for this account.")
            self.store._require(owner, row["chat_id"])
            return {**{key: row[key] for key in ("id", "chat_id", "created", "updated", "status", "source", "error")},
                    **{key: json.loads(row[key]) for key in ("cases", "settings", "captures")}}

    def list(self, owner):
        with self.store.lock:
            rows = self.store.db.execute("""SELECT id,chat_id,created,updated,status,source,settings,captures,error
                FROM response_evaluations WHERE owner=? ORDER BY created DESC LIMIT 50""", (owner,)).fetchall()
            return [{key: row[key] for key in ("id", "chat_id", "created", "updated", "status", "source", "error")} |
                    {"settings": json.loads(row["settings"]), "captured": len(json.loads(row["captures"]))} for row in rows]

    def capture(self, owner, ident, record):
        with self.store.lock, self.store.db:
            run = self.get(owner, ident)
            if run["status"] != "running":
                raise ChatError("This evaluation is no longer accepting generated responses.")
            records = [*run["captures"], record]
            evaluate(run["cases"], records)
            self.store.db.execute("UPDATE response_evaluations SET captures=?,updated=? WHERE owner=? AND id=?",
                (json.dumps(records, ensure_ascii=False), time.time(), owner, ident))

    def finish(self, owner, ident, status, error=""):
        if status not in {"complete", "failed", "stopped"} or not isinstance(error, str) or len(error) > 1000:
            raise ChatError("Invalid evaluation status.")
        with self.store.lock, self.store.db:
            self.get(owner, ident)
            self.store.db.execute("UPDATE response_evaluations SET status=?,error=?,updated=? WHERE owner=? AND id=?",
                (status, error, time.time(), owner, ident))

    def report(self, owner, ident, baseline=None):
        run = self.get(owner, ident)
        previous = self.get(owner, baseline) if baseline else None
        if previous:
            known = {case["id"] for case in run["cases"]}
            old = [record for record in previous["captures"] if record["case_id"] in known]
            report = compare_baseline(run["cases"], run["captures"], old)
        else:
            report = evaluate(run["cases"], run["captures"])
        return {"run": run, "report": report, "baseline_id": baseline}

    def review(self, owner, ident, case_id, surface, note):
        structured = isinstance(note, dict)
        if not structured and (not isinstance(note, str) or len(note) > 4000 or "\x00" in note):
            raise ChatError("Keep human review notes under 4,000 characters.")
        if structured and set(note) - {"notes", "scores", "verdict", "expected_response_sha256"}:
            raise ChatError("Use notes, rubric scores, a verdict and the reviewed response digest.")
        with self.store.lock, self.store.db:
            run = self.get(owner, ident)
            if run["status"] == "running":
                raise ChatError("Wait for the evaluation to stop before reviewing its captures.")
            capture = next((row for row in run["captures"] if row["case_id"] == case_id and row["surface"] == surface), None)
            if capture is None:
                raise ChatError("Captured response not found.")
            digest = hashlib.sha256(capture.get("response", "").encode()).hexdigest()
            if structured:
                if note.get("expected_response_sha256") != digest:
                    raise ChatError("This captured response changed. Reload it before saving the human review.")
                review = {key: value for key, value in note.items() if key != "expected_response_sha256"}
            else:
                review = {"notes": note.strip()} if note.strip() else {}
            try:
                validate_human_review(review)
            except (ValueError, TypeError):
                raise ChatError("Use bounded notes and rubric scores from 0 to 4, with a supported verdict.") from None
            if review:
                review.update(response_sha256=digest, reviewed_at=time.time())
            capture["human_review"] = review
            evaluate(run["cases"], run["captures"])
            self.store.db.execute("UPDATE response_evaluations SET captures=?,updated=? WHERE owner=? AND id=?",
                (json.dumps(run["captures"], ensure_ascii=False), time.time(), owner, ident))
        return True
