"""Offline, stdout-only wake evaluation on labeled 16-bit PCM WAVs."""
import argparse
from collections import Counter
from pathlib import Path
import sys
import wave

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

from local_voice import MODELS
from voice_pcm import resample
from wake_listener import FRAME, RATE, Silero, WakeListener
from wake_model import KWS_THRESHOLD, THRESHOLD, make_detector

CATEGORIES = ("slow", "natural", "fast", "joined")


def chunks(path):
    with wave.open(str(path), "rb") as f:
        if f.getsampwidth() != 2 or f.getcomptype() != "NONE":
            raise ValueError("Expected uncompressed 16-bit PCM WAV.")
        rate, channels = f.getframerate(), f.getnchannels()
        while raw := f.readframes(rate * 4):
            pcm = np.frombuffer(raw, "<i2").reshape(-1, channels).astype(np.float32) / 32768
            yield resample(pcm[:, np.abs(pcm).max(axis=0).argmax()], rate)


def evaluate(paths, models, threshold):
    detector = make_detector(models, threshold)
    vad = Silero(models)
    totals, correct = Counter(), Counter()
    false_accepts = seconds = 0
    for path in paths:
        label = path.stem.lower().split("_")[0]
        if label not in (*CATEGORIES, "negative"):
            continue
        detector.reset(0)
        vad.reset()
        observed = Counter()
        listener = WakeListener(detector, vad, lambda kind, _: observed.update([kind]), log=lambda *a, **k: None)
        duration = 0

        def feed(audio):
            for i in range(0, len(audio), FRAME):
                listener.feed(audio[i:i + FRAME])
                # Count every activation in a long negative, without spending
                # the following five seconds waiting for an imaginary speaker.
                if listener.state in ("ACKNOWLEDGING", "CAPTURING"):
                    listener.resume()

        feed(np.zeros(RATE, np.float32))
        for block in chunks(path):
            duration += len(block) / RATE
            feed(block)
        feed(np.zeros(RATE, np.float32))
        listener.close()
        totals[label] += 1
        if label == "negative":
            false_accepts += observed["detected"]
            seconds += duration
            correct[label] += observed["detected"] == 0
        else:
            expected = "capturing" if label == "joined" else "ack"
            correct[label] += observed[expected] == 1 and observed["detected"] == 1
    if not totals:
        raise ValueError("No labeled WAVs found.")
    def recall(key):
        return f"{correct[key]}/{totals[key]} ({correct[key]/totals[key]:.1%})" if totals[key] else "n/a"
    rates = "  ".join(f"{label}={recall(label)}" for label in CATEGORIES)
    hourly = f"{false_accepts * 3600 / seconds:.3f}" if seconds else "n/a"
    print(f"{detector.name} threshold={threshold:.2f}  {rates}  negative_rejected={recall('negative')}  "
          f"false_accepts={false_accepts}  negative_seconds={seconds:.2f}  false_accepts/hour={hourly}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--models", type=Path, default=MODELS)
    parser.add_argument("--thresholds", type=float, nargs="+")
    args = parser.parse_args()
    paths = sorted(args.folder.rglob("*.wav"))
    dedicated = make_detector(args.models).name == "dedicated"
    sweep = args.thresholds or ([.4, THRESHOLD, .6, .7] if dedicated else [.25, KWS_THRESHOLD, .4, .5])
    for threshold in sweep:
        if not 0 < threshold <= 1:
            parser.error("Thresholds must be in (0, 1].")
        evaluate(paths, args.models, threshold)


if __name__ == "__main__":
    main()
