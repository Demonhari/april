"""Standalone wake examples. Keep only session-local spectral features."""
from functools import lru_cache


MAX_EXAMPLES = 3


@lru_cache(maxsize=1)
def _filters():
    import numpy as np
    # Triangular mel filterbank and the first 12 non-energy cepstral coefficients.
    f = np.fft.rfftfreq(512, 1 / 16000)
    edges = (700 * (np.geomspace(1 + 100 / 700, 1 + 7400 / 700, 28) - 1))[:, None]
    ramps = (f - edges[:-1]) / np.diff(edges, axis=0)
    mel = np.maximum(0, np.minimum(ramps[:-1], 1 - ramps[1:]))
    dct = np.cos(np.pi / 26 * (np.arange(26) + .5)[:, None] * np.arange(1, 13))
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
    voiced = np.flatnonzero(power > max(.003 ** 2, power.max() * .008))
    if not len(voiced):
        return None, "quiet"
    span = voiced[-1] - voiced[0]
    if span > 405:
        return None, "long"
    if len(voiced) < 22 or span < 30:
        return None, "short"
    frames = frames[voiced[0]:voiced[-1]+1]
    spectra = np.abs(np.fft.rfft(frames * np.hanning(400), n=512)) ** 2
    bank, dct = _filters()
    bands = spectra @ bank
    # Preserve weaker consonants that distinguish similar vowels in names.
    sequence = np.log(bands + max(bands.max() * 1e-7, 1e-12)) @ dct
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


def matches(reference, candidate):
    """Constrained time warping of two complete greetings. Never match a suffix."""
    import numpy as np
    if reference is None or candidate is None:
        return False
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
    return distance[-1, -1] / max(len(reference), len(candidate)) < .085
