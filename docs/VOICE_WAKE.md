# Hey April on this Mac

Choose **Voice conversation → Automatic · English and Malayalam** or **Malayalam · on this Mac**, enable **Wait for “Hey April”**, then choose **Start voice**. Local voice requests microphone access. Only the separate **Mac speech** route uses Apple Speech. **End voice** invalidates callbacks, stops input, removes the tap and discards the session's audio, examples and models. A decode already inside native code can finish before the worker frees its context. Its result is discarded.

Time, date, arithmetic, agenda and reminder lists use local handlers. Other questions use the existing signed-in plan as text. The local voice route has no audio upload, tool access or paid API fallback. It never starts in the background.

## How a turn works

The same AVAudioEngine tap feeds a stateful AVAudioConverter throughout the session. It selects a live channel and produces 16 kHz mono float32. Changes to the same input's sample rate refresh its tap format in place. A different or unverifiable device stops the session. **Take turns** keeps voice processing off. **Spoken interruption** uses the shared echo-cancelled DuplexAudio graph and EchoGuard so the owner can interrupt a reply.

| Listener state | Behavior |
| --- | --- |
| LISTENING | Run the acoustic detector continuously alongside Silero VAD in 512-sample blocks. Retain two seconds of look-back. A miss leaves the detector running. |
| ACKNOWLEDGING | If speech does not continue in the 350 ms after the keyword, say “Yes?” once. |
| QUESTION_WINDOW | Allow five seconds from playback completion to start a question. **Ask now** opens one window directly. Silence returns to listening without a request. |
| CAPTURING | A joined question skips “Yes?” and starts at the estimated keyword end. A separate question starts at the VAD onset. Keep recording through the selected pause, up to 50 seconds. |
| HELD | Ignore input while decoding, reviewing a greeting or holding a transcript. |
| PLAYBACK_GATED | Discard acknowledgement audio and turn-based replies. Suppress another 300 ms of input after playback, then clear look-back and reset the detectors. This tail is inside the five-second window. |

Fixed uses the saved pause. Fast caps it at 0.8 seconds. Adaptive adds up to one second based on voiced duration, capped at four seconds overall. Manual holds the decoded question until **Send speech**. An uncertain language decision also requires review. Whisper loads on the first command that needs it and uses a fresh decoding history for each question. Malayalam recognition creates an IndicConformer recognizer only when needed.

## Detector and diagnostics

The voice status shows the active detector.

- **fallback** uses the pinned sherpa-onnx 1.13.8 GigaSpeech 3.3M keyword spotter with only “Hey April” at 0.33. It resets the stream after a match. Tokens are timed in 40 ms frames. The first following blank gives an estimated end within the current 320 ms decoder chunk. Up to three approved, session-only greeting patterns can also match a whole VAD segment in this mode. **Teach my “Hey April”** and **Test greeting** never submit a request. The comparison limit is 0.058.
- **dedicated** runs the openWakeWord feature models and a verified owner-trained classifier directly in ONNX Runtime on CPU. The input hop is 1,280 samples. Each embedding uses 76 mel rows and the classifier window comes from its input shape. Two successive scores of at least 0.5 trigger a wake. The first matching frame supplies an approximate cut because the classifier has no token timestamps. Re-evaluate joined speech and negatives before tuning either constant.

Look for `Voice attempt=` in the runtime log. The worker records up to 30 rows per minute with attempt number, detector, native rate/channels, VPIO, VAD speech duration, peak score, decision, decode time, playback and input gap. The fallback exposes a binary match, so its peak is 0.00 or 1.00. A wake and its question share a row, finalized on return to listening, window expiry or shutdown. `gap_ms` counts missing native samples during listening when the device supplies valid sample timestamps. A zero cannot establish hardware continuity without a timestamp. No audio, text, features, device identifiers or credentials are logged.

## Model build

