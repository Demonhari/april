"""Owner-only Piper + openWakeWord training. No audio file output or uploads."""
import argparse
from hashlib import sha256
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

from evaluate_wake import chunks
from local_voice import MODELS, RATE
from voice_pcm import resample
from wake_model import Dedicated

NEGATIVES = ("hey apple", "hey able", "hey people", "april", "hey", "hey siri", "a pril")
SPEEDS = (.8, .9, 1., 1.1, 1.2, 1.3, 1.4)
LENGTH = 2 * RATE


def synthetic(voices, repeats):
    from piper import PiperVoice, SynthesisConfig
    for path in voices:
        voice = PiperVoice.load(path)
        for repeat in range(repeats):
            for i, speed in enumerate(SPEEDS):
                config = SynthesisConfig(length_scale=1 / speed,
                                         speaker_id=repeat % max(1, voice.config.num_speakers))
                for label, phrase in ((1, "hey april"), (0, NEGATIVES[(i + repeat) % len(NEGATIVES)])):
                    audio = np.concatenate([c.audio_float_array for c in voice.synthesize(phrase, config)])
                    yield label, resample(audio, voice.config.sample_rate)


def examples(args, rng):
    voices = sorted(args.voices.rglob("*.onnx"))
    if not voices:
        raise ValueError("Supply local English Piper voices with their JSON files.")
    backgrounds = []
    for path in sorted(args.background.rglob("*.wav")):
        for clip in chunks(path):
            if len(clip):
                backgrounds.append(clip)
            if len(backgrounds) >= 1024:
                break
        if len(backgrounds) >= 1024:
            break
    if not backgrounds:
        raise ValueError("Supply general speech and noise WAVs for negative controls.")

    def background():
        noise = backgrounds[rng.integers(len(backgrounds))]
        start = rng.integers(max(1, len(noise) - LENGTH + 1))
        return np.resize(noise[start:start + LENGTH], LENGTH)

    def sources():
        yield from synthetic(voices, args.repeats)
        if args.owner:
            for path in sorted(args.owner.rglob("*.wav")):
                clip = np.concatenate(list(chunks(path)))
                if len(clip) > LENGTH:
                    raise ValueError("Trim each owner example to at most two seconds.")
                for _ in range(10):
                    yield 1, clip

    for label, audio in sources():
        tail = rng.integers(0, 3201)
        phrase = np.pad(audio, (LENGTH, tail))[-LENGTH:]
        mixed = phrase * rng.uniform(.4, .95) + background() * rng.uniform(0, .25)
        yield label, mixed
        if not label:
            yield 0, background()


def train(args):
    import torch
    from openwakeword.train import Model
    from openwakeword.utils import AudioFeatures
    rng = np.random.default_rng(42)
    torch.manual_seed(42)
    features = AudioFeatures(melspec_model_path=str(args.models / "melspectrogram.onnx"),
                             embedding_model_path=str(args.models / "embedding_model.onnx"),
                             inference_framework="onnx")
    labels, vectors, batch = [], [], []

    def embed():
        pcm = np.clip(np.stack(batch) * 32768, -32768, 32767).astype(np.int16)
        vectors.append(features.embed_clips(pcm, batch_size=32))
        batch.clear()

    for label, clip in examples(args, rng):
        labels.append(label)
        batch.append(clip)
        if len(batch) == 32:
            embed()
    if batch:
        embed()
    x = torch.from_numpy(np.concatenate(vectors)).float()
    y = torch.tensor(labels)
    trainer = Model(input_shape=tuple(x.shape[1:]), seconds_per_example=2)
    # Use the upstream DNN and ONNX exporter with balanced minibatches.
    # Avoid the CLI's dataset downloads, file caches and TFLite conversion.
    model = trainer.model.to(trainer.device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.0003)
    classes = [np.flatnonzero(y.numpy() == label) for label in (0, 1)]
    for _ in range(args.steps):
        ix = np.concatenate([rng.choice(indices, 64) for indices in classes])
        pred = model(x[ix].to(trainer.device)).flatten()
        loss = torch.nn.functional.binary_cross_entropy(pred, y[ix].float().to(trainer.device))
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
    args.output.mkdir(exist_ok=True, parents=True)
    trainer.export_model(model.eval(), "hey_april", str(args.output))
    head = (args.output / "hey_april.onnx").read_bytes()
    Dedicated(args.models, head).accept(np.zeros(RATE, np.float32))
    (args.output / "hey_april.sha256").write_text(sha256(head).hexdigest() + "\n", encoding="ascii")
    print(f"Exported hey_april.onnx and hey_april.sha256 from {len(labels)} examples. Evaluate before installing.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voices", type=Path, required=True)
    parser.add_argument("--background", type=Path, required=True)
    parser.add_argument("--owner", type=Path)
    parser.add_argument("--models", type=Path, default=MODELS)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=50)
    parser.add_argument("--steps", type=int, default=3000)
    args = parser.parse_args()
    if min(args.steps, args.repeats) < 1:
        parser.error("Use positive steps and repeats.")
    train(args)
