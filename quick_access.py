"""Opt-in macOS global Option-Space shortcut without keyboard monitoring.

Carbon registers one fixed hotkey. It does not observe typed text, read the
clipboard, or request Accessibility access. Native calls run on the app thread.
"""
import ctypes
import sys
import threading


class QuickAccessError(RuntimeError):
    pass


class _HotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class _EventType(ctypes.Structure):
    _fields_ = [("event_class", ctypes.c_uint32), ("kind", ctypes.c_uint32)]


class CarbonShortcut:
    def __init__(self, invoke):
        self.invoke = invoke
        self.library = None
        self.hotkey = ctypes.c_void_p()
        self.handler = ctypes.c_void_p()
        self.callback = None
        self.generation = 0
        self.lock = threading.RLock()

    @property
    def enabled(self):
        return bool(self.hotkey.value)

    def _main(self, function):
        if sys.platform != "darwin":
            raise QuickAccessError("The global shortcut is available on macOS.")
        with self.lock:
            self.generation += 1
            generation = self.generation
            if threading.current_thread() is threading.main_thread():
                return function()
        from PyObjCTools import AppHelper
        done = threading.Event()
        values = {}
        def run():
            try:
                with self.lock:
                    if generation != self.generation:
                        values["value"] = False
                        return
                    values["value"] = function()
            except Exception as exc:
                values["error"] = exc
            finally:
                done.set()
        AppHelper.callAfter(run)
        if not done.wait(5):
            with self.lock:
                if generation == self.generation:
                    self.generation += 1
            raise QuickAccessError("The app did not respond to shortcut setup. Try again.")
        if "error" in values:
            raise values["error"]
        return values.get("value")

    def enable(self):
        def register():
            if self.enabled:
                return True
            try:
                lib = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
                callback_type = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
                lib.GetApplicationEventTarget.restype = ctypes.c_void_p
                lib.InstallEventHandler.argtypes = [ctypes.c_void_p, callback_type, ctypes.c_uint32,
                                                    ctypes.POINTER(_EventType), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
                lib.InstallEventHandler.restype = ctypes.c_int32
                lib.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, _HotKeyID,
                                                   ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
                lib.RegisterEventHotKey.restype = ctypes.c_int32
                lib.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
                lib.RemoveEventHandler.argtypes = [ctypes.c_void_p]
                # ByteCount is unsigned long in Apple's MacTypes.h (pointer
                # sized on supported 64-bit Macs), not an unsigned int.
                lib.GetEventParameter.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                    ctypes.POINTER(ctypes.c_uint32), ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]
                lib.GetEventParameter.restype = ctypes.c_int32
                self.library = lib
                def pressed(_next, _event, _data):
                    try:
                        ident = _HotKeyID()
                        actual_type, actual_size = ctypes.c_uint32(), ctypes.c_ulong()
                        kind = int.from_bytes(b"hkid", "big")  # typeEventHotKeyID
                        status = lib.GetEventParameter(_event, int.from_bytes(b"----", "big"), kind,
                            ctypes.byref(actual_type), ctypes.sizeof(ident), ctypes.byref(actual_size), ctypes.byref(ident))
                        if (status or actual_type.value != kind or actual_size.value != ctypes.sizeof(ident)
                                or ident.signature != int.from_bytes(b"Aprl", "big") or ident.id != 1):
                            return -9874  # eventNotHandledErr: let other handlers see their own shortcuts.
                        with self.lock:
                            generation = self.generation
                            active = self.enabled
                        if active:
                            # pywebview evaluates JavaScript by waiting for a
                            # Cocoa callback; never wait from the Cocoa thread.
                            def invoke_current():
                                with self.lock:
                                    if generation != self.generation or not self.enabled:
                                        return
                                self.invoke()
                            threading.Thread(target=invoke_current, daemon=True).start()
                    except Exception:
                        pass
                    return 0
                self.callback = callback_type(pressed)
                event = _EventType(int.from_bytes(b"keyb", "big"), 6)  # kEventHotKeyReleased
                target = lib.GetApplicationEventTarget()
                if lib.InstallEventHandler(target, self.callback, 1, ctypes.byref(event), None, ctypes.byref(self.handler)):
                    raise QuickAccessError("macOS could not install the APRIL shortcut.")
                # Physical Space key, Option modifier. No global key listener.
                if lib.RegisterEventHotKey(49, 1 << 11, _HotKeyID(int.from_bytes(b"Aprl", "big"), 1), target, 0, ctypes.byref(self.hotkey)):
                    raise QuickAccessError("Option-Space is already in use or unavailable. Use Command-K inside APRIL.")
                return True
            except QuickAccessError:
                self._remove()
                raise
            except Exception:
                self._remove()
                raise QuickAccessError("This macOS version could not register the global shortcut. Command-K remains available inside APRIL.") from None
        return self._main(register)

    def _remove(self):
        if self.library:
            if self.hotkey.value:
                self.library.UnregisterEventHotKey(self.hotkey)
            if self.handler.value:
                self.library.RemoveEventHandler(self.handler)
        self.hotkey = ctypes.c_void_p()
        self.handler = ctypes.c_void_p()
        self.callback = None

    def disable(self):
        # Revocation also cancels a registration already queued on Cocoa; it
        # must happen even before that registration has created native handles.
        with self.lock:
            self.generation += 1
            if not self.enabled and not self.handler.value:
                return True
        return self._main(lambda: (self._remove(), True)[1])
