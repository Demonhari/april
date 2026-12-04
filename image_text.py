"""On-device image OCR through an installed Apple Vision framework, if present.

Only explicitly selected image bytes are accepted. No network or download API
is used. Non-macOS systems and unavailable frameworks report an honest status.
"""
import io
import sys
import math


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


def render_pdf_pages(data, pages):
    """Rasterize only selected 1-based pages with native Core Graphics, in memory.

    Each bitmap is capped at 2,400 pixels on either axis. PDF actions, URLs and
    attachments are never opened. Quartz draws static page contents only.
    """
    if sys.platform != "darwin":
        raise RuntimeError("PDF OCR requires macOS Core Graphics and Apple Vision.")
    from Foundation import NSData, NSMutableData
    import Quartz as Q
    source = NSData.dataWithBytes_length_(data, len(data))
    provider = Q.CGDataProviderCreateWithCFData(source)
    document = Q.CGPDFDocumentCreateWithProvider(provider)
    if not document or Q.CGPDFDocumentIsEncrypted(document):
        raise ValueError("An unencrypted PDF is required.")
    count = Q.CGPDFDocumentGetNumberOfPages(document)
    for number in pages:
        if not 1 <= number <= count:
            raise ValueError("PDF page is unavailable.")
        page = Q.CGPDFDocumentGetPage(document, number)
        box = Q.CGPDFPageGetBoxRect(page, Q.kCGPDFCropBox)
        width, height = float(box.size.width), float(box.size.height)
        if not all(math.isfinite(v) and 0 < v <= 100000 for v in (width, height)):
            raise ValueError("PDF page dimensions exceed the OCR limit.")
        scale = min(2.0, 2400/max(width, height))
        width, height = max(1, int(width*scale)), max(1, int(height*scale))
        context = Q.CGBitmapContextCreate(None, width, height, 8, width*4,
                                         Q.CGColorSpaceCreateDeviceRGB(), Q.kCGImageAlphaPremultipliedLast)
        if context is None:
            raise RuntimeError("Cannot allocate an OCR page bitmap.")
        target = Q.CGRectMake(0, 0, width, height)
        Q.CGContextSetRGBFillColor(context, 1, 1, 1, 1)
        Q.CGContextFillRect(context, target)
        transform = Q.CGPDFPageGetDrawingTransform(page, Q.kCGPDFCropBox, target, 0, True)
        Q.CGContextConcatCTM(context, transform)
        Q.CGContextDrawPDFPage(context, page)
        image = Q.CGBitmapContextCreateImage(context)
        buffer = NSMutableData.data()
        destination = Q.CGImageDestinationCreateWithData(buffer, "public.jpeg", 1, None)
        if not destination:
            raise RuntimeError("Cannot encode an OCR page bitmap.")
        Q.CGImageDestinationAddImage(destination, image, {Q.kCGImageDestinationLossyCompressionQuality: 0.9})
        if not Q.CGImageDestinationFinalize(destination):
            raise RuntimeError("Cannot finish an OCR page bitmap.")
        yield number, bytes(buffer)
