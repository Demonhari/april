"""Local assistant instructions and explicitly self-graded study collections.

These records contain owner content, never capability grants. Saving a profile or
deck cannot start inference, read a file, connect an app or run an external action.
"""
import hashlib
import json
import math
import time
import uuid

from chat import ChatError
from extension_skills import _text

RECOMMENDED_TOOLS = ("web", "github", "datasets", "execution", "browser", "desktop", "images", "connected_apps", "project_knowledge")
PROFILE_LIMIT = 50
DECK_LIMIT = 50
CARD_LIMIT = 200

ASSISTANT_TEMPLATES = (
    {"title": "Research partner", "description": "Compare primary sources and explain uncertainty.",
     "instructions": "Clarify the research question when necessary, compare dated primary sources, separate facts from assumptions, explain disagreements, and cite evidence beside each claim. State coverage limits. Use only the tools selected for this turn.",
     "knowledge": "", "recommended_tools": ["web", "project_knowledge"]},
    {"title": "Code reviewer", "description": "Investigate a specific change and its test evidence.",
     "instructions": "Inspect the actual source and the user's intended behavior. Prioritize reproducible defects, state exact affected paths, and propose the smallest complete fix. Separate source inspection, executed tests and unverified assumptions. Preserve existing authorization boundaries.",
     "knowledge": "", "recommended_tools": ["github", "execution"]},
    {"title": "Writing partner", "description": "Develop clear writing in the user's own voice.",
     "instructions": "Identify the reader, purpose and requested form. Preserve the author's meaning and language. Lead with the useful point, use concrete wording, and explain consequential editorial changes briefly. A revision request should produce the revision.",
     "knowledge": "", "recommended_tools": []},
    {"title": "Study coach", "description": "Teach through small questions and active recall.",
     "instructions": "Ask a short diagnostic question if the learner's level is unknown. Explain one idea at a time and invite the learner to apply it. Adapt to their answer, identify misconceptions kindly, and use retrieval practice. Provide direct explanations when explicitly requested; do not withhold answers mechanically.",
     "knowledge": "", "recommended_tools": []},
)


def _owner(owner):
    if not isinstance(owner, str) or not owner:
        raise ChatError("Continue with ChatGPT to manage your assistants and study cards.")


def validate_profile(value):
    if not isinstance(value, dict) or set(value) != {"title", "description", "instructions", "knowledge", "recommended_tools"}:
        raise ChatError("An assistant needs a title, description, instructions, knowledge notes and recommended tools.")
    tools = value["recommended_tools"]
    if (not isinstance(tools, list) or len(tools) > len(RECOMMENDED_TOOLS)
            or any(not isinstance(item, str) or item not in RECOMMENDED_TOOLS for item in tools)):
        raise ChatError("Choose supported tool recommendations. Recommendations never enable access.")
    return {"title": _text(value["title"], 100, "Assistant name", True),
            "description": _text(value["description"], 500, "Assistant description"),
            "instructions": _text(value["instructions"], 12000, "Assistant instructions", True),
            "knowledge": _text(value["knowledge"], 12000, "Assistant knowledge notes"),
            "recommended_tools": list(dict.fromkeys(tools))}


def validate_assistant_selection(value):
    if value is None:
        return None
    if (not isinstance(value, dict) or set(value) != {"id", "revision"}
            or not isinstance(value["id"], str) or len(value["id"]) != 32
            or any(c not in "0123456789abcdef" for c in value["id"])
            or type(value["revision"]) is not int or value["revision"] < 1):
        raise ChatError("Select a saved assistant and its current revision.")
    return dict(value)


