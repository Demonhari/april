# April native desktop — live diagnostics

Live diagnostics are enabled for the **installed macOS desktop** and do not
require running April from Terminal, Uvicorn, a local HTTP server, or a
developer console.

## Live follow in a second Terminal

```bash
tail -n 80 -F "$HOME/Library/Logs/APRIL/live.log"
```

Open April normally from Finder or Dock. **For every new foreground April
launch, April opens a separate Terminal window** running the same fixed
`tail -n 80 -F "$HOME/Library/Logs/APRIL/live.log"` command. This is also
used when April is called "Friday"; there is no second independent app involved.
macOS may ask permission the first time April automates Terminal. Allow this
if you want the log window; if you deny it, April still runs and writes
`terminal.failed` to the local log. Hidden wake-at-login launches do not open
Terminal to avoid surprising the user. Launching an already running single
instance does not create another log window.

Events append immediately as JSON lines and are mirrored to stdout if April
was started in the foreground.
The file is owner-only (0600) in an owner-only directory (0700). Rotation
limits the active log to approximately 2 MB and retains one older
`live.log.1` file.

Open **April → Settings → Diagnostics → Write test log entry**. You should see
`ui.click` with `action=diagnostics` appear in the log. If it doesn't appear,
the native UI-to-Python bridge or logger is failing.

## AirPods troubleshooting

1. Open **Settings → Voice**. Expect `ui.section` with `action=voice`,
   then `airpods.scan`. A `count=0` scan means CoreAudio exposed no Bluetooth
   audio devices to April. `supported=false` means the macOS audio reader
   was unavailable, so the app cannot enrol anything. `active=true` means
   **some** Bluetooth output is selected, not necessarily April's saved pair.
   New safe flags `enrolled_active=false`, `reenroll_needed=true` show that
   the currently active output is not the approved exact-UID endpoint. This can
   occur when macOS exposes two same-name AirPods audio profiles.
2. Select your AirPods in the chooser. Expect `ui.change` with
   `action=airpods_select`. April does **not** automatically enrol a device
   merely by selecting it. When an already saved endpoint differs from the
   **ACTIVE** output, April labels the former **saved earlier (INACTIVE)**,
   displays a warning, and disables **Greet and start voice now**. Click
   **Update selected AirPods** and confirm that you want to replace the saved
   device. Then test the greeting.
3. Click **Enable for selected AirPods** (or **Update selected AirPods**)
   and approve the consent sheet if prompted. Expect `ui.click` with
   `action=airpods_enable` or `airpods_update` and an `airpods.enroll`
   result. If the device exists but is not the current macOS audio output,
   April refuses enrolment with `reason=selected_airpods_not_active`.
   Select the endpoint marked **ACTIVE Mac audio output** or set it in
   Control Centre > Sound, then choose **Re-scan audio devices**. The previous
   enrolment is preserved when this check fails. A
   `reason=bluetooth_device_not_connected` instead indicates that the exact
   CoreAudio UID was not discovered. Names and UIDs are never logged.
4. After enrolment, `airpods.route` shows whether the approved output is
   `active` and whether `mic_ready` is true. `mic_not_ready` means the
   Mac's input must be set to the paired AirPods microphone and re-enrolled.
5. Click **Greet and start voice now** to test. `airpods.greeting` progresses
   through `started` and `success` (or `failed` with a safe reason, e.g.,
   `no_female_voice` or `say_failed`).
6. On reconnection, the watcher emits `airpods.route` only when its
   activation state changes. A successful greeting can lead to
   `airpods.handsfree` with `state=active`; `state=failed` means microphone
   or hosted speech configuration prevented automatic capture.

If April starts with the AirPods already connected, it deliberately does not
assume a new connection occurred. Test the greeting explicitly or disconnect
and reconnect while April is running.

## Event families

