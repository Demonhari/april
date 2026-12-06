"""Native echo-cancelled PCM adapter for an explicitly authorized cloud session.

No WebView media access or audio files. The microphone permission is requested
only after the owner starts a separately reviewed real-time session.
"""
from array import array
import math
import sys
import threading

from native_duplex import DuplexAudio
from realtime_voice import RATE, RealtimeVoiceError


def float_pcm16(samples):
    values = array("h", (int(max(-1, min(1, float(value) if math.isfinite(float(value)) else 0)) * 32767)
                         for value in samples))
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def pcm16_float(pcm):
    values = array("h")
    values.frombytes(pcm)
    if sys.byteorder != "little":
        values.byteswap()
    return [value / 32768 for value in values]


class NativeRealtimeAudio(DuplexAudio):
    def __init__(self):
        super().__init__()
        self._input_converter = None
        self._pcm_format = None
        self._played_by_item = {}

    def _permission(self):
        granted, done = [False], threading.Event()

        def request():
            if self._closed:
                done.set()
                return True
            status = self.audio.AVCaptureDevice.authorizationStatusForMediaType_(self.audio.AVMediaTypeAudio)
            if status == self.audio.AVAuthorizationStatusAuthorized:
                granted[0] = True
                done.set()
            elif status == self.audio.AVAuthorizationStatusNotDetermined:
                def result(allowed):
                    granted[0] = bool(allowed)
                    done.set()
                self.audio.AVCaptureDevice.requestAccessForMediaType_completionHandler_(self.audio.AVMediaTypeAudio, result)
            else:
                done.set()
            return True

        if not self._call(request) or not done.wait(30) or not granted[0] or self._closed:
            raise RealtimeVoiceError("Microphone permission is required. Allow APRIL in macOS Privacy & Security, then start again.")

    def start(self, receiver, error):
        self._permission()

        def begin():
            if self._closed:
                return False
            self._pcm_format = self.audio.AVAudioFormat.alloc().initStandardFormatWithSampleRate_channels_(float(RATE), 1)

            def receive(buffer, _when):
                with self.lock:
                    if self._closed:
                        return
                source = buffer.format()
                rate, count = float(source.sampleRate()), int(buffer.frameLength())
                if not math.isfinite(rate) or rate <= 0 or not 0 < count <= 8192:
                    raise RealtimeVoiceError("The microphone supplied an unsupported audio format.")
                if self._input_converter is None or not self._input_converter.inputFormat().isEqual_(source):
                    self._input_converter = self.audio.AVAudioConverter.alloc().initFromFormat_toFormat_(source, self._pcm_format)
                if self._input_converter is None:
                    raise RealtimeVoiceError("The microphone audio could not be converted.")
                capacity = math.ceil(count * RATE / rate) + 512
                if capacity > 8192:
                    raise RealtimeVoiceError("The microphone buffer exceeded its limit.")
                output = self.audio.AVAudioPCMBuffer.alloc().initWithPCMFormat_frameCapacity_(self._pcm_format, capacity)
                supplied = [False]

                def supply(_count, _status):
                    if supplied[0]:
                        return None, self.audio.AVAudioConverterInputStatus_NoDataNow
                    supplied[0] = True
                    return buffer, self.audio.AVAudioConverterInputStatus_HaveData

                converted = self._input_converter.convertToBuffer_error_withInputFromBlock_(output, None, supply)
                status = converted[0] if isinstance(converted, tuple) else converted
                if status == self.audio.AVAudioConverterOutputStatus_Error:
                    raise RealtimeVoiceError("Microphone conversion failed.")
                length = int(output.frameLength())
                if length:
                    channel = output.floatChannelData()[0]
                    pcm = float_pcm16(channel[index] for index in range(length))
                    # Native input buffers can be larger than a transport packet.
                    for offset in range(0, len(pcm), 4096):
                        receiver(pcm[offset:offset + 4096])

            super(NativeRealtimeAudio, self).start(receive, error, self)
            return True

        if not self._call(begin):
            raise RealtimeVoiceError("The echo-cancelled microphone could not start. Check your audio device and try again.")

    def play(self, pcm, item):
        if not isinstance(pcm, bytes) or not pcm or len(pcm) % 2 or len(pcm) > 196608:
            raise RealtimeVoiceError("The returned audio exceeded the native playback limit.")

        def enqueue():
            with self.lock:
                if self._closed or self.player is None:
                    return False
                generation = self._play_generation
                if self._queued_seconds + len(pcm) / (RATE * 2) > 30:
                    raise RealtimeVoiceError("Real-time playback fell behind. Start a new session.")
                self._played_by_item.setdefault(item, 0)
                while len(self._played_by_item) > 64:
                    self._played_by_item.pop(next(iter(self._played_by_item)))
            # DataPlayedBack callbacks provide a conservative heard position.
            # Split into <=100 ms input buffers for fine interruption granularity.
            # Unconfirmed playback is removed conservatively from remote context.
            for offset in range(0, len(pcm), 4800):
                with self.lock:
                    if self._closed or generation != self._play_generation:
                        return False
                values = pcm16_float(pcm[offset:offset + 4800])
                buffer = self.audio.AVAudioPCMBuffer.alloc().initWithPCMFormat_frameCapacity_(self._pcm_format, len(values))
                buffer.setFrameLength_(len(values))
                channel = buffer.floatChannelData()[0]
                for index, value in enumerate(values):
                    channel[index] = value
                output = self._converted(buffer)
                frames = int(output.frameLength())
                if not frames:
                    continue
                duration = frames / 48000
                with self.lock:
                    self._pending += 1
                    self._queued_seconds += duration

                def played(_kind, frames=frames, duration=duration):
                    with self.lock:
                        if generation == self._play_generation and not self._closed:
                            self._played_by_item[item] = self._played_by_item.get(item, 0) + frames
                            self._pending = max(0, self._pending - 1)
                            self._queued_seconds = max(0, self._queued_seconds - duration)

                self.player.scheduleBuffer_completionCallbackType_completionHandler_(
                    output, self.audio.AVAudioPlayerNodeCompletionDataPlayedBack, played)
            if not self.player.isPlaying():
                self.player.play()
            return True

        if not self._call(enqueue):
            raise RealtimeVoiceError("Native real-time playback stopped. Start a new session.")

    def interrupt(self, item):
        def stop():
            with self.lock:
                heard = self._played_by_item.get(item, 0) * 1000 // 48000
                self._play_generation += 1
                self._pending = 0
                self._queued_seconds = 0
                self._played_by_item.clear()
                self.converter = None
                if self.player is not None:
                    self.player.stop()
                return heard
        heard = self._call(stop)
        if type(heard) is not int:
            raise RealtimeVoiceError("Native audio could not be interrupted.")
        return heard

    def playback_complete(self, item):
        """Whether all queued output has actually reached the audio device."""
        with self.lock:
            return item in self._played_by_item and self._pending == 0 and not self._closed
