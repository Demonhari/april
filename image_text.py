"""On-device image OCR through an installed Apple Vision framework, if present.

Only explicitly selected image bytes are accepted. No network or download API
is used. Non-macOS systems and unavailable frameworks report an honest status.
"""
import io
import sys


def _recognize(data):
    if sys.platform != "darwin":
        raise RuntimeError("Image OCR requires Apple Vision on macOS.")
    from Foundation import NSData
    from Vision import VNRecognizeTextRequest, VNImageRequestHandler, VNRequestTextRecognitionLevelAccurate
    request = VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(False)
    if hasattr(request,"setAutomaticallyDetectsLanguage_"):
        request.setAutomaticallyDetectsLanguage_(True)
    image = NSData.dataWithBytes_length_(data,len(data))
    handler = VNImageRequestHandler.alloc().initWithData_options_(image,{})
    result = handler.performRequests_error_([request],None)
    success = result[0] if isinstance(result,tuple) else result
    if not success:
        raise RuntimeError("Apple Vision could not recognize the selected image.")
    lines=[]
    for observation in (request.results() or [])[:2000]:
        candidates=observation.topCandidates_(1)
        if candidates:
            lines.append(str(candidates[0].string()))
    return lines


def extract_image_text(data,recognizer=None):
    empty={"text":"","status":"Image OCR is unavailable on this system.","truncated":False,"units":0}
    if not isinstance(data,bytes) or len(data)>8*1024*1024:
        return {**empty,"status":"Image exceeds the OCR byte limit."}
    if recognizer is None and sys.platform!="darwin":
        return empty
    try:
        from PIL import Image,ImageOps
        with Image.open(io.BytesIO(data)) as source:
            if source.width*source.height>12000000:
                return {**empty,"status":"Image exceeds the 12 megapixel OCR limit."}
            source.seek(0)
            rgba=ImageOps.exif_transpose(source).convert("RGBA")
            image=Image.new("RGB",rgba.size,"white")
            image.paste(rgba,mask=rgba.getchannel("A"))
            image.thumbnail((2400,2400))
            buffer=io.BytesIO()
            image.save(buffer,format="JPEG",quality=90)
        lines=(recognizer or _recognize)(buffer.getvalue())
        if not isinstance(lines,(list,tuple)) or any(not isinstance(s,str) for s in lines):
            raise ValueError()
        text="\n".join(lines[:2000])
        return {"text":text[:180000],"status":"Apple Vision OCR excerpt; verify transcription." if text.strip() else "No text was recognized in the image.",
                "truncated":len(text)>180000 or len(lines)>2000,"units":1}
    except Exception:
        return empty
