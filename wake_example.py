"""Standalone wake examples. Keep only session-local spectral features."""
from functools import lru_cache


MAX_EXAMPLES = 3
MATCH_LIMIT = .058


class SpeechActivity:
    """Locate speech in a bounded 16 kHz turn independently of the tap size."""
    STEP = 320  # 20 ms

    def __init__(self):
        self.tail = None
        self.power = []
        self.first = self.recent = None
        self.last = self.voiced = 0

    def update(self, block):
        import numpy as np
        if self.tail is not None and self.tail.size:
            block = np.concatenate((self.tail, block))
        size = len(block) // self.STEP * self.STEP
        self.tail = block[size:]
        if not size:
            return
        frames = block[:size].reshape(-1, self.STEP)
        self.power.extend(np.mean(frames * frames, axis=1).tolist())
        # A fan or headset can keep every tap above an absolute threshold.
        # Reclassify the onset too, so the first noisy buffer cannot anchor
        # all subsequent greetings. Cap the floor for immediate, loud starts.
        levels = np.asarray(self.power)
        quiet = min(len(levels) // 10, 15)
        floor = np.partition(levels[-150:], quiet)[quiet]
        threshold = max(.003 ** 2, min(.018 ** 2, floor * 5))
        active = np.flatnonzero(levels >= threshold)
        self.voiced = len(active) * self.STEP
        if not len(active):
            self.first = self.recent = None
            self.last = 0
            return
        self.first = int(active[0]) * self.STEP
        self.last = (int(active[-1]) + 1) * self.STEP
        # Only a genuine pause can start a new attempt. Never slide over
        # arbitrary suffixes of an uninterrupted conversation.
        gaps = np.flatnonzero(np.diff(active) > 28)
        self.recent = int(active[gaps[-1] + 1]) * self.STEP if len(gaps) else self.first


@lru_cache(maxsize=1)
def _filters():
    import numpy as np
    # Keep the broad vocal tract envelope. Higher cepstral coefficients
    # were sensitive to pitch changes and short reflections in the room.
    f = np.fft.rfftfreq(512, 1 / 16000)
    edges = (700 * (np.geomspace(1 + 40 / 700, 1 + 5400 / 700, 28) - 1))[:, None]
    ramps = (f - edges[:-1]) / np.diff(edges, axis=0)
    mel = np.maximum(0, np.minimum(ramps[:-1], 1 - ramps[1:]))
    dct = np.cos(np.pi / 26 * (np.arange(26) + .5)[:, None] * np.arange(1, 7))
    return mel.T, dct


def analyse(samples):
    """Return a fixed-size, pace-normalised pattern and a safe review status."""
    import numpy as np
    if len(samples) < 2800:
        return None, "short"
    if len(samples) > 16000 * 8:
        return None, "long"
    # A 25 ms window every 5 ms preserves consonants in a rapid greeting.
    # Measure the active phrase, independently of the microphone block size.
    frames = np.lib.stride_tricks.sliding_window_view(samples, 400)[::80]
    power = (frames ** 2).mean(axis=1)
    floor = np.percentile(power, 15)
    voiced = np.flatnonzero(power > max(.003 ** 2, power.max() * .008, min(.018 ** 2, floor * 5)))
    if not len(voiced):
        return None, "quiet"
    span = voiced[-1] - voiced[0]
    if span > 405:
        return None, "long"
    if len(voiced) < 22 or span < 30:
        return None, "short"
    quiet = frames[power <= min(floor * 1.5, power.max() * .04)]
    frames = frames[voiced[0]:voiced[-1]+1]
    spectra = np.abs(np.fft.rfft(frames * np.hanning(400), n=512)) ** 2
    bank, dct = _filters()
    bands = spectra @ bank
    if len(quiet) >= 12:
        # Estimate stationary noise from the actual pauses in this capture.
        # Keep a soft spectral floor so weak consonants survive subtraction.
        noise = np.abs(np.fft.rfft(quiet[::3] * np.hanning(400), n=512)) ** 2
        bands = np.maximum(bands * .06, bands - noise.mean(axis=0) @ bank)
    # Preserve weaker consonants that distinguish similar vowels in names.
    sequence = np.log(bands + max(bands.max() * 1e-6, 1e-12)) @ dct
    # Average adjacent frames before alignment, retaining the first and
    # last consonants even for very short examples.
    padded = np.pad(sequence, ((2, 2), (0, 0)), mode="edge")
    sequence = np.lib.stride_tricks.sliding_window_view(padded, 5, axis=0).mean(axis=2)
    sequence -= sequence.mean(axis=0)
    # Resample the spectral trajectory, never the waveform. This preserves
    # pitch while removing the overall speaking rate before local alignment.
    positions = np.linspace(0, len(sequence) - 1, 48)
    left = positions.astype(int)
    fraction = (positions - left)[:, None]
    sequence = sequence[left] * (1 - fraction) + sequence[np.ceil(positions).astype(int)] * fraction
    norms = np.linalg.norm(sequence, axis=1, keepdims=True)
    if np.median(norms) < 1:
        return None, "unclear"
    return sequence / np.maximum(norms, 1e-6), "ready"


def features(samples):
    return analyse(samples)[0]


def distance(reference, candidate):
    """Constrained time warping of two complete greetings. Never match a suffix."""
    import numpy as np
    if reference is None or candidate is None:
        return float("inf")
    costs = 1 - reference @ candidate.T
    distance = np.full((len(reference) + 1, len(candidate) + 1), np.inf)
    distance[0, 0] = 0
    for i, row in enumerate(costs, 1):
        for j, cost in enumerate(row, 1):
            if abs(i / len(reference) - j / len(candidate)) < .22:
                distance[i, j] = cost + min(distance[i-1, j-1], .05 + distance[i-1, j], .05 + distance[i, j-1])
    # This optional example can arm a five-second command window by itself.
    # Require close agreement even after time warping. A broad match also
    # accepted similar-sounding phrases such as “hey people”.
    return float(distance[-1, -1]) / max(len(reference), len(candidate))


def matches(reference, candidate):
    return distance(reference, candidate) < MATCH_LIMIT


def compare(examples, candidate):
    """Use the same decision for live attempts and the owner's local test."""
    if not examples or candidate is None:
        return None
    score = min(distance(ref, candidate) for ref in examples)
    if not -1e-6 <= score < float("inf"):
        return None
    score = max(0., score)
    return {"matched": score < MATCH_LIMIT, "distance": round(score, 4), "limit": MATCH_LIMIT}