| Event | What it tells you |
| --- | --- |
| `app.launch`, `app.start`, `app.ready`, `app.failed` | Python application startup state |
| `webview.assets_ready`, `webview.loaded`, `webview.ui_ready` | Native window and frontend readiness |
| `ui.click`, `ui.change`, `ui.section`, `ui.error` | Desktop interactions by safe action category |
| `airpods.scan`, `airpods.enroll`, `airpods.route` | Bluetooth output and selected microphone gate |
| `airpods.greeting`, `airpods.handsfree` | Pinned female-voice playback and capture activation |
| `voice.style` | The approved macOS voice-profile preset changed (preset ID only) |
| `wake.configure`, `wake.listener`, `wake.detected` | Optional wake-phrase operations |
| `wake.recognition` | Native recognizer callback seen (`started`), near-match rejected (`rejected`), or recognition task error (`failed`). No speech text is logged |
| `core.request`, `core.failed` | Non-polling Core operations, with HTTP status but no content |

## Debugging a listener that hears audio but never wakes

The Swift helper now explicitly retains the listener for the native run-loop
lifetime. It emits three **fixed** status codes through its local pipe; the
Python bridge translates them to `wake.recognition` diagnostic events.
The pipe never transmits transcripts or raw audio.

With APRIL.app running, Mac speakers and the built-in microphone selected,
and quiet wake explicitly enabled, say **Hey April** once.

- `wake.listener state=listening` with **no** `wake.recognition` after
  speaking means AVAudioEngine received buffers but Apple Speech is not
  returning results. Investigate its recognition task, input audio format and
  on-device locale before changing the phrase matching logic.
- `wake.recognition state=started` but **no** `wake.detected` means
  recognition returned something but the wake phrase was not an exact match.
  The exact words are deliberately not logged.
- `wake.recognition state=rejected reason=wake_phrase_nonexact` means the
  phrase occurred within a longer transcription. APRIL intentionally did not
  wake, to avoid waking on unrelated conversation.
- `wake.recognition state=failed` means the Speech recognition task
  delivered an error and was scheduled for recovery.
- `wake.detected state=started` without success means the Python route,
  owner permission or selected output rejected the greeting.
- `wake.detected state=success` confirms the wake command passed the Python
  action checks; verify that the window focused and the greeting was audible.

A local smoke test cannot establish live wake success; only the owner's spoken
test on the actual Mac can do so.

## Privacy and reliability

The **default** fixed event schema discards arbitrary identifiers, raw
CoreAudio UIDs, names, file paths, prompt messages, OAuth URLs, transcripts,
model outputs, passwords, access tokens and Python exception messages.
Only fixed event/action names, bounded counts, booleans, a fixed reason
vocabulary, and HTTP statuses are accepted.

The only exception is an **explicit opt-in** in **Settings → Diagnostics →
Include completed April replies in live logs**. With this enabled, the
native desktop writes an `assistant.reply` JSON event containing the finalized
assistant response text (at most 8,000 characters per reply), once per
successful turn, including voice-origin conversations. No user questions,
partial streaming tokens, failed/cancelled replies, microphone recordings
or transcriptions are captured. Known-looking API tokens and credentials are
redacted on a best-effort basis, **not guaranteed**. A reply can still include
personal or confidential material: review this file before sharing it.
Consent starts **off**, is saved in an owner-only preference file and can be
disabled at any time. The **Clear saved reply text from logs** control removes
old `assistant.reply` entries from `live.log` and `live.log.1`, retaining
ordinary diagnostic events and all actual conversation history. New replies
appear in the same Terminal `tail -F` view if enabled. Private reply text is
not echoed to April's Python stdout. Clearing files cannot erase existing
Terminal scrollback, screenshots, or copies of a log that have already been
shared; close or clear those separately if needed.

If diagnostics itself cannot write safely (symlink, ownership failure, disk
error), it fails closed without blocking the desktop. Confirm event delivery
using the test button before relying on the logs.

The log is still local application metadata. Review it before sharing if you
do not want to reveal activity times or which features you used. No background
log upload or analytics service is implemented.
