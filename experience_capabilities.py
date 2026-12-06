"""Desktop quick access, selected dataset analysis and local video review."""
import json
import sys

from attachments import attachment_size, MAX_FILES, MAX_REQUEST_BYTES, AttachmentError
from chat import ChatError
from dataset_analysis import DatasetSession, load_dataset, analyze
from dataset_join import analyze_join
from quick_access import CarbonShortcut, QuickAccessError
from video_review import prepare_video, frame_attachments


class ExperienceCapabilitiesMixin:
    def _init_experience(self):
        self._datasets = DatasetSession()
        self._video_review = None
        self._quick_access = CarbonShortcut(self._show_quick_chat)

    def _reset_experience(self):
        if hasattr(self, "_datasets"):
            self._datasets.clear()
        self._video_review = None
        if hasattr(self, "_quick_access"):
            try:
                self._quick_access.disable()
            except QuickAccessError:
                # The callback still checks the signed-in owner before exposing
                # anything. Shutdown must continue even if Cocoa is closing.
                pass

    def _experience_state(self):
        return {"datasets": self._datasets.list(self.owner) if self.owner else [],
                "quick_access": {"available": sys.platform == "darwin", "enabled": self._quick_access.enabled,
                                 "shortcut": "Option-Space", "in_app_shortcut": "Command-K"},
                "video_review": {"available": sys.platform == "darwin", "max_frames": 4, "max_minutes": 10,
                                 "pending": bool(self._video_review)}}

    def _show_quick_chat(self):
        if not self.owner or not self._window:
            return
        self._window.show()
        self._window.restore()
        self._window.evaluate_js("window.dispatchEvent(new CustomEvent('april:quick-chat'));")

    def configure_quick_access(self, enabled):
        def action():
            self._require()
            if type(enabled) is not bool:
                raise ChatError("Choose whether to enable the global shortcut.")
            if enabled:
                self._quick_access.enable()
            else:
                self._quick_access.disable()
            return self._experience_state()["quick_access"]
        return self._action(action)

    def choose_dataset(self, sheet=""):
        def action():
            owner = self._require()
            path = self._pick("OPEN", file_types=("Data files (*.csv;*.tsv;*.xlsx)",))
            if path is None:
                return False
            dataset = load_dataset(path, sheet)
            if owner != self.owner:
                raise ChatError("The account changed. Select the dataset again.")
            return self._datasets.add(owner, dataset)
        return self._action(action)

    def close_dataset(self, ident):
        def action():
            owner = self._require()
            if not isinstance(ident, str):
                raise ChatError("Choose an open dataset.")
            return self._datasets.remove(owner, ident)
        return self._action(action)

    def query_dataset(self, ident, spec):
        def action():
            owner = self._require()
            snapshot = self._datasets.snapshots(owner, [ident])[ident]
            return analyze(snapshot, spec)
        return self._action(action)

    def export_dataset_result(self, ident, spec):
        def action():
            owner = self._require()
            snapshot = self._datasets.snapshots(owner, [ident])[ident]
            result = analyze(snapshot, spec)
            data = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
            path = self._pick("SAVE", save_filename="april-analysis.json")
            if path is None:
                return False
            if owner != self.owner:
                raise ChatError("The account changed before saving.")
            if not self._save_bytes(path, data):
                return False
            return {"saved": True, "name": path.name, "source_sha256": snapshot.sha256}
        return self._action(action)

    def query_dataset_join(self, left_id, right_id, spec):
        def action():
            owner = self._require()
            snapshots = self._datasets.snapshots(owner, [left_id, right_id])
            result = analyze_join(snapshots[left_id], snapshots[right_id], spec)
            if owner != self.owner:
                raise ChatError("The account changed. Run the join again.")
            return result
        return self._action(action)

    def export_dataset_join_result(self, left_id, right_id, spec):
        def action():
            owner = self._require()
            snapshots = self._datasets.snapshots(owner, [left_id, right_id])
            result = analyze_join(snapshots[left_id], snapshots[right_id], spec)
            data = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
            path = self._pick("SAVE", save_filename="april-joined-analysis.json")
            if path is None:
                return False
            if owner != self.owner:
                raise ChatError("The account changed before saving.")
            # Closed selections cannot be exported by a delayed save dialog.
            self._datasets.snapshots(owner, [left_id, right_id])
            if not self._save_bytes(path, data):
                return False
            return {"saved": True, "name": path.name, "join_sha256": result["dataset"]["sha256"],
                    "source_sha256": [snapshots[left_id].sha256, snapshots[right_id].sha256]}
        return self._action(action)

    def choose_video(self, count=4, start=0, end=None):
        def action():
            owner = self._require()
            path = self._pick("OPEN", file_types=("Videos (*.mp4;*.mov;*.m4v)",))
            if path is None:
                return False
            review = prepare_video(path, count, start, end)
            if owner != self.owner:
                raise ChatError("The account changed. Select the video again.")
            self._video_review = {"owner": owner, "review": review}
            return review
        return self._action(action)

    def discard_video_review(self, review_id):
        def action():
            owner = self._require()
            if not isinstance(review_id, str) or not review_id or len(review_id) > 100:
                raise AttachmentError("Choose the video review to discard.")
            pending = self._video_review
            if not pending or pending["owner"] != owner or pending["review"]["id"] != review_id:
                return False
            self._video_review = None
            return True
        return self._action(action)

    def attach_video_frames(self, review_id, indices):
        def action():
            owner = self._require()
            pending = self._video_review
            if not pending or pending["owner"] != owner or pending["review"]["id"] != review_id:
                raise AttachmentError("Choose and review the video again.")
            frames = frame_attachments(pending["review"], indices)
            combined = [*self.pending_files, *frames]
            if len(combined) > MAX_FILES or attachment_size(combined) > MAX_REQUEST_BYTES:
                raise AttachmentError("Remove other attachments or choose fewer video frames. Each selection also includes one timestamp manifest.")
            self.pending_files = combined
            self._video_review = None
            return {"attached": len(frames)-1, "note": "Reviewed frames and timestamps are ready. Send a message to share them with the model."}
        return self._action(action)