Run `./install.sh` on the Mac. `voice_engine/prepare.py` verifies SHA-256 pins on the [Silero release](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models) and [openWakeWord v0.5.1 feature files](https://github.com/dscripka/openWakeWord/releases/tag/v0.5.1). The bundle includes the Silero MIT license, the openWakeWord Apache license and its published CC BY-NC-SA 4.0 model terms. See the [upstream licensing notes](https://github.com/dscripka/openWakeWord#license). The application never imports openWakeWord or downloads models at runtime.

The default build uses the fallback. The optional pair is `voice_engine/hey_april.onnx` and `voice_engine/hey_april.sha256`. A missing pair or mismatched hash removes stale copies and selects the fallback. Runtime also verifies the head before loading it. A checksum protects against accidental changes. Only install models from a trusted source.

## Train an optional head

The scripts are owner tools outside the application. Use a separate environment. The following CPU setup targets Python 3.12 on Linux. A GPU notebook can use matching CUDA PyTorch wheels. For Intel Macs with older PyTorch wheels, use a supported Python and a matching torch/torchaudio pair, or train elsewhere with synthetic examples. Budget hours on CPU for many voices. GPU training can shorten the fitting step, while Piper synthesis and feature extraction still run on CPU. Measure a short run before scaling up.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cpu
python -m pip install 'numpy<2' scipy==1.15.3 onnxruntime==1.20.1 onnx==1.17.0 \
  piper-tts==1.3.0 torchinfo torchmetrics==1.6.3 speechbrain==1.0.3 \
  audiomentations torch-audiomentations pronouncing acoustics mutagen 'setuptools<81' \
  requests tqdm scikit-learn pyyaml sherpa-onnx==1.13.8
python -m pip install --no-deps openwakeword==0.6.0
```

Keep all recordings and generated assets outside Git. Use the verified models from a source build in `.april-build/voice-models`, or pass that directory with `--models`. Use many local English Piper ONNX voices with their matching `.onnx.json` files, including Indian English or other accents when available. Put general speech and room noise in a separate background directory. Inputs are uncompressed 16-bit PCM WAV. Optionally supply isolated owner greetings of up to two seconds with `--owner` on a trusted local machine. Never upload owner recordings to a hosted notebook.

```sh
python scripts/train_hey_april.py --voices ~/april-data/voices \
  --background ~/april-data/background --output ~/april-data/candidate
```

The trainer cycles speeds 0.8–1.4, uses “hey apple”, “hey able”, “hey people”, “april”, “hey”, “hey siri” and “a pril” as hard negatives, mixes backgrounds and fits an openWakeWord DNN. It writes the classifier and SHA-256 file. `--repeats 1 --steps 2` checks the pipeline only. Never install that smoke-test model.

## Evaluate and install

Keep held-out recordings separate from training. Name positive files `slow_01.wav`, `natural_01.wav`, `fast_01.wav` or `joined_01.wav`. Include `negative_apple.wav` and other confusables plus a long `negative_room.wav` recording without the trigger. Use at least an hour of representative negatives to interpret a false-accept rate. Record built-in and headset results separately.

```sh
python scripts/evaluate_wake.py ~/april-data/held-out
cp .april-build/voice-models/{melspectrogram,embedding_model,silero_vad}.onnx ~/april-data/candidate/
python scripts/evaluate_wake.py ~/april-data/held-out --models ~/april-data/candidate
```

The evaluator prints the threshold sweep to stdout. A standalone positive needs exactly one acknowledgement, and a joined positive needs exactly one capture without an acknowledgement. The rate uses actual negative recording duration, excluding padding. No question is transcribed or sent. Compare recall and false accepts on identical held-out audio. After accepting a candidate, copy its `hey_april.onnx` and `hey_april.sha256` into `voice_engine/`, rebuild and confirm **dedicated** in the UI. Remove both and rebuild to revert. Complete [on-Mac acceptance](../ON_MAC_ACCEPTANCE.md) for the installed build.
