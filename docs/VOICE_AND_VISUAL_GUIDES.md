# Longer dictation and on-screen guidance

## Dictate a long message

Open Voice, choose an installed recognition language, and select **Continuous dictation · 20 min**. Approve the microphone session and macOS Speech permission. Start speaking before the initial listening timeout in Voice settings. **Hide live text** conceals the transcript while recording continues.

Choose **Finish recording** to stop, review the transcript, then choose **Use transcript**. Correct the draft before sending. **Discard** or Escape stops capture and clears the draft. The ordinary **Dictate a message** option still records a short utterance.

Speech recognition stays on the Mac. Continuous mode keeps a single microphone stream and starts a fresh on-device recognition request about every 45 seconds or when Apple Speech ends a segment. The next request accepts incoming sound while the previous segment finishes. Words near these boundaries may be missed or changed. If recognition is interrupted, review any available partial text marked incomplete.

Capture stops after 20 minutes, 200 segments, a transcript exceeding 100,000 characters, a permission or input failure, a change of chat or sign-out. A native error or prolonged silence may end capture earlier. Dictation does not submit a message.

## Find a control in a Mac app

1. Open **Capabilities → Selected Mac apps**. Refresh the list, select an app, check **Allow ten-second visual guides** and choose **Enable selected apps**. Confirm the app names and visual guide permission.
2. Arrange the windows so the control in question remains visible. In **Tools & options**, enable the selected Mac app for this message. Ask APRIL to point out a control, such as the sidebar button in Finder.
3. A blue outline and a short label can appear for up to ten seconds. Choose **Clear visual guide** above the composer to dismiss it early. The guide disappears when its target moves or becomes unavailable. To revoke access, disconnect the selected apps.

The guide uses a fresh, unambiguous Accessibility control in an approved window. It draws a temporary overlay without moving your cursor or clicking. Your own clicks pass through to the application. Covered controls, password fields and unsupported custom controls may be unavailable. Asking APRIL to change the app still requires a separate approval.

## On-Mac checks

Try speaking across two segment changes, hide and restore the live text, then discard and check that the microphone indicator turns off. Repeat and verify the transcript stays in the original composer until you send. Try showing a guide on a second display, then hide the target, switch apps and revoke access. Check that the guide clears and no application action occurs.
