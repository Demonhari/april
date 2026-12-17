"""Owner-run "Hey April" classifier training. Local only, no uploads.

Writes only hey_april.onnx and hey_april.sha256, and only when the held-out
gate passes: recall on unseen voices at the runtime threshold, and false
accepts per hour on negative audio that training never saw. Features come
from the same ONNX feature models and the same 80 ms hops as the app.

Requires numpy, onnx, onnxruntime and sherpa-onnx. No PyTorch.
"""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

from evaluate_wake import chunks
from local_voice import MODELS
from voice_pcm import resample
from wake_model import PATIENCE, RATE, THRESHOLD, Dedicated, Features

STEP = Features.STEP
WINDOW = 16
LEAD = 2 * RATE              # context before each phrase, so no window sees padding
POSITIVES = ("Hey April.", "Hey April", "Hey, April.")
# Clearly different phrases only. Greetings that differ by one word
# ("Hi April", "OK April") are neither trained as positives nor negatives.
CONFUSABLES = (
    "Hey Apple.", "Hey able.", "Hey people.", "Hey Abel.", "Hey Ava.", "Hey Avril.", "Hey a pill.",
    "Hey, a prize.", "Hey Siri.", "Hey Alexa.", "Hey, I propose.", "Hey, apricot.", "April.",
    "A pril.", "Hey.", "Hey there.", "Hey, hold on.", "Apple pie.", "In April we travel.",
    "My birthday is in April.", "Hey everyone, April showers.", "I paid the bill.", "Hey, nobody.",
    "Hey, they replied.", "Pay apple.", "Hey, how are you?", "It is April fourth.", "Okay people.",
)
SPEEDS = (.8, .9, 1., 1.1, 1.2, 1.3, 1.4)


def find(root, pattern):
    """Recursive search that also follows symlinked folders (Python 3.11+)."""
    found = []
    for folder, _, _ in os.walk(root, followlinks=True):
        found.extend(Path(folder).glob(pattern))
    return sorted(found)


class Voices:
    """Local sherpa-onnx TTS voice folders (Piper/VITS or Kokoro)."""
    def __init__(self, root, threads):
        import sherpa_onnx as so
        self.engines = []
        for tokens in find(root, "tokens.txt"):
            folder = tokens.parent
            data = folder / "espeak-ng-data"
            if (folder / "voices.bin").is_file():
                model = so.OfflineTtsModelConfig(kokoro=so.OfflineTtsKokoroModelConfig(
                    model=str(next(folder.glob("*.onnx"))), voices=str(folder / "voices.bin"),
                    tokens=str(tokens), data_dir=str(data)), num_threads=threads)
            else:
                onnx = sorted(folder.glob("*.onnx"))
                if len(onnx) != 1:
                    continue
                model = so.OfflineTtsModelConfig(vits=so.OfflineTtsVitsModelConfig(
                    model=str(onnx[0]), tokens=str(tokens), data_dir=str(data)), num_threads=threads)
            tts = so.OfflineTts(so.OfflineTtsConfig(model=model))
            self.engines.append((folder.name, tts))
        if not self.engines:
            raise ValueError("No sherpa-onnx TTS voices found under --voices.")

    def speakers(self, per_voice, held_out):
        """Deterministic, evenly spaced speakers; every held_out-th is never trained on."""
        train, test = [], []
        for index, (_, tts) in enumerate(self.engines):
            count = max(1, int(tts.num_speakers))
            ids = sorted(set(np.linspace(0, count - 1, min(count, per_voice)).round().astype(int).tolist()))
            for n, sid in enumerate(ids):
                (test if n % held_out == held_out - 1 else train).append((index, sid))
        if not test:
            test, train = train[-1:], train[:-1] or train
        return train, test

    def say(self, voice, sid, text, speed):
        tts = self.engines[voice][1]
        audio = tts.generate(text, sid=int(sid), speed=float(speed))
        return resample(np.asarray(audio.samples, np.float32), audio.sample_rate)


