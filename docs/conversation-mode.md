# Conversation Mode design

## Reused paths

- The existing loop is `refreshHeadphones()` → exact native AirPods status → `V.startHandsFree()` VAD → `core.transcribe()` (`/voice/transcribe`) → `send(text, "voice")` → reply playback.
- Quiet wake enters `DesktopVoiceWake.recognized()`, shows/restores/activates the window, then plays the fixed greeting through `/usr/bin/say` pinned to the selected output. After successful playback it calls a fixed WebView entry point; no transcript crosses the bridge.
- Voice turns use the existing Core conversation stream and persisted `origin="voice"`; hosted STT remains `/voice/transcribe`, hosted inference remains TRI-TRIAG, and Mac replies remain `MacSpeechPlayback`/`say`.

## State machine

`off → greeting → listening → transcribing → thinking → speaking → listening` repeats per utterance; `ending → off` handles exits. Wake, orb long-press, or Option-Space starts only when the owner enabled Conversation Mode and microphone consent. One controller owns capture, turn state, idle timeout and native microphone ownership. The AirPods route is validated by its exact enrolled CoreAudio UID.

Capture is half-duplex: stop and close the recorder before transcription or speech; never reopen it during greeting, hosted streaming or `say`. Voice replies speak sentence chunks as the hosted stream arrives, then wait for native monotonic `speech_done_seq` and 400 ms before reopening. Reuse `V.startHandsFree` VAD. Empty/very short hosted transcripts are discarded. Every unmatched utterance calls `send(text, "voice")`, preserving Core as the persisted history authority.

Fixed whole-utterance commands handle show/hide chat, stop speech and goodbye locally. They do not invoke inference. Voice cannot approve actions; approval-required turns reveal chat and use a fixed spoken prompt. Chat is hidden in orb-only mode by default during a session; showing or hiding it does not stop the session.

End on goodbye, owner-selected 30/60/120/300/600 second silence, app hide, route change, STT/provider failure, or an explicit disable. Each utterance is limited to 30 seconds with 1,200 ms endpoint silence. Esc, orb click and Option-Space stop speech and resume listening. Ending releases capture and asks native quiet wake to resume. UI captions show state only; diagnostics never contain transcripts, prompts or replies.

## Consent, routing and provider policy

Conversation Mode and microphone consent are separate owner-private settings; both default off. The native bridge rechecks consent and live CoreAudio input/output UIDs before capture. Built-in endpoints and exactly enrolled AirPods are accepted only when alive and selected. No device identity is inferred from its displayed name.

The voice brain setting travels through typed Core and Runtime request fields. Voice turns add a fixed concise-answer system hint. The ChatGPT plan lane uses subscription authentication and limits, not API billing; explicit Codex CLI is also a subscription lane. Auto follows existing provider policy. Non-voice lane selection is unchanged, and all unavailable selected lanes fail closed.


## Native Apple Speech bridge (owner-approved, November 2026)

The **signed `APRILWakeHelper` is the only Mac microphone consumer** in wake,
Conversation Mode and enrolled AirPods hands-free. The WebView never calls
`getUserMedia` for these native workflows. Existing browser WAV capture and
`/voice/transcribe` remain for the optional browser companion.

APRIL sends line-delimited JSON commands over the existing helper stdin pipe:
`wake_pause`, `wake_resume`, `wake_phrases`, `dictate_start` with a request ID,
locale, 30,000 ms maximum and 1,200 ms endpoint silence, and `dictate_cancel`.
The helper replies on its existing stdout pipe with bounded `DICTATION_RESULT`
(base64 UTF-8) or fixed `DICTATION_ERROR` codes. Only the parent's pending
request receives text. Neither process emits transcripts to logs or stderr.
The Speech request always sets `requiresOnDeviceRecognition = true`, and
rejects unsupported locales/permissions without network fallback.

Wake stays paused from `conversation_start` until `conversation_end` (also on
interrupts and route changes); it is never independently restarted during
one conversation. Listening is strictly half-duplex, beginning 400 ms after
system speech finishes. An empty dictation counts toward the configured
30/60/120/300/600 second silence limit; deterministic UI commands never reach the AI.
On transient capture errors the user sees a fixed reason, not raw errors or
transcripts. Speech is cancelled on Esc, orb interruption or session end.

The owner can save 1–8 validated wake phrases in Settings → Voice. Every phrase
must include `april` and have 2–5 words. The helper maps matches to bounded
`phrase_index` integers for diagnostics, without printing owner text. On a
locale/model build failure, contextual phrase hints are used, still on-device.

AirPods require the exact enrolled audio route, explicit consent, and the
same native dictation; the route change is debounced, then repeated failures
back off 2, 4, 8 ... 30 seconds without additional engine instances.
