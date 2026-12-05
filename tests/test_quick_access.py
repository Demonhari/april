"""Native shortcut lease revocation and Carbon event routing without macOS."""
import ctypes
import sys
import threading
import types
import unittest
from unittest.mock import patch

from quick_access import CarbonShortcut, _HotKeyID


class Function:
    def __init__(self, action): self.action = action
    def __call__(self, *args): return self.action(*args)


class Carbon:
    def __init__(self):
        self.signature = int.from_bytes(b"Aprl", "big")
        self.ident = 1
        self.parameter_error = 0
        self.type_code = int.from_bytes(b"hkid", "big")
        self.registered = 0
        self.removed = 0
        self.GetApplicationEventTarget = Function(lambda: 1)
        self.InstallEventHandler = Function(self.install)
        self.RegisterEventHotKey = Function(self.register)
        self.UnregisterEventHotKey = Function(lambda _: 0)
        self.RemoveEventHandler = Function(self.remove)
        self.GetEventParameter = Function(self.parameter)

    def install(self, target, callback, count, event, data, output):
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.c_void_p(11)
        return 0

    def register(self, key, modifiers, ident, target, options, output):
        self.registered += 1
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.c_void_p(12)
        return 0

    def remove(self, _):
        self.removed += 1
        return 0

    def parameter(self, event, name, kind, actual_type, size, actual_size, output):
        ctypes.cast(actual_type, ctypes.POINTER(ctypes.c_uint32))[0] = self.type_code
        ctypes.cast(actual_size, ctypes.POINTER(ctypes.c_ulong))[0] = ctypes.sizeof(_HotKeyID)
        ident = ctypes.cast(output, ctypes.POINTER(_HotKeyID)).contents
        ident.signature, ident.id = self.signature, self.ident
        return self.parameter_error


class ShortcutTests(unittest.TestCase):
    def test_disable_revokes_queued_registration_before_handles_exist(self):
        queued, submitted, result = [], threading.Event(), {}
        def schedule(function): queued.append(function); submitted.set()
        objc = types.SimpleNamespace(AppHelper=types.SimpleNamespace(callAfter=schedule))
        carbon = Carbon(); shortcut = CarbonShortcut(lambda: None)
        with patch("quick_access.sys.platform", "darwin"), patch.dict(sys.modules, {"PyObjCTools": objc}), patch("quick_access.ctypes.CDLL", return_value=carbon):
            worker = threading.Thread(target=lambda: result.update(value=shortcut.enable()))
            worker.start()
            self.assertTrue(submitted.wait(1))
            self.assertFalse(shortcut.enabled)
            self.assertTrue(shortcut.disable())
            queued.pop()()
            worker.join(1)
            self.assertFalse(worker.is_alive())
            self.assertFalse(result["value"])
            self.assertEqual(carbon.registered, 0)
            self.assertFalse(shortcut.enabled)

    def test_only_own_hotkey_id_routes_and_queued_invocation_is_revocable(self):
        calls, queued = [], []
        carbon = Carbon(); shortcut = CarbonShortcut(lambda: calls.append("opened"))
        class Worker:
            def __init__(self, target, daemon): self.target = target
            def start(self): queued.append(self.target)
        with patch("quick_access.sys.platform", "darwin"), patch("quick_access.ctypes.CDLL", return_value=carbon):
            self.assertTrue(shortcut.enable())
            callback = shortcut.callback
            with patch("quick_access.threading.Thread", Worker):
                carbon.signature = int.from_bytes(b"else", "big")
                self.assertEqual(callback(None, 1, None), -9874)
                carbon.signature = int.from_bytes(b"Aprl", "big"); carbon.ident = 2
                self.assertEqual(callback(None, 1, None), -9874)
                carbon.ident = 1; carbon.parameter_error = 1
                self.assertEqual(callback(None, 1, None), -9874)
                carbon.parameter_error = 0
                self.assertEqual(callback(None, 1, None), 0)
                self.assertEqual(len(queued), 1)
                queued.pop()()
                self.assertEqual(calls, ["opened"])
                callback(None, 1, None)
                self.assertEqual(len(queued), 1)
            shortcut.disable()
            queued.pop()()
            self.assertEqual(calls, ["opened"])
            self.assertFalse(shortcut.enabled)
            self.assertEqual(carbon.removed, 1)


if __name__ == "__main__": unittest.main()
