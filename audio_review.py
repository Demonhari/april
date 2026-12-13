"""Capture the actual selected audio bytes for a bounded on-device review."""
import hashlib
import os
from pathlib import Path
import stat
import tempfile
from native_voice import VoiceError

MAX_AUDIO = 50 * 1024 * 1024
SUFFIXES = {".wav",".aiff",".aif",".m4a",".mp3",".caf"}


def review_audio(path, locale, transcriber):
    path=Path(path)
    if path.suffix.lower() not in SUFFIXES:
        raise VoiceError("Choose a supported local audio file.")
    if not hasattr(os,"O_NOFOLLOW"):
        raise VoiceError("Secure local audio selection is unavailable.")
    with tempfile.TemporaryDirectory(prefix="april-audio-") as tmp:
        target=Path(tmp)/("audio"+path.suffix.lower())
        try:
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,"rb") as stream, target.open("xb") as output:
                before=os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or not 0<before.st_size<=MAX_AUDIO:
                    raise VoiceError("Choose a regular audio file of at most 50 MiB.")
                digest=hashlib.sha256()
                size=0
                while True:
                    block=stream.read(65536)
                    if not block:break
                    size+=len(block)
                    if size>MAX_AUDIO:
                        raise VoiceError("The selected audio exceeded 50 MiB.")
                    digest.update(block)
                    output.write(block)
                after=os.fstat(stream.fileno())
                if (size!=before.st_size or after.st_size!=before.st_size
                        or after.st_mtime_ns!=before.st_mtime_ns):
                    raise VoiceError("The audio changed while it was being copied. Select it again.")
        except OSError:
            raise VoiceError("The selected audio file could not be read.") from None
        result=transcriber(target,locale)
        if not isinstance(result,dict) or result.get("on_device") is not True or not isinstance(result.get("text"),str):
            raise VoiceError("No verified on-device transcript was returned.")
        return {**result,"name":path.name,"sha256":digest.hexdigest(),"bytes":size}


def review_recording_clip(path, locale, start, seconds, transcriber):
    """Transcribe the first audio stream of a selected recording, entirely locally."""
    import wave
    from recording_analysis import read_recording
    from recording_decoder import _run
    if type(start) is not int or not 0 <= start < 1200 or type(seconds) is not int or not 1 <= seconds <= 300:
        raise VoiceError("Enter a whole starting second and a length of 1–300 seconds.")
    record = read_recording(path)
    details = record["metadata"]
    if not details["has_audio"] or start >= details["duration_seconds"]:
        raise VoiceError("Choose a recording with speech and a start before the end.")
    args = ["-v", "error", "-nostdin", "-threads", "1", "-protocol_whitelist", "pipe"]
    if record["kind"] == "video":
        args += ["-f", "mov"]
    args += ["-i", "pipe:0", "-map", "0:a:0", "-vn", "-ss", str(start), "-t", str(seconds),
             "-ac","1","-ar","16000","-f","s16le","-c:a","pcm_s16le","pipe:1"]
    pcm = _run("ffmpeg", args, record["data"], timeout=30, max_bytes=seconds*32000)
    if not pcm or len(pcm)%2:
        raise VoiceError("The recording has no decodable speech in this range.")
    with tempfile.TemporaryDirectory(prefix="april-speech-") as tmp:
        target = Path(tmp)/"clip.wav"
        with wave.open(str(target),"wb") as clip:
            clip.setparams((1,2,16000,0,"NONE","not compressed"))
            clip.writeframes(pcm)
        result = transcriber(target,locale)
        if (not isinstance(result,dict) or result.get("on_device") is not True
                or not isinstance(result.get("text"),str) or not result["text"].strip()):
            raise VoiceError("No verified local transcript was returned.")
        return {"name":record["name"], "sha256":record["sha256"], "locale":locale,
                "seconds":round(len(pcm)/32000,3), "start":start, "on_device":True,
                "text":result["text"]}