def wavs(folder):
    out = []
    for path in find(folder, "*.wav"):
        audio = np.concatenate(list(chunks(path)) or [np.empty(0, np.float32)])
        if len(audio):
            out.append(audio)
    return out


def trim(audio):
    """Speech span of a clean synthetic or isolated owner clip."""
    frames = audio[:len(audio) // 160 * 160].reshape(-1, 160)
    level = np.sqrt(np.mean(frames ** 2, axis=1))
    active = np.flatnonzero(level > max(level.max() * .03, 1e-4))
    if not len(active):
        return audio[:0]
    return audio[active[0] * 160:(active[-1] + 1) * 160]


class Augment:
    def __init__(self, backgrounds, rirs, rng):
        self.backgrounds, self.rirs, self.rng = backgrounds, rirs, rng

    def noise(self, length):
        if not self.backgrounds:
            return np.zeros(length, np.float32)
        clip = self.backgrounds[self.rng.integers(len(self.backgrounds))]
        start = self.rng.integers(max(1, len(clip) - length + 1))
        return np.resize(clip[start:start + length], length).astype(np.float32)

    def __call__(self, speech, lead=LEAD, tail=0, follow=None):
        rng = self.rng
        x = speech * 10 ** (rng.uniform(-10, 6) / 20) / (np.sqrt(np.mean(speech ** 2)) / .05 + 1e-9)
        dry = len(x)
        if self.rirs and rng.random() < .5:
            rir = self.rirs[rng.integers(len(self.rirs))]
            rir = rir[:RATE] / (np.abs(rir).max() + 1e-9)
            x = np.convolve(x, rir)[:len(x) + RATE // 4]
        if rng.random() < .2:   # headset-like narrowband capture
            # Anti-aliased 8 kHz round trip: 16 kHz read as 32 kHz halves the rate.
            x = resample(resample(x.astype(np.float32), 2 * RATE), RATE // 2)[:len(x)]
        after = follow if follow is not None else np.zeros(tail, np.float32)
        audio = np.concatenate((np.zeros(lead, np.float32), x.astype(np.float32), after))
        end = lead + dry
        if rng.random() < .85:
            noise = self.noise(len(audio))
            power = np.mean(x ** 2) / (np.mean(noise ** 2) + 1e-12)
            audio = audio + noise * np.sqrt(power / 10 ** (rng.uniform(5, 30) / 10))
        peak = np.abs(audio).max()
        return (audio / peak * .95 if peak > .95 else audio).astype(np.float32), end


class Head:
    """openWakeWord DNN shape: Linear-LayerNorm-ReLU, one block, sigmoid."""
    def __init__(self, rng, inputs=WINDOW * 96, width=128):
        def linear(n, m):
            return rng.uniform(-1, 1, (n, m)).astype(np.float32) / np.sqrt(n)
        self.p = {"w1": linear(inputs, width), "b1": np.zeros(width, np.float32),
                  "g1": np.ones(width, np.float32), "c1": np.zeros(width, np.float32),
                  "w2": linear(width, width), "b2": np.zeros(width, np.float32),
                  "g2": np.ones(width, np.float32), "c2": np.zeros(width, np.float32),
                  "w3": linear(width, 1), "b3": np.zeros(1, np.float32)}
        self.m = {k: np.zeros_like(v) for k, v in self.p.items()}
        self.v = {k: np.zeros_like(v) for k, v in self.p.items()}
        self.t = 0

    @staticmethod
    def _norm(h, g, c):
        mu = h.mean(axis=1, keepdims=True)
        var = h.var(axis=1, keepdims=True)
        inv = 1 / np.sqrt(var + 1e-5)
        n = (h - mu) * inv
        return n * g + c, (n, inv)

    def logits(self, x, keep=False):
        p = self.p
        x = x.reshape(len(x), -1)
        h1 = x @ p["w1"] + p["b1"]
        n1, s1 = self._norm(h1, p["g1"], p["c1"])
        a1 = np.maximum(n1, 0)
        h2 = a1 @ p["w2"] + p["b2"]
        n2, s2 = self._norm(h2, p["g2"], p["c2"])
        a2 = np.maximum(n2, 0)
        z = (a2 @ p["w3"] + p["b3"])[:, 0]
        if keep:
            self.cache = (x, n1, s1, a1, n2, s2, a2)
        return z

    def scores(self, x):
        out = [1 / (1 + np.exp(-self.logits(x[i:i + 4096]))) for i in range(0, len(x), 4096)]
        return np.concatenate(out) if out else np.empty(0, np.float32)

    @staticmethod
    def _norm_back(d, g, cache):
        n, inv = cache
        dn = d * g
        dh = inv * (dn - dn.mean(axis=1, keepdims=True) - n * (dn * n).mean(axis=1, keepdims=True))
        return dh, (d * n).sum(0), d.sum(0)

    def gradients(self, x, y, weight):
        p = self.p
        z = self.logits(x, keep=True)
        x, n1, s1, a1, n2, s2, a2 = self.cache
        prob = 1 / (1 + np.exp(-z))
        dz = ((prob - y) * weight / weight.sum())[:, None].astype(np.float32)
        g = {"w3": a2.T @ dz, "b3": dz.sum(0)}
        d = (dz @ p["w3"].T) * (n2 > 0)
        dh2, g["g2"], g["c2"] = self._norm_back(d, p["g2"], s2)
        g["w2"], g["b2"] = a1.T @ dh2, dh2.sum(0)
        d = (dh2 @ p["w2"].T) * (n1 > 0)
        dh1, g["g1"], g["c1"] = self._norm_back(d, p["g1"], s1)
        g["w1"], g["b1"] = x.T @ dh1, dh1.sum(0)
        loss = -(weight * (y * np.log(prob + 1e-7) + (1 - y) * np.log(1 - prob + 1e-7))).sum() / weight.sum()
        return float(loss), g

    def step(self, x, y, weight, lr):
        p = self.p
        loss, g = self.gradients(x, y, weight)
        self.t += 1
        for k in p:   # AdamW
            self.m[k] = .9 * self.m[k] + .1 * g[k]
            self.v[k] = .999 * self.v[k] + .001 * g[k] ** 2
            update = (self.m[k] / (1 - .9 ** self.t)) / (np.sqrt(self.v[k] / (1 - .999 ** self.t)) + 1e-8)
            decay = 1e-4 * p[k] if k.startswith("w") else 0
            p[k] = (p[k] - lr * (update + decay)).astype(np.float32)
        return loss

    def snapshot(self):
        return {k: v.copy() for k, v in self.p.items()}

    def onnx(self, params):
        import onnx
        from onnx import TensorProto, helper, numpy_helper
        nodes = [
            helper.make_node("Flatten", ["x"], ["f"], axis=1),
            helper.make_node("Gemm", ["f", "w1", "b1"], ["h1"]),
            helper.make_node("LayerNormalization", ["h1", "g1", "c1"], ["n1"], axis=-1, epsilon=1e-5),
            helper.make_node("Relu", ["n1"], ["a1"]),
            helper.make_node("Gemm", ["a1", "w2", "b2"], ["h2"]),
            helper.make_node("LayerNormalization", ["h2", "g2", "c2"], ["n2"], axis=-1, epsilon=1e-5),
            helper.make_node("Relu", ["n2"], ["a2"]),
            helper.make_node("Gemm", ["a2", "w3", "b3"], ["z"]),
            helper.make_node("Sigmoid", ["z"], ["score"]),
        ]
        graph = helper.make_graph(
            nodes, "hey_april",
            [helper.make_tensor_value_info("x", TensorProto.FLOAT, ["batch", WINDOW, 96])],
            [helper.make_tensor_value_info("score", TensorProto.FLOAT, ["batch", 1])],
            [numpy_helper.from_array(v.astype(np.float32), k) for k, v in params.items()])
        model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)],
                                  producer_name="april-train-hey-april")
        model.ir_version = 8
        onnx.checker.check_model(model)
        return model.SerializeToString()


