"""Local chat history and the single authorized text inference path."""
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

import httpx
from markdown_it import MarkdownIt

BASE = "https://api.openai.com/v1"
MAX_INPUT = 500_000
MAX_REPLY = 500_000

# No raw HTML, remote images, or clickable links inside the privileged WebView.
MARKDOWN = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table")
MARKDOWN.disable(["image", "link", "autolink"])

def render(text):
    return MARKDOWN.render(text)

class ChatError(RuntimeError):
    pass

class Store:
    def __init__(self, path: Path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.execute("PRAGMA foreign_keys = ON")
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS chats (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL,
                    updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL
                    REFERENCES chats(id) ON DELETE CASCADE, role TEXT NOT NULL,
                    body TEXT NOT NULL, status TEXT NOT NULL);
                UPDATE messages SET status='stopped' WHERE status='streaming';
            """)

    def _require(self, owner, chat_id):
        row = self.db.execute("SELECT * FROM chats WHERE owner=? AND id=?",
                              (owner, chat_id)).fetchone()
        if not row:
            raise ChatError("Chat not found.")
        return row

    def create(self, owner):
        chat_id = str(uuid.uuid4())
        with self.lock, self.db:
            self.db.execute("INSERT INTO chats VALUES (?,?,?,?)",
                            (chat_id, owner, "New chat", time.time()))
        return chat_id

    def list(self, owner):
        with self.lock:
            return [dict(row) for row in self.db.execute(
                "SELECT id,title FROM chats WHERE owner=? ORDER BY updated DESC",
                (owner,))]

    def messages(self, owner, chat_id):
        with self.lock:
            self._require(owner, chat_id)
            return [dict(row) for row in self.db.execute(
                "SELECT id,role,body,status FROM messages WHERE chat_id=? ORDER BY id",
                (chat_id,))]

    def rename(self, owner, chat_id, title):
        if not isinstance(title, str) or not title.strip() or len(title) > 160:
            raise ChatError("Enter a chat name of 1–160 characters.")
        with self.lock, self.db:
            self._require(owner, chat_id)
            self.db.execute("UPDATE chats SET title=? WHERE id=?", (title.strip(), chat_id))

    def delete(self, owner, chat_id):
        with self.lock, self.db:
            self._require(owner, chat_id)
            self.db.execute("DELETE FROM chats WHERE id=?", (chat_id,))

    def start(self, owner, chat_id, text=None):
        """Atomically insert a turn, or replace the last answer on retry."""
        with self.lock, self.db:
            chat = self._require(owner, chat_id)
            rows = self.messages(owner, chat_id)
            if any(row["status"] == "streaming" for row in rows):
                raise ChatError("A response is already running.")
            if text is None:
                if len(rows) < 2 or rows[-1]["role"] != "assistant" or rows[-2]["role"] != "user":
                    raise ChatError("There is no answer to retry.")
                context = rows[:-1]
            else:
                if not isinstance(text, str) or not text.strip() or len(text) > MAX_INPUT:
                    raise ChatError("Enter a nonempty message under 500,000 characters.")
                context = rows + [{"role": "user", "body": text.strip(), "status": "complete"}]
            prompt = [{"role": row["role"], "content": row["body"]} for row in context
                      if row["status"] == "complete" and row["body"]]
            if sum(len(row["content"]) for row in prompt) > MAX_INPUT:
                raise ChatError("This conversation is too long. Start a new chat.")
            if text is None:
                self.db.execute("DELETE FROM messages WHERE id=?", (rows[-1]["id"],))
            else:
                self.db.execute(
                    "INSERT INTO messages(chat_id,role,body,status) VALUES (?,?,?,?)",
                    (chat_id, "user", text.strip(), "complete"))
                if not rows and chat["title"] == "New chat":
                    self.db.execute("UPDATE chats SET title=? WHERE id=?",
                                    (" ".join(text.split())[:70], chat_id))
            cursor = self.db.execute(
                "INSERT INTO messages(chat_id,role,body,status) VALUES (?,?,?,?)",
                (chat_id, "assistant", "", "streaming"))
            self.db.execute("UPDATE chats SET updated=? WHERE id=?", (time.time(), chat_id))
            return cursor.lastrowid, prompt

    def save(self, owner, chat_id, message_id, body, status):
        if status not in {"streaming", "complete", "failed", "stopped"}:
            raise ValueError("Invalid response status")
        with self.lock, self.db:
            self._require(owner, chat_id)
            self.db.execute(
                "UPDATE messages SET body=?,status=? WHERE id=? AND chat_id=? AND role='assistant'",
                (body, status, message_id, chat_id))

def status_error(status):
    if status == 401:
        return "ChatGPT authorization expired. Sign in again."
    if status == 403:
        return "Your ChatGPT plan or authorization does not allow this request."
    if status in (402, 429):
        return "ChatGPT usage limit reached or unavailable. Check Manage usage."
    return "OpenAI could not complete the request. Please retry."

async def discover(account, transport=None):
    token = await account.access_token()
    async with httpx.AsyncClient(transport=transport, timeout=30, trust_env=False) as client:
        response = await client.get(BASE + "/models", headers={"Authorization": "Bearer " + token})
        if response.status_code != 200:
            raise ChatError(status_error(response.status_code))
        if len(response.content) > 8_000_000:
            raise ChatError("Model catalog is too large.")
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            raise ChatError("ChatGPT model discovery returned an unexpected response.")
        result = []
        seen = set()
        for row in data["models"]:
            if not isinstance(row, dict) or row.get("visibility") != "list":
                continue
            slug = row.get("slug")
            if not isinstance(slug, str) or not slug or slug in seen:
                continue
            seen.add(slug)
            label = row.get("display_name")
            result.append({"slug": slug, "label": label if isinstance(label, str) and label else slug})
        if not result:
            raise ChatError("No models are available to this ChatGPT account.")
        return result

async def stream(account, model, prompt, on_delta, transport=None):
    token = await account.access_token()
    total = 0
    async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(120, connect=15),
                                 trust_env=False) as client:
        async with client.stream("POST", BASE + "/responses",
            headers={"Authorization": "Bearer " + token},
            json={"model": model, "input": prompt, "store": False, "stream": True,
                  "instructions": "You are APRIL, a helpful personal AI assistant."}) as response:
            if response.status_code != 200:
                raise ChatError(status_error(response.status_code))
            if "text/event-stream" not in response.headers.get("content-type", ""):
                raise ChatError("OpenAI did not return a response stream.")
            data = []
            async for line in response.aiter_lines():
                if line.startswith("data:"):
                    data.append(line[5:].lstrip(" "))
                    if sum(map(len, data)) > 2_000_000:
                        raise ChatError("Response event is too large.")
                elif line == "" and data:
                    payload = "\n".join(data)
                    data = []
                    if payload == "[DONE]":
                        break
                    event = json.loads(payload)
                    kind = event.get("type")
                    if kind in ("response.output_text.delta", "response.refusal.delta"):
                        delta = event.get("delta")
                        if not isinstance(delta, str):
                            raise ChatError("Invalid response text.")
                        total += len(delta)
                        if total > MAX_REPLY:
                            raise ChatError("Response exceeded the local size limit.")
                        on_delta(delta)
                    elif kind == "response.completed":
                        if not total:
                            raise ChatError("The completed response contained no text.")
                        return
                    elif kind in ("response.failed", "response.incomplete", "error"):
                        detail = event.get("response") or event
                        error = detail.get("error") or detail
                        if error.get("code") in ("subscription_sharing_usage_limit_exceeded",
                                                  "subscription_sharing_usage_unavailable"):
                            raise ChatError("ChatGPT usage limit reached or unavailable. Check Manage usage.")
                        raise ChatError("The response did not complete. Please retry.")
            raise ChatError("The response stream ended before completion. Please retry.")
