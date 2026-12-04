"""Account/session isolation and fixed controls for the raster preview bridge."""
import base64
from io import BytesIO
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import Mock,patch

from PIL import Image

from chat import ChatError
from preview_capabilities import PreviewCapabilitiesMixin,preview_action,preview_raster
from workspace import WorkspaceStore


def raster():
    output=BytesIO()
    Image.new("RGB",(1100,760),"white").save(output,format="PNG")
    return {"data_url":"data:image/png;base64,"+base64.b64encode(output.getvalue()).decode(),
            "width":1100,"height":760,"sequence":1}


class FakeRuntime:
    def __init__(self,owner,source):
        self.owner=owner;self.source=source;self.closed=False;self.controls=[];self.frames=0
        self.next_frame=raster();self.on_frame=None
    def status(self):return {"active":not self.closed,"characters":len(self.source)}
    def frame(self):
        self.frames+=1
        if self.on_frame:self.on_frame()
        return self.next_frame
    def input(self,control):self.controls.append(control);return self.status()
    def close(self):self.closed=True


class PreviewBridge(PreviewCapabilitiesMixin):
    def __init__(self,store):
        self.store=store;self.owner="a";self.busy=False;self.guard=threading.RLock()
        self._window=SimpleNamespace(create_confirmation_dialog=Mock(return_value=True))
    def _require(self):
        if not self.owner:raise ChatError("Sign in first.")
        return self.owner
    def _chat_store(self,owner,chat):self.store._require(owner,chat);return self.store
    def _action(self,action):
        with self.guard:
            if self.busy:return {"error":"Busy"}
            try:return {"value":action()}
            except ChatError as exc:return {"error":str(exc)}


