from pathlib import Path
import inspect
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from attachments import AttachmentError
from video_review import sample_times, prepare_video, frame_attachments, visual_timeline, _native_frames


class VideoReviewTests(unittest.TestCase):
    def test_sampling_stays_within_selected_range(self):
        self.assertEqual(sample_times(20,4,4,12), [5,7,9,11])
        for args in [(601,), (float("nan"),), (10,True), (10,5), (10,2,0,20), (10,2,-1,2), (10,2,3,3)]:
            with self.subTest(args=args), self.assertRaises(AttachmentError): sample_times(*args)

    def test_snapshot_and_manifest_include_actual_timestamps_and_limitations(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)/"clip.mp4"; source.write_bytes(b"source bytes")
            def decoder(path, count, start, end):
                self.assertNotEqual(path, source)
                self.assertEqual(path.read_bytes(), b"source bytes")
                return 10, [{"time":2.1, "requested_time":2.5, "png":b"png1"}, {"time":7.1, "requested_time":7.5, "png":b"png2"}]
            review = prepare_video(source, 2, decoder=decoder)
        rows = frame_attachments(review, [1,0])
        self.assertEqual(len(rows), 3)
        self.assertIn("2.1, 7.1", rows[0]["part"]["text"])
        self.assertIn("unsampled", rows[0]["part"]["text"])
        self.assertIn(review["sha256"], rows[0]["part"]["text"])
        self.assertTrue(rows[1]["part"]["image_url"].startswith("data:image/png;base64,"))
        selected_timeline = visual_timeline([{"part": {"type": "input_image"}}, rows[2]])
        self.assertIn("Image 2", selected_timeline)
        self.assertIn("decoded timestamp 7.1s", selected_timeline)
        self.assertNotIn("decoded timestamp 2.1s", selected_timeline)
        self.assertIn("unsampled", selected_timeline)
        self.assertEqual(visual_timeline([{"part": {"type": "input_image"}}]), "")
        for indices in ([], [True], [0,0], [2], ["0"]):
            with self.assertRaises(AttachmentError): frame_attachments(review, indices)

    def test_refuses_symlink_and_unsupported_video(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)/"clip.mp4"; source.write_bytes(b"source")
            link = Path(directory)/"link.mp4"; link.symlink_to(source)
            with self.assertRaises(AttachmentError): prepare_video(link)
            with self.assertRaises(AttachmentError): prepare_video(source.with_suffix(".m3u8"))


