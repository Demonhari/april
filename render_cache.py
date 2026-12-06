"""Bound completed-message rendering to avoid repeated work during UI polling."""
from collections import OrderedDict
import hashlib


class MessageRenderCache:
    def __init__(self,max_entries=80,max_bytes=4*1024*1024):
        self.max_entries=max_entries
        self.max_bytes=max_bytes
        self.entries=OrderedDict()
        self.bytes=0

    def clear(self):
        self.entries.clear()
        self.bytes=0

    def render(self,owner,chat_id,row,renderer):
        text=row.get("body","")
        if row.get("status")!="complete" or len(text)>500000:
            return renderer(text)
        key=(owner,chat_id,row.get("id"))
        digest=hashlib.sha256(text.encode("utf-8",errors="replace")).hexdigest()
        previous=self.entries.pop(key,None)
        if previous is not None:
            self.bytes-=previous[2]
            if previous[0]==digest:
                self.entries[key]=previous
                self.bytes+=previous[2]
                return previous[1]
        html=renderer(text)
        size=len(html.encode("utf-8"))
        if size<=self.max_bytes:
            self.entries[key]=(digest,html,size)
            self.bytes+=size
            while len(self.entries)>self.max_entries or self.bytes>self.max_bytes:
                _,removed=self.entries.popitem(last=False)
                self.bytes-=removed[2]
        return html
