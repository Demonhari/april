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
    from Foundation import NSURL, NSValue, NSMutableData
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
    values = [NSValue.valueWithCMTime_(CM.CMTimeMakeWithSeconds(t, 600)) for t in times]
    done, lock = threading.Event(), threading.Lock()
    results, failures = [], []
    active = [True]
    def received(requested, image, actual, result, error):
        with lock:
            if not active[0]:
                return
            try:
                if error is not None or image is None or result != 0:
                    raise ValueError("Frame decoding failed")
                data = NSMutableData.data()
                destination = Quartz.CGImageDestinationCreateWithData(data, "public.png", 1, None)
                Quartz.CGImageDestinationAddImage(destination, image, None)
                if not Quartz.CGImageDestinationFinalize(destination):
                    raise ValueError("PNG encoding failed")
                encoded = bytes(data)
                timestamp = CM.CMTimeGetSeconds(actual)
                if len(encoded) > 2 * 1024 * 1024 or not math.isfinite(timestamp) or not start <= timestamp <= range_end:
                    raise ValueError("Frame exceeds limits")
                results.append({"time": timestamp, "requested_time": CM.CMTimeGetSeconds(requested), "png": encoded})
            except Exception:
                failures.append(True)
            if len(results)+len(failures) == len(values):
                done.set()
    try:
        generator.generateCGImagesAsynchronouslyForTimes_completionHandler_(values, received)
        if not done.wait(30):
            raise AttachmentError("Video decoding timed out. Choose a shorter local MP4 or MOV clip.")
        if failures:
            raise AttachmentError("Some selected video frames could not be decoded. Choose another range or clip.")
        return duration, sorted(results, key=lambda item: item["requested_time"])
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
                       "part": {"type": "input_image", "image_url": row["image_url"]}})
    return result
