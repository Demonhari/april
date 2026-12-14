"""Explicit owner actions for local conversations, skills and analysis."""
import threading

from attachments import MAX_FILES, MAX_REQUEST_BYTES, attachment_size, metadata
from chat import ChatError
from desktop_workflows import prepare_image, profile, rules, set_rule


class AssistantDesktopMixin:
    def pin_chat(self, chat_id, pinned):
        return self._action(lambda:self.store.pin(self._require(),chat_id,pinned))

    def import_gesture_image(self, chat_id, data):
        def action():
            owner=self._require()
            if chat_id and self._chat_store(owner,chat_id) is not self.store:
                raise ChatError("Choose an ordinary conversation to import into your library.")
            row,(width,height)=prepare_image(data)
            if len(self.pending_files)>=MAX_FILES or attachment_size(self.pending_files+[row])>MAX_REQUEST_BYTES:
                raise ChatError("Remove a pending file or use a smaller image.")
            if not self._confirm_native("Save and attach this image?",
                    f"Save a {width} × {height} PNG in your local library and attach that copy. "
                    "It stays there even after removing the attachment. Submit a message to send it."):
                return False
            if owner!=self.owner:
                raise ChatError("The account changed.")
            ident=self.store.library_add(owner,[row])[0]
            self.pending_files.append(self.store.library_file(owner,ident))
            return metadata(self.pending_files)
        return self._action(action)

    def skill_triggers(self):
        return self._action(lambda:rules(self.skills,self._require()))

    def set_skill_trigger(self, ident, revision, phrase):
        def action():
            owner=self._require()
            return set_rule(self.skills,owner,ident,revision,phrase,
                            lambda *args:self._confirm_native(*args) and owner==self.owner)
        return self._action(action)

    def analyze_columns(self, ids):
        def action():
            snapshots=self._datasets.snapshots(self._require(),ids)
            if not snapshots:
                raise ChatError("Choose at least one open dataset.")
            return [profile(d) for d in snapshots.values()]
        return self._action(action)

    def prepare_analytics_runtime(self, start=False):
        def action():
            from container_analytics import _setup
            owner=self._require()
            if type(start) is not bool:
                raise ChatError("Choose build or check progress.")
            if start and not getattr(self,"_building_python",False):
                if not self._confirm_native("Build local Python environment?",
                        "Use your running local Docker engine to download the Python base and packages, "
                        "build the bundled analysis image and verify isolation. This may take several minutes. "
                        "No files from your dataset are included.") or owner!=self.owner:
                    return False
                self._building_python=True
                self._python_status="Building and checking isolation…"
                def build():
                    try:
                        _setup()
                        status="Python is ready."
                    except Exception:
                        status="Build failed. Check Docker Desktop, available space and network access."
                    with self.guard:
                        self._python_status=status
                        self._capability_cache.pop("analytics_runtime",None)
                        self._building_python=False
                threading.Thread(target=build,daemon=True).start()
            return {"running":getattr(self,"_building_python",False),"status":getattr(self,"_python_status","")}
        return self._action(action)
