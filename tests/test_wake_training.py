"""Owner training tools: runtime parity, gradients, export and the false-accept rule. Offline."""
import importlib.util
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import train_hey_april as train  # noqa: E402
import wake_model  # noqa: E402

MODELS = ROOT / ".april-build" / "voice-models"
HAVE_FEATURES = all((MODELS / n).is_file() for n in ("melspectrogram.onnx", "embedding_model.onnx"))
HAVE_RUNTIME = importlib.util.find_spec("onnxruntime") is not None
HAVE_ONNX = importlib.util.find_spec("onnx") is not None


class TrainingRuleTests(unittest.TestCase):
    def test_false_accepts_use_the_runtime_patience_rule(self):
        self.assertEqual(wake_model.PATIENCE, 2)
        self.assertEqual(train.activations([.6, .4, .6, .4], .5), 0)
        self.assertEqual(train.activations([.6, .6, .6, .6], .5), 2)
        self.assertEqual(train.activations([.6, .6, .6, .1, .6, .6], .5), 2)

    def test_windows_end_at_the_requested_hop(self):
        sequence = np.arange(40 * 96, dtype=np.float32).reshape(40, 96)
        block, = train.windows(sequence, [20])
        self.assertEqual(block.shape, (train.WINDOW, 96))
        np.testing.assert_array_equal(block[-1], sequence[20])
        np.testing.assert_array_equal(block[0], sequence[20 - train.WINDOW + 1])

    def test_trim_keeps_only_the_spoken_span(self):
        audio = np.concatenate((np.zeros(1600), np.full(3200, .2), np.zeros(1600))).astype(np.float32)
        self.assertEqual(len(train.trim(audio)), 3200)
        self.assertEqual(len(train.trim(np.zeros(800, np.float32))), 0)

    def test_head_gradients_match_finite_differences(self):
        rng = np.random.default_rng(0)
        head = train.Head(rng, width=8)
        for key in head.p:
            head.p[key] = head.p[key].astype(np.float64) + rng.normal(0, .05, head.p[key].shape)
        x = rng.normal(0, 1, (6, train.WINDOW, 96))
        y = np.array([1, 0, 1, 0, 0, 1], np.float64)
        weight = np.array([1, 3, 1, 3, 3, 1], np.float64)
        _, grads = head.gradients(x, y, weight)

        def loss():
            z = head.logits(x)
            prob = 1 / (1 + np.exp(-z))
            return -(weight * (y * np.log(prob + 1e-7) + (1 - y) * np.log(1 - prob + 1e-7))).sum() / weight.sum()
        for key in ("w1", "g1", "c1", "w2", "b2", "w3", "b3"):
            index = tuple(rng.integers(n) for n in head.p[key].shape)
            original = head.p[key][index]
            head.p[key][index] = original + 1e-6
            up = loss()
            head.p[key][index] = original - 1e-6
            down = loss()
            head.p[key][index] = original
            self.assertAlmostEqual(grads[key][index], (up - down) / 2e-6, places=5, msg=key)

    @unittest.skipUnless(HAVE_ONNX and HAVE_RUNTIME, "onnx and onnxruntime are owner training dependencies")
    def test_exported_graph_reproduces_the_trained_network(self):
        import onnxruntime as ort
        rng = np.random.default_rng(1)
        head = train.Head(rng)
        x = rng.normal(0, 3, (32, train.WINDOW, 96)).astype(np.float32)
        y = (rng.random(32) > .5).astype(np.float32)
        for _ in range(5):
            head.step(x, y, np.ones(32, np.float32), 1e-3)
        model = head.onnx(head.snapshot())
        session = ort.InferenceSession(model, providers=["CPUExecutionProvider"])
        self.assertEqual(session.get_inputs()[0].shape[1:], [train.WINDOW, 96])
        exported = session.run(None, {"x": x})[0][:, 0]
        np.testing.assert_allclose(exported, head.scores(x), atol=1e-5)


@unittest.skipUnless(HAVE_FEATURES and HAVE_RUNTIME, "requires the built openWakeWord feature models")
class FeatureParityTests(unittest.TestCase):
    def test_batch_features_equal_the_streaming_detector(self):
        rng = np.random.default_rng(2)
        audio = (rng.standard_normal(1280 * 30) * .05).astype(np.float32)
        audio[12000:20000] += np.sin(np.arange(8000) * .3).astype(np.float32) * .3
        batch = wake_model.Features(MODELS)(audio)
        seen = []

        class Head:
            def get_inputs(self):
                return [type("I", (), {"name": "x", "shape": [1, 16, 96]})()]

            def run(self, _, feed):
                seen.append(feed["x"][0, -1].copy())
                return [np.zeros((1, 1), np.float32)]
        detector = wake_model.Dedicated.__new__(wake_model.Dedicated)
        detector.mel = wake_model.Features(MODELS).mel
        detector.embedding = wake_model.Features(MODELS).embedding
        detector.head, detector.window, detector.threshold = Head(), 16, .5
        detector.reset(0)
        for i in range(0, len(audio), 777):
            detector.accept(audio[i:i + 777])
        stream = np.array(seen)
        self.assertEqual(len(stream), len(batch) - 5)
        np.testing.assert_allclose(batch[5:], stream, atol=1e-4)


if __name__ == "__main__":
    unittest.main()