class NativeVideoPolicyTests(unittest.TestCase):
    def native_modules(self, *, actual_time=None, applied_restriction=0xffff, on_generate=None):
        observed = {}
        asset = SimpleNamespace(duration=lambda: 10., referenceRestrictions=lambda: applied_restriction)
        def create_asset(url, options):
            observed["options"] = options
            return asset
        class Generator:
            def setAppliesPreferredTrackTransform_(self, value): observed["transform"] = value
            def setMaximumSize_(self, value): observed["size"] = value
            def setRequestedTimeToleranceBefore_(self, value): observed["before"] = value
            def setRequestedTimeToleranceAfter_(self, value): observed["after"] = value
            def generateCGImageAsynchronouslyForTime_completionHandler_(self, requested, received):
                # Match the actual PyObjC single-image block, not the older
                # five-argument Apple batch handler with broken bridge metadata.
                parameters = list(inspect.signature(received).parameters.values())
                if len(parameters) != 3 or any(parameter.kind != inspect.Parameter.POSITIONAL_OR_KEYWORD for parameter in parameters):
                    raise TypeError("The native single-image block requires exactly three arguments")
                observed.setdefault("requests", []).append(requested)
                observed.setdefault("callbacks", []).append(received)
                if on_generate is not None:
                    on_generate(requested, received)
                else:
                    received(object(), requested if actual_time is None else actual_time, None)
            def cancelAllCGImageGeneration(self): observed["cancelled"] = True
        generator = Generator()
        observed["generator"] = generator
        def encode(data, *_):
            observed["encoded"] = observed.get("encoded", 0) + 1
            data.extend(b"\x89PNG\r\n\x1a\n")
        av = SimpleNamespace(AVURLAssetReferenceRestrictionsKey="referenceRestrictions", AVAssetReferenceRestrictionForbidAll=0xffff,
            AVURLAssetShouldSupportAliasDataReferencesKey="aliases", AVURLAsset=SimpleNamespace(URLAssetWithURL_options_=create_asset),
            AVAssetImageGenerator=SimpleNamespace(assetImageGeneratorWithAsset_=lambda _: generator))
        modules = {"AVFoundation":av,
            "CoreMedia":SimpleNamespace(kCMTimeZero=0., CMTimeGetSeconds=lambda t: t, CMTimeMakeWithSeconds=lambda t, scale:t),
            "Foundation":SimpleNamespace(NSURL=SimpleNamespace(fileURLWithPath_=lambda p:p), NSMutableData=SimpleNamespace(data=bytearray)),
            "Quartz":SimpleNamespace(CGImageDestinationCreateWithData=lambda data,*_:data,
                CGImageDestinationAddImage=encode, CGImageDestinationFinalize=lambda _:True)}
        return modules, observed

    def test_local_container_restriction_and_zero_tolerance_are_enforced(self):
        modules, observed = self.native_modules()
        with patch("video_review.sys.platform", "darwin"), patch.dict(sys.modules, modules):
            duration, frames = _native_frames(Path("selected.mp4"), 2, 2, 8)
        self.assertEqual(observed["options"], {"referenceRestrictions":0xffff, "aliases":False})
        self.assertEqual((observed["before"], observed["after"]), (0.,0.))
        self.assertEqual([frame["time"] for frame in frames], [3.5,6.5])
        self.assertEqual(observed["requests"], [3.5,6.5])
        self.assertEqual([frame["requested_time"] for frame in frames], [3.5,6.5])
        self.assertTrue(observed["cancelled"])

    def test_missing_single_image_api_fails_without_a_batch_or_sync_fallback(self):
        modules, observed = self.native_modules()
        observed["generator"].generateCGImageAsynchronouslyForTime_completionHandler_ = None
        with patch("video_review.sys.platform", "darwin"), patch.dict(sys.modules, modules), self.assertRaisesRegex(AttachmentError, "macOS 13"):
            _native_frames(Path("selected.mp4"), 2, 2, 8)
        self.assertNotIn("requests", observed)
        self.assertTrue(observed["cancelled"])

    def test_native_error_or_missing_image_rejects_partial_success(self):
        for missing_image in (False, True):
            with self.subTest(missing_image=missing_image):
                def received_error(requested, received):
                    if requested < 5:
                        received(object(), requested, None)
                    else:
                        received(None if missing_image else object(), requested, None if missing_image else object())
                modules, observed = self.native_modules(on_generate=received_error)
                with patch("video_review.sys.platform", "darwin"), patch.dict(sys.modules, modules), self.assertRaisesRegex(AttachmentError, "frames could not be decoded"):
                    _native_frames(Path("selected.mp4"), 2, 2, 8)
                self.assertEqual(observed["encoded"], 1)
                self.assertTrue(observed["cancelled"])

    def test_duplicate_and_late_callbacks_do_not_encode_extra_frames(self):
        def duplicate(requested, received):
            received(object(), requested, None)
            received(object(), 1, None)
        modules, observed = self.native_modules(on_generate=duplicate)
        with patch("video_review.sys.platform", "darwin"), patch.dict(sys.modules, modules):
            _, frames = _native_frames(Path("selected.mp4"), 2, 2, 8)
            for received in observed["callbacks"]:
                received(object(), 4, None)
        self.assertEqual([frame["time"] for frame in frames], [3.5,6.5])
        self.assertEqual(observed["encoded"], 2)

    def test_total_decode_deadline_cancels_and_ignores_late_results(self):
        modules, observed = self.native_modules(on_generate=lambda *_: None)
        now, waits = [100.], []
        class Completion:
            def __init__(self): self.signaled = False
            def set(self): self.signaled = True
            def wait(self, timeout):
                waits.append(timeout)
                # Each native request takes twelve seconds. The third request
                # has only six seconds left in the shared thirty-second budget.
                now[0] += min(12, timeout)
                if timeout >= 12:
                    observed["callbacks"][-1](object(), observed["requests"][-1], None)
                return self.signaled
        with patch("video_review.sys.platform", "darwin"), patch.dict(sys.modules, modules), patch("video_review.time.monotonic", side_effect=lambda: now[0]), patch("video_review.threading.Event", Completion):
            with self.assertRaisesRegex(AttachmentError, "timed out"):
                _native_frames(Path("selected.mp4"), 4, 2, 8)
            self.assertEqual(waits, [30.,18.,6.])
            self.assertEqual(len(observed["requests"]), 3)
            self.assertTrue(observed["cancelled"])
            # A native callback can still arrive while cancellation completes.
            observed["callbacks"][-1](object(), observed["requests"][-1], None)
            self.assertEqual(observed["encoded"], 2)

    def test_external_reference_protection_is_required_and_no_outside_frame_is_returned(self):
        modules, observed = self.native_modules()
        del modules["AVFoundation"].AVURLAssetReferenceRestrictionsKey
        with patch("video_review.sys.platform", "darwin"), patch.dict(sys.modules, modules), self.assertRaisesRegex(AttachmentError, "restrict video references"):
            _native_frames(Path("selected.mp4"), 2, 2, 8)
        self.assertNotIn("options", observed)
        modules, observed = self.native_modules(applied_restriction=0)
        with patch("video_review.sys.platform", "darwin"), patch.dict(sys.modules, modules), self.assertRaisesRegex(AttachmentError, "could not be verified"):
            _native_frames(Path("selected.mp4"), 2, 2, 8)
        modules, observed = self.native_modules(actual_time=1)
        with patch("video_review.sys.platform", "darwin"), patch.dict(sys.modules, modules), self.assertRaisesRegex(AttachmentError, "frames could not be decoded"):
            _native_frames(Path("selected.mp4"), 2, 2, 8)
        self.assertTrue(observed["cancelled"])


class VideoReviewLeaseTests(unittest.TestCase):
    from tests.test_capability_integration import CapabilityIntegrationTests as _Fixture
    setUp = _Fixture.setUp
    tearDown = _Fixture.tearDown

    def test_late_discard_does_not_erase_a_newer_or_different_account_review(self):
        pending = {"owner":"owner", "review":{"id":"new-review"}}
        self.bridge._video_review = pending
        self.assertFalse(self.bridge.discard_video_review("old-review")["value"])
        self.assertIs(self.bridge._video_review, pending)
        self.assertTrue(self.bridge.discard_video_review("new-review")["value"])
        self.assertIsNone(self.bridge._video_review)
        pending = {"owner":"other", "review":{"id":"new-review"}}
        self.bridge._video_review = pending
        self.assertFalse(self.bridge.discard_video_review("new-review")["value"])
        self.assertIs(self.bridge._video_review, pending)


if __name__ == "__main__": unittest.main()
