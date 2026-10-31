from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from apps.device_agent.executor import Workspace
from services.cloud.protocol import Action, canonical, verify_command


def validate_server(url: str) -> str:
    p = urlparse(url)
    if (
        p.scheme != "https"
        or not (p.hostname or "").endswith(".ts.net")
        or p.username
        or p.password
        or p.path not in ("", "/")
        or p.query
        or p.fragment
        or p.port not in (None, 443)
    ):
        raise ValueError("Use the private HTTPS .ts.net origin, with no path or credentials")
    return url.rstrip("/")


def seal(path: Path, value: dict, password: str) -> None:
    if len(password) < 12:
        raise ValueError("Use an agent passphrase of at least 12 characters")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    key = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode())
    data = salt + nonce + AESGCM(key).encrypt(nonce, canonical(value), b"april-device-v1")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def unseal(path: Path, password: str) -> dict:
    if path.is_symlink():
        raise ValueError("Credential file cannot be a symlink")
    data = path.read_bytes()
    key = Scrypt(salt=data[:16], length=32, n=2**15, r=8, p=1).derive(password.encode())
    return json.loads(AESGCM(key).decrypt(data[16:28], data[28:], b"april-device-v1"))


class AgentJournal:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        path.chmod(0o600)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS executions(id TEXT PRIMARY KEY,digest TEXT,result TEXT)"
        )
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(executions)")}
        if "reported" not in columns:
            self.db.execute("ALTER TABLE executions ADD COLUMN reported INTEGER NOT NULL DEFAULT 0")
        self.db.commit()

    def pending(self) -> list[tuple[str, dict]]:
        rows = self.db.execute("SELECT id,result FROM executions WHERE reported=0").fetchall()
        result = []
        for identity, payload in rows:
            value = (
                json.loads(payload)
                if payload
                else {
                    "status": "outcome_unknown",
                    "error": "Agent restarted during execution; action was not repeated",
                }
            )
            if payload is None:
                self.finish(identity, value)
            result.append((identity, value))
        return result

    def reported(self, identity: str) -> None:
        self.db.execute("UPDATE executions SET reported=1 WHERE id=?", (identity,))
        self.db.commit()

    def begin(self, task: str, digest: str) -> tuple[bool, dict | None]:
        row = self.db.execute("SELECT digest,result FROM executions WHERE id=?", (task,)).fetchone()
        if row:
            if row[0] != digest:
                raise ValueError("Replayed task has a different action digest")
            return False, json.loads(row[1]) if row[1] else {
                "status": "outcome_unknown",
                "error": "Agent stopped during execution; action was not repeated",
            }
        self.db.execute("INSERT INTO executions(id,digest,result) VALUES(?,?,NULL)", (task, digest))
        self.db.commit()
        return True, None

    def finish(self, task: str, result: dict) -> None:
        self.db.execute(
            "UPDATE executions SET result=? WHERE id=?", (canonical(result).decode(), task)
        )
        self.db.commit()


