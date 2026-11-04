# APRIL — AirPods-only automatic voice

The installed Mac application can watch **one explicitly selected Bluetooth
audio device** and wake into hands-free voice on that device becoming the
active Mac audio output. Enrollment is **off by default**, requires a deliberate
action in April's Voice settings, and stores the persistent CoreAudio **device
UID**, not a display-name match or Bluetooth MAC address.

## Set up on the Mac

1. Connect your AirPods. In macOS Control Centre > Sound, set these AirPods
   as the output. In System Settings > Sound > Input, select their microphone
   if you want hands-free speech.
2. Open `APRIL.app` > **Settings** > **Voice** > **My AirPods — automatic voice**.
3. The Bluetooth-device chooser is populated from macOS CoreAudio. Pick the
   exact endpoint marked **ACTIVE Mac audio output**, then click **Enable for
   selected AirPods** and confirm the microphone/cloud-transcription disclosure.
   April can see multiple Bluetooth endpoints, including a microphone profile,
   even when their names are identical. The inactive endpoints are labelled
   and disabled. If nothing is active, select AirPods as output under macOS
   Control Centre > Sound, then click **Re-scan audio devices**.
   The backend checks the current CoreAudio output UID again when saving and
   rejects `selected_airpods_not_active`; the previous enrolled UID remains
   unchanged if that check fails.
4. While the AirPods are still selected, click **Greet and start voice now**
   to test immediately, or disconnect/reconnect to test automatic activation.
5. When the approved AirPods become the active audio output, April plays
   exactly **"Welcome back sir"** using the selected macOS voice preset.
   The default **FRIDAY-inspired** preset prefers `Moira` (Irish English) at
   154 words per minute; if it is not installed, April chooses an installed
   female fallback such as `Serena` (British English). The Mac Voice settings
   let the owner choose a different preset; it also applies to spoken replies
   and the no-headphones wake greeting. This is an original assistant style,
   **not a recording or cloned version of the film actor's voice**.
   The `say -a <current-device-id>` option explicitly routes audio to those
   AirPods. No sound is deliberately routed to Mac speakers.
6. After the greeting finishes, April enters hands-free conversation only
   while **that exact approved Bluetooth output and its enrolled Bluetooth
   microphone** are still the active Mac devices, microphone access is
   permitted, and a hosted STT provider is configured.
7. **Disable automatic voice** immediately revokes activation. Press
   **Escape** while listening to pause hands-free voice until the next
   qualifying reconnect.

## Trigger definition and limitations

macOS exposes stable per-device CoreAudio UIDs and selected audio routes, but
not a supported, reliable public signal saying that a specific AirPod is
**physically in the user's ear**. This feature observes audio-route connection
transitions; it does not claim to detect skin contact or in-ear wear.

For a greeting to trigger, April must **already be running**, and the chosen
AirPods must transition from not-selected to selected Mac audio output.
Starting April when those AirPods are already selected does not speak
unprompted; use the test/start button or reconnect them. Multiple Bluetooth
devices with identical names cannot trigger each other because the UID is the
authority. Re-pairing/replacing AirPods may change the UID; re-enroll the pair.

AirPods-only hands-free mode uses simple microphone amplitude/silence detection
to segment utterances in RAM; it is **not a wake-word or speaker-authentication
model**. Utterances may include nearby conversation, and recognized speech is
sent to the configured hosted STT service. Nothing is written to disk. The
existing Core consent, token/billing constraints and approvals still apply.
Mac microphone authorization may be requested when you first start voice.
If hosted STT isn't connected, the greeting still works, but conversation
does not start. The UI logs a hands-free error rather than claiming successful
activation. When the owner has **also explicitly enabled** wake recognition,
the on-device "Hey April" listener may instead use the exact enrolled AirPods
mic after the failed hands-free session. That fallback only greets and reveals
the app; it does not provide voice transcription or grant tool approvals.
It requires compatible native Speech framework bindings and macOS permissions.
Mac WebView microphone behavior requires physical-device testing.

Use `say -v '?'` in Terminal to list installed system voices. On current
macOS versions, you can download Moira or Serena using System Settings >
Accessibility > Read & Speak > System Voice (on older macOS versions, Spoken
Content). April never installs voice models itself. Voice presets are saved
locally in the owner-only file
`~/Library/Application Support/APRIL/personal-preview/data/system_voice.json`.

## Privacy and implementation

The selected UID, enrolled Bluetooth microphone UID, device display name, and
on/off flag are written to:

`~/Library/Application Support/APRIL/personal-preview/data/airpods_auto_voice.json`

The file is created with owner-only mode `0600`, using an atomic replacement
and symlink/owner checks. The WebView can request local devices and configure
the preference, but it never obtains an API bearer token. No Bluetooth
device is enrolled by default or selected by guessing its name.

Components: `apps/desktop/airpods_auto_voice.py` (CoreAudio, device watcher,
pinned device speech), `apps/desktop/native_app.py` (bridge), desktop Voice
settings and `voice.js`/assistant shell (optional hands-free capture).

Offline tests: `tests/test_airpods_auto_voice.py` and
`tests/js/airpods_handsfree.test.cjs`.

**Release gate:** This change is not yet verified on the target Intel Mac
with real AirPods and the bundled pywebview microphone permissions.
