"""Real AVFoundation decoding on both macOS CI architectures, offline."""
import base64
import os
from pathlib import Path
import sys
import unittest

from video_review import prepare_video


@unittest.skipUnless(sys.platform == "darwin" or os.environ.get("APRIL_REQUIRE_NATIVE_VIDEO") == "1", "Native video decoding requires macOS")
class NativeVideoSmokeTests(unittest.TestCase):
    def test_actual_local_asset_decodes_reviewable_png_frames(self):
        # prepare_video verifies the actual AVAsset referenceRestrictions value
        # after creating it with ForbidAll, and requires both zero-tolerance APIs.
        # Two frames exercise repeated calls through the real macOS 13+ async
        # single-image block, whose PyObjC signature includes the NSError slot.
        result = prepare_video(Path(__file__).parent / "fixtures" / "video_sample.mp4", 2, .25, 1.75)
        self.assertAlmostEqual(result["duration"], 2, delta=.15)
        self.assertEqual(len(result["frames"]), 2)
        self.assertEqual([frame["requested_time"] for frame in result["frames"]], [.625,1.375])
        for frame in result["frames"]:
            data = base64.b64decode(frame["image_url"].split(",",1)[1])
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertTrue(.25 <= frame["time"] <= 1.75)
        self.assertEqual((result["selected_start"], result["selected_end"]), (.25,1.75))


if __name__ == "__main__": unittest.main()
