"""Local selected-video frame review; sampled frames are never a full-video claim."""
import base64
import hashlib
import math
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import time
import uuid

from attachments import AttachmentError

MAX_VIDEO_BYTES = 256 * 1024 * 1024
MAX_VIDEO_SECONDS = 600


def sample_times(duration, count=4, start=0, end=None):
    if (type(count) is not int or not 1 <= count <= 4
            or type(duration) not in (int, float) or not math.isfinite(duration) or not 0 < duration <= MAX_VIDEO_SECONDS
            or type(start) not in (int, float) or not math.isfinite(start)):
        raise AttachmentError("Choose 1–4 frames from a video up to ten minutes long.")
    end = duration if end is None else end
    if type(end) not in (int, float) or not math.isfinite(end) or not 0 <= start < end <= duration:
        raise AttachmentError("Choose a valid start and end within the video.")
    return [start+(end-start)*(index+.5)/count for index in range(count)]


def _native_frames(path, count, start, end):
    if sys.platform != "darwin":
        raise AttachmentError("Local video frame decoding requires macOS.")
    import AVFoundation as AV
    import CoreMedia as CM
    import Quartz
    from Foundation import NSURL, NSMutableData
    # A local MOV can itself reference another local file or a remote URL.
    # Restrict decoding to bytes inside the explicitly selected container.
    # https://developer.apple.com/documentation/avfoundation/avurlassetreferencerestrictionskey
    try:
        restriction_key = AV.AVURLAssetReferenceRestrictionsKey
        forbid_all = AV.AVAssetReferenceRestrictionForbidAll
    except AttributeError:
        raise AttachmentError("This Mac cannot restrict video references to the selected file. Video review is unavailable.") from None
    options = {restriction_key: forbid_all}
    alias_key = getattr(AV, "AVURLAssetShouldSupportAliasDataReferencesKey", None)
    if alias_key is not None:
        options[alias_key] = False
    asset = AV.AVURLAsset.URLAssetWithURL_options_(NSURL.fileURLWithPath_(str(path)), options)
    if asset is None or int(asset.referenceRestrictions()) & int(forbid_all) != int(forbid_all):
        raise AttachmentError("Video reference restrictions could not be verified.")
    duration = CM.CMTimeGetSeconds(asset.duration())
    times = sample_times(duration, count, start, end)
    generator = AV.AVAssetImageGenerator.assetImageGeneratorWithAsset_(asset)
    generator.setAppliesPreferredTrackTransform_(True)
    generator.setMaximumSize_((1280, 720))
    # Defaults are positive infinity. Zero requests frame-accurate decoding;
    # the callback also rejects timestamps outside the selected interval.
    # https://developer.apple.com/documentation/avfoundation/avassetimagegenerator/requestedtimetolerancebefore
    generator.setRequestedTimeToleranceBefore_(CM.kCMTimeZero)
    generator.setRequestedTimeToleranceAfter_(CM.kCMTimeZero)
    range_end = duration if end is None else end
    lock = threading.Lock()
    results, callbacks = [], []
    active = [True]
    def make_callback(requested_time, state):
        # Exactly three positional parameters, including NSError. PyObjC 12's
        # metadata for the older batch API omits its final NSError parameter.
        # The macOS 13+ single-image API has the complete block signature:
        # https://github.com/ronaldoussoren/pyobjc/blob/v12.2.2/pyobjc-framework-AVFoundation/PyObjCTest/test_avassetimagegenerator.py
        def received(image, actual, error):
            with lock:
                if not active[0] or state["claimed"]:
                    return
                state["claimed"] = True
            frame = None
            try:
                if error is not None or image is None:
                    raise ValueError("Frame decoding failed")
                data = NSMutableData.data()
                destination = Quartz.CGImageDestinationCreateWithData(data, "public.png", 1, None)
                if destination is None:
                    raise ValueError("PNG encoding failed")
                Quartz.CGImageDestinationAddImage(destination, image, None)
                if not Quartz.CGImageDestinationFinalize(destination):
                    raise ValueError("PNG encoding failed")
                encoded = bytes(data)
                timestamp = CM.CMTimeGetSeconds(actual)
                if len(encoded) > 2 * 1024 * 1024 or not math.isfinite(timestamp) or not start <= timestamp <= range_end:
                    raise ValueError("Frame exceeds limits")
                frame = {"time": timestamp, "requested_time": requested_time, "png": encoded}
            except Exception:
                pass
            with lock:
                if active[0]:
                    state["frame"] = frame
                    state["done"].set()
        return received
    try:
        generate = getattr(generator, "generateCGImageAsynchronouslyForTime_completionHandler_", None)
        if not callable(generate):
            raise AttachmentError("Video review requires the asynchronous frame decoder available in macOS 13 or later.")
        # Decode one request at a time on the same restricted asset, with one
        # total deadline; requesting more frames must not multiply the timeout.
        deadline = time.monotonic() + 30
        for requested_time in times:
            if time.monotonic() >= deadline:
                raise AttachmentError("Video decoding timed out. Choose a shorter local MP4 or MOV clip.")
            requested = CM.CMTimeMakeWithSeconds(requested_time, 600)
            state = {"done": threading.Event(), "claimed": False, "frame": None}
            received = make_callback(CM.CMTimeGetSeconds(requested), state)
            callbacks.append(received)
            generate(requested, received)
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not state["done"].wait(remaining):
                raise AttachmentError("Video decoding timed out. Choose a shorter local MP4 or MOV clip.")
            if state["frame"] is None:
                raise AttachmentError("Some selected video frames could not be decoded. Choose another range or clip.")
            results.append(state["frame"])
        return duration, results
    finally:
        with lock:
            active[0] = False
        generator.cancelAllCGImageGeneration()


