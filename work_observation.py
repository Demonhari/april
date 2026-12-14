"""Local coarse history and opt-in Accessibility sampling. Optional window titles exclude field values."""
from collections import Counter
import ctypes as ct
import sys
import time


def microphone_in_use():
    """Whether the default Core Audio input device is running, not who owns it."""
    if sys.platform != "darwin":
        return None
    try:
        get = ct.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio").AudioObjectGetPropertyData
        def read(device,selector):
            prop = (ct.c_uint32*3)(int.from_bytes(selector,"big"),int.from_bytes(b"glob","big"),0)
            size = ct.c_uint32(4)
            result = ct.c_uint32()
            if get(device,prop,0,None,ct.byref(size),ct.byref(result)) or size.value!=4:
                raise ValueError()
            return result.value
        return bool(read(read(1,b"dIn "),b"goin"))
    except Exception:
        return None


def summary(rows):
    switches = Counter(row["step"][10:] for row in rows if row["step"].startswith("Switch to "))
    apps = ", ".join(f"{app} ({count})" for app,count in switches.most_common(6))
    return (f"{len(rows)} recorded steps in {len(set(r['session'] for r in rows))} sessions. "
            f"Most visited apps by switch count · {apps or 'none yet'}")


def remember_flow(store,owner,state):
    # Only names already approved in the native prompt enter memory. Never
    # include freeform notes, control labels or document contents.
    apps = state["path"]
    if len(apps)<3:
        return
    store.memory_save(owner,"observed workflow "+state["session"],
        "Observed app sequence on this Mac · "+" → ".join(apps[-15:]),
        policy={"scope_project":"","pinned":False,"expires_at":time.time()+7*86400})


_ALLOWED = {"com.apple.dt.Xcode","com.apple.finder","com.apple.TextEdit","com.apple.iWork.Keynote",
            "com.apple.iWork.Pages","com.apple.iWork.Numbers","com.microsoft.VSCode","com.apple.Preview"}
_ROLES = {"AXButton","AXMenuItem","AXCheckBox","AXRadioButton","AXPopUpButton","AXDisclosureTriangle"}
_LABELS = {"new","open","close","save","done","next","back","add","remove","cancel","build","run",
           "test","stop","share","export","import","copy","paste","edit","view","find","replace",
           "duplicate","undo","redo","show navigator","hide navigator","play","pause","zoom"}


def describe_button(adapter,ref):
    role = adapter._attribute(ref,"AXRole","")
    if (role not in _ROLES or adapter._attribute(ref,"AXProtectedContent",False)
            or adapter._attribute(ref,"AXSubrole")=="AXSecureTextField"):
        return ""
    name = str(adapter._attribute(ref,"AXTitle","")).strip()
    return role[2:]+(" “"+name.casefold()+"”" if name.casefold() in _LABELS else "")


def sample_clicks(bridge,state):
    """Infer likely clicks, using event counts only. No key or pointer history."""
    try:
        import Quartz as q
        from desktop_tools import AppleAccessibility
        adapter=AppleAccessibility()
        if not adapter.trusted():
            return
        count=lambda:q.CGEventSourceCounterForEventType(q.kCGEventSourceStateCombinedSessionState,q.kCGEventLeftMouseDown)
        last=count()
        state["sampling"]=True
        while time.monotonic()<min(state["until"],state["beat"]+30):
            time.sleep(.16)
            if getattr(bridge,"_activity",None) is not state:
                break
            now=count()
            if last==now:
                continue
            last=now
            app=adapter.appkit.NSWorkspace.sharedWorkspace().frontmostApplication()
            name=str(app.localizedName())
            if name not in state["apps"] or str(app.bundleIdentifier()) not in _ALLOWED:
                continue
            pid=int(app.processIdentifier())
            pos=q.CGEventGetLocation(q.CGEventCreate(None))
            root=adapter.ax.AXUIElementCreateApplication(pid)
            adapter.ax.AXUIElementSetMessagingTimeout(root,.3)
            error,ref=adapter.ax.AXUIElementCopyElementAtPosition(root,pos.x,pos.y,None)
            if error or not adapter.belongs(ref,{"pid":pid}):
                continue
            label=describe_button(adapter,ref)
            with bridge.guard:
                if bridge._activity is not state or bridge.owner!=state["owner"]:
                    break
                if label:
                    bridge._activity_event(state["owner"],state["chat"],"Possible click on "+label+" in "+name+" · verify target")
    except Exception:
        return
    finally:
        state["sampling"]=False


def window_context(name, adapter=None, labels=False):
    """Opt-in editor title and visible labels only. Never read the value of a field."""
    from desktop_tools import AppleAccessibility, _sensitive
    try:
        adapter = adapter or AppleAccessibility()
        if not adapter.trusted():
            return ""
        app=adapter.appkit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if str(app.localizedName())!=name or str(app.bundleIdentifier()) not in _ALLOWED:
            return ""
        pid=int(app.processIdentifier())
        root=adapter.ax.AXUIElementCreateApplication(pid)
        adapter.ax.AXUIElementSetMessagingTimeout(root,.2)
        ref=adapter._attribute(root,"AXFocusedWindow")
        if ref is None or not adapter.belongs(ref,{"pid":pid}):
            return ""
        read=lambda key:adapter._attribute(ref,key)
        if read("AXRole")!="AXWindow" or read("AXSubrole")!="AXStandardWindow" or read("AXProtectedContent"):
            return ""
        title=read("AXTitle")
        if not isinstance(title,str) or not title.isprintable() or _sensitive({"label":title}):
            return ""
        if any(marker in title.lower() for marker in ("://","@","private","incognito",".env","keychain","credential")):
            return ""
        result=title.strip()[:160]
        if labels:
            # Only inspect explicitly visible direct children. Do not descend
            # through arbitrary AX trees or collect edit fields and typed text.
            excerpts=[]
            deadline=time.monotonic()+.25
            for node in (read("AXVisibleChildren") or [])[:12]:
                if len(excerpts)>=3 or time.monotonic()>=deadline:
                    break
                if not adapter.belongs(node,{"pid":pid}):
                    continue
                if adapter._attribute(node,"AXRole") not in ("AXStaticText","AXHeading"):
                    continue
                if adapter._attribute(node,"AXProtectedContent"):
                    continue
                label=adapter._attribute(node,"AXTitle")
                if not isinstance(label,str) or not label.isprintable() or _sensitive({"label":label}):
                    continue
                if not 1<=len(label.strip())<=60 or any(x in label.lower() for x in
                        ("@","private","secret","://","token","login","credential","password")):
                    continue
                if label!=title and label not in excerpts:
                    excerpts.append(label.strip())
            if excerpts:
                result+=" · "+" · ".join(excerpts)
        return result[:280]
    except Exception:
        return ""
