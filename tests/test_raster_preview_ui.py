"""Real-browser raster overlay controls and late-response isolation."""
import json
import math
import unittest

from tests.test_raster_preview import raster
from tests.test_ui_workspace import BrowserHarness


MOCK=r'''
Object.assign(uiState.capabilities,{account_scope:"preview-account-a",interactive_preview:{available:true,reason:"Local Docker preview runtime ready",session:null}});
uiState.messages=[{id:21,role:"assistant",body:"```html\n<button id='untrusted-preview-button'>Test</button>\n```",status:"complete",attachments:[],html:"<pre><code class='language-html'>&lt;button id='untrusted-preview-button'&gt;Test&lt;/button&gt;</code></pre>"}];
window.previewTestRaster=PREVIEW_RASTER;
let previewTestCounter=0,previewTestSequence=0;
const priorPreviewApi=window.pywebview.api;
window.pywebview.api=new Proxy(priorPreviewApi,{get:(target,name)=>{
 if(!["open_interactive_preview","close_interactive_preview","preview_frame","preview_input","repository_preview","preview_demo"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args,time:performance.now()});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="open_interactive_preview"){
   const session={session_id:"preview-session-"+(++previewTestCounter),active:true};uiState.capabilities.interactive_preview.session=session;return {value:structuredClone(session)};
  }
  if(name==="repository_preview"){
   const session={session_id:"studio-session",active:true,repository:args[1],branch:args[2],commit:"b".repeat(40),count:1,omitted:0};
   uiState.capabilities.interactive_preview.session=session;return {value:structuredClone(session)};
  }
  if(name==="close_interactive_preview"){
   if(args[0]&&uiState.capabilities.interactive_preview.session?.session_id!==args[0])return {error:"Stale preview"};
   uiState.capabilities.interactive_preview.session=null;return {value:true};
  }
  if(name==="preview_frame")return {value:{...previewTestRaster,sequence:++previewTestSequence}};
  if(name==="preview_input")return {value:{active:true}};
  if(name==="preview_demo"){
   if(uiState.capabilities.interactive_preview.session?.session_id!==args[0])return {error:"Stale preview"};
   return {value:args[1]==="frame"?1:true};
  }
 };
}});
'''.replace("PREVIEW_RASTER",json.dumps(raster()))


