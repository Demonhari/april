# APRIL single-owner Mac daily-driver acceptance

This checklist is for the **installed APRIL.app on the owner's Intel Mac**, not
the separate cloud/Android/CLI edition. The native bundle uses hosted inference,
in-process Core/Runtime routing, macOS Keychain and local SQLite. None of the
steps below requires publishing APRIL to other people.

## 1. Rebuild from an inspected checkout

Quit APRIL before installation. Use Python 3.11–3.13; no APRIL
packages need to be installed into your base Python environment.
The preflight creates and removes a temporary bundled runtime with the same
dependencies used by the installer:

```bash
./install.sh --doctor
./install.sh --preflight
./install.sh --install
open "$HOME/Applications/APRIL.app"
tail -n 80 -F "$HOME/Library/Logs/APRIL/live.log"
```

After installing, run `./install.sh --voice-doctor` to inspect the installed
Speech/AVFoundation modules without starting a microphone or contacting an AI
provider. This distinguishes missing Python bindings from real hardware or
microphone-permission problems.

Expected preflight markers:
- `APRIL_BUNDLE_CHECK_OK mandatory=4`
- `APRIL_QUIET_WAKE_BINDINGS available` **or** `unavailable` (the latter
  disables quiet wake, not the whole desktop).

An error about an embedded route, asset manifest or import is a **failed**
acceptance, not a harmless warning. Preflight and packaging use committed Git
HEAD via a disposable detached worktree; existing local changes are untouched
and never silently bundled. The previous installed application remains backed
up on an attempted update. Do not disable Gatekeeper globally.

## 2. Real chat with an explicitly chosen connection

In **Settings → Connections**, first verify the intended lane with a *real*
provider call. For subscription-only Mac chat, verify **Claude Code**, then
select **Everyday Mac chat → Claude Code subscription (CLI)**. The CLI must be
signed in with the owner's official subscription and is tool-free for normal
replies. The optional owner-local Terminal bridge remains necessary if the GUI
cannot access the Claude subscription login.

Leave paid-API consent disabled when checking subscription-only chat.
Send a short new message and resume an existing conversation after quitting and
reopening APRIL. The test only passes if the response comes from the selected
lane, the history survives restart, and an unavailable CLI returns a connection
error **without** silently using Claude API credits.

If you select **Claude API** instead, verify the API key, set explicit
nonzero spend limits, consent to API billing, and check actual usage receipts.

## 3. Local voice playback and voice input

In **Settings → Voice**, choose an actually installed female macOS voice,
enable **Read replies aloud**, and send a text message. Confirm that it speaks
through the currently selected Mac output; stop playback and confirm it stops.
With an un-enrolled Bluetooth output selected, read-aloud must refuse playback.
With the Mac speakers selected, simply having paired headphones must not block
a fixed voice preview. Do not expect neural emotional prosody from `say`.

**Voice input is a separate acceptance gate**: the existing recorder needs
an explicitly configured hosted STT provider. The installed Mac currently does
not have a verified, general-purpose offline dictation backend. Quiet wake
requires available PyObjC Speech/AVFoundation bindings and microphone/Speech
permissions; test the on-device `Hey April` command on the actual Mac and
verify no unexpected legacy command overlay. First test `Hey April` with
Mac speakers. With your exact enrolled AirPods active and hosted transcription
unavailable, APRIL may fall back to on-device wake **only if wake was separately
enabled**. Verify the listener reports listening, the phrase triggers exactly
one greeting on the AirPods, and ordinary speech is never submitted as a chat
request. The fallback is not a substitute for speech-to-text.

## 4. Developer workflow, data and recovery

Test projects, conversation deletion, reminders, exact-action approvals,
relaunch and `./update.sh` with data still present. Confirm that unrelated
uncommitted Git edits remain untouched and are never bundled into APRIL.app. Run one Claude
Code/Codex Developer Mode task and inspect its generated proposal.

**Developer Mode remains proposal-only**. A generated proposal is not evidence
of applied source edits, tests, Git commits or deployments. True automatic
worktree edit/test/repair/approved-commit support is a separate milestone.

Review the local diagnostic log before sharing: completed response logging is
opt-in and may contain personal text. Back up the local APRIL data directory
before any major data migration; backups and restore have not been independently
accepted on the target Mac.

## 5. Release decision

Do not claim 'daily-driver verified' until:
- On the actual Mac, a local development environment passes the focused Python
  and JavaScript regression checks, with no dependency on GitHub Actions.
- A newly built same-Mac DMG installs, launches and updates reliably.
- Real provider sign-in/chat, local spoken replies, microphone and selected
  AirPods paths pass the exact target-Mac tests.
- SQLite history and permission boundaries survive restart and update.

GitHub Actions is **not** a release gate for this personal Mac installation.
The bundled preflight verifies imports/assets/routes; the actual Mac must still
pass the voice and provider checks above. Never substitute a test-only simulated
provider for live acceptance.