def run(config: dict, journal_path: Path, once: bool = False) -> None:
    server = validate_server(config["server"])
    workspace = Workspace(Path(config["workspace"]), config.get("apps", {}))
    journal = AgentJournal(journal_path)
    pending: tuple[str, dict] | None = None
    with httpx.Client(
        timeout=30,
        follow_redirects=False,
        trust_env=False,
        headers={"Authorization": "Bearer " + config["token"]},
    ) as client:
        while True:
            try:
                if pending is None:
                    recovering = journal.pending()
                    pending = recovering[0] if recovering else None
                if pending is not None:
                    response = client.post(
                        server + f"/v1/worker/{pending[0]}/result", json=pending[1]
                    )
                    response.raise_for_status()
                    journal.reported(pending[0])
                    pending = None
                response = client.post(server + "/v1/worker/claim")
                response.raise_for_status()
                envelope = response.json().get("envelope")
                if envelope:
                    command = verify_command(
                        envelope,
                        config["server_public_key"],
                        config["device_id"],
                        set(config["capabilities"]),
                    )
                    task = command["task_id"]
                    response = client.post(
                        server + f"/v1/worker/{task}/start",
                        json={"action_digest": command["action_digest"]},
                    )
                    response.raise_for_status()
                    fresh, result = journal.begin(task, command["action_digest"])
                    if fresh:
                        try:
                            # Recheck expiry and signature immediately before the local operation.
                            verify_command(
                                envelope,
                                config["server_public_key"],
                                config["device_id"],
                                set(config["capabilities"]),
                            )
                            evidence = workspace.execute(Action.model_validate(command["action"]))
                            result = {"status": "succeeded", "evidence": evidence}
                        except Exception as exc:
                            result = {
                                "status": "failed",
                                "error": type(exc).__name__,
                                "detail": str(exc)[:300],
                            }
                        journal.finish(task, result)
                    if result is None:
                        raise ValueError("Execution journal did not contain result evidence")
                    pending = (task, result)
                    response = client.post(server + f"/v1/worker/{task}/result", json=result)
                    response.raise_for_status()
                    journal.reported(pending[0])
                    pending = None
                    print("APRIL task", task, result["status"], flush=True)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in {401, 403}:
                    raise SystemExit(
                        "Agent revoked, stopped, or no longer authorised. Check the phone/"
                        "server before restarting."
                    ) from None
                print(
                    "APRIL connection failed; no action replay:",
                    exc.response.status_code,
                    flush=True,
                )
            except (httpx.HTTPError, ValueError) as exc:
                print("APRIL unavailable:", type(exc).__name__, flush=True)
            if once:
                break
            time.sleep(5)
    journal.db.close()


def main() -> None:
    p = argparse.ArgumentParser(description="APRIL scoped device agent; press Ctrl-C to disconnect")
    p.add_argument("command", choices=["enroll", "run"])
    p.add_argument("--file", type=Path, default=Path.home() / ".april-device" / "identity.enc")
    p.add_argument("--server")
    p.add_argument("--workspace", type=Path)
    p.add_argument("--name")
    p.add_argument("--once", action="store_true")
    args = p.parse_args()
    if args.command == "enroll":
        if args.file.exists():
            p.error("Identity already exists; revoke it before enrolling a replacement")
        if not args.server or not args.workspace or not args.name:
            p.error("Enrollment needs --server, --workspace and --name")
        workspace = Workspace(args.workspace)
        server = validate_server(args.server)
        invitation = getpass.getpass("One-time WORKER invitation (hidden): ")
        password = getpass.getpass("New local agent passphrase (12+ characters): ")
        if password != getpass.getpass("Repeat passphrase: ") or len(password) < 12:
            p.error("Passphrases do not match or are too short")
        with httpx.Client(timeout=30, trust_env=False, follow_redirects=False) as client:
            response = client.post(
                server + "/v1/enroll", json={"invitation": invitation, "name": args.name}
            )
            response.raise_for_status()
            config = response.json()
        if config["role"] != "worker":
            p.error("Use a WORKER invitation; this credential must now be revoked")
        print("Server signing key:", config["server_public_key"])
        if input("Compare this key with the server console. Type MATCH to trust it: ") != "MATCH":
            p.error("Server key not confirmed; revoke this enrollment from the server")
        # Windows does not falsely advertise filesystem support in this release.
        if os.name == "nt":
            config["capabilities"] = [
                c for c in config["capabilities"] if not c.startswith("files.")
            ]
        config.update(server=server, workspace=str(workspace.root), apps={})
        seal(args.file, config, password)
        print("Enrolled. Run with the same --file and enter your local passphrase.")
    else:
        config = unseal(args.file, getpass.getpass("Local agent passphrase (hidden): "))
        try:
            run(config, args.file.with_suffix(".journal.sqlite3"), args.once)
        except KeyboardInterrupt:
            print("APRIL agent disconnected. Already completed actions are not undone.")


if __name__ == "__main__":
    main()
