# Reviewed website dialogs

The isolated browser preserves JavaScript dialogs and returns a bounded dialog
observation when one blocks an action. Old control and screenshot IDs are
invalidated. The initiating interaction can already have affected the website,
so its outcome remains uncertain and it is never automatically replayed.

For an ordinary alert, confirmation or before-unload dialog, the model may
propose `browser.respond_to_dialog` using the current dialog ID and an explicit
accept/dismiss boolean. APRIL shows the owner a separate native review containing
the exact website message, dialog type and decision. It then rechecks the
account, tab, URL, frame origins, dialog identity and two-minute lifetime before
consuming that one-use decision. A successful dialog acknowledgement records
only that decision; fresh page evidence is still needed to assess the original
website action.

Prompt input, sensitive messages, messages above 2,000 characters, formatting
controls that prevent an exact native review, expired dialogs and unreviewed
frame origins require `browser.handoff`. Prompt message/default fields and
unreviewed frame messages are not read for the model. During handoff, browser
tools and dialog inspection remain paused. The owner completes the visible
step and chooses Resume browser in APRIL; the native resumption review asks
them to finish or close dialogs first. No password or one-time code entry is
automated.

Declining the native decision leaves the website dialog for the owner. The same
decision ID cannot automatically ask again. If accepting or dismissing times out,
the decision is consumed and the outcome is uncertain. APRIL does not undo or
retry the action.

## Validation

```sh
.venv-chat/bin/python -m unittest tests.test_browser_dialogs tests.test_browser_recovery tests.test_browser_handoff tests.test_browser_security
APRIL_REQUIRE_UI_BROWSER=1 .venv-chat/bin/python -m unittest tests.test_browser_dialogs
```

The integration fixture serves its HTML directly through Playwright routing,
opens a real Chromium confirmation, and verifies that the original click runs
once after a separate dialog review. It uses no website account or network
request. Required CI mode fails if Chromium cannot launch; an ordinary local
test run reports that environment limitation as a skip.

macOS acceptance should exercise accept, dismiss, decline, owner-handled prompt,
expiry during native review, a second dialog after the first, closing the tab,
account/session revocation and recovery after an uncertain initiating action.
Verify native dialog visibility and handoff behavior in the packaged app.
