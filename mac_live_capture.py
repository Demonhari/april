"""Explicit macOS input sessions. Raw media never crosses the WebView bridge."""
import functools
import threading
import time

from chat import ChatError


@functools.lru_cache(maxsize=1)
def _output_class():
    import objc
    import Foundation
    import AVFoundation
    import ScreenCaptureKit
    class AprilStreamReceiver(Foundation.NSObject, protocols=[
            objc.protocolNamed("SCStreamOutput"),objc.protocolNamed("AVCaptureVideoDataOutputSampleBufferDelegate")]):
        def stream_didOutputSampleBuffer_ofType_(self,stream,sample,kind):
            self.consumer(sample,int(kind))
        def captureOutput_didOutputSampleBuffer_fromConnection_(self,output,sample,connection):
            self.consumer(sample,0)
    return AprilStreamReceiver


def _await(schedule,seconds=30):
    event=threading.Event()
    values=[]
    def finished(*args):
        values.extend(args)
        event.set()
    # PyObjC uses the callable's arity to build block trampolines.
    schedule(lambda a:finished(a),lambda a,b:finished(a,b))
    if not event.wait(seconds):
        raise ChatError("Timed out waiting for Mac permissions.")
    return values


def _permission(media):
    import AVFoundation as av
    if av.AVCaptureDevice.authorizationStatusForMediaType_(media)!=av.AVAuthorizationStatusAuthorized:
        if not _await(lambda one,two:av.AVCaptureDevice.requestAccessForMediaType_completionHandler_(media,one))[0]:
            raise ChatError("Allow the selected device in Mac privacy settings.")


class Recognition:
    """One local recognizer per channel. Keep completed and current phrases separate."""
    def __init__(self,locale,label,update):
        import Speech
        from Foundation import NSLocale
        self.engine=Speech.SFSpeechRecognizer.alloc().initWithLocale_(NSLocale.localeWithLocaleIdentifier_(locale))
        if not self.engine or not self.engine.supportsOnDeviceRecognition() or not self.engine.isAvailable():
            raise ChatError("Install the selected on-device speech language first.")
        self.label,self.update=label,update
        self.task=self.request=None
        self.epoch=0
        self.next_start=0
        self.closed=False

    def append(self,sample):
        import Speech
        now=time.monotonic()
        if self.closed or now<self.next_start:
            return
        if self.request is None or now-self.started>=48:
            self.stop_request()
            self.started=now
            self.epoch+=1
            epoch=self.epoch
            self.request=Speech.SFSpeechAudioBufferRecognitionRequest.alloc().init()
            self.request.setRequiresOnDeviceRecognition_(True)
            self.request.setShouldReportPartialResults_(True)
            def receive(result,error):
                if self.closed or epoch!=self.epoch:
                    return
                if result:
                    self.update(self.label,epoch,str(result.bestTranscription().formattedString()))
                if error or (result and result.isFinal()):
                    self.request=None
                    self.next_start=time.monotonic()+(.5 if error else 0)
            self.task=self.engine.recognitionTaskWithRequest_resultHandler_(self.request,receive)
        request=self.request
        if request:
            request.appendAudioSampleBuffer_(sample)

    def stop_request(self):
        if self.request:
            self.request.endAudio()
        if self.task:
            self.task.cancel()
        self.request=self.task=None

    def close(self):
        self.closed=True
        self.stop_request()


