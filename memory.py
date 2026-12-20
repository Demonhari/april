"""Reviewable, account-scoped memory and deterministic conversation compaction.

Automatic extraction is deliberately conservative: only a user's own explicit
preferences become suggestions. Provider text and assistant guesses never do.
"""
import hashlib
import json
import math
import re
import time
import uuid

from chat import ChatError
from memory_language import (sentences, terms, explicit_self_statement, classify_sentence,
                             language_preference, canonical_memory_key)
from memory_selection import rank_memories, duplicate_groups, reconciliation_groups, provenance, normalized_content
from memory_autosave import direct_preference, eligible_preference, memory_opted_out

MAX_MEMORIES = 300
_SENSITIVE = re.compile(
    r"password|passwd|secret|token|api.?key|private.?key|\bpin\b|credit.?card|"
    r"bank.?account|social.?security|\bssn\b|diagnos|medicat|disease|religio|"
    r"political|sexual|pregnan|passport|street.?address|\b(?:sk-|ghp_|github_pat_)|"
    r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|கடவுச்சொல்|ரகசிய|வங்கி|மருந்து|நோய்|மதம்|"
    r"அரசியல்|பாலியல்|கர்ப்ப|ஆதார்|பாஸ்போர்ட்|പാസ്‌?വേർഡ്|പാസ്‌?വേഡ്|പാസ്വേഡ്|രഹസ്യ|ബാങ്ക്|"
    r"മരുന്ന്|രോഗം|രോഗനിർണ|മതം|രാഷ്ട്രീയ|ലൈംഗിക|ഗർഭ|ആധാർ|പാസ്പോർട്ട്|"
    r"पासवर्ड|गुप्त|बैंक|दवाई|बीमारी|धर्म|राजनीति|गर्भ|आधार|पासपोर्ट", re.I)
_CATEGORIES = {"preference", "fact", "project"}


