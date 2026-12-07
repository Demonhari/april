"""Bound completed-message rendering to avoid repeated work during UI polling."""
from collections import OrderedDict
import hashlib
import threading


class MessageRenderCache:
    def __init__(self,max_entries=80,max_bytes=4*1024*1024):
        self.max_entries=max_entries
        self.max_bytes=max_bytes
        self.entries=OrderedDict()
        self.bytes=0
        self._lock=threading.RLock()
        self._epoch=0

    def clear(self):
        with self._lock:
            self.entries.clear()
            self.bytes=0
            self._epoch+=1

    def render(self,owner,chat_id,row,renderer):
        text=row.get("body","")
        if row.get("status")!="complete" or len(text)>500000:
            return renderer(text)
        key=(owner,chat_id,row.get("id"))
        digest=hashlib.sha256(text.encode("utf-8",errors="replace")).hexdigest()
        with self._lock:
            epoch=self._epoch
            previous=self.entries.pop(key,None)
            if previous is not None:
                self.bytes-=previous[2]
                if previous[0]==digest:
                    self.entries[key]=previous
                    self.bytes+=previous[2]
                    return previous[1]
        html=renderer(text)
        size=len(html.encode("utf-8"))
        with self._lock:
            # Rendering outside the lock keeps other completed cache hits
            # responsive. A sign-out/clear invalidates in-flight insertions.
            if epoch!=self._epoch:
                return html
            if size<=self.max_bytes:
                previous=self.entries.pop(key,None)
                if previous is not None:
                    self.bytes-=previous[2]
                self.entries[key]=(digest,html,size)
                self.bytes+=size
                while len(self.entries)>self.max_entries or self.bytes>self.max_bytes:
                    _,removed=self.entries.popitem(last=False)
                    self.bytes-=removed[2]
        return html
