# APRIL — Wake by AirPods, Mac voice phrase, and owner identity

The installed macOS app has two **optional, independent** wake triggers. Neither
is identity verification or permission to perform a tool call.

| Scenario | Status | Trigger |
| --- | --- | --- |
| 1. Enrolled AirPods | Implemented, Mac hardware acceptance pending | One exact, explicitly approved CoreAudio output UID becomes selected |
| 2. No headphones: “April wake up” | Implemented using macOS command recognition, hardware acceptance pending | Opt-in system speech recognizer hears an exact command; April is running normally or hidden in the login session |
| 3. Voice **and face** identification | **Not implemented; fail closed** | Requires explicit biometric enrollment, camera permission and real-device accuracy/liveness testing |

## Your AirPods — scenario 1

Connect the AirPods and make them your Mac's audio output. Open April >
Settings > Voice > **My AirPods — automatic voice**. Choose your exact device
listed by macOS and approve enrollment. Select their microphone as your Mac's
input device and re-enroll if you want AirPods hands-free chat. Click **Greet and
start voice now** to test. Only this precise Bluetooth output UID can start the
greeting; it is never matched by a display name. April uses `say -a <device-id>`
so it cannot deliberately play the AirPods greeting through Mac speakers.

A connection/selected audio route is **not** a reliable in-ear detection API.
April must already be running for this transition to be observed. The greeting
is “Welcome back sir,” using an installed female macOS system voice. Live AirPods
and pywebview microphone permissions must still be validated on the target Mac.
For more details, read [AirPods voice](airpods-auto-voice.md).

## Voice wake with no headphones — scenario 2

1. Install APRIL.app and open Settings > Voice.
2. Under **April, wake up — Mac speakers**, choose **Enable wake phrase**.
   Read and confirm the microphone disclosure. No microphone wake listener
   starts without consent.
3. Optionally check **Keep April running hidden at Mac login** before enabling.
   This registers the owner-only LaunchAgent
   `~/Library/LaunchAgents/local.april.assistant.voice-wake.plist`; it becomes
   active on your **next login**. The LaunchAgent invokes the bundled installed
   APRIL executable with `--background`. It is not a cloud service or root daemon.
4. With headphones disconnected and April running/hidden, say **“April wake up”**.
   “Hey April” and “April, wake up” are supported too.
5. April's preferred quiet wake mode uses Apple's modern Speech framework,
   requires explicit microphone/Speech permission and on-device availability,
   and does **not** use the deprecated macOS floating microphone feedback UI
   or play an APRIL command chime. If unsupported, the owner may deliberately
   select Legacy macOS commands, which can show system overlays or sound.
   The window becomes visible and macOS `say` plays “Welcome back sir” using
   April's selected measured female voice through the selected non-Bluetooth
   output device. No APRIL AI speech model is loaded. See
   [Quiet wake and voice delivery](quiet-wake-and-voice-delivery.md).
6. APRIL suspends this recognizer when Bluetooth is selected for Mac audio or
   enrolled AirPods hands-free is active. It resumes once audio is routed away.
   This avoids microphone competition and accidental playback to headphones.
7. **Disable wake phrase** stops recognition and removes only the owned
   LaunchAgent. It does not delete your projects, credentials or memories.

There is no speech recognition while APRIL is quit *unless* its opt-in login
agent has started it hidden in the current login session. Quitting APRIL stops
the recognizer until you reopen it or next log in. Do not attempt to wake a Mac
that is shut down, logged out or sleeping and expect it to open an app.

The voice service is a macOS command recognizer, which Apple has deprecated.
Availability and whether your OS needs its speech services/network can vary.
April's consent screen does not claim speech is guaranteed offline. Listen
performance, microphone authorization, headphones routing and AppKit behavior
need testing on the target Intel Mac.

## Owner verification — scenario 3 (pending)

**A wake phrase is not a voiceprint.** A recognized command can come from
anyone nearby or from a recording. An AirPods device UID is not a person.

There is currently **no camera-based face matching** and April does not store
photos, voiceprints or face templates. The bridge returns
`identity_verified: false` and never treats wake events as authenticated
ownership. All existing approvals and credentials remain governed by Core.

A production-quality implementation requires:

- Owner-initiated enrollment of multiple face images and spoken samples after
  explicit camera/microphone permission and a trusted macOS owner verification.
- Opt-in on-device face matching with a documented false-match threshold,
  enrollment deletion and protection for templates (Keychain-encrypted private
  storage); speech identity separately enrolled if desired.
- Camera activation **only** during an intentional identity check, with clear
  visible feedback; no continuous webcam surveillance or hidden snapshots.
- Liveness/challenge checks to reduce photograph and replay attacks; audio
  or facial similarity alone must **not** approve sensitive tools.
- Mac LocalAuthentication (Touch ID or account password) plus APRIL's
  existing exact-action approval for privileged operations.
- Real owner data for calibration and hardware-level acceptance on this Mac.
  Apple Vision face detection alone does not determine whose face it is.

## Safe tests

```bash
python -m pytest tests/test_desktop_voice_wake.py tests/test_airpods_auto_voice.py -q
python -m pytest tests/test_macos_preview.py tests/test_native_desktop.py -q
node tests/js/airpods_handsfree.test.cjs
# Run on your Mac after the checkout has no tracked modifications:
./install.sh --install
```

The automated tests use fake Bluetooth snapshots, audio and windows; they
are not claims of successful in-ear detection, macOS wake recognition or
visual identity matching.
