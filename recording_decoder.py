"""Bounded local recording reads for the documented client video_read protocol.

Decoder input and output use pipes only. FFmpeg cannot dereference network or
filesystem URLs embedded in a recording. A non-streamable container fails
closed; it is never retried with relaxed protocol permissions.
"""
import base64
from fractions import Fraction
import io
import json
import math
import re
import shutil
import subprocess
import time

from chat import ChatError


class RecordingError(ChatError):
    pass


MAX_DURATION = 600
MAX_FRAMES = 12
MAX_FRAME_PIXELS = 1280 * 720
MAX_SEGMENT_SECONDS = 30
MAX_SEGMENT_BYTES = 16 * 1024 * 1024


def decoder_status():
    return {"available": bool(shutil.which("ffmpeg") and shutil.which("ffprobe")),
            "requirement": "Install FFmpeg and FFprobe to inspect video recordings locally.",
            "max_video_seconds": MAX_DURATION, "max_frames_per_read": MAX_FRAMES}


def _run(program, args, raw, *, timeout=20, max_bytes=4 * 1024 * 1024, frame_time=False):
    executable = shutil.which(program)
    if not executable:
        raise RecordingError("Install FFmpeg and FFprobe before analyzing video recordings.")
    # All callers supply fixed flags and validated numbers. Input is immutable
    # selected bytes, never a provider-authored path or URL. close_fds prevents
    # a pipe: reference from reading application descriptors.
    try:
        result = subprocess.run([executable, *args], input=raw, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=timeout, close_fds=True)
    except (OSError, subprocess.TimeoutExpired):
        raise RecordingError("The selected recording could not be decoded within the time limit.") from None
    if result.returncode or not result.stdout or len(result.stdout) > max_bytes:
        raise RecordingError("This recording could not be read safely. Try a shorter, streamable MP4 or supported audio clip.")
    if frame_time:
        found = re.findall(rb"\[Parsed_showinfo_\d+ @ 0x[0-9A-Fa-f]+\] n:\s*0 pts:\s*-?\d+ pts_time:([-+0-9.eE]+)", result.stderr)
        if not found:
            raise RecordingError("The decoder could not verify the video frame timestamp.")
        timestamp = float(found[-1])
        if not math.isfinite(timestamp):
            raise RecordingError("The decoder returned an invalid frame timestamp.")
        return result.stdout, timestamp
    return result.stdout


def probe_recording(raw, *, video=False):
    args = ["-v", "error", "-protocol_whitelist", "pipe"]
    if video:
        args += ["-f", "mov"]
    args += ["-show_entries", "format=duration:stream=codec_type,width,height,avg_frame_rate,duration",
             "-of", "json", "-i", "pipe:0"]
    try:
        value = json.loads(_run("ffprobe", args, raw, timeout=15, max_bytes=32000))
        streams = value.get("streams", [])
        duration_value = value.get("format", {}).get("duration")
        if duration_value is None and not video:
            # Pipe inputs can omit duration for WAV/MP3. Count decoded mono
            # samples under a strict twenty-minute/output bound instead of
            # guessing duration from compressed byte length.
            pcm = _run("ffmpeg", ["-v", "error", "-nostdin", "-threads", "1", "-protocol_whitelist", "pipe",
                       "-i", "pipe:0", "-map", "0:a:0", "-vn", "-t", "1201", "-ac", "1", "-ar", "16000",
                       "-f", "s16le", "-c:a", "pcm_s16le", "pipe:1"], raw, timeout=30, max_bytes=1200 * 32000)
            duration_value = len(pcm) / 32000
        duration = float(duration_value)
        if not math.isfinite(duration) or not 0 < duration <= (MAX_DURATION if video else 1200):
            raise ValueError()
        result = {"duration_seconds": duration, "has_audio": any(x.get("codec_type") == "audio" for x in streams)}
        if video:
            visual = next(x for x in streams if x.get("codec_type") == "video")
            width, height = visual["width"], visual["height"]
            fps = float(Fraction(visual["avg_frame_rate"]))
            if (type(width) is not int or type(height) is not int or not 1 <= width <= 8192
                    or not 1 <= height <= 8192 or not math.isfinite(fps) or not 0 < fps <= 240):
                raise ValueError()
            result.update(width=width, height=height, source_fps=fps)
        elif not result["has_audio"]:
            raise ValueError()
        return result
    except (ValueError, TypeError, KeyError, StopIteration, ZeroDivisionError):
        raise RecordingError("Choose audio up to twenty minutes or video up to ten minutes with readable media metadata.") from None