class RasterPreviewBrowserTests(BrowserHarness):
    EXTRA_MOCK=MOCK

    def open_preview(self):
        self.page.locator(".interactive-preview-open").click()
        self.page.wait_for_function("""() => {
          const image=document.getElementById('interactive-preview-image');
          return document.getElementById('interactive-preview-dialog').open && image.complete &&
            image.naturalWidth===1100 && image.naturalHeight===760;
        }""")

    def test_click_explicit_typing_keys_scroll_and_close_use_only_scoped_controls(self):
        page=self.page;self.open_preview()
        self.assertEqual(page.locator("#interactive-preview-dialog iframe, #interactive-preview-dialog script").count(),0)
        self.assertEqual(page.locator("#untrusted-preview-button").count(),0)
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='open_interactive_preview').args"),["chat1",21,0])
        image=page.locator("#interactive-preview-image")
        image.evaluate("""image=>image.addEventListener('click',event=>{
          const rect=image.getBoundingClientRect();
          window.previewClickMeasurement={clientX:event.clientX,clientY:event.clientY,
            left:rect.left,top:rect.top,width:rect.width,height:rect.height};
        },{capture:true,once:true})""")
        rect=image.bounding_box();self.assertIsNotNone(rect)
        page.mouse.click(rect["x"]+rect["width"]/4,rect["y"]+rect["height"]/2)
        page.wait_for_function("uiCalls.some(c=>c.name==='preview_input') && !document.getElementById('interactive-preview-text').disabled")
        args=page.evaluate("uiCalls.find(c=>c.name==='preview_input').args")
        self.assertEqual(args[0],"preview-session-1");self.assertEqual(args[1]["kind"],"click")
        point=page.evaluate("previewClickMeasurement")
        normalized_x=(point["clientX"]-point["left"])/point["width"]
        normalized_y=(point["clientY"]-point["top"])/point["height"]
        # Browsers quantize pointer coordinates in CSS pixels. Assert the
        # actual measured click maps exactly into the fixed 1100×760 raster.
        self.assertAlmostEqual(normalized_x,0.25,delta=1.01/point["width"])
        self.assertAlmostEqual(normalized_y,0.5,delta=1.01/point["height"])
        self.assertEqual(args[1]["x"],math.floor((point["clientX"]-point["left"])*1100/point["width"]))
        self.assertEqual(args[1]["y"],math.floor((point["clientY"]-point["top"])*760/point["height"]))
        value="<img src=x onerror=evil()>\nA name"
        page.locator("#interactive-preview-text").fill(value)
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='preview_input'&&c.args[1].kind==='text')"))
        page.locator("#interactive-preview-insert").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='preview_input'&&c.args[1].kind==='text') && !document.getElementById('interactive-preview-text').disabled")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='preview_input'&&c.args[1].kind==='text').args"),["preview-session-1",{"kind":"text","value":value}])
        self.assertEqual(page.locator("#interactive-preview-text").input_value(),"")
        page.locator("#interactive-preview-send-key").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='preview_input'&&c.args[1].kind==='press') && !document.getElementById('interactive-preview-scroll-down').disabled")
        page.locator("#interactive-preview-scroll-down").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='preview_input'&&c.args[1].kind==='wheel')")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='preview_input'&&c.args[1].kind==='press').args[1]"),{"kind":"press","key":"Enter"})
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='preview_input'&&c.args[1].kind==='wheel').args[1]"),{"kind":"wheel","dx":0,"dy":500})
        page.locator("#interactive-preview-close").click()
        page.wait_for_function("!document.getElementById('interactive-preview-dialog').open && uiCalls.some(c=>c.name==='close_interactive_preview')")
        self.assertIsNone(page.locator("#interactive-preview-image").get_attribute("src"))
        frames=page.evaluate("uiCalls.filter(c=>c.name==='preview_frame').length")
        page.wait_for_timeout(650)
        self.assertEqual(page.evaluate("uiCalls.filter(c=>c.name==='preview_frame').length"),frames)
        self.assertFalse(page.evaluate("uiCalls.some(c=>String(c.name).includes('clipboard')||c.name==='copy_text')"))

    def test_missing_runtime_disables_preview_and_shows_setup_reason(self):
        page=self.page
        page.evaluate("uiState.capabilities.interactive_preview={available:false,reason:'Start local Docker and run ./scripts/setup_preview.sh',session:null};refreshState()")
        page.wait_for_function("document.querySelector('.interactive-preview-open').disabled")
        self.assertIn("setup_preview.sh",page.locator(".interactive-preview-open").get_attribute("title"))
        page.locator("#capabilities").click()
        self.assertIn("Start local Docker",page.locator("#interactive-preview-status").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='open_interactive_preview')"))

    def test_polling_is_bounded_and_keyboard_outside_overlay_does_not_send_controls(self):
        page=self.page;self.open_preview();page.wait_for_timeout(1150)
        times=page.evaluate("uiCalls.filter(c=>c.name==='preview_frame').map(c=>c.time)")
        self.assertGreaterEqual(len(times),2)
        self.assertTrue(all(later-earlier>=480 for earlier,later in zip(times,times[1:])),times)
        page.evaluate("Object.defineProperty(document,'hasFocus',{configurable:true,value:()=>false});window.dispatchEvent(new Event('blur'))")
        paused=page.evaluate("uiCalls.filter(c=>c.name==='preview_frame').length")
        page.wait_for_timeout(650)
        self.assertEqual(page.evaluate("uiCalls.filter(c=>c.name==='preview_frame').length"),paused)
        page.evaluate("delete document.hasFocus;window.dispatchEvent(new Event('focus'))")
        page.locator("#interactive-preview-close").click()
        page.locator("#input").fill("Host composer")
        page.locator("#input").press("ArrowLeft")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='preview_input')"))

    def test_late_image_is_discarded_after_account_change(self):
        page=self.page
        page.evaluate("uiHoldActions=['preview_frame']")
        page.locator(".interactive-preview-open").click()
        page.wait_for_function("!!uiPendingActions.preview_frame")
        page.evaluate("uiState.capabilities.account_scope='preview-account-b';uiState.capabilities.interactive_preview.session=null;refreshState()")
        page.wait_for_function("!document.getElementById('interactive-preview-dialog').open")
        page.evaluate("uiHoldActions=[];uiPendingActions.preview_frame({value:previewTestRaster})")
        page.wait_for_function("!uiPendingActions.preview_frame")
        self.assertIsNone(page.locator("#interactive-preview-image").get_attribute("src"))
        self.assertEqual(page.locator("#interactive-preview-text").input_value(),"")


