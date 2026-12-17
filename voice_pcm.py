"""Tap conversion. AVAudioConverter carries its filter state across callbacks."""
import math
import sys

import numpy as np

RATE = 16000


def _channel(buffer, index):
    count = int(buffer.frameLength())
    channel = buffer.floatChannelData()[index]
    try:
        return np.frombuffer(channel.as_buffer(count), dtype=np.float32, count=count)
    except (AttributeError, BufferError, TypeError, ValueError):
        return np.fromiter((channel[i] for i in range(count)), dtype=np.float32, count=count)


def strongest(buffer, channels):
    # Hardware interfaces can expose unused inputs, including a silent left.
    if channels == 1:
        return 0
    return max(range(channels), key=lambda i: float(np.max(np.abs(_channel(buffer, i)))))


def resample(samples, rate):
    """Windowed-sinc reference for offline WAVs and non-Mac test taps."""
    x = np.asarray(samples, dtype=np.float32)
    if x.ndim != 1 or not np.isfinite(x).all() or not 8000 <= rate <= 192000:
        raise ValueError("Invalid audio input.")
    if rate == RATE or not len(x):
        return x.copy()
    ratio = rate / RATE
    cutoff = .92 / max(1, ratio)
    radius = math.ceil(48 / cutoff)
    taps = np.arange(-radius, radius + 1)
    padded = np.pad(x, radius, mode="reflect")
    out = np.empty(round(len(x) / ratio), np.float32)
    for start in range(0, len(out), 1024):
        pos = np.arange(start, min(start + 1024, len(out))) * ratio
        index = pos.astype(np.int64)
        distance = taps - (pos - index)[:, None]
        kernel = np.sinc(distance * cutoff) * np.blackman(len(taps))
        block = padded[index[:, None] + taps + radius]
        out[start:start + len(pos)] = np.sum(kernel * block, axis=1) / kernel.sum(axis=1)
    return out


class TapConverter:
    def __init__(self):
        self.converter = self.target = self.channel = None
        self.format = None

    def convert(self, buffer):
        fmt = buffer.format()
        frames = int(buffer.frameLength())
        rate, channels = float(fmt.sampleRate()), int(fmt.channelCount())
        if not 0 < frames <= 32768 or not 8000 <= rate <= 192000 or not 0 < channels <= 64:
            raise ValueError("Invalid microphone format.")
        channel = strongest(buffer, channels)
        self.format = (rate, channels)
        if sys.platform != "darwin":
            return resample(_channel(buffer, channel), rate)
        import AVFoundation as av
        if self.converter is None or not self.converter.inputFormat().isEqual_(fmt):
            self.target = av.AVAudioFormat.alloc().initStandardFormatWithSampleRate_channels_(RATE, 1)
            self.converter = av.AVAudioConverter.alloc().initFromFormat_toFormat_(fmt, self.target)
            if self.converter is None:
                raise ValueError("Unsupported microphone format.")
            self.channel = None
        if channels > 1 and self.channel != channel:
            self.converter.setChannelMap_([channel])
            self.channel = channel
        capacity = math.ceil(frames * RATE / rate) + 512
        output = av.AVAudioPCMBuffer.alloc().initWithPCMFormat_frameCapacity_(self.target, capacity)
        supplied = False

        def supply(_count, _status):
            nonlocal supplied
            if supplied:
                return None, av.AVAudioConverterInputStatus_NoDataNow
            supplied = True
            return buffer, av.AVAudioConverterInputStatus_HaveData

        result = self.converter.convertToBuffer_error_withInputFromBlock_(output, None, supply)
        status = result[0] if isinstance(result, tuple) else result
        if status == av.AVAudioConverterOutputStatus_Error:
            raise ValueError("Microphone conversion failed.")
        return _channel(output, 0).copy() if output.frameLength() else np.empty(0, np.float32)
