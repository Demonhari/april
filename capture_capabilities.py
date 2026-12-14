"""Native capture grants are local, time limited and tied to one open conversation."""
import platform
import re
import sys
import threading
import time
import uuid

from chat import ChatError
from mac_live_capture import MacCapture
from media import visual_feedback


class Capture:
    def __init__(self,owner,chat,mode,question,session=None,clock=time.monotonic):
        self.id=uuid.uuid4().hex
        self.owner,self.chat,self.mode,self.question,self.session=owner,chat,mode,question,session
        self.clock=clock
        self.lock=threading.RLock()
        self.fragments={}
        self.frame=None
        self.sent=0
        self.error=""
        self.closed=False
        self.source=None
        self.started=self.last=self.next_frame=clock()

    def phrase(self,label,epoch,text):
        with self.lock:
            if not self.closed and not self.error:
                key=(label,epoch)
                previous=self.fragments.get(key)
                self.fragments[key]=(previous[0] if previous else int(self.clock()-self.started),text[:6000])
                if sum(len(t) for _,t in self.fragments.values())>64000:
                    self.error="Transcript limit reached. Review the captured portion."

    def sample(self,data):
        with self.lock:
            if not self.closed:
                self.frame=(self.clock(),data)

    def failed(self):
        self.error="Capture interrupted. Check device access and start again."

    def expired(self):
        return (self.closed or self.error or self.clock()-self.last>8 or
                self.clock()-self.started>=(3600 if self.mode=="meeting" else 120) or self.sent>=12)

    def stop(self):
        with self.lock:
            if self.closed:
                return
            self.closed=True
            self.frame=None
        if self.source:
            try:
                self.source.close()
            except Exception:
                self.error="Device shutdown was interrupted. Check Mac recording indicators."

    def watch(self):
        while not self.expired():
            time.sleep(.5)
        self.stop()

    def poll(self):
        if self.expired():
            self.stop()
        with self.lock:
            self.last=self.clock()
            if self.frame and self.last>=self.next_frame and not self.closed and self.session:
                status=self.session.status()
                if (status.get("state")=="listening" and not status.get("manual_input_ms")
                        and not status.get("muted") and self.last-self.frame[0]<2):
                    try:
                        self.session.submit_visual([{"type":"input_image","image_url":visual_feedback(self.frame[1])}],self.question)
                        self.sent+=1
                        self.next_frame=self.last+10
                    except Exception:
                        self.failed()
                    finally:
                        self.frame=None
            text="\n".join(f"[{at//60:02d}:{at%60:02d}] {key[0]}: {value}"
                           for key,(at,value) in self.fragments.items() if value)
            return {"id":self.id,"mode":self.mode,"transcript":text,"sent":self.sent,
                    "active":not self.closed,"seconds":int(self.last-self.started),"error":self.error}


class CaptureMixin:
    def _discard_capture(self):
        value=getattr(self,"_live_capture",None)
        self._live_capture=None
        if value:
            value.stop()

    def begin_capture(self,chat_id,mode,locale,question=""):
        def action():
            owner=self._require()
            if (mode not in ("screen","camera","meeting") or not isinstance(locale,str)
                    or not re.fullmatch(r"[a-zA-Z]{2,3}(?:[-_][a-zA-Z0-9]{2,8}){0,3}",locale)
                    or self._chat_store(owner,chat_id) is not self.store):
                raise ChatError("Choose a supported language and an ordinary saved conversation.")
            if sys.platform!="darwin" or int(platform.mac_ver()[0].split(".")[0])<15:
                raise ChatError("Live capture requires macOS 15 or later.")
            if getattr(self,"_live_capture",None) and not self._live_capture.closed:
                raise ChatError("Stop your existing capture first.")
            session=None
            if mode=="meeting":
                if self._voice_context or self._realtime_active() or self._dictation.active():
                    raise ChatError("End other voice input before starting meeting notes.")
                notice=("Confirm everyone has agreed to recording. Capture the microphone and system audio on this Mac "
                        "for up to one hour. Speech recognition stays on device. Audio is discarded. "
                        "Review the transcript before saving it or sending it to the model. Keep Voice open.")
            else:
                session=self._realtime_voice
                if (not session or session.owner!=owner or getattr(session,"chat_id",None)!=chat_id
                        or not session.status()["active"] or not hasattr(session,"submit_visual")):
                    raise ChatError("Start a linked real-time voice session for this chat first.")
                if not isinstance(question,str) or not 1<=len(question.strip())<=1000:
                    raise ChatError("Enter a short question for the shared frames.")
                source="entire main display, including open messages" if mode=="screen" else "default camera"
                notice=(f"Share your {source} with this billed voice session for up to two minutes. "
                        "Up to 12 frames will be sent automatically, at least 10 seconds apart when listening. "
                        "Sensitive information may be visible. Close Voice or choose Stop to end sharing.\n\n"+question)
            if not self._confirm_native("Start "+mode+" capture?",notice):
                return False
            if self.owner!=owner or session and session is not self._realtime_voice:
                raise ChatError("The audio session or account changed.")
            value=Capture(owner,chat_id,mode,question,session)
            value.source=MacCapture(mode,locale,value.phrase,value.sample,value.failed)
            try:
                value.source.start()
            except ChatError:
                value.stop()
                raise
            except Exception:
                value.stop()
                raise ChatError("Could not open native capture. Check macOS permissions, installed frameworks and devices.") from None
            value.started=value.last=value.next_frame=time.monotonic()
            self._live_capture=value
            threading.Thread(target=value.watch,daemon=True).start()
            return value.poll()
        return self._action(action)

    def capture_progress(self,chat_id,ident,stop=False):
        # A stop must still work during an exclusive operation.
        with self.guard:
            value=getattr(self,"_live_capture",None)
            if not value or value.owner!=self.owner or value.id!=ident or value.chat!=chat_id or type(stop) is not bool:
                return {"error":"Capture is no longer available."}
            if stop or value.session and (self._realtime_voice is not value.session or not value.session.status()["active"]):
                value.stop()
            try:
                self.store._require(self._require(),chat_id)
                result=value.poll()
                if not result["active"]:
                    self._discard_capture()
                return {"value":result}
            except Exception:
                self._discard_capture()
                return {"error":"Capture stopped. Review device permissions."}