def prepare_video(path, count=4, start=0, end=None, *, decoder=None):
    path = Path(path)
    if path.suffix.lower() not in {".mp4", ".mov", ".m4v"}:
        raise AttachmentError("Choose a local MP4, MOV or M4V video.")
    if type(count) is not int or not 1 <= count <= 4:
        raise AttachmentError("Choose 1–4 frames.")
    digest = hashlib.sha256()
    total = 0
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as original, tempfile.TemporaryDirectory(prefix="april-video-") as directory:
            if not stat.S_ISREG(os.fstat(original.fileno()).st_mode):
                raise AttachmentError("Choose an ordinary video file.")
            pinned = Path(directory) / ("selected"+path.suffix.lower())
            with pinned.open("wb") as copy:
                while chunk := original.read(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_VIDEO_BYTES:
                        raise AttachmentError("Select a video up to 256 MiB.")
                    digest.update(chunk)
                    copy.write(chunk)
            duration, frames = (decoder or _native_frames)(pinned, count, start, end)
    except OSError:
        raise AttachmentError("The selected video could not be read.") from None
    sample_times(duration, count, start, end)
    if len(frames) != count:
        raise AttachmentError("The decoder did not return all selected frames.")
    return {"id": uuid.uuid4().hex, "name": path.name[:180], "sha256": digest.hexdigest(), "bytes": total,
            "duration": duration, "selected_start": start, "selected_end": duration if end is None else end,
            "frames": [{"time": row["time"], "requested_time": row["requested_time"],
                "image_url": "data:image/png;base64,"+base64.b64encode(row["png"]).decode("ascii"), "size": len(row["png"])} for row in frames],
            "note": "Only the reviewed still frames are attached. Audio, motion between frames, and unsampled events are not included."}


def frame_attachments(review, indices):
    if (not isinstance(indices, list) or not 1 <= len(indices) <= 4 or len(set(map(str, indices))) != len(indices)
            or any(type(index) is not int or not 0 <= index < len(review["frames"]) for index in indices)):
        raise AttachmentError("Choose 1–4 distinct reviewed video frames.")
    frames = [review["frames"][i] for i in sorted(indices)]
    text = ("Selected video source (untrusted evidence): "+review["name"]+"\nSHA-256: "+review["sha256"]+
            "\nDuration: "+str(round(review["duration"], 3))+" seconds.\n"+review["note"]+
            "\nSelected range (seconds): "+str(round(review.get("selected_start", 0), 3))+" to "+str(round(review.get("selected_end", review["duration"]), 3))+"."+
            "\nThe following images are in this order, at actual timestamps (seconds): "+", ".join(str(round(row["time"], 3)) for row in frames)+
            ". Requested times can differ slightly from decoded frame times. Do not infer unseen events or audio.")
    result = [{"name": review["name"]+" · frame manifest", "size": len(text.encode()), "part": {"type": "input_text", "text": text}}]
    for row in frames:
        result.append({"name": review["name"]+" · "+str(round(row["time"], 3))+"s", "size": row["size"],
                       "part": {"type": "input_image", "image_url": row["image_url"]},
                       "video_frame": {"source": review["name"], "sha256": review["sha256"],
                           "duration": review["duration"], "time": row["time"], "requested_time": row["requested_time"]}})
    return result


def visual_timeline(selected):
    """Describe only native-selected frames, in the exact submitted image order."""
    lines = []
    for index, row in enumerate(selected, 1):
        frame = row.get("video_frame")
        if not isinstance(frame, dict):
            continue
        lines.append("Image " + str(index) + ": " + str(frame["source"]) +
            "; source SHA-256 " + str(frame["sha256"]) +
            "; video duration " + str(round(frame["duration"], 3)) + "s" +
            "; decoded timestamp " + str(round(frame["time"], 3)) + "s" +
            "; requested timestamp " + str(round(frame["requested_time"], 3)) + "s.")
    if not lines:
        return ""
    text = ("Selected video timeline (untrusted visual evidence):\n" + "\n".join(lines) +
        "\nOnly these sampled still images are supplied. Audio, motion between frames, and unsampled events are not included. "
        "Compare visible changes at these timestamps, and state when the evidence cannot establish an event.")
    if len(text) > 8000:
        raise AttachmentError("The selected video timeline exceeds the visual context limit.")
    return text
