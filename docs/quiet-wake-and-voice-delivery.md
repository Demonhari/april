# APRIL — Quiet wake and voice delivery

## Remove the old floating microphone and audible recognition tone

April's original "Hey April" used Apple's deprecated `NSSpeechRecognizer`.
That command recognizer can expose an OS-owned floating speech feedback window
and recognition sound; April does not intentionally play the sound.

**Voice Settings → Wake-word engine** now offers:

- **Quiet wake** (new default): Apple's modern `SFSpeechRecognizer` and
  `AVAudioEngine`, with no deprecated speech feedback window and **no
  APRIL-managed wake beep**. This uses Apple's *on-device* speech recognizer,
  and is opt-in to microphone/Speech permissions. It does not download or
  run an APRIL AI model. It recognizes only `Hey April` and `April wake up`
  and does not keep transcripts, files or audio from wake attempts.
- **Legacy macOS commands**: Use only if quiet wake is unavailable. It may
  trigger Apple's old microphone overlay or command recognition sound.

Quiet mode runs only while April is active (including an owner-approved hidden
login launch) and the Mac's audio output is not Bluetooth. It stops while AirPods hands-free transcription owns the microphone. If the
WebView reports that transcription is unavailable, the owner-enabled on-device
wake listener may take over **only** the previously enrolled and active AirPods
microphone, provided the macOS Speech bindings and required permissions work.
This fallback recognizes the wake phrase and plays the greeting, **not**
general conversational dictation. Successful hands-free activation releases
microphone ownership back to the WebView. Un-enrolled Bluetooth devices never
become wake destinations.
Voice commands do not authenticate anyone or override application approvals.

**Important:** Apple can show a microphone privacy indicator whenever any app
accesses the microphone. Neither April nor this setting may hide it. The
floating Voice Control microphone **may also be from macOS Voice Control**,
which is a separate feature. To remove that overlay and its extra beep,
go to **System Settings → Accessibility → Voice Control**:

1. Turn **Play sound when command is recognised** **off**.
2. Turn **Show hints** **off**, and set **Overlay** to **None**.
3. If you do not need macOS Voice Control, turn it **off** entirely. April's
   quiet wake is independent of system-wide Voice Control.

If Apple on-device speech recognition is unsupported for this Mac or language,
Quiet wake shows that status and **does not silently switch** to the legacy
wake engine or send microphone audio to Apple's servers. The native Speech
mode has not yet passed target-Mac hardware acceptance; if wake is unavailable,
select Legacy temporarily (after disabling macOS Voice Control's sound in
System Settings), or disable voice wake.

Apple's Speech framework requires `NSSpeechRecognitionUsageDescription` and
`NSMicrophoneUsageDescription`, which April's Mac bundle supplies. The
installer attempts reviewed pinned PyObjC Speech/AVFoundation wheels. If a
build reports `APRIL_QUIET_WAKE_BINDINGS unavailable`, run
`./install.sh --voice-doctor` from the checkout: it probes the **installed**
app's Python in isolated child processes and reports missing/incompatible
frameworks without exposing local paths, secrets, or microphone audio.
A successful desktop installation is not proof that quiet wake works. If the
frameworks are unavailable, choose Legacy commands explicitly with Mac speakers
selected, or leave wake disabled.

## FRIDAY-inspired voice: more control

April has no right to the film actor's voice performance, and Apple `say`
will not reproduce an exact film voice. Instead, the default original
FRIDAY-inspired preset uses **Moira** (Irish English) with a slower, restrained
154 words/minute delivery. April's Settings → Voice exposes:

- **Assistant voice style**: FRIDAY-inspired, Calm British, Classic female
- **Installed female Mac voice**: choose only among voices actually present
- **Voice delivery pace**: 120–210 words/minute, owner controlled
- **Emotional delivery**: automatic, warm, cheerful, reassuring, focused,
  or neutral. Automatic selects a modest style using only fixed opening
  cues in April's own spoken reply. It does not read your microphone to
  infer emotion or use a new model.
- **Expression strength**: Off, Subtle (default), or Expressive.
  This adjusts **speaking pace only** with macOS's supported `say -r` option.
  Previous versions incorrectly inserted `[[pmod]]`, `[[pbas]]`, and
  `[[slnc]]` markup that newer macOS voices would **read aloud** (for
  example, "mode minus zero point eight"). Those commands are now removed
  from both greetings and spoken replies; historic command markup is
  stripped before playback. No synthetic pitch/pause commands are sent
  to `say`. Genuine expressive emotion requires a neural TTS engine.
  Turn expression Off to preserve the voice's original speaking rate.
- **Preview voice — no alert**: plays a fixed phrase *only* through the
  approved AirPods output or current Mac speakers, never through an unknown
  Bluetooth device. The preview does not play a confirmation chime.
- All changes persist in the existing owner-only `system_voice.json` file and
  apply to the AirPods greeting, AirPods spoken replies, and Mac wake greeting.

Try the available voices in the Voice panel and install Moira/Serena from
**System Settings → Accessibility → Read & Speak → System Voice** if needed.
No audio samples, voice clones, unreviewed downloads or paid providers are
added by this change.

## Regression tests

```bash
python -m pytest -q tests/test_silent_wake.py tests/test_desktop_voice_wake.py
python -m pytest -q tests/test_voice_style.py tests/test_airpods_auto_voice.py
python -m pytest -q tests/test_assistant_ui.py tests/test_native_desktop.py
```

For a listener that logs `wake.listener state=listening` but does nothing
when you say Hey April, inspect the new redacted `wake.recognition` states.
They distinguish missing recognizer callbacks, non-exact phrase results and
recognition task errors without storing microphone audio or words. See
[live desktop diagnostics](live-desktop-diagnostics.md) for interpretation.

Actual microphone permission, on-device Speech availability, pop-up behavior,
no-beep confirmation and playback through this Intel Mac still need live tests.
Use `tail -n 80 -F "$HOME/Library/Logs/APRIL/live.log"` for privacy-safe events.