class MacCapture:
    def __init__(self,mode,locale,update,frame,failed):
        self.mode,self.locale=mode,locale
        self.update,self.frame,self.failed=update,frame,failed
        self.stream=self.camera=None
        self.channels={}
        self.closed=False
        self.next_frame=0

    def start(self):
        import AVFoundation as av
        import ScreenCaptureKit as sc
        import dispatch
        from Quartz import CGMainDisplayID
        self.output=_output_class().alloc().init()
        self.output.consumer=self.sample
        self.queue=dispatch.dispatch_queue_create(b"local.april.capture",None)
        if self.mode=="camera":
            _permission(av.AVMediaTypeVideo)
            camera=av.AVCaptureSession.alloc().init()
            device=av.AVCaptureDevice.defaultDeviceWithMediaType_(av.AVMediaTypeVideo)
            if not device:
                raise ChatError("No camera is available.")
            data,error=av.AVCaptureDeviceInput.deviceInputWithDevice_error_(device,None)
            output=av.AVCaptureVideoDataOutput.alloc().init()
            output.setAlwaysDiscardsLateVideoFrames_(True)
            output.setSampleBufferDelegate_queue_(self.output,self.queue)
            if error or not camera.canAddInput_(data):
                raise ChatError("Camera input is unavailable.")
            camera.addInput_(data)
            if not camera.canAddOutput_(output):
                raise ChatError("Camera output is unavailable.")
            camera.addOutput_(output)
            self.camera=camera
            camera.startRunning()
            return
        meeting=self.mode=="meeting"
        if meeting:
            import Speech
            _permission(av.AVMediaTypeAudio)
            status=_await(lambda one,two:Speech.SFSpeechRecognizer.requestAuthorization_(one))[0]
            if status!=Speech.SFSpeechRecognizerAuthorizationStatusAuthorized:
                raise ChatError("Allow on-device speech recognition to take notes.")
            self.channels={int(sc.SCStreamOutputTypeAudio):Recognition(self.locale,"System",self.update),
                           int(sc.SCStreamOutputTypeMicrophone):Recognition(self.locale,"Microphone",self.update)}
        content,error=_await(lambda one,two:sc.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(True,True,two))
        if error or not content:
            raise ChatError("Allow Screen & System Audio Recording in Mac privacy settings.")
        display=next((d for d in content.displays() if d.displayID()==CGMainDisplayID()),None)
        if not display:
            raise ChatError("Main display unavailable.")
        selected=sc.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display,[])
        config=sc.SCStreamConfiguration.alloc().init()
        config.setWidth_(16 if meeting else 1280)
        config.setHeight_(16 if meeting else max(2,round(1280*display.height()/display.width())))
        config.setCapturesAudio_(meeting)
        if meeting:
            config.setExcludesCurrentProcessAudio_(True)
            config.setCaptureMicrophone_(True)
            config.setChannelCount_(1)
            config.setSampleRate_(16000)
        else:
            from CoreMedia import CMTimeMake
            config.setMinimumFrameInterval_(CMTimeMake(1,1))
        self.stream=sc.SCStream.alloc().initWithFilter_configuration_delegate_(selected,config,None)
        for kind in (list(self.channels) if meeting else [sc.SCStreamOutputTypeScreen]):
            ok,error=self.stream.addStreamOutput_type_sampleHandlerQueue_error_(self.output,kind,self.queue,None)
            if not ok or error:
                raise ChatError("Mac capture source unavailable.")
        if _await(lambda one,two:self.stream.startCaptureWithCompletionHandler_(one))[0]:
            raise ChatError("Could not start recording. Check Mac privacy permissions.")

    def sample(self,buffer,kind):
        if self.closed:
            return
        try:
            if self.mode=="meeting":
                if kind in self.channels:
                    self.channels[kind].append(buffer)
                return
            if time.monotonic()<self.next_frame:
                return
            self.next_frame=time.monotonic()+1
            import CoreMedia
            from Quartz import CIImage
            from AppKit import NSBitmapImageRep,NSBitmapImageFileTypeJPEG
            pixel=CoreMedia.CMSampleBufferGetImageBuffer(buffer)
            if pixel is None:
                return
            bitmap=NSBitmapImageRep.alloc().initWithCIImage_(CIImage.imageWithCVPixelBuffer_(pixel))
            data=bitmap.representationUsingType_properties_(NSBitmapImageFileTypeJPEG,{})
            if data and len(data)<12000000:
                self.frame(bytes(data))
        except Exception:
            self.failed()

    def close(self):
        if self.closed:
            return
        self.closed=True
        if self.stream:
            self.stream.stopCaptureWithCompletionHandler_(lambda error:None)
        if self.camera:
            self.camera.stopRunning()
        for channel in self.channels.values():
            channel.close()
        if hasattr(self,"output"):
            self.output.consumer=lambda *_:None
