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
