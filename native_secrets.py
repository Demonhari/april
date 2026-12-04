"""Secure native entry for optional integrations; never pass credentials via WebView."""
import threading


def secret_prompt(title, description, button="Continue"):
    from AppKit import NSAlert, NSSecureTextField, NSAlertFirstButtonReturn
    from PyObjCTools import AppHelper
    result, done = [None], threading.Event()

    def run():
        try:
            alert = NSAlert.alloc().init()
            alert.setMessageText_(title)
            alert.setInformativeText_(description)
            field = NSSecureTextField.alloc().initWithFrame_(((0, 0), (440, 24)))
            alert.setAccessoryView_(field)
            alert.addButtonWithTitle_(button)
            alert.addButtonWithTitle_("Cancel")
            alert.window().setInitialFirstResponder_(field)
            if alert.runModal() == NSAlertFirstButtonReturn:
                result[0] = str(field.stringValue())
            field.setStringValue_("")
        finally:
            done.set()
    if threading.current_thread() is threading.main_thread():
        run()
    else:
        AppHelper.callAfter(run)
        done.wait()
    return result[0]
