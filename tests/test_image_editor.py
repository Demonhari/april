import base64
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from PIL import Image

from image_editing import canonical_image, render_marks, validate_marks, image_bytes, attachment
from media import Images, IMAGE_MODEL, MediaError
from workspace import WorkspaceStore
from tests.test_media_workflows import Keys
from media_workflow_capabilities import MediaWorkflowMixin


def pixels(size=(100, 60)):
    stream = io.BytesIO()
    Image.new("RGB", size, "#58975c").save(stream, format="PNG")
    return stream.getvalue()


def marks():
    return {"annotations":[{"x":.1,"y":.2,"width":.2,"height":.3,"text":"Make this pot blue"}],
            "mask":[{"points":[[.7,.5],[.8,.5]],"width":.05}],
            "sketch":[{"points":[[.4,.2],[.5,.3]],"width":.02,"color":"#ff0000"}]}


class GeometryTests(unittest.TestCase):
    def test_native_rasterization_creates_real_transparency_and_separate_sketch(self):
        source = pixels()
        result = render_marks(source, marks())
        with Image.open(io.BytesIO(result["mask"])) as mask:
            self.assertEqual(mask.size, (100, 60))
            self.assertEqual(mask.getpixel((15, 20))[3], 0)
            self.assertEqual(mask.getpixel((75, 30))[3], 0)
            self.assertEqual(mask.getpixel((95, 55))[3], 255)
        with Image.open(io.BytesIO(result["sketch"])) as sketch:
            self.assertEqual(sketch.getpixel((40, 12))[:3], (255, 0, 0))
        self.assertEqual(source, pixels())
        self.assertIn("10.0, 20.0, 20.0, 30.0", result["comments"])

    def test_masks_reject_nonfinite_coordinates_outside_regions_and_injected_data(self):
        for value in (float("nan"), float("inf"), -1, True, "0.2"):
            bad=marks();bad["annotations"][0]["x"]=value
            with self.subTest(value=value),self.assertRaises(MediaError):validate_marks(bad)
        bad=marks();bad["annotations"][0]["width"]=.95
        with self.assertRaises(MediaError):validate_marks(bad)
        bad=marks();bad["image_url"]="https://example.org/private"
        with self.assertRaises(MediaError):validate_marks(bad)
        bad=marks();bad["sketch"][0]["color"]="url(javascript:alert(1))"
        with self.assertRaises(MediaError):validate_marks(bad)
        bad=marks();bad["mask"][0]["points"]=[[.5,.5]]*1201
        with self.assertRaises(MediaError):validate_marks(bad)

    def test_blank_sketch_requires_marks_and_canonical_image_is_bounded(self):
        empty={"annotations":[],"mask":[],"sketch":[]}
        source=canonical_image()
        with self.assertRaises(MediaError):render_marks(source["data"],empty,blank=True)
        resized=canonical_image(pixels((3000, 1000)))
        self.assertEqual(resized["width"],2048)
        self.assertEqual(image_bytes(attachment(resized["data"])),resized["data"])
        with self.assertRaises(MediaError):image_bytes({"part":{"type":"input_image","image_url":"file:///secret.png"}})


class VisualImageRequestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.store=WorkspaceStore(Path(self.directory.name)/"a.db")
        self.chat=self.store.create("owner")
        self.other=self.store.create("owner")
        self.images=Images(self.store,Keys())
        self.images.connect("owner","sk-proj-visual-edit-test-only-123456")
        self.source=canonical_image(pixels())["data"]

    def tearDown(self):
        self.store.db.close();self.directory.cleanup()

    async def apply(self, prepared, approve, transport):
        return await self.images.run("owner",self.chat,"apply_visual_edit",
            {"edit_id":prepared["edit_id"],"prompt":"Make the selected pot blue","model":IMAGE_MODEL},[],approve,transport)

    def response(self):
        return httpx.Response(200,json={"data":[{"b64_json":base64.b64encode(self.source).decode()}]})

    async def test_prepared_geometry_is_sent_as_mask_and_sketch_and_cannot_replay(self):
        prepared=self.images.prepare_visual_edit("owner",self.chat,self.source,marks())
        submitted=[];reviews=[]
        def transport(request):
            self.assertEqual(request.url.path,"/v1/images/edits")
            self.assertIn(b'name="mask"',request.content)
            self.assertIn(b"owner-edit-mask.png",request.content)
            self.assertEqual(request.content.count(b'name="image[]"'),2)
            self.assertIn(b"Make this pot blue",request.content)
            self.assertIn(render_marks(self.source,marks())["mask"],request.content)
            submitted.append(request)
            return self.response()
        result=await self.apply(prepared,lambda title,body:reviews.append(body) or True,httpx.MockTransport(transport))
        self.assertTrue(result["mask_applied"])
        self.assertEqual(len(submitted),1)
        self.assertIn("separately connected OpenAI API",reviews[0])
        with self.assertRaises(MediaError):await self.apply(prepared,lambda *_:self.fail("Consumed edit was reviewed again"),httpx.MockTransport(transport))

    async def test_cancelled_review_does_not_submit_or_consume_and_clear_revokes(self):
        prepared=self.images.prepare_visual_edit("owner",self.chat,self.source,marks())
        result=await self.apply(prepared,lambda *_:False,httpx.MockTransport(lambda _:self.fail("Cancelled request submitted")))
        self.assertTrue(result["cancelled"])
        self.images._visual_edit("owner",self.chat,prepared["edit_id"])
        self.images.clear_visual_edits()
        with self.assertRaises(MediaError):await self.apply(prepared,lambda *_:True,None)

    async def test_review_time_revocation_and_wrong_chat_never_submit(self):
        prepared=self.images.prepare_visual_edit("owner",self.chat,self.source,marks())
        with self.assertRaises(MediaError):self.images._visual_edit("owner",self.other,prepared["edit_id"])
        def approve(*_):
            self.images.clear_visual_edits()
            return True
        with self.assertRaises(MediaError):await self.apply(prepared,approve,httpx.MockTransport(lambda _:self.fail("Revoked edit submitted")))

    async def test_prepared_sketch_uses_sketch_as_actual_reference_without_a_mask(self):
        blank=canonical_image()["data"]
        drawing={"annotations":[],"mask":[],"sketch":marks()["sketch"]}
        prepared=self.images.prepare_visual_edit("owner",self.chat,blank,drawing,blank=True)
        sketch=render_marks(blank,drawing,blank=True)["sketch"]
        def transport(request):
            self.assertEqual(request.url.path,"/v1/images/edits")
            self.assertIn(sketch,request.content)
            self.assertNotIn(b'name="mask"',request.content)
            return self.response()
        result=await self.apply(prepared,lambda *_:True,httpx.MockTransport(transport))
        self.assertFalse(result["mask_applied"])

    async def test_invalid_mask_is_rejected_before_billing_review(self):
        with self.assertRaises(MediaError):
            await self.images.generate("owner",self.chat,"Edit",IMAGE_MODEL,[attachment(self.source)],
                lambda *_:self.fail("Invalid mask reached billing review"),mask=pixels((10,10)))

    async def test_native_editor_adds_reviewed_pixels_and_tool_reference_to_next_message(self):
        class Host(MediaWorkflowMixin):
            def _require(host):return "owner"
            def _action(host,action):
                try:return {"value":action()}
                except Exception as exc:return {"error":str(exc)}
        host=Host();host.images=self.images;host.store=self.store;host.pending_files=[]
        host._init_media_workflows()
        with self.store.lock,self.store.db:
            self.store.db.execute("INSERT INTO generated_images VALUES(?,?,?,?,?,?,?,?)",("saved-image","owner",self.chat,"Source",IMAGE_MODEL,"image/png",self.source,1))
        opened=host.open_image_editor(self.chat,"saved-image")["value"]
        self.assertTrue(opened["data_url"].startswith("data:image/png;base64,"))
        self.assertIn("error",host.prepare_image_edit(self.other,opened["id"],marks()))
        prepared=host.prepare_image_edit(self.chat,opened["id"],marks())["value"]
        self.assertTrue(prepared["has_mask"])
        self.assertEqual(len(host.pending_files),3)
        self.assertIn("Owner-prepared visual edit ID",host.pending_files[-1]["part"]["text"])
        self.assertNotIn("mask",host.pending_files[0]["part"])
        self.assertIsNone(host._image_editor)
        self.assertIn("error",host.prepare_image_edit(self.chat,opened["id"],marks()))
        self.assertTrue(self.images._prepared_edits)
        host._reset_media_workflows()
        self.assertEqual(self.images._prepared_edits,{})


if __name__=="__main__":unittest.main()