def windows(sequence, ends):
    """Classifier inputs that end at the given hop indexes (inclusive)."""
    return np.stack([sequence[end - WINDOW + 1:end + 1] for end in ends]).astype(np.float32)


def activations(scores, threshold):
    """Runtime rule: PATIENCE consecutive scores, then the streak restarts."""
    count = streak = 0
    for score in scores:
        streak = streak + 1 if score >= threshold else 0
        if streak == PATIENCE:
            count, streak = count + 1, 0
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--voices", type=Path, required=True, help="sherpa-onnx TTS voice folders")
    parser.add_argument("--background", type=Path, required=True, help="speech and room-noise WAVs")
    parser.add_argument("--validation", type=Path, help="long negative WAVs never used for training")
    parser.add_argument("--validation-features", type=Path, help="(T, 96) negative feature array")
    parser.add_argument("--negative-features", type=Path, action="append", default=[],
                        help="(N, 16, 96) or (T, 96) negative feature arrays, memory-mapped")
    parser.add_argument("--owner", type=Path, help="isolated owner greetings, at most 2 s each")
    parser.add_argument("--rirs", type=Path, help="room impulse response WAVs")
    parser.add_argument("--models", type=Path, default=MODELS)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--speakers", type=int, default=60, help="speakers per multi-speaker voice")
    parser.add_argument("--augment", type=int, default=3, help="noisy copies per synthetic clip")
    parser.add_argument("--steps", type=int, default=6000)
    parser.add_argument("--max-negative-weight", type=float, default=30.)
    parser.add_argument("--max-false-accepts-per-hour", type=float, default=.5)
    parser.add_argument("--min-recall", type=float, default=.85)
    parser.add_argument("--min-validation-hours", type=float, default=1.)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    if (args.validation is None) == (args.validation_features is None):
        parser.error("Give exactly one of --validation or --validation-features.")
    if min(args.steps, args.speakers, args.augment) < 1:
        parser.error("Use positive steps, speakers and augment counts.")

    rng = np.random.default_rng(args.seed)
    features = Features(args.models, args.threads)
    backgrounds = wavs(args.background)
    if not backgrounds:
        parser.error("Supply general speech and noise WAVs in --background.")
    augment = Augment(backgrounds, wavs(args.rirs) if args.rirs else [], rng)
    voices = Voices(args.voices, args.threads)
    train_speakers, test_speakers = voices.speakers(args.speakers, held_out=6)
    print(f"{len(voices.engines)} voices, {len(train_speakers)} training and {len(test_speakers)} held-out speakers",
          flush=True)

    def positive(speech, follow_rng):
        # Following sound enters windows 1-3 hops after the name, as it does
        # for a joined question at runtime.
        if follow_rng.random() < .5:
            follow = augment.noise(RATE)
        else:
            other = backgrounds[follow_rng.integers(len(backgrounds))]
            start = follow_rng.integers(max(1, len(other) - RATE + 1))
            follow = np.resize(other[start:start + RATE], RATE).astype(np.float32) * .5
        audio, end = augment(speech, follow=follow)
        sequence = features(audio)
        last = int(np.ceil(end / STEP)) - 1
        return sequence, [k for k in range(last, last + 4) if WINDOW - 1 <= k < len(sequence)]

    def negative(speech):
        audio, _ = augment(speech, tail=RATE // 2)
        sequence = features(audio)
        return sequence, list(range(WINDOW - 1, len(sequence)))

    def synthesize(speakers, copies):
        pos, neg = [], []
        for n, (voice, sid) in enumerate(speakers):
            for i, speed in enumerate(SPEEDS):
                phrase = trim(voices.say(voice, sid, POSITIVES[(n + i) % len(POSITIVES)], speed))
                confusable = trim(voices.say(voice, sid, CONFUSABLES[(n * len(SPEEDS) + i) % len(CONFUSABLES)], speed))
                for _ in range(copies):
                    if len(phrase):
                        pos.append(positive(phrase, rng))
                    if len(confusable):
                        neg.append(negative(confusable))
            if n % 10 == 9:
                print(f"  synthesized {n + 1}/{len(speakers)} speakers", flush=True)
        return pos, neg

    train_pos, train_neg = synthesize(train_speakers, args.augment)
    test_pos, test_neg = synthesize(test_speakers, 1)
    if args.owner:
        owner = [trim(clip) for clip in wavs(args.owner)]
        if any(len(clip) > 2 * RATE for clip in owner):
            parser.error("Trim each owner greeting to at most two seconds.")
        for index, clip in enumerate(owner):
            target = test_pos if index % 4 == 3 else train_pos
            for _ in range(1 if target is test_pos else 4 * args.augment):
                target.append(positive(clip, rng))
        print(f"{len(owner)} owner greetings, every fourth held out", flush=True)
    for clip in backgrounds:
        for start in range(0, len(clip), 30 * RATE):
            sequence = features(np.concatenate((np.zeros(LEAD, np.float32), clip[start:start + 30 * RATE])))
            train_neg.append((sequence, list(range(WINDOW - 1 + LEAD // STEP, len(sequence)))))

    external = []
    for path in args.negative_features:
        array = np.load(path, mmap_mode="r")
        if array.ndim == 2 and array.shape[1] == 96:
            external.append(("continuous", array))
        elif array.ndim == 3 and array.shape[1:] == (WINDOW, 96):
            external.append(("windows", array))
        else:
            parser.error(f"Unsupported negative feature shape {array.shape} in {path}.")

    if args.validation_features:
        stream = np.load(args.validation_features, mmap_mode="r")
        if stream.ndim != 2 or stream.shape[1] != 96:
            parser.error("--validation-features must be a (T, 96) array.")
        # Each chunk carries WINDOW - 1 rows of context so no window is lost or counted twice.
        validation = [(np.asarray(stream[max(0, i - WINDOW + 1):i + 45000], np.float32), WINDOW - 1)
                      for i in range(0, len(stream), 45000)]
        hours = len(stream) * STEP / RATE / 3600
    else:
        validation, seconds = [], 0.
        for clip in wavs(args.validation):
            seconds += len(clip) / RATE
            for start in range(0, len(clip), 60 * RATE):
                part = clip[max(0, start - LEAD):start + 60 * RATE]
                sequence = features(part if start else np.concatenate((np.zeros(LEAD, np.float32), part)))
                # Rows before LEAD // STEP are context already counted in the previous chunk.
                validation.append((sequence, LEAD // STEP))
        hours = seconds / 3600
    if hours < args.min_validation_hours:
        parser.error(f"Validation negatives cover {hours:.2f} h; at least {args.min_validation_hours} h is required "
                     "for a false-accept estimate.")

    def flatten(items):
        return [(s, k) for s, ends in items for k in ends]
    pos_index, neg_index = flatten(train_pos), flatten(train_neg)
    if not pos_index or not neg_index:
        parser.error("Training produced no positive or negative windows.")
    print(f"{len(pos_index)} positive and {len(neg_index)} negative training windows; "
          f"{hours:.2f} h validation negatives", flush=True)

    def batch(index, count):
        picks = rng.integers(len(index), size=count)
        return windows_from([index[i] for i in picks])

    def windows_from(pairs):
        return np.stack([s[k - WINDOW + 1:k + 1] for s, k in pairs]).astype(np.float32)

    def external_batch(count):
        kind, array = external[rng.integers(len(external))]
        if kind == "windows":
            return np.asarray(array[np.sort(rng.integers(len(array), size=count))], np.float32)
        starts = np.sort(rng.integers(len(array) - WINDOW, size=count))
        return np.stack([array[s:s + WINDOW] for s in starts]).astype(np.float32)

    def recall(head, items):
        hits = 0
        for sequence, ends in items:
            first = ends[0] if ends else len(sequence)
            span = range(max(WINDOW - 1, first - 6), min(len(sequence), first + 6))
            hits += activations(head.scores(windows(sequence, list(span))), THRESHOLD) > 0
        return hits / max(1, len(items))

    def false_accepts(head):
        total = 0
        for sequence, first in validation:
            if len(sequence) > first:
                total += activations(head.scores(windows(sequence, range(first, len(sequence)))), THRESHOLD)
        return total / hours

    def confusable_accepts(head):
        return sum(activations(head.scores(windows(s, ends)), THRESHOLD) > 0 for s, ends in test_neg if ends)

    head = Head(rng)
    best = None
    checks = sorted(set(np.linspace(args.steps // 2, args.steps, 10).astype(int).tolist()))
    for step in range(1, args.steps + 1):
        x_pos = batch(pos_index, 256)
        parts = [batch(neg_index, 768 if not external else 384)]
        if external:
            parts.append(external_batch(384))
        x_neg = np.concatenate(parts)
        x = np.concatenate((x_pos, x_neg))
        y = np.concatenate((np.ones(len(x_pos)), np.zeros(len(x_neg)))).astype(np.float32)
        ramp = 1 + (args.max_negative_weight - 1) * min(1., step / (.6 * args.steps))
        weight = np.where(y == 1, 1., ramp * len(x_pos) / len(x_neg)).astype(np.float32)
        progress = step / args.steps
        lr = 1e-3 * min(1., step / (.05 * args.steps)) * (.5 * (1 + np.cos(np.pi * progress)) * .95 + .05)
        loss = head.step(x, y, weight, lr)
        if step in checks:
            r, fa, conf = recall(head, test_pos), false_accepts(head), confusable_accepts(head)
            passed = r >= args.min_recall and fa <= args.max_false_accepts_per_hour
            print(f"step {step}: loss={loss:.4f} held-out recall={r:.1%} false_accepts/hour={fa:.2f} "
                  f"held-out confusables accepted={conf}/{len(test_neg)}{' PASS' if passed else ''}", flush=True)
            key = (passed, r if fa <= args.max_false_accepts_per_hour else -fa, -fa)
            if best is None or key > best[0]:
                best = (key, head.snapshot(), r, fa, conf)

    (passed, _, _), params, r, fa, conf = best
    if not passed:
        print(f"No checkpoint met the gate (recall >= {args.min_recall:.0%} and <= "
              f"{args.max_false_accepts_per_hour} false accepts/hour). Best: recall={r:.1%}, "
              f"false_accepts/hour={fa:.2f}. Nothing was exported.", flush=True)
        return 2

    model = head.onnx(params)
    # The exported graph must reproduce the training network exactly.
    check = Head(rng)
    check.p = params
    probe = windows_from([pos_index[i] for i in rng.integers(len(pos_index), size=64)])
    import onnxruntime as ort
    exported = ort.InferenceSession(model, providers=["CPUExecutionProvider"]).run(None, {"x": probe})[0][:, 0]
    if np.abs(exported - check.scores(probe)).max() > 1e-4:
        print("Exported model differs from the trained network. Nothing was exported.", flush=True)
        return 3
    Dedicated(args.models, model).accept(np.zeros(RATE, np.float32))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "hey_april.onnx").write_bytes(model)
    (args.output / "hey_april.sha256").write_text(sha256(model).hexdigest() + "\n", encoding="ascii")
    print(f"Exported hey_april.onnx: held-out recall={r:.1%}, false_accepts/hour={fa:.2f}, "
          f"held-out confusables accepted={conf}/{len(test_neg)}. Run evaluate_wake.py on your own "
          "recordings before installing.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
