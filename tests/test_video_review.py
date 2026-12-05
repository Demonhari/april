from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from attachments import AttachmentError
from video_review import sample_times, prepare_video, frame_attachments, _native_frames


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
        for indices in ([], [True], [0,0], [2], ["0"]):
            with self.assertRaises(AttachmentError): frame_attachments(review, indices)

    def test_refuses_symlink_and_unsupported_video(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)/"clip.mp4"; source.write_bytes(b"source")
            link = Path(directory)/"link.mp4"; link.symlink_to(source)
            with self.assertRaises(AttachmentError): prepare_video(link)
            with self.assertRaises(AttachmentError): prepare_video(source.with_suffix(".m3u8"))


class NativeVideoPolicyTests(unittest.TestCase):
    def native_modules(self, *, actual_time=None, applied_restriction=0xffff):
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
            def generateCGImagesAsynchronouslyForTimes_completionHandler_(self, values, received):
                for requested in values:
                    received(requested, object(), requested if actual_time is None else actual_time, 0, None)
            def cancelAllCGImageGeneration(self): observed["cancelled"] = True
        generator = Generator()
        av = SimpleNamespace(AVURLAssetReferenceRestrictionsKey="referenceRestrictions", AVAssetReferenceRestrictionForbidAll=0xffff,
            AVURLAssetShouldSupportAliasDataReferencesKey="aliases", AVURLAsset=SimpleNamespace(URLAssetWithURL_options_=create_asset),
            AVAssetImageGenerator=SimpleNamespace(assetImageGeneratorWithAsset_=lambda _: generator))
        modules = {"AVFoundation":av,
            "CoreMedia":SimpleNamespace(kCMTimeZero=0., CMTimeGetSeconds=lambda t: t, CMTimeMakeWithSeconds=lambda t, scale:t),
            "Foundation":SimpleNamespace(NSURL=SimpleNamespace(fileURLWithPath_=lambda p:p), NSValue=SimpleNamespace(valueWithCMTime_=lambda t:t), NSMutableData=SimpleNamespace(data=bytearray)),
            "Quartz":SimpleNamespace(CGImageDestinationCreateWithData=lambda data,*_:data,
                CGImageDestinationAddImage=lambda data,*_:data.extend(b"\x89PNG\r\n\x1a\n"), CGImageDestinationFinalize=lambda _:True)}
        return modules, observed

    def test_local_container_restriction_and_zero_tolerance_are_enforced(self):
        modules, observed = self.native_modules()
        with patch("video_review.sys.platform", "darwin"), patch.dict(sys.modules, modules):
            duration, frames = _native_frames(Path("selected.mp4"), 2, 2, 8)
        self.assertEqual(observed["options"], {"referenceRestrictions":0xffff, "aliases":False})
        self.assertEqual((observed["before"], observed["after"]), (0.,0.))
        self.assertEqual([frame["time"] for frame in frames], [3.5,6.5])
        self.assertTrue(observed["cancelled"])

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