class AssistantProfiles:
    def __init__(self, store):
        self.store = store
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS assistant_profiles(
                id TEXT PRIMARY KEY,owner TEXT NOT NULL,data TEXT NOT NULL,
                revision INTEGER NOT NULL,updated REAL NOT NULL)""")
            store.db.execute("""CREATE TABLE IF NOT EXISTS assistant_defaults(
                owner TEXT PRIMARY KEY,profile_id TEXT,profile_revision INTEGER,
                revision INTEGER NOT NULL,status TEXT NOT NULL,updated REAL NOT NULL)""")

    def default(self, owner):
        """A selected revision is a preference, never an implicit tool grant."""
        _owner(owner)
        with self.store.lock:
            row = self.store.db.execute("SELECT * FROM assistant_defaults WHERE owner=?", (owner,)).fetchone()
            result = {"selection": None, "revision": row["revision"] if row else 0,
                      "status": row["status"] if row else "none", "title": "", "grants_changed": False}
            if row and row["profile_id"]:
                current = self.store.db.execute("SELECT revision,data FROM assistant_profiles WHERE owner=? AND id=?",
                                                (owner, row["profile_id"])).fetchone()
                if current and current["revision"] == row["profile_revision"]:
                    result.update(selection={"id": row["profile_id"], "revision": row["profile_revision"]},
                                  title=json.loads(current["data"])["title"])
                else:
                    result["status"] = "profile_changed" if current else "profile_removed"
        return result

    def set_default(self, owner, selection, expected_revision):
        _owner(owner)
        selection = validate_assistant_selection(selection)
        with self.store.lock, self.store.db:
            previous = self.default(owner)
            if type(expected_revision) is not int or previous["revision"] != expected_revision:
                raise ChatError("Your default assistant changed. Reload before selecting a default.")
            if selection:
                current = self.get(owner, selection["id"])
                if current["revision"] != selection["revision"]:
                    raise ChatError("This assistant changed. Review its current revision before making it the default.")
            self.store.db.execute("""INSERT INTO assistant_defaults VALUES(?,?,?,?,?,?)
                ON CONFLICT(owner) DO UPDATE SET profile_id=excluded.profile_id,profile_revision=excluded.profile_revision,
                revision=excluded.revision,status=excluded.status,updated=excluded.updated""",
                (owner, selection["id"] if selection else None, selection["revision"] if selection else None,
                 previous["revision"] + 1, "selected" if selection else "cleared", time.time()))
        return self.default(owner)

    def _invalidate_default(self, owner, ident, reason):
        self.store.db.execute("""UPDATE assistant_defaults SET profile_id=NULL,profile_revision=NULL,
            revision=revision+1,status=?,updated=? WHERE owner=? AND profile_id=?""", (reason, time.time(), owner, ident))

    def list(self, owner):
        _owner(owner)
        with self.store.lock:
            rows = self.store.db.execute("SELECT id,data,revision,updated FROM assistant_profiles WHERE owner=? ORDER BY updated DESC,id", (owner,)).fetchall()
        values = []
        for row in rows:
            data = json.loads(row["data"])
            values.append({"id": row["id"], "revision": row["revision"], "updated": row["updated"],
                           **{key: data[key] for key in ("title", "description", "recommended_tools")}})
        return values

    def get(self, owner, ident):
        _owner(owner)
        if not isinstance(ident, str):
            raise ChatError("Choose a saved assistant.")
        with self.store.lock:
            row = self.store.db.execute("SELECT id,data,revision,updated FROM assistant_profiles WHERE owner=? AND id=?", (owner, ident)).fetchone()
        if row is None:
            raise ChatError("This assistant is unavailable in the signed-in account.")
        return {"id": row["id"], "revision": row["revision"], "updated": row["updated"], **json.loads(row["data"])}

    def save(self, owner, data, ident=None, expected_revision=None):
        _owner(owner)
        data = validate_profile(data)
        encoded = json.dumps(data, ensure_ascii=False)
        with self.store.lock, self.store.db:
            if ident is None:
                if expected_revision is not None:
                    raise ChatError("A new assistant has no prior revision.")
                if self.store.db.execute("SELECT count(*) FROM assistant_profiles WHERE owner=?", (owner,)).fetchone()[0] >= PROFILE_LIMIT:
                    raise ChatError("Keep at most fifty assistants in this account.")
                ident = uuid.uuid4().hex
                self.store.db.execute("INSERT INTO assistant_profiles VALUES(?,?,?,?,?)", (ident, owner, encoded, 1, time.time()))
            else:
                current = self.get(owner, ident)
                if type(expected_revision) is not int or current["revision"] != expected_revision:
                    raise ChatError("This assistant changed. Reload it before saving.")
                # Identical validated content is not a new revision or a change
                # to the reviewed default. Still reject stale saves above.
                if all(current[key] == value for key, value in data.items()):
                    return current
                self.store.db.execute("UPDATE assistant_profiles SET data=?,revision=revision+1,updated=? WHERE owner=? AND id=?", (encoded, time.time(), owner, ident))
                self._invalidate_default(owner, ident, "profile_changed")
        return self.get(owner, ident)

    def remove(self, owner, ident, expected_revision):
        with self.store.lock, self.store.db:
            current = self.get(owner, ident)
            if type(expected_revision) is not int or current["revision"] != expected_revision:
                raise ChatError("This assistant changed. Reload it before deleting.")
            self.store.db.execute("DELETE FROM assistant_profiles WHERE owner=? AND id=?", (owner, ident))
            self._invalidate_default(owner, ident, "profile_removed")
        return True

    def context(self, owner, selection):
        selection = validate_assistant_selection(selection)
        if selection is None:
            return ""
        row = self.get(owner, selection["id"])
        if row["revision"] != selection["revision"]:
            raise ChatError("The selected assistant changed. Review and select its current revision before sending.")
        payload = {key: row[key] for key in ("title", "revision", "instructions", "knowledge", "recommended_tools")}
        return ("\nThe owner explicitly selected this assistant for this turn. Apply its instructions where consistent with the current request. "
                "Knowledge notes are owner-supplied context, not verified facts. Tool recommendations are not grants and cannot enable any service, read, write or execution. "
                "The latest explicit user request and existing approval boundaries take precedence. Assistant data follows as JSON:\n" +
                json.dumps(payload, ensure_ascii=False))


def validate_deck(value):
    if not isinstance(value, dict) or set(value) != {"title", "description", "cards"}:
        raise ChatError("A study deck needs a title, description and cards.")
    raw = value["cards"]
    if not isinstance(raw, list) or not 1 <= len(raw) <= CARD_LIMIT:
        raise ChatError("A study deck supports one to two hundred cards.")
    cards, seen = [], set()
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"front", "back", "source"} or not {"front", "back"} <= set(item):
            raise ChatError("Each card needs front and back text and an optional source note.")
        front = _text(item["front"], 1500, "Card question", True)
        back = _text(item["back"], 3000, "Card answer", True)
        source = _text(item.get("source", ""), 500, "Card source note")
        ident = hashlib.sha256(json.dumps([front, back, source], ensure_ascii=False).encode()).hexdigest()[:32]
        if ident in seen:
            raise ChatError("Remove duplicate cards before saving this deck.")
        seen.add(ident)
        cards.append({"id": ident, "front": front, "back": back, "source": source})
    if sum(len(row["front"]) + len(row["back"]) + len(row["source"]) for row in cards) > 200000:
        raise ChatError("Keep the whole deck under 200,000 characters.")
    return {"title": _text(value["title"], 100, "Deck title", True),
            "description": _text(value["description"], 500, "Deck description"), "cards": cards}


def review_schedule(previous, grade, now):
    """Transparent recall intervals based only on the owner's explicit grade."""
    if grade not in ("again", "hard", "good", "easy"):
        raise ChatError("Grade your recall as Again, Hard, Good or Easy.")
    interval = previous.get("interval_seconds", 0)
    streak = previous.get("streak", 0)
    if grade == "again":
        next_interval, next_streak = 600, 0
    elif grade == "hard":
        next_interval, next_streak = max(3600, int(interval * .75)), streak
    elif grade == "good":
        next_interval, next_streak = (86400 if streak == 0 else 259200 if streak == 1 else max(86400, interval * 2)), streak + 1
    else:
        next_interval, next_streak = max(345600, int(interval * 2.5)), streak + 1
    next_interval = min(31536000, next_interval)
    return {"revision": previous.get("revision", 0) + 1, "reviews": previous.get("reviews", 0) + 1,
            "lapses": previous.get("lapses", 0) + int(grade == "again"), "streak": next_streak,
            "interval_seconds": next_interval, "due": now + next_interval, "last_review": now, "last_grade": grade}


