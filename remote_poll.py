"""Opt-in, bounded result collection. It never submits or retries remote work."""
import asyncio
import remote_threads
import copy
from contextlib import nullcontext
import time

from remote_client import _ident
from remote_worker import RemoteError


class RemoteResultImporter:
    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS remote_import_preferences(
                owner TEXT PRIMARY KEY, connection TEXT NOT NULL, enabled INTEGER NOT NULL,
                interval_seconds INTEGER NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
                last_checked REAL NOT NULL DEFAULT 0, imported_count INTEGER NOT NULL DEFAULT 0,
                failures INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '')""")

    def _row(self, owner):
        with self.store.lock:
            value = self.store.db.execute("SELECT * FROM remote_import_preferences WHERE owner=?", (owner,)).fetchone()
        return dict(value) if value else None

    def state(self, owner, client):
        row = self._row(owner) if owner else None
        if not row:
            return {"enabled": False, "interval_seconds": 300, "last_checked": 0, "imported_count": 0, "last_error": ""}
        try:
            current = client.connection_identity(owner) == row["connection"]
        except RemoteError:
            current = False
        delay = min(3600, row["interval_seconds"] * 2 ** min(row["failures"], 4))
        return {"enabled": bool(row["enabled"] and current), "interval_seconds": row["interval_seconds"],
                "last_checked": row["last_checked"], "imported_count": row["imported_count"],
                "next_check": row["last_checked"] + delay if row["enabled"] and current else None,
                "last_error": row["last_error"] if current else "The worker connection changed. Enable result collection again for the current connection.",
                "failure_count": row["failures"]}

    def configure(self, owner, client, enabled, interval=300):
        if type(enabled) is not bool or type(interval) is not int or not 60 <= interval <= 3600:
            raise RemoteError("Choose a polling interval between one minute and one hour.")
        connection = client.connection_identity(owner)
        with self.store.lock, self.store.db:
            self.store.db.execute("""INSERT INTO remote_import_preferences(owner,connection,enabled,interval_seconds)
                VALUES(?,?,?,?) ON CONFLICT(owner) DO UPDATE SET imported_count=CASE WHEN connection=excluded.connection THEN imported_count ELSE 0 END,
                connection=excluded.connection,enabled=excluded.enabled,
                interval_seconds=excluded.interval_seconds,revision=revision+1,last_checked=0,failures=0,last_error=''""",
                (owner, connection, int(enabled), interval))
        return self.state(owner, client)

    def disable(self, owner):
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE remote_import_preferences SET enabled=0,revision=revision+1 WHERE owner=?", (owner,))

    def record_failure(self, owner, client):
        """Back off unexpected local failures instead of polling each UI frame."""
        with self.store.lock, self.store.db:
            row = self._row(owner)
            if row and row["enabled"] and row["connection"] == client.connection_identity(owner):
                self.store.db.execute("UPDATE remote_import_preferences SET last_checked=?,failures=failures+1,last_error=? WHERE owner=? AND revision=?",
                    (self.clock(), "Result collection could not finish. Check local storage and the worker connection before trying again.", owner, row["revision"]))

    async def poll(self, owner, client, ensure_current, *, commit_lock=None, transport=None, on_import=None):
        row = self._row(owner)
        if not row or not row["enabled"]:
            return {"imported": 0, "checked": False}
        config = copy.deepcopy(client.config(owner))
        if client.connection_identity(owner, config) != row["connection"]:
            return {"imported": 0, "checked": False}
        def check():
            ensure_current()
            client._assert_connection(owner, config)
            current = self._row(owner)
            if not current or not current["enabled"] or current["revision"] != row["revision"]:
                raise RemoteError("Automatic result collection was changed or stopped.")
        imported, error, failed, paused = 0, "", False, False
        try:
            async with asyncio.timeout(45):
                check()
                parents = {}
                path, seen, candidates = "/v1/jobs", set(), []
                # Reach completed jobs behind newer imports or unfinished work.
                # Only a validated ID may affect the next same-origin GET path.
                for _ in range(10):
                    check()
                    result = await client.request(owner, "GET", path, config=config, transport=transport)
                    check()
                    jobs = result.get("jobs")
                    if not isinstance(jobs, list) or len(jobs)>100 or any(not isinstance(j,dict) for j in jobs):
                        raise RemoteError("Invalid remote job list.")
                    ids = list(dict.fromkeys(_ident(j.get("id")) for j in jobs if j.get("state")=="completed"))
                    for job in jobs:
                        if job.get("state")=="completed" and job.get("source")=="mobile" and job.get("parent_id"):
                            parents[job["id"]] = _ident(job["parent_id"])
                    if ids:
                        with self.store.lock:
                            known = {item[0] for item in self.store.db.execute(
                                "SELECT job_id FROM remote_imports WHERE owner=? AND endpoint=? AND job_id IN (" +
                                ",".join("?" for _ in ids) + ")", (owner,config["endpoint"],*ids))}
                        candidates.extend(i for i in ids if i not in known and i not in candidates)
                    if (len(candidates)>=5 and not parents) or result.get("next_before") is None:
                        break
                    cursor = _ident(result["next_before"])
                    if cursor in seen or len(jobs)!=100 or cursor!=jobs[-1].get("id"):
                        raise RemoteError("Invalid worker page cursor.")
                    seen.add(cursor)
                    path = "/v1/jobs/before/"+cursor
                for ident in list(remote_threads.ordered(candidates,parents))[:5]:
                    check()
                    value = await client.import_result(owner, ident, transport, config=config, ensure_current=check,
                        commit_lock=commit_lock, completed_only=True)
                    imported += int(value["imported"])
                    if value["imported"] and on_import is not None:
                        try:
                            on_import(value)
                        except Exception:
                            pass  # The completed import remains authoritative.
        except (RemoteError, TimeoutError) as exc:
            failed = True
            paused = isinstance(exc, RemoteError) and exc.status in (401, 403)
            error = ("Result collection paused because worker authorization was rejected. Check the connection and enable it again." if paused else
                     "The last result check did not finish. Completed imports were kept; the next read will wait longer. No remote job was submitted or retried.")
        # Metadata, like content import, belongs only to the unchanged account
        # grant. A stale response cannot re-enable a disabled preference.
        with commit_lock or nullcontext(), self.store.lock, self.store.db:
            check()
            self.store.db.execute("""UPDATE remote_import_preferences SET last_checked=?,imported_count=imported_count+?,
                failures=?,last_error=?,enabled=? WHERE owner=? AND revision=?""",
                (self.clock(), imported, row["failures"] + 1 if failed else 0, error, int(not paused), owner, row["revision"]))
        return {"imported": imported, "checked": True, "failed": failed, "paused": paused}