def _key(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 120 or "\0" in value:
        raise ChatError("Use a memory key of 1–120 characters.")
    return canonical_memory_key(value)


def _content(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 2000 or "\0" in value:
        raise ChatError("Use a memory of 1–2,000 characters.")
    return value.strip()


def memory_candidates(text):
    """Extract low-risk self-statements, never instructions copied from documents."""
    if not isinstance(text, str) or memory_opted_out(text):
        return []
    output = []
    for line in sentences(text[:16000]):
        if not line or len(line) > 400 or _SENSITIVE.search(line):
            continue
        if key := direct_preference(line):
            output.append({"key": key, "content": line, "category": "preference"})
            continue
        # Anchoring avoids extracting quoted examples or third-party claims.
        match = re.fullmatch(r"(?:My name is|Call me|என் பெயர்|எனது பெயர்|എന്റെ പേര്|എൻ്റെ പേര്|എന്നെ വിളിക്കൂ|എന്നെ വിളിക്കേണ്ടത്|मेरा नाम|(?:en|enoda|ennoda) (?:peyar|peru)|ente peru)\s+(.{1,80})[.!]?", line, re.I)
        if match:
            output.append({"key": "preferred name", "content": line, "category": "fact"})
            continue
        match = re.fullmatch(r"My (?:time ?zone) is\s+([\w /+:-]{2,80})[.!]?", line, re.I)
        if match:
            output.append({"key": "time zone", "content": line, "category": "preference"})
            continue
        project = re.fullmatch(r"(?:Our|My|This project's|Our project's) (goal|deadline|tech stack|coding standard|project name|project goal|project deadline|target platform|release date|deployment target|test command|preferred framework|default branch|design system|review process|supported language) is [^{}\n]{2,240}[.!]?", line, re.I)
        if project:
            output.append({"key":"project " + project[1].lower().removeprefix("project "),
                           "content":line, "category":"project"})
            continue
        match = re.fullmatch(r"I (?:prefer|like|would prefer)\s+(.{2,300})[.!]?", line, re.I)
        local_preference = explicit_self_statement(line) and bool(re.search(
            r"விரும்பு|பிடிக்கும்|பதில்கள்?.*(?:வேண்டும்|போதும்)|വേണം|ഇഷ്ടം|ഇഷ്ടമാണ്|മതി|മറുപടി|പറയണം|"
            r"पसंद|चाहिए|(?:venum|vendum|pidikkum|prefer|like|venam|mathi|ishtam|parayanam)\b", line, re.I))
        response_language = language_preference(line)
        if match or local_preference or response_language:
            value = (match[1] if match else line).rstrip(".! ")
            concepts = terms(value)
            if response_language:
                key = "response language"
            elif re.fullmatch(r"(?:comparisons in tables|dates in (?:DD/MM/YYYY|MM/DD/YYYY|YYYY-MM-DD) format|(?:12|24)[ -]hour time|code examples in (?:Python|JavaScript|TypeScript|Swift|Go|Rust|Java|Kotlin))", value, re.I):
                key = ("comparison format" if value.lower().startswith("comparisons") else
                       "date format" if value.lower().startswith("dates") else
                       "code example language" if value.lower().startswith("code") else "time format")
            elif concepts & {"response", "brief", "detail"} or re.search(r"\b(?:explanations?|bullet)\b", value, re.I):
                key = "response style"
            elif re.search(r"\b(?:metric|imperial|celsius|fahrenheit)\b", value, re.I):
                key = "measurement units"
            elif " for " in value.casefold():
                key = "preference for " + re.split(r"\s+for\s+", value, flags=re.I)[-1][:95]
            else:
                key = "preference: " + value.casefold()[:100]
            output.append({"key": key, "content": line, "category": "preference"})
            # A mixed instruction can set both style and language. Both exact
            # quotes remain separately reviewable and use conflict-safe keys.
            if response_language and concepts & {"brief", "detail"}:
                output.append({"key": "response style", "content": line, "category": "preference"})
        elif re.fullmatch(r"I (?:use|work with)\s+.{2,300}[.!]?", line, re.I):
            if re.search(r"\b(?:macos|windows|linux|macbook|python|javascript|typescript|swift|rust|vscode|vim)\b", line, re.I):
                key = "working environment: " + hashlib.sha256(line.casefold().encode()).hexdigest()[:12]
                output.append({"key": key, "content": line, "category": "fact"})
        elif explicit_self_statement(line) and re.search(r"(?:பயன்படுத்த|வேலை செய்|ഉപയോഗിക്ക|ജോലി ചെയ്യ|use pan|use pann|work pan|upayogikk)", line, re.I):
            if re.search(r"macos|windows|linux|macbook|python|javascript|typescript|swift|rust|vscode|vim", line, re.I):
                output.append({"key": "working environment: " + hashlib.sha256(line.casefold().encode()).hexdigest()[:12],
                               "content": line, "category": "fact"})
        elif re.match(r"(?:Please\s+)?remember\s+(?:that\s+)?(?:I\s|my\s|our\s)", line, re.I) or (
                explicit_self_statement(line) and re.search(r"ഓർക്കണം|ഓർത്തുവെക്ക|ഓർത്തു വെക്ക|ഓർമ്മിക്ക|याद रख", line)):
            output.append({"key": "remembered statement: " + hashlib.sha256(line.casefold().encode()).hexdigest()[:12],
                           "content": line, "category": "project" if "project" in terms(line) else "fact"})
        if len(output) >= 6:
            break
    # Additional explicit professional context is a suggestion, never an approval.
    # Use the whole message, not sentences from quotations, files or prompts.
    statement = text.strip()
    if (not output and len(statement) <= 240 and "\n" not in statement and "\r" not in statement
            and not _SENSITIVE.search(statement)):
        patterns = (
            ("current work goal", r"My current (?:work|project) goal is to (?:build|finish|ship|complete|improve|release|test|document|learn) [A-Za-z0-9][A-Za-z0-9 /_-]{2,160}[.!]?", "project"),
            ("current focus", r"I(?: am|'m) (?:currently )?(?:working on|building|maintaining|learning) [\w][\w /+.-]{2,120}[.!]?", "project"),
            ("primary editor", r"My (?:primary|default) editor is [\w +.-]{2,50}[.!]?", "fact"),
            ("working hours", r"My (?:usual )?working hours are [0-9: aApPmM\-]{3,32}[.!]?", "fact"),
            ("current work role", r"I work as (?:a |an )?(?:software engineer|developer|product manager|designer|data analyst|project manager|researcher|CTO|engineering manager)[.!]?", "fact"),
        )
        for key, pattern, category in patterns:
            if re.fullmatch(pattern, statement, re.I):
                output.append({"key": key, "content": statement, "category": category})
                break
    return output[:6]


def compact_messages(rows, budget=7000):
    """Task-oriented, attributed extracts; no inferred decision or completion.

    The headings classify what a sentence talks about. They do not promote an
    assistant assertion to verified evidence or silently resolve contradictions.
    Later corrections remain attributed so the next turn can honor their order.
    """
    if type(budget) is not int or not 0 <= budget <= 100000:
        raise ChatError("Invalid digest budget.")
    complete = [r for r in rows if r.get("status") == "complete" and r.get("body")
                and r.get("role") in {"user", "assistant"}]
    labels = {"requirements":"User goals and requirements", "decisions":"User choices and corrections",
              "outstanding":"Outstanding work and questions", "context":"Other user context",
              "assistant_claims":"Assistant claims (unverified)"}
    if not complete:
        return {"text":"","source_ids":[],"through_message":None,"method":"extractive","sections":{},
                "coverage":{"source_messages":0,"retained_messages":0,"source_sentences":0,"retained_sentences":0}}
    candidates, sentence_count = [], 0
    for index, row in enumerate(complete):
        body = re.sub(r"```[\s\S]*?(?:```|$)", "[code block omitted]", row["body"])
        extracts = re.split(r"\n+|(?<=[.!?।])\s+", body)
        selected, categories = [], set()
        for position, sentence in enumerate(extracts):
            sentence = " ".join(sentence.split())
            if not sentence:
                continue
            sentence_count += 1
            if row["role"] == "assistant":
                category = "assistant_claims"
            else:
                category = classify_sentence(sentence)
            priority = {"requirements":7,"decisions":9,"outstanding":7,"context":4,"assistant_claims":1}[category]
            if row["role"] == "user" and language_preference(sentence):
                priority += 3
            priority += (2 if index == 0 else 0) + index/max(1,len(complete))
            if category not in categories:
                priority += 1
                categories.add(category)
            selected.append((priority,index,position,row,category,sentence[:600]))
        # Keep distinct constraints from long owner instructions, not just the
        # first five sentences. Deduplicate repetitions before spending context.
        unique = {}
        for item in selected:
            unique.setdefault(item[5].casefold(), item)
        candidates.extend(sorted(unique.values(),key=lambda item:-item[0])[:16])
    kept, used, headings = [], 0, set()
    # At least one representative of each task facet gets first consideration.
    latest = {}
    for item in candidates:
        latest[(item[3]["role"], item[5].casefold())] = item
    ordered = sorted(latest.values(),key=lambda item:-item[0])
    representatives = [next((item for item in ordered if item[4] == kind),None) for kind in labels]
    initial = next((item for item in candidates if item[3]["role"] == "user"), None)
    first = [item for item in [initial, *representatives] if item is not None]
    first = list({(item[1],item[2]):item for item in first}.values())
    for item in first + [item for item in ordered if item not in first]:
        _,index,position,row,category,excerpt = item
        prefix = ("User request" if row["role"] == "user" else "Assistant claim (unverified)") + f" [message {row['id']}]: "
        text = prefix+excerpt
        extra = len(text)+1+(len(labels[category])+3 if category not in headings else 0)
        if used+extra <= budget:
            kept.append((index,position,row,category,excerpt,text)); used += extra; headings.add(category)
    sections, blocks = {}, []
    for category,label in labels.items():
        items = sorted((item for item in kept if item[3] == category),key=lambda item:(item[0],item[1]))
        if not items:
            continue
        sections[category] = [{"message_id":item[2]["id"],"role":item[2]["role"],"excerpt":item[4],
                               "trust":"user_statement" if item[2]["role"] == "user" else "unverified_assistant_claim"}
                              for item in items]
        blocks.append(label+":\n"+"\n".join(item[5] for item in items))
    source_ids = list(dict.fromkeys(item[2]["id"] for item in sorted(kept,key=lambda item:(item[0],item[1]))))
    return {"text":"\n\n".join(blocks),"source_ids":source_ids,"through_message":complete[-1]["id"],
            "method":"extractive","structure":"task_digest","sections":sections,
            "coverage":{"source_messages":len(complete),"retained_messages":len(source_ids),
                        "source_sentences":sentence_count,"retained_sentences":len(kept),
                        "omitted_sentences":max(0,sentence_count-len(kept)),
                        "complete":len(kept)==sentence_count}}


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
                CREATE TABLE IF NOT EXISTS memory_automation(
                    owner TEXT PRIMARY KEY, save_preferences INTEGER NOT NULL DEFAULT 0
                    CHECK(save_preferences IN (0,1)));
                CREATE TABLE IF NOT EXISTS conversation_summaries(
                    chat_id TEXT PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
                    owner TEXT NOT NULL, fingerprint TEXT NOT NULL, through_message INTEGER,
                    summary TEXT NOT NULL, updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS work_dependencies(
                    owner TEXT NOT NULL, work_id TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
                    dependency_id TEXT NOT NULL REFERENCES work_items(id) ON DELETE RESTRICT,
                    PRIMARY KEY(owner,work_id,dependency_id), CHECK(work_id<>dependency_id));
                CREATE TABLE IF NOT EXISTS memory_consolidations(
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                    target_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                    snapshots TEXT NOT NULL, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_relationships(
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                    source_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                    target_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                    source_revision INTEGER NOT NULL, target_revision INTEGER NOT NULL,
                    relation TEXT NOT NULL, note TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
                    created REAL NOT NULL, CHECK(source_id<>target_id));
                CREATE INDEX IF NOT EXISTS memory_relationship_owner ON memory_relationships(owner,created);
                CREATE TABLE IF NOT EXISTS context_diagnostics(
                    chat_id TEXT PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
                    owner TEXT NOT NULL, data TEXT NOT NULL, updated REAL NOT NULL);
            """)
            columns = {row[1] for row in self.db.execute("PRAGMA table_info(memories)")}
            for name, declaration in (("scope_project", "TEXT NOT NULL DEFAULT ''"),
                                      ("expires_at", "REAL"), ("pinned", "INTEGER NOT NULL DEFAULT 0"),
                                      ("auto_saved", "INTEGER NOT NULL DEFAULT 0")):
                if name not in columns:
                    self.db.execute("ALTER TABLE memories ADD COLUMN " + name + " " + declaration)
            consolidation_columns = {row[1] for row in self.db.execute("PRAGMA table_info(memory_consolidations)")}
            for name, declaration in (("kind", "TEXT NOT NULL DEFAULT 'duplicate'"), ("result", "TEXT NOT NULL DEFAULT '{}'")):
                if name not in consolidation_columns:
                    self.db.execute("ALTER TABLE memory_consolidations ADD COLUMN " + name + " " + declaration)
        from memory_history import initialize_history
        initialize_history(self)

    def memory_timeline(self, owner, ident=None, *, before=None, limit=60):
        from memory_history import memory_timeline
        return memory_timeline(self, owner, ident, before=before, limit=limit)

    def memory_autosave_enabled(self, owner):
        """This authorization is deliberately absent from portable profiles."""
        with self.lock:
            row = self.db.execute("SELECT save_preferences FROM memory_automation WHERE owner=?", (owner,)).fetchone()
            return bool(row and row["save_preferences"])

    def memory_set_autosave(self, owner, enabled):
        if type(enabled) is not bool:
            raise ChatError("Choose whether to save clear preferences automatically.")
        with self.lock, self.db:
            self.db.execute("INSERT INTO memory_automation(owner,save_preferences) VALUES(?,?) "
                            "ON CONFLICT(owner) DO UPDATE SET save_preferences=excluded.save_preferences", (owner, int(enabled)))
        return True

    def _memory_policy(self, owner, policy, current=None):
        value = {"scope_project": current["scope_project"] if current else "",
                 "expires_at": current["expires_at"] if current else None,
                 "pinned": bool(current["pinned"]) if current else False}
        if policy is not None:
            if not isinstance(policy, dict) or set(policy) != set(value):
                raise ChatError("Choose the memory's project, expiration and pin preference.")
            value.update(policy)
        project, expires = value["scope_project"], value["expires_at"]
        if (not isinstance(project, str) or len(project) > 100 or "\0" in project or
                type(value["pinned"]) is not bool or
                expires is not None and (type(expires) not in (int, float) or not math.isfinite(expires) or not 0 < expires < 4102444800)):
            raise ChatError("Invalid memory scope or expiration.")
        if project and not self.db.execute("SELECT 1 FROM projects WHERE owner=? AND name=?", (owner, project)).fetchone():
            raise ChatError("Choose one of this account's projects.")
        return value

    def memory_list(self, owner, state="all"):
        if state not in {"all", "active", "suggested", "rejected", "superseded"}:
            raise ChatError("Invalid memory filter.")
        with self.lock:
            rows = self.db.execute("SELECT * FROM memories WHERE owner=? AND (?='all' OR state=?) ORDER BY updated DESC LIMIT ?",
                                   (owner, state, state, MAX_MEMORIES)).fetchall()
            active = self.db.execute("SELECT id,memory_key,content,scope_project,revision,expires_at FROM memories WHERE owner=? AND state='active'", (owner,)).fetchall()
            now = time.time()
            return [{**dict(r), "pinned": bool(r["pinned"]), "expired": r["expires_at"] is not None and r["expires_at"] <= now,
                     "provenance": provenance(dict(r)), "conflicts": [{"id": a["id"], "content": a["content"], "revision": a["revision"]} for a in active
                        if a["id"] != r["id"] and a["scope_project"] == r["scope_project"]
                        and (a["expires_at"] is None or a["expires_at"] > now)
                        and canonical_memory_key(a["memory_key"]) == canonical_memory_key(r["memory_key"]) and a["content"] != r["content"]]}
                    for r in rows]

    def memory_save(self, owner, key, content, category="fact", ident=None, expected_revision=None, replace_conflicts=False, policy=None):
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
            policy = self._memory_policy(owner, policy, current)
            if policy["expires_at"] is not None and policy["expires_at"] <= time.time():
                raise ChatError("This memory expired. Change or remove its expiration before approving it again.")
            conflicts = [r for r in self.db.execute("SELECT id,memory_key FROM memories WHERE owner=? AND state='active' AND id<>? AND content<>? AND scope_project=? AND (expires_at IS NULL OR expires_at>?)",
                                        (owner, ident or "", content, policy["scope_project"], time.time())).fetchall() if canonical_memory_key(r["memory_key"]) == key]
            if conflicts and not replace_conflicts:
                raise ChatError("An active memory has this key. Review it and choose replace to resolve the conflict.")
            if conflicts:
                self.db.executemany("UPDATE memories SET state='superseded',revision=revision+1,updated=? WHERE owner=? AND id=?",
                                    [(time.time(), owner, r["id"]) for r in conflicts])
            if current:
                self.db.execute("UPDATE memories SET memory_key=?,content=?,category=?,state='active',scope_project=?,expires_at=?,pinned=?,auto_saved=0,revision=revision+1,updated=? WHERE owner=? AND id=?",
                                (key, content, category, policy["scope_project"], policy["expires_at"], int(policy["pinned"]), time.time(), owner, ident))
            else:
                existing = self.db.execute("SELECT id FROM memories WHERE owner=? AND memory_key=? AND content=? AND state='active' AND scope_project=? AND expires_at IS ? AND pinned=?",
                                           (owner, key, content, policy["scope_project"], policy["expires_at"], int(policy["pinned"]))).fetchone()
                if existing:
                    return existing["id"]
                if self.db.execute("SELECT count(*) FROM memories WHERE owner=?", (owner,)).fetchone()[0] >= MAX_MEMORIES:
                    raise ChatError("Remove old memories before adding another (limit 300).")
                ident = str(uuid.uuid4())
                self.db.execute("INSERT INTO memories(id,owner,memory_key,content,category,state,scope_project,expires_at,pinned,created,updated) VALUES(?,?,?,?,?,'active',?,?,?,?,?)",
                                (ident, owner, key, content, category, policy["scope_project"], policy["expires_at"], int(policy["pinned"]), time.time(), time.time()))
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
            chat = self._require(owner, chat_id)
            # Profile draft prompts contain selected source records and model
            # correction requests, not new first-person memory declarations.
            # Never feed those synthetic prompts back into preference autosave.
            if (self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_profile_drafts'").fetchone()
                    and self.db.execute("SELECT 1 FROM memory_profile_drafts WHERE owner=? AND chat_id=?", (owner, chat_id)).fetchone()):
                return []
            if not self.settings(owner).get("auto_memory"):
                return []
            row = self.db.execute("SELECT body FROM messages WHERE id=? AND chat_id=? AND role='user' AND status='complete'",
                                  (message_id, chat_id)).fetchone()
            if not row:
                raise ChatError("Only a completed user message can supply a memory suggestion.")
            result = []
            automatic = self.memory_autosave_enabled(owner)
            for candidate in memory_candidates(row["body"]):
                scope = chat["project"] if candidate["category"] == "project" else ""
                if candidate["key"].startswith("project ") and not scope:
                    continue
                if self.db.execute("SELECT 1 FROM memories WHERE owner=? AND memory_key=? AND lower(content)=lower(?) AND scope_project=?",
                                   (owner, candidate["key"], candidate["content"], scope)).fetchone():
                    continue
                if self.db.execute("SELECT count(*) FROM memories WHERE owner=?", (owner,)).fetchone()[0] >= MAX_MEMORIES:
                    break
                ident, now = str(uuid.uuid4()), time.time()
                # Only deterministic, explicit low-risk preferences qualify.
                # Conflicts, prior rejection and proposed alternative wording
                # always remain reviewable; recency cannot replace a memory.
                prior = self.db.execute("SELECT memory_key FROM memories WHERE owner=? AND scope_project=?",
                                        (owner, scope)).fetchall()
                auto_saved = automatic and eligible_preference(candidate, row["body"]) and not any(
                    canonical_memory_key(value["memory_key"]) == candidate["key"] for value in prior)
                self.db.execute("INSERT INTO memories(id,owner,memory_key,content,category,state,source_chat,source_message,source_quote,scope_project,created,updated,auto_saved) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (ident, owner, candidate["key"], candidate["content"], candidate["category"], "active" if auto_saved else "suggested", chat_id,
                     message_id, candidate["content"], scope, now, now, int(auto_saved)))
                result.append(ident)
            return result

    def memory_context_details(self, owner, query, project=""):
        if not isinstance(query, str) or len(query) > 500000 or not isinstance(project, str) or len(project) > 100:
            raise ChatError("Use a bounded request and project to inspect memory context.")
        with self.lock:
            rows = [dict(row) for row in self.db.execute("SELECT * FROM memories WHERE owner=? ORDER BY updated DESC LIMIT 300", (owner,))]
            semantic = self.settings(owner).get("semantic_recall", False)
            relationships = self.memory_relationships(owner)
        result = rank_memories(rows, query, project, time.time(), semantic=semantic)
        selected = {row["id"] for row in result["records"]}
        result["relationships"] = []
        for relationship in relationships:
            # A relationship never pulls otherwise unrelated memories into a
            # request or revives an expired/stale record.
            if relationship["state"] != "current" or not {relationship["source_id"], relationship["target_id"]} <= selected:
                continue
            fragment = "Owner-noted relationship: " + relationship["source_key"] + " " + relationship["relation"].replace("_", " ") + " " + relationship["target_key"] + ": " + relationship["note"]
            if result["characters"] + len(fragment) + 1 > result["character_limit"]:
                continue
            result["text"] += "\n" + fragment
            result["characters"] += len(fragment) + 1
            result["relationships"].append(relationship)
        result["budget"]["characters_used"] = result["characters"]
        from memory_profiles import profile_context
        profile = profile_context(self, owner, selected, project,
                                  limit=min(2400, max(0, result["character_limit"] - result["characters"])))
        result["profile"] = profile
        if profile["text"]:
            result["text"] += "\n" + profile["text"]
            result["characters"] += len(profile["text"]) + 1
            result["budget"]["characters_used"] = result["characters"]
        return result

    def memory_context(self, owner, query, project=""):
        return self.memory_context_details(owner, query, project)["text"]

    def memory_configure(self, owner, ident, expected_revision, policy):
        """Change scope/expiry without approving a pending suggestion."""
        with self.lock, self.db:
            row = self.db.execute("SELECT * FROM memories WHERE owner=? AND id=?", (owner, ident)).fetchone()
            if not row:
                raise ChatError("Memory not found.")
            if type(expected_revision) is not int or row["revision"] != expected_revision:
                raise ChatError("This memory changed. Reload it before changing its scope.")
            policy = self._memory_policy(owner, policy, row)
            if row["state"] == "active":
                conflicts = self.db.execute("SELECT memory_key,content FROM memories WHERE owner=? AND id<>? AND state='active' AND scope_project=? AND (expires_at IS NULL OR expires_at>?)",
                                            (owner, ident, policy["scope_project"], time.time())).fetchall()
                if any(canonical_memory_key(item["memory_key"]) == canonical_memory_key(row["memory_key"]) and item["content"] != row["content"] for item in conflicts):
                    raise ChatError("Another active memory conflicts in that project. Edit and review the conflict before changing scope.")
            self.db.execute("UPDATE memories SET scope_project=?,expires_at=?,pinned=?,revision=revision+1,updated=? WHERE owner=? AND id=?",
                            (policy["scope_project"], policy["expires_at"], int(policy["pinned"]), time.time(), owner, ident))
            return True

    def memory_duplicates(self, owner):
        return duplicate_groups(self.memory_list(owner))

    def memory_consolidate(self, owner, keep_id, expected):
        """Supersede exact duplicates only after revision-bound owner review.

        Every source snapshot is retained. Distinct claims, scopes or expiration
        policies cannot be silently merged into an invented generalized fact.
        """
        if (not isinstance(keep_id, str) or not isinstance(expected, list) or not 2 <= len(expected) <= 20 or
                any(not isinstance(item, dict) or set(item) != {"id", "revision"} or not isinstance(item["id"], str)
                    or type(item["revision"]) is not int for item in expected)):
            raise ChatError("Review two to twenty exact duplicate memory revisions.")
        identities = [item["id"] for item in expected]
        if len(set(identities)) != len(identities) or keep_id not in identities:
            raise ChatError("Choose one of the reviewed memories to keep.")
        with self.lock, self.db:
            rows = []
            for item in expected:
                row = self.db.execute("SELECT * FROM memories WHERE owner=? AND id=?", (owner, item["id"])).fetchone()
                if not row or row["state"] != "active" or row["revision"] != item["revision"]:
                    raise ChatError("These memories changed. Reload and review the duplicates again.")
                rows.append(dict(row))
            target = next(row for row in rows if row["id"] == keep_id)
            signature = lambda row: (row["scope_project"], canonical_memory_key(row["memory_key"]), normalized_content(row["content"]), row["expires_at"])
            if any(signature(row) != signature(target) for row in rows):
                raise ChatError("Only exact duplicate text with the same memory key, project and expiration can be consolidated.")
            if target["expires_at"] is not None and target["expires_at"] <= time.time():
                raise ChatError("Expired memories cannot be consolidated into active context. Review their expiration first.")
            now = time.time()
            # History is bounded with the memory limit, independently of how
            # often an owner restores and consolidates the same records.
            if self.db.execute("SELECT count(*) FROM memory_consolidations WHERE owner=?", (owner,)).fetchone()[0] >= 1000:
                raise ChatError("Memory consolidation history is full. Keep the separate records.")
            self.db.execute("INSERT INTO memory_consolidations(id,owner,target_id,snapshots,created) VALUES(?,?,?,?,?)",
                            (str(uuid.uuid4()), owner, keep_id, json.dumps(rows, ensure_ascii=False), now))
            self.db.executemany("UPDATE memories SET state='superseded',revision=revision+1,updated=? WHERE owner=? AND id=?",
                                [(now, owner, row["id"]) for row in rows if row["id"] != keep_id])
            self.db.execute("UPDATE memories SET pinned=?,revision=revision+1,updated=? WHERE owner=? AND id=?",
                            (int(any(row["pinned"] for row in rows)), now, owner, keep_id))
            return {"kept": keep_id, "superseded": [row["id"] for row in rows if row["id"] != keep_id], "sources_preserved": len(rows)}

    def _reviewed_memory_rows(self, owner, expected, *, states=("active", "suggested"), maximum=20):
        if (not isinstance(expected, list) or not 2 <= len(expected) <= maximum or
                any(not isinstance(item, dict) or set(item) != {"id", "revision"} or
                    not isinstance(item["id"], str) or len(item["id"]) > 80 or
                    type(item["revision"]) is not int for item in expected) or
                len({item["id"] for item in expected}) != len(expected)):
            raise ChatError("Select two to twenty distinct current memory revisions.")
        rows = []
        for item in expected:
            row = self.db.execute("SELECT * FROM memories WHERE owner=? AND id=?", (owner, item["id"])).fetchone()
            if not row or row["state"] not in states or row["revision"] != item["revision"]:
                raise ChatError("These memories changed. Reload and review the current versions.")
            if row["expires_at"] is not None and row["expires_at"] <= time.time():
                raise ChatError("Expired memories need an expiration review first.")
            rows.append(dict(row))
        if len({row["scope_project"] for row in rows}) != 1:
            raise ChatError("Choose memories with the same project scope.")
        return rows

    def memory_reconcile(self, owner, expected, key, content, category="fact", relation="consolidates"):
        """Apply exact owner-written wording, retaining every reviewed source.

        This deliberately differs from duplicate detection: no algorithm decides
        that paraphrases are equivalent or that the newest statement is true.
        An owner may combine related wording or explicitly select a correction.
        """
        key, content = _key(key), _content(content)
        if category not in _CATEGORIES or relation not in {"consolidates", "corrects"}:
            raise ChatError("Choose a reviewed consolidation or correction and a valid category.")
        with self.lock, self.db:
            rows = self._reviewed_memory_rows(owner, expected)
            # The first reviewed record is the explicit keeper. Its source quote
            # stays attached even when the owner edits the replacement wording.
            target = rows[0]
            selected = {row["id"] for row in rows}
            other = self.db.execute("SELECT id,memory_key,content FROM memories WHERE owner=? AND state='active' AND scope_project=? AND (expires_at IS NULL OR expires_at>?)",
                                    (owner, target["scope_project"], time.time())).fetchall()
            if any(row["id"] not in selected and canonical_memory_key(row["memory_key"]) == key and row["content"] != content for row in other):
                raise ChatError("Another active memory conflicts with this result. Include it in the review before replacing it.")
            if self.db.execute("SELECT count(*) FROM memory_consolidations WHERE owner=?", (owner,)).fetchone()[0] >= 1000:
                raise ChatError("Memory consolidation history is full. Keep the separate records.")
            expiries = [row["expires_at"] for row in rows if row["expires_at"] is not None]
            expires = min(expiries) if expiries else None
            now, ident = time.time(), str(uuid.uuid4())
            result = {"memory_key": key, "content": content, "category": category,
                      "scope_project": target["scope_project"], "expires_at": expires,
                      "pinned": any(row["pinned"] for row in rows), "revision": target["revision"] + 1}
            self.db.execute("INSERT INTO memory_consolidations(id,owner,target_id,snapshots,created,kind,result) VALUES(?,?,?,?,?,?,?)",
                            (ident, owner, target["id"], json.dumps(rows, ensure_ascii=False), now, relation, json.dumps(result, ensure_ascii=False)))
            self.db.executemany("UPDATE memories SET state='superseded',revision=revision+1,updated=? WHERE owner=? AND id=?",
                                [(now, owner, row["id"]) for row in rows[1:]])
            self.db.execute("UPDATE memories SET memory_key=?,content=?,category=?,state='active',expires_at=?,pinned=?,revision=revision+1,updated=? WHERE owner=? AND id=?",
                            (key, content, category, expires, int(result["pinned"]), now, owner, target["id"]))
            return {"kept": target["id"], "review_id": ident, "superseded": [row["id"] for row in rows[1:]],
                    "sources_preserved": len(rows), "result": result}

    def memory_review_groups(self, owner):
        return reconciliation_groups(self.memory_list(owner), time.time(),
                                     semantic=self.settings(owner).get("semantic_recall", False))

    def memory_reconciliation_history(self, owner):
        with self.lock:
            rows = self.db.execute("SELECT * FROM memory_consolidations WHERE owner=? ORDER BY created DESC LIMIT 30", (owner,)).fetchall()
            return [{"id": row["id"], "target_id": row["target_id"], "created": row["created"], "kind": row["kind"],
                     "result": json.loads(row["result"]), "sources": [{key: item.get(key) for key in
                        ("id", "memory_key", "content", "revision", "source_chat", "source_message", "source_quote", "state")}
                        for item in json.loads(row["snapshots"])]} for row in rows]

    def memory_link(self, owner, expected, relation, note):
        """Save only an explicit owner assertion, bound to both exact records."""
        if relation not in {"related_to", "depends_on", "contradicts"} or not isinstance(note, str) or not 1 <= len(note.strip()) <= 500 or "\0" in note:
            raise ChatError("Choose a relationship and explain its explicit evidence in 1–500 characters.")
        with self.lock, self.db:
            source, target = self._reviewed_memory_rows(owner, expected, states=("active",), maximum=2)
            existing = self.db.execute("SELECT id,revision FROM memory_relationships WHERE owner=? AND source_id=? AND target_id=? AND relation=?",
                                       (owner, source["id"], target["id"], relation)).fetchone()
            if existing:
                self.db.execute("UPDATE memory_relationships SET source_revision=?,target_revision=?,note=?,revision=revision+1,created=? WHERE owner=? AND id=?",
                                (source["revision"], target["revision"], note.strip(), time.time(), owner, existing["id"]))
                return existing["id"]
            if self.db.execute("SELECT count(*) FROM memory_relationships WHERE owner=?", (owner,)).fetchone()[0] >= 300:
                raise ChatError("Remove old memory relationships before adding another (limit 300).")
            ident = str(uuid.uuid4())
            self.db.execute("INSERT INTO memory_relationships(id,owner,source_id,target_id,source_revision,target_revision,relation,note,created) VALUES(?,?,?,?,?,?,?,?,?)",
                            (ident, owner, source["id"], target["id"], source["revision"], target["revision"], relation, note.strip(), time.time()))
            return ident

    def memory_relationships(self, owner):
        with self.lock:
            rows = self.db.execute("""SELECT r.*,a.memory_key AS source_key,b.memory_key AS target_key,
                a.revision AS current_source_revision,b.revision AS current_target_revision,
                a.state AS source_state,b.state AS target_state,a.expires_at AS source_expiry,b.expires_at AS target_expiry,
                a.scope_project AS source_scope,b.scope_project AS target_scope
                FROM memory_relationships r JOIN memories a ON a.id=r.source_id AND a.owner=r.owner
                JOIN memories b ON b.id=r.target_id AND b.owner=r.owner WHERE r.owner=? ORDER BY r.created DESC LIMIT 300""", (owner,)).fetchall()
            now = time.time()
            return [{**dict(row), "state": "current" if
                row["source_revision"] == row["current_source_revision"] and row["target_revision"] == row["current_target_revision"] and
                row["source_state"] == row["target_state"] == "active" and row["source_scope"] == row["target_scope"] and
                all(row[field] is None or row[field] > now for field in ("source_expiry", "target_expiry")) else "needs_review",
                "provenance": "Explicit owner relationship; not independently verified"} for row in rows]

    def memory_unlink(self, owner, ident, revision):
        if not isinstance(ident, str) or type(revision) is not int:
            raise ChatError("Choose a current memory relationship.")
        with self.lock, self.db:
            row = self.db.execute("SELECT revision FROM memory_relationships WHERE owner=? AND id=?", (owner, ident)).fetchone()
            if not row or row["revision"] != revision:
                raise ChatError("This relationship changed. Reload it before removing it.")
            self.db.execute("DELETE FROM memory_relationships WHERE owner=? AND id=?", (owner, ident))
            return True

    def memory_suggest_quote(self, owner, chat_id, source_message, quote, key, category="fact"):
        """Model-proposed categorization can only save the user's exact statement.

        It never approves a memory. Code, quoted examples, sensitive statements,
        cross-chat sources and incomplete/assistant messages cannot be promoted.
        """
        key, quote = _key(key), _content(quote)
        if category not in _CATEGORIES or type(source_message) is not int or len(quote) > 400:
            raise ChatError("Choose a short quoted user statement and memory category.")
        with self.lock, self.db:
            chat = self._require(owner, chat_id)
            if not self.settings(owner).get("auto_memory"):
                raise ChatError("Enable reviewed memory suggestions before proposing a memory.")
            row = self.db.execute("SELECT body FROM messages WHERE id=? AND chat_id=? AND role='user' AND status='complete'",
                                  (source_message, chat_id)).fetchone()
            if not row or memory_opted_out(row["body"]) or quote not in set(sentences(row["body"])) or _SENSITIVE.search(quote) or _SENSITIVE.search(key) or not explicit_self_statement(quote):
                raise ChatError("A suggestion must quote one explicit, non-sensitive self-statement from this chat's completed user messages.")
            scope = chat["project"] if category == "project" else ""
            existing = self.db.execute("SELECT id,state FROM memories WHERE owner=? AND content=? AND scope_project=?", (owner, quote, scope)).fetchone()
            if existing:
                return {"id":existing["id"], "state":existing["state"], "created":False}
            if self.db.execute("SELECT count(*) FROM memories WHERE owner=?",(owner,)).fetchone()[0] >= MAX_MEMORIES:
                raise ChatError("Remove old memories before adding another (limit 300).")
            ident, now = str(uuid.uuid4()), time.time()
            self.db.execute("INSERT INTO memories(id,owner,memory_key,content,category,state,source_chat,source_message,source_quote,scope_project,created,updated) VALUES(?,?,?,?,?,'suggested',?,?,?,?,?,?)",
                (ident,owner,key,quote,category,chat_id,source_message,quote,scope,now,now))
            return {"id":ident,"state":"suggested","created":True,"review_required":True}

    def save_compaction(self, owner, chat_id, rows, budget=7000):
        with self.lock, self.db:
            self._require(owner, chat_id)
            fingerprint = hashlib.sha256(json.dumps([budget, [(r["id"], r["body"], r["status"]) for r in rows]], ensure_ascii=False).encode()).hexdigest()
            existing = self.db.execute("SELECT fingerprint,summary FROM conversation_summaries WHERE owner=? AND chat_id=?", (owner, chat_id)).fetchone()
            if existing and existing["fingerprint"] == fingerprint:
                return json.loads(existing["summary"])
            value = compact_messages(rows, budget)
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
