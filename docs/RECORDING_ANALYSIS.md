# Recording analysis and GPT-6.3 Astra

APRIL recognizes the documented GPT-6.3 Astra reasoning levels and context
limits when the signed-in account's catalog actually contains that model.
Explicit catalog restrictions still win. A model name never creates account
access or changes the selected model automatically.

## Analyze a recording

Open **Tools & options → Audio and video analysis**. Connect a dedicated OpenAI
API key through the native secure prompt, then open an ordinary saved chat and
choose **Open recording analysis**. Install FFmpeg and FFprobe if the setup
status reports that the local decoder is unavailable. They are optional and
are not installed or executed during ordinary chat or on-device voice.

Choose a local recording and write a question. Selection only reads the local
file. **Review and analyze** displays the source name, content hash, question,
model, transfer behavior and request budget in a native confirmation dialog.
The analysis sends media only after approval. Results appear in the recording
panel, with inspected video intervals and their frame/audio coverage. Use
**Add analysis to a message** to bring a result into ordinary conversation.
This does not send the message automatically.

Supported audio files are WAV, MP3, M4A, OGG and audio WebM, up to 32 MiB and
20 minutes. Supported video files are MP4, MOV and M4V, up to 128 MiB and
10 minutes. These are APRIL's local bounds; provider decoding limits can still
reject a compressed file. Files with external references, unsupported formats
or containers that cannot be safely decoded from a pipe fail without a
less-restricted fallback.

## What is sent

Audio is sent inline using the documented `input_audio.audio_url` data URL.
Video uses the documented `video_read` tool with `execution: client`. The
original video stays local. APRIL supplies metadata and only the frames and
soundtrack segments requested within the approved analysis budget. FFmpeg
receives selected immutable bytes through standard input with only the `pipe`
protocol allowed. It cannot open filesystem or network URLs embedded in media.

Each analysis is stateless (`store: false`) and may make up to six model
requests and sixteen video metadata/read calls within three minutes. Each
model request has an 8,192 output-token ceiling disclosed during review. Each
read covers at most thirty seconds and twelve frames at up to 1280 × 720
pixels in total. Video read output is replayed with the original provider
call and compression value. No remote Files upload API, hosted executable
tool, browser credential, arbitrary path or URL is used.

The separate recording API connection is account scoped in macOS Keychain.
ChatGPT plan sign-in cannot be used as a recording API credential. No normal
text request falls back to this key. Every recording analysis has its own
native billing/transfer review. Cancelling, signing out, changing the
connection or changing account prevents late results from being saved.
Completed text and bounded source/read receipts are stored with the selected
ordinary conversation; the original media and inline decoder data are not
written to that results table. Private and temporary chats do not use this
workflow.

## Evidence and practical limits

A completed API answer is model analysis, not an exhaustive transcript, a
verified speaker identity or proof about uninspected moments. The panel shows
which video intervals were returned, unavailable reads and actual output
frame counts. Continue with a narrower question if a read or request budget is
reached. Incomplete/failed responses are not promoted to completed results.
The UI and source deliberately distinguish the existing sampled still-frame
attachment flow, on-device transcription and this optional native-media API.

Offline tests exercise source hashing and isolation, decline and revocation,
exact Responses request shapes, stateless video call replay, bounded decoder
requests, absence of external protocol access, safe UI output and explicit
result attachment. A local FFmpeg fixture tests real frame/audio metadata
reading when the decoder is installed. These tests do not establish a live
API account's allowance or measure ChatGPT-level recording quality.

## Primary documentation checked on 12 December 2026

- [GPT-6.3 Astra model](https://developers.openai.com/api/docs/models/gpt-6.3-astra)
- [Audio understanding](https://developers.openai.com/api/docs/guides/audio-understanding)
- [Video understanding and client reads](https://developers.openai.com/api/docs/guides/tools-video-understanding)
- [Sign in with ChatGPT limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)

The last document still excludes audio/video input from the ChatGPT plan
usage route. Model availability in ChatGPT therefore does not imply that
recording analysis uses the same entitlement. GPT-Live is also a distinct API;
this change does not relabel existing Realtime sessions as GPT-Live.
