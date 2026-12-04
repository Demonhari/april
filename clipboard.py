"""Native, write-only macOS clipboard for explicit UI copy actions."""
import threading

MAX_COPY_CHARS = 1_000_000

def _native_write(text):
    from AppKit import NSPasteboard, NSPasteboardTypeString
    from PyObjCTools import AppHelper

    def write():
        board = NSPasteboard.generalPasteboard()
        board.clearContents()
        return bool(board.setString_forType_(text, NSPasteboardTypeString))

    if threading.current_thread() is threading.main_thread():
        return write()
    done = threading.Event()
    result = [False]
    def on_main():
        try:
            result[0] = write()
        except Exception:
            result[0] = False
        finally:
            done.set()
    AppHelper.callAfter(on_main)
    return done.wait(5) and result[0]

def copy_text(text, writer=None):
    if not isinstance(text, str) or not text or len(text) > MAX_COPY_CHARS or "\x00" in text:
        return {"error": "There is no valid text to copy."}
    try:
        if (writer or _native_write)(text):
            return {"value": True}
    except Exception:
        pass
    return {"error": "Could not copy to the macOS clipboard."}
