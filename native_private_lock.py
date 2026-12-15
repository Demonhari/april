"""Native application/session/sleep notifications for private-chat relocking."""
import sys
import threading


class PrivateLockObservers:
    def __init__(self, callback):
        self.tokens = []
        self.available = False
        if sys.platform != "darwin":
            return
        from AppKit import (NSApplicationDidResignActiveNotification, NSWorkspace,
                            NSWorkspaceWillSleepNotification, NSWorkspaceSessionDidResignActiveNotification)
        from Foundation import NSDistributedNotificationCenter, NSNotificationCenter

        def relock(notification):
            # Do not block the Cocoa event loop behind an active bridge/native
            # dialog. The lease also expires independently of these events.
            reason = ("application inactive" if notification.name() == NSApplicationDidResignActiveNotification
                      else "session inactive")
            threading.Thread(target=callback, args=(reason,), daemon=True).start()

        registrations = (
            (NSNotificationCenter.defaultCenter(), NSApplicationDidResignActiveNotification),
            (NSWorkspace.sharedWorkspace().notificationCenter(), NSWorkspaceWillSleepNotification),
            (NSWorkspace.sharedWorkspace().notificationCenter(), NSWorkspaceSessionDidResignActiveNotification),
            (NSDistributedNotificationCenter.defaultCenter(), "com.apple.screenIsLocked"),
        )
        try:
            for center, name in registrations:
                token = center.addObserverForName_object_queue_usingBlock_(name, None, None, relock)
                self.tokens.append((center, token))
            self.available = True
        except Exception:
            self.close()
            raise

    def close(self):
        for center, token in self.tokens:
            center.removeObserver_(token)
        self.tokens = []
        self.available = False