class RasterPreviewScopeTests(unittest.TestCase):
    def setUp(self):
        self.store=WorkspaceStore(":memory:");self.addCleanup(self.store.db.close)
        self.chat=self.store.create("a");self.bridge=PreviewBridge(self.store)
        self.message,_,_=self.store.begin_turn("a",self.chat,"Show a local prototype")
        self.body="```html\n<button>First</button>\n```\n```html\n<input><button>Second</button>\n```"
        self.store.save("a",self.chat,self.message,self.body,"complete")
        self.support=patch("preview_capabilities.preview_support",return_value={"available":True,"reason":"Local runtime ready"})
        self.runtime=patch("preview_capabilities.InteractivePreview",FakeRuntime)
        self.support.start();self.runtime.start();self.addCleanup(self.support.stop);self.addCleanup(self.runtime.stop)
        self.addCleanup(self.bridge._close_interactive_preview)

    def opened(self,index=1):
        result=self.bridge.open_interactive_preview(self.chat,self.message,index)
        self.assertNotIn("error",result)
        return result["value"]["session_id"]

    def test_reviewed_stored_source_click_type_scroll_and_close_while_chat_is_busy(self):
        session=self.opened();runtime=self.bridge._interactive_preview
        self.assertIn("Second",runtime.source);self.assertNotIn("First",runtime.source)
        self.bridge._window.create_confirmation_dialog.assert_called_once()
        self.assertIn("local isolated container",self.bridge._window.create_confirmation_dialog.call_args.args[1])
        self.bridge.busy=True
        self.assertEqual(self.bridge.preview_frame(session)["value"],runtime.next_frame)
        controls=[{"kind":"click","x":275,"y":380},{"kind":"text","value":"<img onerror=evil()>\nName"},
                  {"kind":"press","key":"Enter"},{"kind":"wheel","dx":0,"dy":500}]
        for control in controls:self.assertNotIn("error",self.bridge.preview_input(session,control))
        self.assertEqual(runtime.controls,controls)
        self.assertEqual(self.store.messages("a",self.chat)[-1]["body"],self.body)
        self.assertTrue(self.bridge.close_interactive_preview(session)["value"])
        self.assertTrue(runtime.closed)
        self.assertIn("error",self.bridge.preview_frame(session))

    def test_other_accounts_and_replaced_sessions_cannot_read_control_or_close(self):
        first=self.opened();old=self.bridge._interactive_preview
        self.bridge.owner="b"
        for result in (self.bridge.preview_frame(first),self.bridge.preview_input(first,{"kind":"press","key":"Enter"}),
                       self.bridge.close_interactive_preview(first)):
            self.assertIn("error",result)
        self.assertEqual(old.frames,0);self.assertEqual(old.controls,[]);self.assertFalse(old.closed)
        self.bridge.owner="a";second=self.opened(0);current=self.bridge._interactive_preview
        self.assertTrue(old.closed);self.assertNotEqual(first,second)
        for result in (self.bridge.preview_frame(first),self.bridge.preview_input(first,{"kind":"click","x":0,"y":0}),
                       self.bridge.close_interactive_preview(first)):
            self.assertIn("error",result)
        self.assertFalse(current.closed);self.assertEqual(current.frames,0);self.assertEqual(current.controls,[])
        self.assertEqual(self.bridge._interactive_preview_state()["session"]["session_id"],second)

    def test_native_review_cancel_or_account_change_never_starts_a_runtime(self):
        self.bridge._window.create_confirmation_dialog.return_value=False
        with patch("preview_capabilities.InteractivePreview") as launch:
            self.assertFalse(self.bridge.open_interactive_preview(self.chat,self.message,0)["value"])
            launch.assert_not_called()
        def switched(*_):self.bridge.owner="b";return True
        self.bridge._window.create_confirmation_dialog.side_effect=switched
        with patch("preview_capabilities.InteractivePreview") as launch:
            self.assertIn("error",self.bridge.open_interactive_preview(self.chat,self.message,0));launch.assert_not_called()

    def test_fence_labels_preserve_the_rendered_block_order(self):
        body="```HTML title=first\n<button>First</button>\n```\n```html\n<button>Second</button>\n```"
        self.store.save("a",self.chat,self.message,body,"complete")
        self.opened(0);self.assertIn("First",self.bridge._interactive_preview.source)
        self.opened(1);self.assertIn("Second",self.bridge._interactive_preview.source)

    def test_invalid_controls_cannot_reach_the_worker(self):
        session=self.opened();runtime=self.bridge._interactive_preview
        invalid=[None,[],{"kind":"eval","code":"process.exit()"},
            {"kind":"click","x":True,"y":0},{"kind":"click","x":1100,"y":0},
            {"kind":"click","x":0,"y":-1},{"kind":"click","x":0.5,"y":0},
            {"kind":"click","x":0,"y":0,"url":"file:///private"},
            {"kind":"wheel","dx":0,"dy":2001},{"kind":"wheel","dx":False,"dy":0},
            {"kind":"press","key":"Control+V"},{"kind":"press","key":["Enter"]},
            {"kind":"text","value":"x"*2001},{"kind":"text","value":"\0"},
            {"kind":"text","value":"\x1b"},{"kind":"text","value":"\ud800"},
            {"kind":"text","value":""},{"kind":"text","value":"safe","path":"/tmp/x"}]
        for control in invalid:
            with self.subTest(control=repr(control)):
                self.assertIn("error",self.bridge.preview_input(session,control))
        self.assertEqual(runtime.controls,[])
        self.assertEqual(preview_action({"kind":"text","value":"Tamil தமிழ்\n\t"})["value"],"Tamil தமிழ்\n\t")

    def test_late_frame_is_discarded_after_account_changes(self):
        session=self.opened();runtime=self.bridge._interactive_preview
        runtime.on_frame=lambda:setattr(self.bridge,"owner","b")
        response=self.bridge.preview_frame(session)
        self.assertIn("error",response);self.assertNotIn("value",response)
        self.assertIsNone(self.bridge._interactive_preview_state()["session"])

    def test_malformed_worker_image_stops_preview_without_returning_content(self):
        session=self.opened();runtime=self.bridge._interactive_preview
        runtime.next_frame={**raster(),"data_url":"data:image/svg+xml;base64,PHN2Zz4="}
        result=self.bridge.preview_frame(session)
        self.assertIn("error",result);self.assertNotIn("value",result);self.assertTrue(runtime.closed)
        valid=raster();self.assertEqual(preview_raster(valid),valid)
        invalid=[{**valid,"width":1099},{**valid,"height":True},{**valid,"sequence":True},
            {**valid,"sequence":-1},{**valid,"sequence":2**53},{**valid,"extra":"untrusted"},
            {**valid,"data_url":"https://example.invalid/image.png"},
            {**valid,"data_url":"data:image/png;base64,"+base64.b64encode(b"<script>bad()</script>").decode()},
            {**valid,"data_url":valid["data_url"].replace("image/png","image/jpeg")}]
        for frame in invalid:
            with self.subTest(keys=list(frame)):
                with self.assertRaises(ChatError):preview_raster(frame)


if __name__=="__main__":unittest.main()
