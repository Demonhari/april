"""Actual composed-browser interactions for drawn edits and explicit voice mode."""
import base64
import io
import json
import unittest
from PIL import Image
from tests.test_ui_workspace import BrowserHarness

_png=io.BytesIO();Image.new("RGB",(512,256),"#678765").save(_png,format="PNG")
_url="data:image/png;base64,"+base64.b64encode(_png.getvalue()).decode()
MOCK=r'''
Object.assign(uiState.capabilities,{images:true,account_scope:"visual-owner",generated_images:[{id:"image-one",prompt:"Garden",created:1}]});
const originalVisualApi=window.pywebview.api;
window.pywebview.api=new Proxy(originalVisualApi,{get:(target,name)=>{
 if(!["open_image_editor","prepare_image_edit","voice_health"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(name==="open_image_editor")return {value:{id:"native-editor-one",width:512,height:256,blank:!!args[2],data_url:IMAGE_URL}};
  if(name==="prepare_image_edit"){uiState.pending_files=[{name:"visual-edit-source.png",size:1500},{name:"image-edit-instructions.txt",size:500}];return {value:{files:uiState.pending_files,has_mask:true,has_sketch:true}};}
  if(name==="voice_health")return {value:{active:true,first_transcript_ms:210,finalization_ms:320,health:{voice_processing:true,sample_rate:48000,input_level:.2,last_audio_ms:15}}};
 };
}});
'''.replace("IMAGE_URL",json.dumps(_url))


class VisualVoiceBrowserTests(BrowserHarness):
    EXTRA_MOCK=MOCK

    def open_editor(self):
        self.page.locator(".image-edit").click()
        self.page.wait_for_function("document.getElementById('image-editor-dialog').open && !localBusy")

    def test_region_comments_brush_and_sketch_prepare_native_geometry_without_sending(self):
        page=self.page;self.open_editor()
        page.locator("#image-edit-canvas").click(position={"x":100,"y":70})
        page.locator("#image-edit-comment-text").fill("<img src=x onerror=alert(1)> Make this pot blue")
        page.locator("#image-edit-add-comment").click()
        self.assertEqual(page.locator("#image-edit-regions img").count(),0)
        self.assertIn("Make this pot blue",page.locator("#image-edit-regions").inner_text())
        for mode in ("mask","sketch"):
            page.locator("#image-edit-mode").select_option(mode)
            page.locator("#image-edit-canvas").scroll_into_view_if_needed()
            box=page.locator("#image-edit-canvas").bounding_box()
            page.mouse.move(box["x"]+180,box["y"]+90);page.mouse.down()
            page.mouse.move(box["x"]+220,box["y"]+110,steps=5);page.mouse.up()
        page.locator("#image-edit-request").fill("Keep the garden and change the marked pots")
        page.locator("#image-edit-prepare").click()
        page.wait_for_function("!document.getElementById('image-editor-dialog').open && !localBusy")
        args=page.evaluate("uiCalls.find(row=>row.name==='prepare_image_edit').args")
        self.assertEqual(args[:2],["chat1","native-editor-one"])
        self.assertEqual(len(args[2]["annotations"]),1)
        self.assertEqual(len(args[2]["mask"]),1)
        self.assertEqual(len(args[2]["sketch"]),1)
        self.assertGreater(len(args[2]["mask"][0]["points"]),1)
        self.assertNotIn("data_url",args[2])
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='send')"))
        self.assertTrue(page.locator("#tool-images").is_checked())
        self.assertEqual(page.locator("#input").input_value(),"Keep the garden and change the marked pots")

    def test_undo_removes_mark_and_account_change_clears_editor(self):
        page=self.page;self.open_editor()
        page.locator("#image-edit-mode").select_option("sketch")
        page.locator("#image-edit-canvas").click(position={"x":120,"y":80})
        page.locator("#image-edit-undo").click()
        page.evaluate("uiState.capabilities.account_scope='another-owner';uiState.email='other@example.invalid';refreshState()")
        page.wait_for_function("!document.getElementById('image-editor-dialog').open")
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='prepare_image_edit')"))

    def test_spoken_interruption_and_wake_are_explicit_and_audio_check_is_read_only(self):
        page=self.page
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='start_voice')"))
        page.locator("#voice-open").click()
        page.locator("#voice-conversation-mode").select_option("interrupt")
        page.locator("#voice-wake-session").check()
        page.locator("#voice-start").click()
        page.wait_for_function("state.capabilities.voice.active && !localBusy")
        args=page.evaluate("uiCalls.find(row=>row.name==='start_voice').args")
        self.assertEqual(args[4:],["interrupt",True,"fixed"])
        page.locator("#voice-audio-check").click()
        page.wait_for_function("document.getElementById('voice-audio-health').textContent.includes('210 ms')")
        self.assertIn("Native echo cancellation active",page.locator("#voice-audio-health").inner_text())
        self.assertEqual(page.evaluate("uiCalls.filter(row=>row.name==='start_voice').length"),1)


if __name__=="__main__":unittest.main()
