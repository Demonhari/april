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


class ChannelChoice:
    """Hold one input channel. Switching per buffer would splice two microphones.

    Interfaces can expose unused inputs, including a silent left channel. Pick
    the first channel with signal and move only when another stays at least
    SWITCH_DB louder for HOLD seconds.
    """
    SWITCH_DB = 10.
    HOLD = 1.
    FLOOR = 1e-10

    def __init__(self):
        self.channels = self.channel = None
        self.louder = 0

    def select(self, buffer, channels, rate):
        if channels == 1:
            return 0
        if channels != self.channels:
            self.channels, self.channel, self.louder = channels, None, 0
        power = [float(np.mean(np.square(_channel(buffer, i), dtype=np.float64))) for i in range(channels)]
        best = int(np.argmax(power))
        if self.channel is None:
            if power[best] <= self.FLOOR:
                return best
            self.channel = best
        elif best != self.channel and power[best] > max(self.FLOOR, power[self.channel]) * 10 ** (self.SWITCH_DB / 10):
            self.louder += int(buffer.frameLength())
            if self.louder >= round(self.HOLD * rate):
                self.channel, self.louder = best, 0
        else:
            self.louder = 0
        return self.channel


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
        self.choice = ChannelChoice()

    def convert(self, buffer):
        fmt = buffer.format()
        frames = int(buffer.frameLength())
        rate, channels = float(fmt.sampleRate()), int(fmt.channelCount())
        if not 0 < frames <= 32768 or not 8000 <= rate <= 192000 or not 0 < channels <= 64:
            raise ValueError("Invalid microphone format.")
        channel = self.choice.select(buffer, channels, rate)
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
