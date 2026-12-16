"""Optional standalone wake example. Keep only session-local spectral features."""
from functools import lru_cache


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


def features(samples):
    import numpy as np
    if not 4800 <= len(samples) <= 16000 * 8:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(samples, 400)[::240]
    power = (frames ** 2).mean(axis=1)
    voiced = np.flatnonzero(power > max(.003 ** 2, power.max() * .008))
    if len(voiced) < 14 or not 19 <= voiced[-1] - voiced[0] <= 135:
        return None
    frames = frames[voiced[0]:voiced[-1]+1]
    spectra = np.abs(np.fft.rfft(frames * np.hanning(400), n=512)) ** 2
    bank, dct = _filters()
    sequence = np.log(spectra @ bank + 1e-8) @ dct
    sequence -= sequence.mean(axis=0)
    norms = np.linalg.norm(sequence, axis=1, keepdims=True)
    if np.median(norms) < 1:
        return None
    return sequence / np.maximum(norms, 1e-6)


def matches(reference, candidate):
    """Constrained time warping of two complete greetings. Never match a suffix."""
    import numpy as np
    if reference is None or candidate is None or not .72 <= len(candidate) / len(reference) <= 1.38:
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
