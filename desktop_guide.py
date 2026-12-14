"""Noninteractive Mac annotations for one current, visible Accessibility control."""
import ctypes as ct
import math
import threading
import time

CAPTIONS = {"locate": "Look here", "inspect": "Review this", "next": "Next step"}
SECONDS = 10


def accessibility_pair(value, kind):
    # PyObjC does not wrap AXValueGetValue's polymorphic output pointer. Both
    # CGPoint and CGSize contain two CGFloats on 64-bit Intel / Apple Silicon.
    import objc
    from ApplicationServices import AXValueGetTypeID
    from CoreFoundation import CFGetTypeID
    if value is None or CFGetTypeID(value) != AXValueGetTypeID() or kind not in (1, 2):
        raise ValueError("Missing Accessibility geometry.")
    library = ct.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    read = library.AXValueGetValue
    read.restype = ct.c_ubyte
    read.argtypes = [ct.c_void_p, ct.c_uint32, ct.c_void_p]
    pair = (ct.c_double * 2)()
    if not read(objc.pyobjc_id(value), kind, ct.byref(pair)):
        raise ValueError("Unsupported Accessibility geometry.")
    return tuple(pair)


def visible_bounds(adapter, window, ref):
    """Never take a coordinate, drawing, or caption from the model."""
    ax = adapter.ax
    get = adapter._attribute
    if get(ref, "AXWindow") != window or get(window, "AXMinimized", False):
        raise ValueError("Control is outside the selected window.")
    x, y = accessibility_pair(get(ref, "AXPosition"), 1)
    w, h = accessibility_pair(get(ref, "AXSize"), 2)
    if (not all(math.isfinite(v) for v in (x, y, w, h)) or abs(x) > 65536 or abs(y) > 65536
            or not 3 <= w <= 1600 or not 3 <= h <= 900):
        raise ValueError("Invalid control size.")
    # Check z-order without inspecting or returning the covering app's data.
    root = ax.AXUIElementCreateSystemWide()
    ax.AXUIElementSetMessagingTimeout(root, .2)
    error, hit = ax.AXUIElementCopyElementAtPosition(root, x + w / 2, y + h / 2, None)
    if error or hit != ref:
        raise ValueError("Expose the control in the selected window first.")
    return x, y, w, h


def layout(box, screens):
    """Translate AX (upper-left) to AppKit (lower-left), including other displays."""
    x, y, w, h = box
    y = screens[0][1] + screens[0][3] - y - h
    for sx, sy, sw, sh in screens:
        if sx <= x and x + w <= sx + sw and sy <= y and y + h <= sy + sh:
            above = y + h + 8
            text_y = above if above + 26 <= sy + sh else y - 34
            if text_y < sy:
                break
            return ((x-4, y-4, w+8, h+8),
                    (max(sx, min(sx+sw-166, x+w/2-83)), text_y, 166, 26),
                    "↓" if text_y == above else "↑")
    raise ValueError("Move the control fully onto one display.")


class MacGuide:
    """All panels and timers are created on AppKit's main thread."""
    def __init__(self):
        self._ticket = None
        self._panels = []
        self._lock = threading.RLock()

    @property
    def visible(self):
        return bool(self._ticket)

    def clear(self, ticket=None):
        with self._lock:
            if self._ticket is None or ticket is not None and self._ticket is not ticket:
                return
            self._ticket.set()
            self._ticket = None
            panels, self._panels = self._panels, []
        if panels:
            from PyObjCTools import AppHelper
            AppHelper.callAfter(self._hide, panels)

    @staticmethod
    def _hide(panels):
        for panel in panels:
            panel.orderOut_(None)
            panel.close()

    def show(self, box, cue, check):
        from PyObjCTools import AppHelper
        self.clear()
        ticket = threading.Event()
        done = threading.Event()
        with self._lock:
            self._ticket = ticket
        deadline = time.monotonic() + SECONDS

        def present():
            panels = []
            try:
                if ticket.is_set():
                    return
                import AppKit as kit
                import Quartz  # Load PyObjC metadata for CALayer and CGColor.
                screens = [screen.frame() for screen in kit.NSScreen.screens()]
                ring, badge, arrow = layout(box, [(f.origin.x, f.origin.y, f.size.width, f.size.height)
                                                  for f in screens])
                tint = kit.NSColor.colorWithCalibratedRed_green_blue_alpha_(.1, .49, 1, 1)
                # Four thin edges leave the control itself uncovered, even for
                # system-wide Accessibility hit tests while the guide is visible.
                x, y, w, h = ring
                edges = [(x, y, w, 3), (x, y+h-3, w, 3),
                         (x, y+3, 3, h-6), (x+w-3, y+3, 3, h-6)]
                for frame in [*edges, badge]:
                    panel = kit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                        kit.NSMakeRect(*frame), kit.NSWindowStyleMaskBorderless |
                        kit.NSWindowStyleMaskNonactivatingPanel, kit.NSBackingStoreBuffered, False)
                    panels.append(panel)
                    panel.setReleasedWhenClosed_(False)
                    panel.setOpaque_(False)
                    panel.setBackgroundColor_(kit.NSColor.clearColor())
                    panel.setIgnoresMouseEvents_(True)
                    panel.setLevel_(kit.NSFloatingWindowLevel)
                    panel.setHidesOnDeactivate_(False)
                    panel.setHasShadow_(False)
                    view = panel.contentView()
                    view.setWantsLayer_(True)
                    layer = view.layer()
                    if frame != badge:
                        layer.setBackgroundColor_(tint.CGColor())
                    else:
                        layer.setCornerRadius_(8)
                        layer.setBackgroundColor_(kit.NSColor.blackColor().CGColor())
                        label = kit.NSTextField.labelWithString_(arrow+"  APRIL · "+CAPTIONS[cue])
                        label.setTextColor_(kit.NSColor.whiteColor())
                        label.setFont_(kit.NSFont.boldSystemFontOfSize_(12))
                        label.setAlignment_(kit.NSTextAlignmentCenter)
                        label.setFrame_(kit.NSMakeRect(2, 4, 162, 18))
                        view.addSubview_(label)
                with self._lock:
                    if not ticket.is_set() and time.monotonic() < deadline:
                        AppHelper.callLater(SECONDS, self.clear, ticket)
                        for panel in panels:
                            panel.orderFrontRegardless()
                        self._panels, panels = panels, []
            except Exception:
                self.clear(ticket)
            finally:
                if panels:
                    self._hide(panels)
                done.set()

        def observe():
            try:
                while not ticket.wait(.4) and time.monotonic() < deadline and check():
                    pass
            except Exception:
                # The AX target disappeared or permission was revoked.
                pass
            finally:
                self.clear(ticket)

        AppHelper.callAfter(present)
        if not done.wait(2) or ticket.is_set() or not check():
            self.clear(ticket)
            return False
        threading.Thread(target=observe, daemon=True, name="april-screen-guide").start()
        return True