def validate_segment(call, metadata):
    start, end = call.get("start_seconds"), call.get("end_seconds")
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (start, end)):
        raise RecordingError("The requested video interval is invalid.")
    end = min(end, metadata["duration_seconds"])
    if not 0 <= start < end or end - start > MAX_SEGMENT_SECONDS:
        raise RecordingError("Request a video interval of at most thirty seconds within the recording.")
    modalities = call.get("modalities")
    if (not isinstance(modalities, list) or not modalities
            or any(v not in ("frames", "audio") for v in modalities)
            or len(set(modalities)) != len(modalities)):
        raise RecordingError("Request video frames, audio, or both.")
    if "audio" in modalities and end - start < .0125:
        raise RecordingError("Request at least 12.5 milliseconds of audio.")
    result = {"start": start, "end": end, "modalities": modalities}
    if "frames" in modalities:
        frames = call.get("frames")
        if not isinstance(frames, dict) or set(frames) - {"fps", "size", "crop"}:
            raise RecordingError("The requested frame settings are unsupported.")
        fps = frames.get("fps")
        size = frames.get("size")
        if type(fps) not in (int, float) or not math.isfinite(fps) or not 0 < fps <= min(8, metadata.get("source_fps", 8)):
            raise RecordingError("Request a frame rate between zero and eight frames per second.")
        count = math.ceil((end - start) * fps - 1e-9)
        if not 1 <= count <= MAX_FRAMES:
            raise RecordingError("Request at most twelve frames per read; choose a shorter interval or lower frame rate.")
        if not isinstance(size, dict) or set(size) != {"width", "height"}:
            raise RecordingError("Provide the exact requested frame width and height.")
        width, height = size["width"], size["height"]
        if (any(type(v) is not int or not 1 <= v <= 1280 for v in (width, height))
                or width * height > MAX_FRAME_PIXELS):
            raise RecordingError("Request a frame size of at most 1280 by 720 pixels in total.")
        crop = frames.get("crop")
        if crop is not None:
            if not isinstance(crop, dict) or set(crop) != {"x", "y", "width", "height"}:
                raise RecordingError("The requested crop is unsupported.")
            x, y, cw, ch = (crop[k] for k in ("x", "y", "width", "height"))
            if (any(type(v) is not int for v in (x, y, cw, ch)) or x < 0 or y < 0 or cw < 1 or ch < 1
                    or x + cw > metadata["width"] or y + ch > metadata["height"]):
                raise RecordingError("Keep the crop within the original video frame.")
        result.update(fps=fps, count=count, size=size, crop=crop)
    return result


def read_segment(raw, metadata, call, *, check=lambda: None):
    spec = validate_segment(call, metadata)
    result, size = {}, 0
    deadline = time.monotonic() + 35
    def remaining():
        check()
        left = deadline - time.monotonic()
        if left <= 0:
            raise RecordingError("The selected video read reached its local decoding time limit.")
        return min(12, left)
    common = ["-v", "error", "-nostdin", "-threads", "1", "-protocol_whitelist", "pipe", "-f", "mov", "-i", "pipe:0"]
    if "frames" in spec["modalities"]:
        frames = []
        for index in range(spec["count"]):
            timestamp = spec["start"] + index / spec["fps"]
            if timestamp >= spec["end"]:
                break
            crop = spec["crop"]
            target = max(spec["start"], math.floor(timestamp * metadata["source_fps"] + 1e-8) / metadata["source_fps"])
            filters = ["select=gte(t\\," + format(target, ".9f") + ")"]
            if crop:
                filters.append("crop={width}:{height}:{x}:{y}".format(**crop))
            filters.append("scale={width}:{height}".format(**spec["size"]))
            filters.append("showinfo")
            frame_command = list(common)
            frame_command[1] = "info"
            data, actual = _run("ffmpeg", [*frame_command, "-map", "0:v:0", "-an",
                        "-frames:v", "1", "-vf", ",".join(filters), "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"],
                        raw, timeout=remaining(), max_bytes=2 * 1024 * 1024, frame_time=True)
            if not spec["start"] <= actual < spec["end"] or frames and actual <= frames[-1]["timestamp_seconds"]:
                raise RecordingError("The decoder could not return distinct frames inside the requested interval.")
            check()
            from PIL import Image
            try:
                with Image.open(io.BytesIO(data)) as image:
                    if image.format != "JPEG" or image.size != (spec["size"]["width"], spec["size"]["height"]):
                        raise ValueError()
                    image.verify()
            except Exception:
                raise RecordingError("The decoder did not return the requested video frame.") from None
            url = "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
            size += len(url)
            frames.append({"timestamp_seconds": round(actual, 9), "image_url": url})
        result["frames"] = frames
    if "audio" in spec["modalities"] and metadata["has_audio"]:
        data = _run("ffmpeg", [*common, "-ss", format(spec["start"], ".9f"), "-t", format(spec["end"] - spec["start"], ".9f"),
                    "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", "-c:a", "pcm_s16le", "pipe:1"],
                    raw, timeout=remaining(), max_bytes=2 * 1024 * 1024)
        check()
        if not data.startswith(b"RIFF") or data[8:12] != b"WAVE":
            raise RecordingError("The decoder did not return a valid audio segment.")
        url = "data:audio/wav;base64," + base64.b64encode(data).decode("ascii")
        size += len(url)
        result["audio"] = {"start_seconds": spec["start"], "audio_url": url}
    if not result:
        raise RecordingError("This video has no audio. Request frames instead.")
    if size > MAX_SEGMENT_BYTES:
        raise RecordingError("Request a shorter video interval; the selected media exceeds the read limit.")
    return result