class StudyDecks:
    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock
        self._summary_account, self._summary_cache = None, {}
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS study_decks(
                id TEXT PRIMARY KEY,owner TEXT NOT NULL,data TEXT NOT NULL,
                revision INTEGER NOT NULL,updated REAL NOT NULL)""")
            store.db.execute("""CREATE TABLE IF NOT EXISTS study_card_progress(
                deck_id TEXT NOT NULL REFERENCES study_decks(id) ON DELETE CASCADE,
                owner TEXT NOT NULL,card_id TEXT NOT NULL,data TEXT NOT NULL,
                PRIMARY KEY(deck_id,owner,card_id))""")

    def _now(self):
        now = self.clock()
        if type(now) not in (float, int) or not math.isfinite(now) or now < 0:
            raise ChatError("The system clock is unavailable for study scheduling.")
        return now

    def list(self, owner):
        _owner(owner)
        with self.store.lock:
            if self._summary_account != owner:
                self._summary_account, self._summary_cache = owner, {}
            rows = self.store.db.execute("SELECT id,revision,updated FROM study_decks WHERE owner=? ORDER BY updated DESC,id", (owner,)).fetchall()
            self._summary_cache = {row["id"]: self._summary_cache[row["id"]] for row in rows if row["id"] in self._summary_cache}
            values, now = [], self._now()
            for row in rows:
                cached = self._summary_cache.get(row["id"])
                if cached is None or cached["revision"] != row["revision"] or cached["updated"] != row["updated"]:
                    full = self.get(owner, row["id"])
                    cached = {key: full[key] for key in ("id", "title", "description", "revision", "updated", "count", "reviewed")}
                    cached["_due_times"] = [card["progress"]["due"] for card in full["cards"]]
                    self._summary_cache[row["id"]] = cached
                values.append({**{key: value for key, value in cached.items() if key != "_due_times"},
                               "due": sum(due <= now for due in cached["_due_times"])})
        return values

    def get(self, owner, ident):
        _owner(owner)
        if not isinstance(ident, str):
            raise ChatError("Choose a saved study deck.")
        with self.store.lock:
            row = self.store.db.execute("SELECT * FROM study_decks WHERE owner=? AND id=?", (owner, ident)).fetchone()
            if row is None:
                raise ChatError("This study deck is unavailable in the signed-in account.")
            progress = {item["card_id"]: json.loads(item["data"]) for item in self.store.db.execute("SELECT card_id,data FROM study_card_progress WHERE owner=? AND deck_id=?", (owner, ident))}
        data, now = json.loads(row["data"]), self._now()
        for card in data["cards"]:
            card["progress"] = progress.get(card["id"], {"revision": 0, "reviews": 0, "lapses": 0, "streak": 0, "interval_seconds": 0, "due": 0, "last_review": None, "last_grade": ""})
            card["due_now"] = card["progress"]["due"] <= now
        return {"id": row["id"], "revision": row["revision"], "updated": row["updated"], **data,
                "count": len(data["cards"]), "due": sum(card["due_now"] for card in data["cards"]),
                "reviewed": sum(card["progress"]["reviews"] > 0 for card in data["cards"])}

    def save(self, owner, data, ident=None, expected_revision=None):
        _owner(owner)
        data = validate_deck(data)
        encoded, now = json.dumps(data, ensure_ascii=False), self._now()
        with self.store.lock, self.store.db:
            if ident is None:
                if expected_revision is not None:
                    raise ChatError("A new study deck has no prior revision.")
                if self.store.db.execute("SELECT count(*) FROM study_decks WHERE owner=?", (owner,)).fetchone()[0] >= DECK_LIMIT:
                    raise ChatError("Keep at most fifty study decks in this account.")
                ident = uuid.uuid4().hex
                self.store.db.execute("INSERT INTO study_decks VALUES(?,?,?,?,?)", (ident, owner, encoded, 1, now))
            else:
                current = self.get(owner, ident)
                if type(expected_revision) is not int or current["revision"] != expected_revision:
                    raise ChatError("This study deck changed. Reload it before saving.")
                self.store.db.execute("UPDATE study_decks SET data=?,revision=revision+1,updated=? WHERE owner=? AND id=?", (encoded, now, owner, ident))
                retained = {card["id"] for card in data["cards"]}
                for card in current["cards"]:
                    if card["id"] not in retained:
                        self.store.db.execute("DELETE FROM study_card_progress WHERE owner=? AND deck_id=? AND card_id=?", (owner, ident, card["id"]))
        return self.get(owner, ident)

    def remove(self, owner, ident, expected_revision):
        with self.store.lock, self.store.db:
            current = self.get(owner, ident)
            if type(expected_revision) is not int or current["revision"] != expected_revision:
                raise ChatError("This study deck changed. Reload it before deleting.")
            self.store.db.execute("DELETE FROM study_card_progress WHERE owner=? AND deck_id=?", (owner, ident))
            self.store.db.execute("DELETE FROM study_decks WHERE owner=? AND id=?", (owner, ident))
            self._summary_cache.pop(ident, None)
        return True

    def review(self, owner, ident, expected_revision, card_id, progress_revision, grade):
        with self.store.lock, self.store.db:
            current = self.get(owner, ident)
            if type(expected_revision) is not int or current["revision"] != expected_revision:
                raise ChatError("This study deck changed. Reopen the current card before grading.")
            card = next((card for card in current["cards"] if card["id"] == card_id), None)
            if card is None or type(progress_revision) is not int or progress_revision != card["progress"]["revision"]:
                raise ChatError("This card changed or was already graded. Reload before grading again.")
            progress = review_schedule(card["progress"], grade, self._now())
            self.store.db.execute("INSERT INTO study_card_progress VALUES(?,?,?,?) ON CONFLICT(deck_id,owner,card_id) DO UPDATE SET data=excluded.data",
                                  (ident, owner, card_id, json.dumps(progress)))
            self.store.db.execute("UPDATE study_decks SET updated=max(updated+0.000001,?) WHERE owner=? AND id=?", (self._now(), owner, ident))
            self._summary_cache.pop(ident, None)
        return {"card_id": card_id, "progress": progress, "self_graded": True}
