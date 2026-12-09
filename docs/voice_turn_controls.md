# Real-time turn controls and observed timing

Voice → Real-time audio now offers three session-local turn styles. The native
Start review names the exact selection and the service must acknowledge its
configuration before APRIL opens the microphone.

| Style | Behavior | Practical tradeoff |
| --- | --- | --- |
| Balanced | Existing server VAD, 550 ms silence, automatic replies and spoken interruption | Short pauses can end a turn |
| Patient | Semantic VAD with low eagerness, automatic replies and spoken interruption | Allows longer pauses and can take longer to reply |
| Send each turn | Turn detection is disabled; the owner chooses Send spoken turn | Automatic interruption is off; microphone input pauses while requesting a reply |

Real-time audio keeps its dedicated API key, separate billing, native microphone
permission and explicit session time limit. Choosing a turn style does not start
audio or connect a service. The standard on-device voice pipeline retains its
existing fast/adaptive/manual endpointing controls.

## Send each turn

Audio is transmitted to the selected API service while the session is listening.
The control becomes available after at least 100 ms of microphone input. It
queues `input_audio_buffer.commit` after the accepted audio frames and then sends
one `response.create`. A second Send is rejected while a reply or reviewed app
read is pending. Each manual turn is capped at 60 seconds of input; further
input is paused until Send or clearing the input.

Mute clears unsent input and a still-queued Send. Once commit starts, muting
pauses input while the requested reply may finish. A completed service response
keeps manual input paused until native playback also finishes; the panel shows
Playing reply during that interval. End, disconnect and session
revocation prevent subsequent queued delivery. Dropped or uncertain audio is
never replayed. If a manual turn contains unsent input, send it or mute to clear
it before sharing reviewed task information or visual inputs.

## What timing measures

The Voice panel shows the latest and median intervals across up to 30 recent
turns that actually returned audio. For automatic modes the interval starts
when APRIL receives the service's speech-stop event. For manual mode it starts
when Send is chosen. It ends when the first valid audio chunk reaches APRIL.
Reviewed app-read time remains part of that interval when the first model
response requests a tool.

These are content-free, session-local observations. They exclude speaker
playback delay and do not establish acoustic end-to-end latency, naturalness,
recognition accuracy or language quality. No audio, recognized text or response
identifiers are included in timing metadata. Changing accounts clears the UI.

## Validation

Offline protocol and race checks:

```sh
.venv-chat/bin/python -m unittest tests.test_realtime_turn_controls tests.test_realtime_voice tests.test_realtime_context tests.test_voice_concurrent_tasks
APRIL_REQUIRE_UI_BROWSER=1 .venv-chat/bin/python -m unittest tests.test_realtime_voice_ui tests.test_voice_concurrent_ui
```

The required browser command fails if a usable Chromium binary is unavailable.
Fake protocol tests do not make API calls or open a microphone.

For macOS acceptance with separately authorized live audio, verify a pause
within a sentence in Balanced and Patient; spoken interruption in those two
modes; one manual request after Send; microphone pausing during a manual reply;
the 60-second cap; mute before and during a queued Send; End while a tool read
is pending; account switching; and a linked session using each turn style.
Check language changes with the user's actual languages and microphone setup.
Record observed timings and transcription errors without treating the mode
name as a quality guarantee. Live acoustic quality and provider acceptance
remain unmeasured until those checks run.

## Protocol sources

- [OpenAI Realtime voice activity detection](https://developers.openai.com/api/docs/guides/realtime-vad)
- [OpenAI Realtime client events](https://developers.openai.com/api/reference/resources/realtime/client-events)
- [OpenAI Realtime server events](https://developers.openai.com/api/reference/resources/realtime/server-events)

The configuration uses the documented `server_vad`, `semantic_vad` with
`eagerness`, and null turn-detection contracts. Handshake validation compares
each requested turn-setting field and rejects a changed or unsupported setting
before opening the microphone.