class RasterPreviewDockBrowserTests(BrowserHarness):
    EXPANDED_SHELL=False
    EXTRA_MOCK=MOCK

    def open_dirty_document(self):
        page=self.page
        page.locator("#documents").click()
        page.locator("#document-list .document-item").first.click()
        page.wait_for_function("editor.id==='doc1' && !localBusy")
        page.locator("#document-title").fill("Unsaved preview title")
        page.locator("#document-body").fill("Unsaved preview paragraph")

    def assert_editor_preserved(self):
        self.assertEqual(self.page.evaluate("editor.id"),"doc1")
        self.assertEqual(self.page.locator("#document-title").input_value(),"Unsaved preview title")
        self.assertEqual(self.page.locator("#document-body").input_value(),"Unsaved preview paragraph")

    def test_studio_leave_approval_precedes_replacing_its_active_preview(self):
        page=self.page
        page.locator("#studio-open").click()
        page.locator("#studio-repo").fill("example/project")
        page.locator("#studio-run").click()
        page.wait_for_function("!document.getElementById('studio-screen').hidden")
        page.locator("#studio-text").fill("Keep this pending Studio text")
        page.locator("#studio-record").click()
        page.wait_for_function("document.getElementById('studio-record').textContent.startsWith('Save demo')")
        self.assertTrue(page.evaluate("window.aprilStudioBusy()"))

        page.locator(".interactive-preview-open").click()
        page.wait_for_function("document.getElementById('modal').open")
        self.assertEqual(page.locator("#modal-title").inner_text(),"Close GitHub studio?")
        self.assertEqual(page.locator("#modal-note").inner_text(),"The running preview or recording will stop.")
        self.assertEqual(page.evaluate("uiCalls.filter(call=>['open_interactive_preview','close_interactive_preview'].includes(call.name))"),[])
        self.assertEqual(page.evaluate("uiState.capabilities.interactive_preview.session.session_id"),"studio-session")
        page.locator('#modal button[value="cancel"]').click()
        page.wait_for_function("!document.getElementById('modal').open")
        self.assertFalse(page.locator("#studio").evaluate("node=>node.hidden"))
        self.assertEqual(page.locator("#studio-text").input_value(),"Keep this pending Studio text")
        self.assertTrue(page.locator("#studio-record").inner_text().startswith("Save demo"))
        self.assertEqual(page.evaluate("uiState.capabilities.interactive_preview.session.session_id"),"studio-session")
        self.assertEqual(page.evaluate("uiCalls.filter(call=>['open_interactive_preview','close_interactive_preview'].includes(call.name))"),[])

        page.locator(".interactive-preview-open").click()
        page.locator("#modal-confirm").click()
        page.wait_for_function("""() => {
            const image=document.getElementById('interactive-preview-image');
            return document.getElementById('interactive-preview-dialog').open && image.complete &&
                image.naturalWidth===1100 && image.naturalHeight===760;
        }""")
        self.assertTrue(page.locator("#studio").evaluate("node=>node.hidden"))
        self.assertEqual(page.locator("#studio-text").input_value(),"")
        self.assertFalse(page.locator("#modal").evaluate("node=>node.open"))
        self.assertEqual(page.evaluate("uiCalls.filter(call=>['open_interactive_preview','close_interactive_preview'].includes(call.name)).map(({name,args})=>({name,args}))"),[
            {"name":"close_interactive_preview","args":["studio-session"]},
            {"name":"open_interactive_preview","args":["chat1",21,0]},
        ])
        self.assertEqual(page.evaluate("uiState.capabilities.interactive_preview.session.session_id"),"preview-session-1")

    def test_cancelled_dock_closes_prepared_preview_without_losing_edits(self):
        page=self.page;self.open_dirty_document()
        page.locator(".interactive-preview-open").click()
        page.wait_for_function("document.getElementById('modal').open && !!uiState.capabilities.interactive_preview.session")
        self.assertFalse(page.locator("#interactive-preview-dialog").evaluate("node=>node.open"))
        page.locator('#modal button[value="cancel"]').click()
        page.wait_for_function("uiState.capabilities.interactive_preview.session===null && uiCalls.some(call=>call.name==='close_interactive_preview')")
        self.assertTrue(page.locator("#documents-dialog").evaluate("node=>node.open"))
        self.assertFalse(page.locator("#interactive-preview-dialog").evaluate("node=>node.open"))
        self.assert_editor_preserved()
        self.assertEqual(page.evaluate("uiCalls.filter(call=>call.name==='close_interactive_preview').map(call=>call.args)"),[["preview-session-1"]])
        self.assertFalse(page.evaluate("uiCalls.some(call=>call.name==='preview_frame')"))

    def test_confirmed_dock_displays_raster_and_releases_preview_on_close(self):
        page=self.page;self.open_dirty_document()
        page.locator(".interactive-preview-open").click()
        page.locator("#modal-confirm").click()
        page.wait_for_function("""() => {
            const panel=document.getElementById('interactive-preview-dialog');
            const image=document.getElementById('interactive-preview-image');
            return panel.open && panel.classList.contains('shell-dock') && image.complete &&
                image.naturalWidth===1100 && image.naturalHeight===760;
        }""")
        self.assertFalse(page.locator("#documents-dialog").evaluate("node=>node.open"))
        self.assert_editor_preserved()
        self.assertEqual(page.evaluate("document.activeElement.id"),"interactive-preview-stage")
        self.assertGreaterEqual(page.locator("#main").bounding_box()["width"],320)
        self.assertGreaterEqual(page.locator("#input").bounding_box()["width"],200)
        self.assertLessEqual(page.locator("#interactive-preview-dialog").evaluate("node=>node.getBoundingClientRect().right"),page.evaluate("innerWidth"))
        page.locator("#interactive-preview-close").click()
        page.wait_for_function("!document.getElementById('interactive-preview-dialog').open && uiState.capabilities.interactive_preview.session===null")
        self.assertIsNone(page.locator("#interactive-preview-image").get_attribute("src"))


if __name__=="__main__":unittest.main()
