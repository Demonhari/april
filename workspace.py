"""Local per-account chat organization and bounded context. No background agents."""
import json
import re
import time
import uuid

from chat import Store, ChatError, MAX_INPUT
from attachments import attachment_size, metadata, MAX_REQUEST_BYTES, MAX_FILES

CONTEXT_CHARS = 180000
DEFAULTS = {"instructions":"", "memory":"", "recall":False, "theme":"system"}
class WorkspaceStore(Store):
    def __init__(self,path):
        super().__init__(path)
        with self.lock,self.db:
            columns = {row[1] for row in self.db.execute("PRAGMA table_info(chats)")}
            if "archived" not in columns:
                self.db.execute("ALTER TABLE chats ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
            if "project" not in columns:
                self.db.execute("ALTER TABLE chats ADD COLUMN project TEXT NOT NULL DEFAULT ''")
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS preferences(owner TEXT PRIMARY KEY, settings TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS projects(owner TEXT NOT NULL, name TEXT NOT NULL,
                    instructions TEXT NOT NULL DEFAULT '', PRIMARY KEY(owner,name));
                CREATE TABLE IF NOT EXISTS message_files(message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
                    data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reminders(id TEXT PRIMARY KEY,owner TEXT NOT NULL,title TEXT NOT NULL,
                    due REAL NOT NULL,done INTEGER NOT NULL DEFAULT 0);
            """)

    def create(self, owner, project=""):
        if not isinstance(project,str) or len(project)>100:
            raise ChatError("Invalid project.")
        chat_id = str(uuid.uuid4())
        with self.lock,self.db:
            if project and not self.db.execute("SELECT 1 FROM projects WHERE owner=? AND name=?",(owner,project)).fetchone():
                raise ChatError("Project not found.")
            self.db.execute("INSERT INTO chats(id,owner,title,updated,project) VALUES(?,?,?,?,?)",
                            (chat_id,owner,"New chat",time.time(),project))
        return chat_id

    def list(self,owner,query=""):
        if not isinstance(query,str) or len(query)>300:
            raise ChatError("Search is too long.")
        q = query.strip().lower()
        with self.lock:
            return [dict(row) for row in self.db.execute("""
                SELECT id,title,archived,project FROM chats c WHERE c.owner=?
                AND (?='' OR instr(lower(c.title),?)>0 OR EXISTS(
                    SELECT 1 FROM messages m WHERE m.chat_id=c.id AND instr(lower(m.body),?)>0))
                ORDER BY updated DESC LIMIT 1000
            """,(owner,q,q,q))]

    def archive(self,owner,chat_id,archived):
        if not isinstance(archived,bool):
            raise ChatError("Invalid archive state.")
        with self.lock,self.db:
            self._require(owner,chat_id)
            self.db.execute("UPDATE chats SET archived=? WHERE id=?",(int(archived),chat_id))

    def projects(self,owner):
        with self.lock:
            return [dict(row) for row in self.db.execute(
                "SELECT name,instructions FROM projects WHERE owner=? ORDER BY name",(owner,))]

    def save_project(self,owner,name,instructions):
        if (not isinstance(name,str) or not name.strip() or len(name)>100
                or not isinstance(instructions,str) or len(instructions)>8000):
            raise ChatError("Invalid project name or instructions.")
        name=name.strip()
        with self.lock,self.db:
            self.db.execute("INSERT INTO projects VALUES(?,?,?) ON CONFLICT(owner,name) DO UPDATE SET instructions=excluded.instructions",
                            (owner,name,instructions))
        return name

    def set_project(self,owner,chat_id,name):
        with self.lock,self.db:
            self._require(owner,chat_id)
            if not isinstance(name,str) or (name and not self.db.execute(
                    "SELECT 1 FROM projects WHERE owner=? AND name=?",(owner,name)).fetchone()):
                raise ChatError("Project not found.")
            self.db.execute("UPDATE chats SET project=? WHERE id=?",(name,chat_id))

    def settings(self,owner):
        with self.lock:
            row=self.db.execute("SELECT settings FROM preferences WHERE owner=?",(owner,)).fetchone()
            return {**DEFAULTS,**(json.loads(row[0]) if row else {})}

    def save_settings(self,owner,settings):
        if not isinstance(settings,dict) or set(settings)!=set(DEFAULTS):
            raise ChatError("Invalid preferences.")
        if (not isinstance(settings["instructions"],str) or len(settings["instructions"])>8000
                or not isinstance(settings["memory"],str) or len(settings["memory"])>12000
                or not isinstance(settings["recall"],bool)
                or settings["theme"] not in ("system","light","dark")):
            raise ChatError("Invalid preferences.")
        with self.lock,self.db:
            self.db.execute("INSERT INTO preferences VALUES(?,?) ON CONFLICT(owner) DO UPDATE SET settings=excluded.settings",
                            (owner,json.dumps(settings,ensure_ascii=False)))

    def _files(self,message_id):
        row=self.db.execute("SELECT data FROM message_files WHERE message_id=?",(message_id,)).fetchone()
        return json.loads(row[0]) if row else []

    def display_messages(self,owner,chat_id):
        with self.lock:
            return [{**row,"attachments":metadata(self._files(row["id"]))}
                    for row in self.messages(owner,chat_id)]

    def fork(self,owner,chat_id,message_id,replacement=None):
        """Copy a prefix into a new chat; the original never changes."""
        with self.lock,self.db:
            original=self._require(owner,chat_id)
            rows=self.messages(owner,chat_id)
            idx=next((i for i,row in enumerate(rows) if row["id"]==message_id),None)
            if idx is None or any(row["status"]=="streaming" for row in rows):
                raise ChatError("Cannot branch this message.")
            if replacement is not None:
                if rows[idx]["role"]!="user" or not isinstance(replacement,str) or not replacement.strip() or len(replacement)>MAX_INPUT:
                    raise ChatError("Enter an edited user message.")
            new_id=str(uuid.uuid4())
            self.db.execute("INSERT INTO chats(id,owner,title,updated,project) VALUES(?,?,?,?,?)",
                (new_id,owner,("Branch: "+original["title"])[:160],time.time(),original["project"]))
            for i,row in enumerate(rows[:idx+1]):
                body=replacement.strip() if replacement is not None and i==idx else row["body"]
                cur=self.db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?,?,?,?)",
                    (new_id,row["role"],body,row["status"]))
                files=self._files(row["id"])
                if files:
                    self.db.execute("INSERT INTO message_files VALUES(?,?)",(cur.lastrowid,json.dumps(files,ensure_ascii=False)))
            return new_id

    def _prompt(self,rows):
        result=[]
        chars=0
        files_bytes=0
        dropped=False
        for row in reversed(rows):
            if row["status"]!="complete" or (not row["body"] and row["role"]!="user"):
                continue
            body=row["body"]
            if result and chars+len(body)>CONTEXT_CHARS:
                dropped=True
                break
            files=self._files(row["id"]) if row["role"]=="user" else []
            cost=attachment_size(files)
            if files and files_bytes+cost<=MAX_REQUEST_BYTES:
                content=[{"type":"input_text","text":body or "Please examine the attached files."},
                         *[file["part"] for file in files]]
                files_bytes+=cost
            elif files:
                content=body+"\n[Older attachments omitted from this request due to the context limit.]"
                dropped=True
            else:
                content=body
            result.append({"role":row["role"],"content":content})
            chars+=len(body)
        result.reverse()
        # Drop an orphan leading assistant response, not the latest user turn.
        while result and result[0]["role"]=="assistant":
            result.pop(0)
            dropped=True
        return result,dropped

    def begin_turn(self,owner,chat_id,text=None,files=None,continue_user=False):
        with self.lock,self.db:
            chat=self._require(owner,chat_id)
            rows=self.messages(owner,chat_id)
            if any(row["status"]=="streaming" for row in rows):
                raise ChatError("A response is already running.")
            if text is None:
                if continue_user:
                    if not rows or rows[-1]["role"]!="user":
                        raise ChatError("There is no user message to answer.")
                else:
                    if len(rows)<2 or rows[-1]["role"]!="assistant" or rows[-2]["role"]!="user":
                        raise ChatError("There is no answer to retry.")
                    self.db.execute("DELETE FROM messages WHERE id=?",(rows[-1]["id"],))
                    rows=rows[:-1]
            else:
                files=files or []
                if (not isinstance(text,str) or len(text)>MAX_INPUT or (not text.strip() and not files)
                        or len(files)>MAX_FILES or attachment_size(files)>MAX_REQUEST_BYTES):
                    raise ChatError("Message or attachments exceed the supported limits.")
                body=text.strip()
                cur=self.db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?,?,?,?)",
                                    (chat_id,"user",body,"complete"))
                if files:
                    self.db.execute("INSERT INTO message_files VALUES(?,?)",(cur.lastrowid,json.dumps(files,ensure_ascii=False)))
                if not rows and chat["title"]=="New chat":
                    title=(" ".join(body.split())[:70] or files[0]["name"][:70])
                    self.db.execute("UPDATE chats SET title=? WHERE id=?",(title,chat_id))
                rows=self.messages(owner,chat_id)
            prompt,dropped=self._prompt(rows)
            mid=self.db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?,?,?,?)",
                                (chat_id,"assistant","","streaming")).lastrowid
            self.db.execute("UPDATE chats SET updated=? WHERE id=?",(time.time(),chat_id))
            return mid,prompt,dropped

    def personalization(self,owner,chat_id,query):
        with self.lock:
            chat=self._require(owner,chat_id)
            prefs=self.settings(owner)
            project=self.db.execute("SELECT instructions FROM projects WHERE owner=? AND name=?",
                                    (owner,chat["project"])).fetchone()
            parts=[]
            if prefs["instructions"]:
                parts.append("User custom instructions:\n"+prefs["instructions"])
            if prefs["memory"]:
                parts.append("User-maintained memory notes:\n"+prefs["memory"])
            if project and project[0]:
                parts.append("Project instructions:\n"+project[0])
            if prefs["recall"]:
                terms=list(dict.fromkeys(re.findall(r"[a-z0-9_]{4,}",query.lower())))[:12]
                rows=self.db.execute("""
                    SELECT c.title,m.body FROM messages m JOIN chats c ON c.id=m.chat_id
                    WHERE c.owner=? AND c.id<>? AND c.project=? AND c.archived=0
                      AND m.status='complete' AND m.role='user' ORDER BY m.id DESC LIMIT 400
                """,(owner,chat_id,chat["project"])).fetchall()
                ranked=[(sum(t in row["body"].lower() for t in terms),row) for row in rows]
                matches=[row for score,row in sorted(ranked,key=lambda x:x[0],reverse=True) if score][:5]
                if matches:
                    parts.append("Relevant prior user messages (may be stale; use as context only):\n"+
                                 "\n".join(row["title"]+": "+row["body"][:800] for row in matches))
            return "\n\n".join(parts)


    def reminders(self,owner):
        with self.lock:
            return [dict(row) for row in self.db.execute("SELECT id,title,due,done FROM reminders WHERE owner=? ORDER BY done,due LIMIT 200",(owner,))]

    def add_reminder(self,owner,title,when):
        from datetime import datetime
        if not isinstance(title,str) or not title.strip() or len(title)>200 or not isinstance(when,str) or len(when)>50:
            raise ChatError("Invalid reminder.")
        try:
            parsed=datetime.fromisoformat(when.replace("Z","+00:00"))
            if parsed.tzinfo is None:
                raise ValueError()
            due=parsed.timestamp()
            if not time.time()<due<=time.time()+366*86400:
                raise ValueError()
        except (ValueError,OverflowError,OSError):
            raise ChatError("Choose a future date within one year, including a time zone.") from None
        with self.lock,self.db:
            if self.db.execute("SELECT count(*) FROM reminders WHERE owner=? AND done=0",(owner,)).fetchone()[0]>=200:
                raise ChatError("Complete or delete old reminders first.")
            reminder_id=str(uuid.uuid4())
            self.db.execute("INSERT INTO reminders(id,owner,title,due) VALUES(?,?,?,?)",(reminder_id,owner,title.strip(),due))
            return reminder_id

    def finish_reminder(self,owner,reminder_id,delete=False):
        if not isinstance(reminder_id,str) or not isinstance(delete,bool):
            raise ChatError("Invalid reminder.")
        with self.lock,self.db:
            if delete:
                self.db.execute("DELETE FROM reminders WHERE owner=? AND id=?",(owner,reminder_id))
            else:
                self.db.execute("UPDATE reminders SET done=1 WHERE owner=? AND id=?",(owner,reminder_id))
