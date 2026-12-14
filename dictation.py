"""One explicitly started on-device dictation session; never calls inference."""
import threading
import time
import uuid

from continuous_dictation import MAX_SECONDS
from native_voice import VoiceSession, VoiceError


class Dictation:
    def __init__(self, factory=VoiceSession):
        self._lock=threading.RLock()
        self._current=None
        self._factory=factory

    def active(self):
        with self._lock:
            return self._current is not None

    def status(self, owner):
        with self._lock:
            row=self._current
            if not row or row["owner"]!=owner:
                return {"active":False}
            status=row["session"].status()
            return {"active":True,"id":row["id"],"chat_id":row["chat_id"],
                    "state":"holding" if row["interrupted"] else status["state"],
                    "locale":status["locale"],"text":row["final"] or row["interrupted"] or status["text"],
                    "continuous":row["continuous"], "limit_seconds":MAX_SECONDS if row["continuous"] else 50,
                    "elapsed_seconds":int((row["stopped"] or time.monotonic()) - row["started"]),
                    "ready":bool(row["final"]),"error":row["error"],
                    "completion_reason":status.get("completion_reason")}

    def start(self,owner,chat_id,locale,*,silence=1.6,initial_timeout=12,continuous=False):
        with self._lock:
            if self._current is not None:
                raise VoiceError("Finish or discard the current dictation.")
            ident=uuid.uuid4().hex
            row={"owner":owner,"chat_id":chat_id,"id":ident,"final":"","error":"",
                 "continuous":continuous,"last":"","interrupted":"","started":time.monotonic(),"stopped":None}
            def progress(status):
                with self._lock:
                    if self._current is row:
                        if status["text"]:
                            row["last"]=status["text"]
                        if status["state"] in {"idle","holding"} and row["stopped"] is None:
                            row["stopped"]=time.monotonic()
                        if status["state"]=="authorizing":
                            row["waiting"]=True
                        if status["state"]=="listening" and row.pop("waiting",False):
                            row["started"]=time.monotonic()
            def completed(text):
                with self._lock:
                    if self._current is row:
                        row["final"]=text
            def failed(message):
                with self._lock:
                    if self._current is row:
                        row["error"]=message
                        if continuous and row["last"]:
                            row["interrupted"]=row["last"]
                            row["error"]+=" The draft is incomplete. Finish to review it or discard it."
            session=self._factory(on_final=completed,on_error=failed,on_update=progress,continuous=continuous,
                                  on_empty=lambda:failed("No speech was recognized."),
                                  endpointing="manual",silence_seconds=silence,initial_timeout=initial_timeout)
            row["session"]=session
            self._current=row
            try:
                session.start(locale)
            except Exception:
                self._current=None
                session.stop()
                raise
            return self.status(owner)

    def _require(self,owner,ident):
        row=self._current
        if not row or row["owner"]!=owner or row["id"]!=ident:
            raise VoiceError("This dictation is no longer active.")
        return row

    def finish(self,owner,ident):
        with self._lock:
            row=self._require(owner,ident)
            if row["interrupted"]:
                row["final"],row["interrupted"]=row["interrupted"],""
                row["error"]="Incomplete transcript. Check the text before using it."
            else:
                row["session"].finish_utterance()
            return self.status(owner)

    def take(self,owner,ident,chat_id):
        with self._lock:
            row=self._require(owner,ident)
            if row["chat_id"]!=chat_id or not row["final"]:
                raise VoiceError("Review a finished transcript in its original composer.")
            value={"text":row["final"],"locale":row["session"].status()["locale"]}
            self._current=None
            row["final"]=row["last"]=row["interrupted"]=""
            row["session"].stop()
            return value

    def cancel(self,owner=None,ident=None):
        with self._lock:
            row=self._current
            if not row or (owner is not None and (owner!=row["owner"] or ident!=row["id"])):
                return False
            self._current=None
            row["final"]=row["last"]=row["interrupted"]=""
            row["session"].stop()
            return True
