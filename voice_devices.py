"""Explicit macOS Sound selection. Never change the route when a device connects."""
import ctypes as ct
import hashlib
import sys

_UInt = ct.c_uint32
_SYSTEM = 1
_DIRECTIONS = {"input": (b"inpt", b"dIn "), "output": (b"outp", b"dOut")}


def address(selector, scope=b"glob"):
    return (_UInt * 3)(int.from_bytes(selector, "big"), int.from_bytes(scope, "big"), 0)


class Sound:
    def __init__(self):
        if sys.platform != "darwin":
            raise OSError("macOS only")
        self.core = ct.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        self.cf = ct.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self.cf.CFStringGetCString.argtypes = [ct.c_void_p, ct.c_char_p, ct.c_long, _UInt]
        self.cf.CFRelease.argtypes = [ct.c_void_p]
        self.cf.CFRelease.restype = None

    def size(self, device, prop):
        size = _UInt()
        if self.core.AudioObjectGetPropertyDataSize(device, prop, 0, None, ct.byref(size)):
            return 0
        return size.value

    def read(self, device, prop, result):
        size = _UInt(ct.sizeof(result))
        if (self.core.AudioObjectGetPropertyData(device, prop, 0, None, ct.byref(size), ct.byref(result))
                or size.value != ct.sizeof(result)):
            raise OSError("Could not read audio route.")
        return result

    def name(self, device):
        value = self.read(device, address(b"lnam"), ct.c_void_p())
        if not value.value:
            return ""
        try:
            text = ct.create_string_buffer(1024)
            if self.cf.CFStringGetCString(value, text, len(text), 0x08000100):
                return " ".join(text.value.decode("utf-8").split())[:160]
            return ""
        finally:
            self.cf.CFRelease(value)

    def devices(self, direction):
        scope, selector = _DIRECTIONS[direction]
        prop = address(b"dev#")
        count = self.size(_SYSTEM, prop) // 4
        if not 0 < count <= 256:
            return []
        current = self.read(_SYSTEM, address(selector), _UInt()).value
        rows = []
        for device in self.read(_SYSTEM, prop, (_UInt * count)()):
            if not device or not self.size(device, address(b"stm#", scope)):
                continue
            try:
                name = self.name(device)
            except (OSError, ValueError):
                continue
            if name:
                token = hashlib.sha256(f"{direction}/{device}/{name}".encode()).hexdigest()
                rows.append((device, {"name": name, "token": token, "selected": current == device}))
        return rows

    def select(self, direction, choice):
        if choice not in self.devices(direction):
            raise OSError("Audio devices changed.")
        prop = address(_DIRECTIONS[direction][1])
        value = _UInt(choice[0])
        if self.core.AudioObjectSetPropertyData(_SYSTEM, prop, 0, None, 4, ct.byref(value)):
            raise OSError("Could not set audio route.")


def inventory():
    try:
        sound = Sound()
        return {direction: [row for _, row in sound.devices(direction)] for direction in _DIRECTIONS}
    except (OSError, AttributeError):
        return {}


def choose(direction, token, confirm):
    if direction not in ("input", "output") or not isinstance(token, str):
        raise ValueError()
    sound = Sound()
    choice = next((item for item in sound.devices(direction) if item[1]["token"] == token), None)
    if not choice:
        raise ValueError()
    if not choice[1]["selected"] and confirm("Change Mac sound " + direction + "?",
            "Use “" + choice[1]["name"] + "” as the default " + direction + " for all apps on this Mac?"):
        sound.select(direction, choice)
    return inventory()
