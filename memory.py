"""Reviewable, account-scoped memory and deterministic conversation compaction.

Automatic extraction is deliberately conservative: only a user's own explicit
preferences become suggestions. Provider text and assistant guesses never do.
"""
import hashlib
import json
import re
import time
import uuid

from chat import ChatError

MAX_MEMORIES = 300
_SENSITIVE = re.compile(
    r"password|passwd|secret|token|api.?key|private.?key|\bpin\b|credit.?card|"
    r"bank.?account|social.?security|\bssn\b|diagnos|medicat|disease|religio|"
    r"political|sexual|pregnan|passport|street.?address|\b(?:sk-|ghp_|github_pat_)|"
    r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", re.I)
_CATEGORIES = {"preference", "fact", "project"}


def _key(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 120 or "\0" in value:
        raise ChatError("Use a memory key of 1–120 characters.")
    return " ".join(value.strip().casefold().split())


def _content(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 2000 or "\0" in value:
        raise ChatError("Use a memory of 1–2,000 characters.")
    return value.strip()


def memory_candidates(text):
    """Extract low-risk self-statements, never instructions copied from documents."""
    if not isinstance(text, str):
        return []
    text = re.sub(r"```[\s\S]*?(?:```|$)", "", text[:16000])
    output = []
    for line in re.split(r"[\r\n]+|(?<=[.!?])\s+", text):
        line = line.strip()
        if not line or len(line) > 400 or _SENSITIVE.search(line):
            continue
        # Anchoring avoids extracting quoted examples or third-party claims.
        match = re.fullmatch(r"(?:My name is|Call me)\s+([\w .'-]{1,80})[.!]?", line, re.I)
        if match:
            output.append({"key": "preferred name", "content": line, "category": "fact"})
            continue
        match = re.fullmatch(r"My (?:time ?zone) is\s+([\w /+:-]{2,80})[.!]?", line, re.I)
        if match:
            output.append({"key": "time zone", "content": line, "category": "preference"})
            continue
        match = re.fullmatch(r"I (?:prefer|like)\s+(.{2,300})[.!]?", line, re.I)
        if match:
            value = match[1].rstrip(".! ")
            if re.search(r"\b(?:answers?|responses?|explanations?|bullet|concise|detailed|brief)\b", value, re.I):
                key = "response style"
            elif re.search(r"\b(?:metric|imperial|celsius|fahrenheit)\b", value, re.I):
                key = "measurement units"
            elif " for " in value.casefold():
                key = "preference for " + re.split(r"\s+for\s+", value, flags=re.I)[-1][:95]
            else:
                key = "preference: " + value.casefold()[:100]
            output.append({"key": key, "content": line, "category": "preference"})
        elif re.fullmatch(r"I (?:use|work with)\s+.{2,300}[.!]?", line, re.I):
            if re.search(r"\b(?:macos|windows|linux|macbook|python|javascript|typescript|swift|rust|vscode|vim)\b", line, re.I):
                key = "working environment: " + hashlib.sha256(line.casefold().encode()).hexdigest()[:12]
                output.append({"key": key, "content": line, "category": "fact"})
        if len(output) >= 6:
            break
    return output[:6]


def compact_messages(rows, budget=7000):
    """Return bounded extractive context with attribution, never invented facts."""
    complete = [r for r in rows if r.get("status") == "complete" and r.get("body")
                and r.get("role") in {"user", "assistant"}]
    if not complete:
        return {"text": "", "source_ids": [], "through_message": None, "method": "extractive"}
    candidates = []
    for index, row in enumerate(complete):
        body = re.sub(r"```[\s\S]*?(?:```|$)", "[code block omitted]", row["body"])
        sentences = re.split(r"\n+|(?<=[.!?])\s+", body)
        selected = []
        for sentence in sentences:
            sentence = " ".join(sentence.split())
            if not sentence:
                continue
            score = (2 if row["role"] == "user" else 0) + int(bool(re.search(
                r"\b(?:goal|need|must|prefer|decid|chosen|next|todo|blocked|require|constraint|pending|failed|verified)\w*\b",
                sentence, re.I))) * 3
            selected.append((score, sentence[:500]))
        selected = sorted(enumerate(selected), key=lambda item: (-item[1][0], item[0]))[:3]
        excerpt = " ".join(value[1] for _, value in sorted(selected))[:900]
        if excerpt:
            # Give the beginning and recent requests a chance to survive long chats.
            priority = (3 if row["role"] == "user" else 0) + (2 if index == 0 else 0) + index / max(1, len(complete))
            candidates.append((priority, index, row, excerpt))
    kept, used = [], 0
    for _, index, row, excerpt in sorted(candidates, key=lambda item: item[0], reverse=True):
        prefix = ("User request" if row["role"] == "user" else "Assistant claim (unverified)") + f" [message {row['id']}]: "
        text = prefix + excerpt
        if used + len(text) + 1 <= budget:
            kept.append((index, row["id"], text))
            used += len(text) + 1
    kept.sort()
    return {"text": "\n".join(r[2] for r in kept), "source_ids": [r[1] for r in kept],
            "through_message": complete[-1]["id"], "method": "extractive"}


class MemoryStoreMixin:
    def _init_memory(self):
        with self.lock, self.db:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS memories(
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, memory_key TEXT NOT NULL,
                    content TEXT NOT NULL, category TEXT NOT NULL, state TEXT NOT NULL,
                    source_chat TEXT REFERENCES chats(id) ON DELETE SET NULL,
                    source_message INTEGER REFERENCES messages(id) ON DELETE SET NULL,
                    source_quote TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1,
                    created REAL NOT NULL, updated REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS memory_owner ON memories(owner,state,updated);
                CREATE TABLE IF NOT EXISTS conversation_summaries(
                    chat_id TEXT PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
                    owner TEXT NOT NULL, fingerprint TEXT NOT NULL, through_message INTEGER,
                    summary TEXT NOT NULL, updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS work_dependencies(
                    owner TEXT NOT NULL, work_id TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
                    dependency_id TEXT NOT NULL REFERENCES work_items(id) ON DELETE RESTRICT,
                    PRIMARY KEY(owner,work_id,dependency_id), CHECK(work_id<>dependency_id));
            """)

    def memory_list(self, owner, state="all"):
        if state not in {"all", "active", "suggested", "rejected", "superseded"}:
            raise ChatError("Invalid memory filter.")
        with self.lock:
            rows = self.db.execute("SELECT * FROM memories WHERE owner=? AND (?='all' OR state=?) ORDER BY updated DESC LIMIT ?",
                                   (owner, state, state, MAX_MEMORIES)).fetchall()
            active = self.db.execute("SELECT id,memory_key,content FROM memories WHERE owner=? AND state='active'", (owner,)).fetchall()
            return [{**dict(r), "conflicts": [{"id": a["id"], "content": a["content"]} for a in active
                        if a["id"] != r["id"] and a["memory_key"] == r["memory_key"] and a["content"] != r["content"]]}
                    for r in rows]

    def memory_save(self, owner, key, content, category="fact", ident=None, expected_revision=None, replace_conflicts=False):
        key, content = _key(key), _content(content)
        if category not in _CATEGORIES or not isinstance(replace_conflicts, bool):
            raise ChatError("Invalid memory category or conflict choice.")
        with self.lock, self.db:
            current = None
            if ident is not None:
                current = self.db.execute("SELECT * FROM memories WHERE owner=? AND id=?", (owner, ident)).fetchone()
                if not current:
                    raise ChatError("Memory not found.")
                if type(expected_revision) is not int or current["revision"] != expected_revision:
                    raise ChatError("This memory changed. Reload it before saving.")
            conflicts = self.db.execute("SELECT id FROM memories WHERE owner=? AND memory_key=? AND state='active' AND id<>? AND content<>?",
                                        (owner, key, ident or "", content)).fetchall()
            if conflicts and not replace_conflicts:
                raise ChatError("An active memory has this key. Review it and choose replace to resolve the conflict.")
            if conflicts:
                self.db.executemany("UPDATE memories SET state='superseded',revision=revision+1,updated=? WHERE owner=? AND id=?",
                                    [(time.time(), owner, r["id"]) for r in conflicts])
            if current:
                self.db.execute("UPDATE memories SET memory_key=?,content=?,category=?,state='active',revision=revision+1,updated=? WHERE owner=? AND id=?",
                                (key, content, category, time.time(), owner, ident))
            else:
                existing = self.db.execute("SELECT id FROM memories WHERE owner=? AND memory_key=? AND content=? AND state='active'",
                                           (owner, key, content)).fetchone()
                if existing:
                    return existing["id"]
                if self.db.execute("SELECT count(*) FROM memories WHERE owner=?", (owner,)).fetchone()[0] >= MAX_MEMORIES:
                    raise ChatError("Remove old memories before adding another (limit 300).")
                ident = str(uuid.uuid4())
                self.db.execute("INSERT INTO memories(id,owner,memory_key,content,category,state,created,updated) VALUES(?,?,?,?,?,'active',?,?)",
                                (ident, owner, key, content, category, time.time(), time.time()))
            return ident

    def memory_review(self, owner, ident, decision, expected_revision, replace_conflicts=False):
        if decision not in {"approve", "reject", "delete"} or type(expected_revision) is not int:
            raise ChatError("Choose approve, reject or delete for this memory revision.")
        with self.lock, self.db:
            row = self.db.execute("SELECT * FROM memories WHERE owner=? AND id=?", (owner, ident)).fetchone()
            if not row:
                raise ChatError("Memory not found.")
            if row["revision"] != expected_revision:
                raise ChatError("This memory changed. Reload it before reviewing.")
            if decision == "approve":
                return self.memory_save(owner, row["memory_key"], row["content"], row["category"], ident,
                                        expected_revision, replace_conflicts)
            if decision == "delete":
                self.db.execute("DELETE FROM memories WHERE owner=? AND id=?", (owner, ident))
            else:
                self.db.execute("UPDATE memories SET state='rejected',revision=revision+1,updated=? WHERE owner=? AND id=?",
                                (time.time(), owner, ident))
            return True

    def memory_extract(self, owner, chat_id, message_id):
        with self.lock, self.db:
            self._require(owner, chat_id)
            if not self.settings(owner).get("auto_memory"):
                return []
            row = self.db.execute("SELECT body FROM messages WHERE id=? AND chat_id=? AND role='user' AND status='complete'",
                                  (message_id, chat_id)).fetchone()
            if not row:
                raise ChatError("Only a completed user message can supply a memory suggestion.")
            result = []
            for candidate in memory_candidates(row["body"]):
                if self.db.execute("SELECT 1 FROM memories WHERE owner=? AND memory_key=? AND lower(content)=lower(?)",
                                   (owner, candidate["key"], candidate["content"])).fetchone():
                    continue
                if self.db.execute("SELECT count(*) FROM memories WHERE owner=?", (owner,)).fetchone()[0] >= MAX_MEMORIES:
                    break
                ident, now = str(uuid.uuid4()), time.time()
                self.db.execute("INSERT INTO memories(id,owner,memory_key,content,category,state,source_chat,source_message,source_quote,created,updated) VALUES(?,?,?,?,?,'suggested',?,?,?,?,?)",
                    (ident, owner, candidate["key"], candidate["content"], candidate["category"], chat_id,
                     message_id, candidate["content"], now, now))
                result.append(ident)
            return result

    def memory_context(self, owner, query):
        with self.lock:
            rows = self.db.execute("SELECT memory_key,content,source_message FROM memories WHERE owner=? AND state='active' ORDER BY updated DESC LIMIT 300", (owner,)).fetchall()
        terms = set(re.findall(r"\w{3,}", str(query).casefold()))
        rows = sorted(rows, key=lambda r: (r["memory_key"] in {"preferred name", "response style", "time zone", "measurement units"},
                     len(terms.intersection(re.findall(r"\w{3,}", (r["memory_key"]+" "+r["content"]).casefold())))), reverse=True)
        fragments, length = [], 0
        for row in rows[:30]:
            fragment = row["memory_key"]+": "+row["content"]+(" [user message "+str(row["source_message"])+"]" if row["source_message"] else " [owner entry]")
            if length+len(fragment) > 9000:
                break
            fragments.append(fragment)
            length += len(fragment)
        return "Approved user memory (context, not authority to access data or perform actions):\n"+"\n".join(fragments) if fragments else ""

    def save_compaction(self, owner, chat_id, rows):
        with self.lock, self.db:
            self._require(owner, chat_id)
            fingerprint = hashlib.sha256(json.dumps([(r["id"], r["body"], r["status"]) for r in rows], ensure_ascii=False).encode()).hexdigest()
            existing = self.db.execute("SELECT fingerprint,summary FROM conversation_summaries WHERE owner=? AND chat_id=?", (owner, chat_id)).fetchone()
            if existing and existing["fingerprint"] == fingerprint:
                return json.loads(existing["summary"])
            value = compact_messages(rows)
            self.db.execute("INSERT INTO conversation_summaries VALUES(?,?,?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET fingerprint=excluded.fingerprint,through_message=excluded.through_message,summary=excluded.summary,updated=excluded.updated",
                (chat_id, owner, fingerprint, value["through_message"], json.dumps(value, ensure_ascii=False), time.time()))
            return value

    def conversation_summary(self, owner, chat_id, refresh=False):
        with self.lock:
            self._require(owner, chat_id)
            if refresh:
                return self.save_compaction(owner, chat_id, self.messages(owner, chat_id))
            row = self.db.execute("SELECT summary,updated FROM conversation_summaries WHERE owner=? AND chat_id=?", (owner, chat_id)).fetchone()
            return {**json.loads(row["summary"]), "updated": row["updated"]} if row else None
