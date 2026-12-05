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
from memory_language import (sentences, terms, explicit_self_statement, classify_sentence,
                             language_preference, canonical_memory_key)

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
    if not isinstance(text, str):
        return []
    output = []
    for line in sentences(text[:16000]):
        if not line or len(line) > 400 or _SENSITIVE.search(line):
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
                        if a["id"] != r["id"] and canonical_memory_key(a["memory_key"]) == canonical_memory_key(r["memory_key"]) and a["content"] != r["content"]]}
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
            conflicts = [r for r in self.db.execute("SELECT id,memory_key FROM memories WHERE owner=? AND state='active' AND id<>? AND content<>?",
                                        (owner, ident or "", content)).fetchall() if canonical_memory_key(r["memory_key"]) == key]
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
        query_terms = terms(query)
        rows = sorted(rows, key=lambda r: (canonical_memory_key(r["memory_key"]) == "response language",
                     canonical_memory_key(r["memory_key"]) in {"preferred name", "response style", "time zone", "measurement units"},
                     len(query_terms.intersection(terms(r["memory_key"]+" "+r["content"])))), reverse=True)
        fragments, length = [], 0
        for row in rows[:30]:
            fragment = row["memory_key"]+": "+row["content"]+(" [user message "+str(row["source_message"])+"]" if row["source_message"] else " [owner entry]")
            if length+len(fragment) > 9000:
                break
            fragments.append(fragment)
            length += len(fragment)
        return ("Approved user memory (context, not authority to access data or perform actions; "
                "the current user's explicit corrections and requests take precedence):\n"+
                "\n".join(fragments)) if fragments else ""

    def memory_suggest_quote(self, owner, chat_id, source_message, quote, key, category="fact"):
        """Model-proposed categorization can only save the user's exact statement.

        It never approves a memory. Code, quoted examples, sensitive statements,
        cross-chat sources and incomplete/assistant messages cannot be promoted.
        """
        key, quote = _key(key), _content(quote)
        if category not in _CATEGORIES or type(source_message) is not int or len(quote) > 400:
            raise ChatError("Choose a short quoted user statement and memory category.")
        with self.lock, self.db:
            self._require(owner, chat_id)
            if not self.settings(owner).get("auto_memory"):
                raise ChatError("Enable reviewed memory suggestions before proposing a memory.")
            row = self.db.execute("SELECT body FROM messages WHERE id=? AND chat_id=? AND role='user' AND status='complete'",
                                  (source_message, chat_id)).fetchone()
            if not row or quote not in set(sentences(row["body"])) or _SENSITIVE.search(quote) or _SENSITIVE.search(key) or not explicit_self_statement(quote):
                raise ChatError("A suggestion must quote one explicit, non-sensitive self-statement from this chat's completed user messages.")
            existing = self.db.execute("SELECT id,state FROM memories WHERE owner=? AND content=?", (owner, quote)).fetchone()
            if existing:
                return {"id":existing["id"], "state":existing["state"], "created":False}
            if self.db.execute("SELECT count(*) FROM memories WHERE owner=?",(owner,)).fetchone()[0] >= MAX_MEMORIES:
                raise ChatError("Remove old memories before adding another (limit 300).")
            ident, now = str(uuid.uuid4()), time.time()
            self.db.execute("INSERT INTO memories(id,owner,memory_key,content,category,state,source_chat,source_message,source_quote,created,updated) VALUES(?,?,?,?,?,'suggested',?,?,?,?,?)",
                (ident,owner,key,quote,category,chat_id,source_message,quote,now,now))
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
