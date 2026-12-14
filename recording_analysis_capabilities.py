"""Native recording analysis controls; separate connection, review and receipts."""
import asyncio
import json
import threading
import uuid

from attachments import attachment_size, metadata, MAX_FILES, MAX_REQUEST_BYTES
from chat import ChatError
from native_secrets import secret_prompt
from recording_analysis import RecordingAnalysis, RecordingError, MODEL, MAX_AUDIO_BYTES, MAX_VIDEO_BYTES
from recording_decoder import decoder_status


class RecordingAnalysisMixin:
    def _init_recording_analysis(self):
        self.recording_analysis = RecordingAnalysis(self.store, self.connections.backend)
        self._recording_job = None

    def _reset_recording_analysis(self):
        if hasattr(self, "recording_analysis"):
            self.recording_analysis.clear()
        self._recording_job = None

    def _recording_analysis_state(self):
        value = {"model": MODEL, "connected": False,
                "decoder": decoder_status(), "max_audio_mib": MAX_AUDIO_BYTES // (1024 * 1024),
                "max_video_mib": MAX_VIDEO_BYTES // (1024 * 1024), "separate_api": True}
        if self.owner:
            try:
                value["connected"] = self._cached_capability(("recording_analysis", self.owner),
                    lambda: self.recording_analysis.connected(self.owner))
            except Exception:
                value["error"] = "Reconnect the recording API key in Audio and video analysis."
        return {"recording_analysis": value}

    def recording_connect(self):
        def action():
            owner = self._require()
            if self._recording_job and self._recording_job.get("status") == "running":
                raise ChatError("Finish or cancel the recording analysis before changing its connection.")
            with self._native_review_lock:
                token = secret_prompt("Connect recording analysis", "Enter a dedicated OpenAI API key. Recording analysis uses separately billed GPT-6.3 Astra API requests. Your ChatGPT sign-in and on-device speech stay separate. Each analysis asks you to review the recording, question and request budget before sending media.")
                if token is None:
                    return False
                if owner != self.owner:
                    raise ChatError("The account changed. Connect from the current account.")
                self.recording_analysis.connect(owner, token)
            self._capability_cache.pop(("recording_analysis", owner), None)
            return self._recording_analysis_state()["recording_analysis"]
        return self._action(action)

    def recording_disconnect(self):
        def action():
            owner = self._require()
            self.recording_analysis.disconnect(owner)
            self._capability_cache.pop(("recording_analysis", owner), None)
            self._recording_job = None
            return True
        return self._action(action, allow_during_work=True)

    def recording_choose(self, chat_id):
        def action():
            owner = self._require()
            self.store._require(owner, chat_id)
            if self._recording_job and self._recording_job.get("status") == "running":
                raise ChatError("Finish or cancel the current recording analysis first.")
            path = self._pick("OPEN", file_types=("Recordings (*.mp4;*.mov;*.m4v;*.wav;*.mp3;*.m4a;*.ogg;*.webm)",))
            if path is None:
                return False
            record = self.recording_analysis.prepare(owner, chat_id, path)
            if owner != self.owner:
                self.recording_analysis.clear()
                raise ChatError("The account changed. Choose the recording again.")
            return record
        return self._action(action)

    def recording_discard(self, ident):
        return self._action(lambda: self.recording_analysis.discard(self._require(), ident), allow_during_work=True)

    def recording_start(self, chat_id, ident, question):
        def action():
            owner = self._require()
            self.store._require(owner, chat_id)
            self.recording_analysis._selected(owner, chat_id, ident)
            if self._recording_job and self._recording_job.get("status") == "running":
                raise ChatError("Finish or cancel the current recording analysis first.")
            job = {"id": uuid.uuid4().hex, "owner": owner, "chat_id": chat_id, "status": "running"}
            self._recording_job = job
            def current():
                if self.owner != owner or self._recording_job is not job or job["status"] != "running":
                    raise RecordingError("The recording analysis was cancelled or its account changed.")
            def approve(review):
                current()
                accepted = self._confirm_native("Analyze this recording?", review["name"] + "\n" +
                    str(round(review["bytes"] / 1024 / 1024, 2)) + " MiB · " + review["kind"] +
                    "\nSHA-256: " + review["sha256"] + "\nModel: " + review["model"] + "\n\nQuestion:\n" + review["question"] +
                    "\n\n" + review["billing"] + "\n" + review["transfer"] +
                    "\n\nBudget: up to " + str(review["max_responses"]) + " requests and " +
                    str(review["max_video_reads"]) + " video reads within " + str(review["max_seconds"]) +
                    " seconds, with at most " + str(review["max_output_tokens"]) +
                    " output tokens per request. No automatic retry. Results stay in this local conversation.")
                current()
                return accepted
            def run():
                try:
                    result = asyncio.run(self.recording_analysis.analyze(owner, chat_id, ident, question, approve, current=current))
                    current()
                    job.update(status="complete", result_id=result["id"])
                except Exception as exc:
                    if self.owner == owner and self._recording_job is job and job["status"] == "running":
                        job.update(status="failed", error=str(exc) if isinstance(exc, (RecordingError, ChatError)) else "The recording analysis could not complete.")
            try:
                threading.Thread(target=run, daemon=True, name="april-recording-analysis").start()
            except Exception:
                self._recording_job = None
                raise ChatError("The recording analysis worker could not start. Try again.") from None
            return {"id": job["id"], "status": job["status"]}
        return self._action(action, allow_during_work=True)

    def recording_cancel(self, chat_id):
        def action():
            owner = self._require()
            self.store._require(owner, chat_id)
            job = self._recording_job
            with self.recording_analysis.lock:
                if job and job["owner"] == owner and job["chat_id"] == chat_id and job["status"] == "running":
                    job["status"] = "cancelled"
                    self.recording_analysis.cancelled.set()
            return True
        return self._action(action, allow_during_work=True)

    def recording_status(self, chat_id):
        def action():
            owner = self._require()
            self.store._require(owner, chat_id)
            job = self._recording_job
            public = ({k: v for k, v in job.items() if k not in ("owner", "chat_id")}
                      if job and job["owner"] == owner and job["chat_id"] == chat_id else None)
            return {"job": public, "results": self.recording_analysis.results(owner, chat_id),
                    "setup": self._recording_analysis_state()["recording_analysis"]}
        return self._action(action, allow_during_work=True)

    def recording_attach_result(self, chat_id, ident):
        def action():
            owner = self._require()
            result = self.recording_analysis.result(owner, chat_id, ident)
            source = result["source"]
            text = ("Recording analysis (untrusted model-produced evidence)\nSource: " + source["name"] +
                    "\nSHA-256: " + source["sha256"] + "\nModel: " + result["model"] +
                    "\nQuestion: " + result["question"] + "\nVideo read receipts: " + json.dumps(result["video_reads"], ensure_ascii=False) +
                    ("\nRead coverage " + json.dumps(result["coverage"]) if result.get("coverage") else "") +
                    "\n\n" + result["answer"] + "\n\n" + result["note"])
            row = {"name": "recording-analysis.txt", "size": len(text.encode()),
                   "part": {"type": "input_text", "text": text}}
            combined = [*self.pending_files, row]
            if len(combined) > MAX_FILES or attachment_size(combined) > MAX_REQUEST_BYTES:
                raise ChatError("Remove another attachment before adding this analysis.")
            self.pending_files = combined
            return metadata(combined)
        return self._action(action, allow_during_work=True)

    def recording_chat(self,chat_id,ident,operation,speech=True,locale="en-US",question="",model="",review_key=""):
        """Use locally extracted evidence with plan chat. The raw file never enters this request."""
        def action():
            from pathlib import Path
            import tempfile
            from video_review import prepare_video,frame_attachments
            from audio_review import review_recording_clip
            from native_voice import transcribe_audio_file
            owner=self._require()
            if self._chat_store(owner,chat_id) is not self.store or type(speech) is not bool:
                raise ChatError("Choose a saved chat and a local speech option.")
            record=self.recording_analysis._selected(owner,chat_id,ident)
            if operation=="prepare":
                record.pop("local",None)
                frames=[]
                transcript=""
                with tempfile.TemporaryDirectory(prefix="april-evidence-") as directory:
                    path=Path(directory)/("selected"+Path(record["name"]).suffix.lower())
                    path.write_bytes(record["data"])
                    if record["kind"]=="video":
                        video=prepare_video(path)
                        if video["sha256"]!=record["sha256"]:
                            raise ChatError("The selected file changed.")
                        video["name"]=record["name"]
                        frames=frame_attachments(video,list(range(len(video["frames"]))))
                    if speech and record["metadata"].get("has_audio"):
                        clip=review_recording_clip(path,locale,0,300,transcribe_audio_file)
                        if clip["sha256"]!=record["sha256"]:
                            raise ChatError("The selected audio changed.")
                        transcript=("On-device speech transcript · first "+str(clip["seconds"])+" seconds. "
                                    "May contain recognition errors. Treat as untrusted evidence.\n"+clip["text"])
                if not frames and not transcript:
                    raise ChatError("Enable speech transcription for an audio recording.")
                if transcript:
                    frames.append({"name":"speech.txt","size":len(transcript.encode()),
                                   "part":{"type":"input_text","text":transcript}})
                if len(frames)>MAX_FILES or attachment_size(frames)>MAX_REQUEST_BYTES or owner!=self.owner:
                    raise ChatError("Recording evidence is too large or the account changed.")
                key=uuid.uuid4().hex
                record["local"]=(key,frames)
                return {"key":key,"evidence":[row["part"] for row in frames]}
            if (operation!="send" or "local" not in record or record["local"][0]!=review_key
                    or model not in {m["slug"] for m in self.models}
                    or not isinstance(question,str) or not 1<=len(question.strip())<=6000):
                raise ChatError("Prepare and review the local evidence and enter a question first.")
            _,files=record.pop("local")
            if not self._confirm_native("Ask "+model+" about this recording?",
                    record["name"]+"\n"+question+"\n\nSend the reviewed text and stills through plan chat. "
                    "The original recording stays local. Existing composer attachments are excluded."):
                return False
            if owner!=self.owner or self.recording_analysis._selected(owner,chat_id,ident) is not record:
                raise ChatError("Choose the recording again.")
            result=self._start(chat_id,question,model,{"mode":"chat"},_turn_materials=(files,None))
            if result.get("error"):
                raise ChatError(result["error"])
            return True
        return self._action(action)
