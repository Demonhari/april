"""Streaming acoustic detectors. Sample positions refer to the listener's clock."""
from hashlib import sha256
from pathlib import Path

import numpy as np

RATE = 16000
# Tune only with scripts/evaluate_wake.py, including the long negative controls.
THRESHOLD = .5
PATIENCE = 2
KWS_THRESHOLD = .33


def verified_head(directory):
    try:
        model = (directory / "hey_april.onnx").read_bytes()
        expected = (directory / "hey_april.sha256").read_text("ascii").split()[0]
        if model and sha256(model).hexdigest() == expected.lower():
            return model
    except (OSError, UnicodeError, IndexError):
        pass
    return None


def make_detector(directory, threshold=None):
    directory = Path(directory)
    head = verified_head(directory)
    if head:
        try:
            return Dedicated(directory, head, THRESHOLD if threshold is None else threshold)
        except Exception:
            # Optional, incompatible model. Never download a replacement.
            pass
    return KeywordDetector(directory, KWS_THRESHOLD if threshold is None else threshold)


class KeywordDetector:
    name = "fallback"

    def __init__(self, directory, threshold=KWS_THRESHOLD):
        from sherpa_onnx import KeywordSpotter
        self.engine = KeywordSpotter(
            tokens=str(directory / "tokens.txt"), keywords_file=str(directory / "keywords.txt"),
            keywords_score=1.8, keywords_threshold=threshold, num_trailing_blanks=0,
            num_threads=1, provider="cpu",
            **{name: str(directory / (name + ".onnx")) for name in ("encoder", "decoder", "joiner")})
        self.reset(0)

    def reset(self, position):
        # Playback can leave unprocessed lookahead in the feature extractor.
        self.stream = self.engine.create_stream()
        self.decoded = position
        self.score = 0.

    def accept(self, audio):
        self.score = 0.
        self.stream.accept_waveform(RATE, audio)
        while self.engine.is_ready(self.stream):
            self.engine.decode_stream(self.stream)
            self.decoded += 5120
            # Read once, before reset. 1.13.8 exposes no posterior, only a
            # thresholded result. Its keyword-spotter.py resets after each hit.
            result = self.engine.keyword_spotter.get_result(self.stream)
            if result.keyword:
                self.engine.reset_stream(self.stream)
                if result.keyword.strip() == "APRIL" and result.timestamps:
                    self.score = 1.
                    # Pinned encoder decode_chunk_len=32 (320 ms), 40 ms
                    # token frames. The decoder's frame_offset restarts after
                    # 1.5 s silence. The first blank after the last token is
                    # in THIS chunk, even when the token was in the previous one.
                    blank = round(result.timestamps[-1] * RATE) + 640
                    return self.decoded - 5120 + blank % 5120
        return None


class Features:
    """Batch form of Dedicated's streaming features, for owner-run training.

    Row k equals the embedding Dedicated computes after its k-th 80 ms hop.
    The melspectrogram model is frame-local, so one call over the whole clip
    yields the same rows as the streaming calls.
    """
    STEP = 1280

    def __init__(self, directory, threads=1):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = threads
        directory = Path(directory)
        self.mel = ort.InferenceSession(str(directory / "melspectrogram.onnx"), opts, providers=["CPUExecutionProvider"])
        self.embedding = ort.InferenceSession(str(directory / "embedding_model.onnx"), opts,
                                              providers=["CPUExecutionProvider"])

    def _mels(self, pcm):
        if len(pcm) < 400:
            return np.empty((0, 32), np.float32)
        return Dedicated._run(self.mel, pcm[None]).reshape(-1, 32) / 10 + 2

    def __call__(self, audio):
        pcm = np.clip(np.asarray(audio, np.float32) * 32768, -32768, 32767).astype(np.int16).astype(np.float32)
        hops = len(pcm) // self.STEP
        if not hops:
            return np.empty((0, 96), np.float32)
        first = self._mels(pcm[:self.STEP])
        rest = self._mels(pcm[self.STEP - 480:hops * self.STEP])[:8 * (hops - 1)]
        mels = np.concatenate((np.ones((76, 32), np.float32), first, rest))
        ends = len(first) + 76 + 8 * np.arange(hops)
        windows = np.stack([mels[end - 76:end] for end in ends])[:, :, :, None]
        out = []
        for i in range(0, len(windows), 256):
            out.append(Dedicated._run(self.embedding, windows[i:i + 256]).reshape(-1, 96))
        return np.concatenate(out).astype(np.float32)


class Dedicated:
    name = "dedicated"
    STEP = 1280

    def __init__(self, directory, head, threshold=THRESHOLD):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1

        def session(source):
            return ort.InferenceSession(source, opts, providers=["CPUExecutionProvider"])

        self.mel = session(str(directory / "melspectrogram.onnx"))
        self.embedding = session(str(directory / "embedding_model.onnx"))
        self.head = session(head)
        _, self.window, width = self.head.get_inputs()[0].shape
        if width != 96 or not 1 <= self.window <= 120:
            raise ValueError("Unsupported wake embedding shape")
        self.threshold = threshold
        self.reset(0)
        self._run(self.head, self.features[None]).item()

    @staticmethod
    def _run(model, data):
        return model.run(None, {model.get_inputs()[0].name: data})[0]

    def reset(self, position):
        self.position = position
        self.remainder = self.overlap = np.empty(0, np.float32)
        self.mels = np.ones((76, 32), np.float32)
        self.features = np.zeros((self.window, 96), np.float32)
        self.streak = self.frames = 0
        self.score = 0.

    def accept(self, audio):
        # openWakeWord 0.6.0 model.py Model.predict and utils.py
        # AudioFeatures._streaming_features: 80 ms hops, 3 preceding
        # 10 ms strides, 76 x 32 mel window, one 96-vector every 8 rows.
        self.score = 0.
        self.remainder = np.concatenate((self.remainder, audio))
        while len(self.remainder) >= self.STEP:
            frame = self.remainder[:self.STEP]
            self.remainder = self.remainder[self.STEP:]
            self.position += self.STEP
            pcm = np.concatenate((self.overlap, frame))
            self.overlap = frame[-480:].copy()
            pcm = np.clip(pcm * 32768, -32768, 32767).astype(np.int16).astype(np.float32)
            mel = self._run(self.mel, pcm[None]).reshape(-1, 32) / 10 + 2
            self.mels = np.concatenate((self.mels, mel))[-76:]
            self.features[:-1] = self.features[1:]
            self.features[-1] = self._run(self.embedding, self.mels[None, :, :, None]).reshape(96)
            self.frames += 1
            score = self._run(self.head, self.features[None]).item() if self.frames > 5 else 0.
            self.score = max(self.score, score)
            self.streak = self.streak + 1 if score >= self.threshold else 0
            if self.streak == PATIENCE:
                # Classifiers have no token alignment. Use the first positive
                # frame's end, preserving speech during the patience interval.
                end = self.position - (PATIENCE - 1) * self.STEP
                self.streak = 0
                return end
        return None
