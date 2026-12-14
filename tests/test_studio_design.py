"""Exercise the actual isolated page renderer with local project fixtures."""
import base64
import io
import unittest

from PIL import Image
from chat import ChatError
from interactive_preview import configure_context,load_preview_page
from site_bundle import bundle
from tests.test_ui_workspace import BrowserHarness


def png(width):
    output=io.BytesIO()
    Image.new("RGB",(width,1),(255,0,0)).save(output,"PNG")
    return output.getvalue()


FILES={
    "index.html":b"""<head><link rel="stylesheet" href="css/base.css">
    <script defer src="first.js"></script><script defer src="last.js"></script></head>
    <body><p id="test">Waiting</p>
    <img id="photo" src="wide.png" srcset="small.png 390w, wide.png 1100w" sizes="100vw">
    <picture><source media="(max-width:500px)" srcset="small.png"><img id="art" src="wide.png"></picture>
    </body>""",
    "first.js":b"var target=document.querySelector('#test');target.textContent='Ready';",
    "last.js":b"target.textContent+='!';",
    "css/base.css":b'@import "./theme/theme.css"; #test {font-size: 25px}',
    "css/theme/theme.css":b'@import url(../color.css) screen; #test{background-image:url(../../small.png)}',
    "css/color.css":b'#test {color: rgb(21, 94, 117)}',
    "wide.png":png(1100),"small.png":png(390),
}


class ResourceTests(unittest.TestCase):
    def test_cycles_missing_external_references_and_limits(self):
        page,missing=bundle(FILES|{"css/color.css":b'@import "base.css";@import "unknown.css";@import "https://invalid.example/external";'})
        self.assertGreaterEqual(missing,2)
        self.assertNotIn("invalid.example",page)
        self.assertGreater(bundle(FILES|{"index.html":b'<img srcset="lost.png 1x">'})[1],0)
        with self.assertRaises(ChatError):
            bundle(FILES|{"index.html":b'<link rel="stylesheet" href="0.css">',**{str(i)+".css":('@import "'+str(i+1)+'.css";').encode() for i in range(100)}})


class StudioTests(BrowserHarness):
    def test_deferred_order_nested_imports_and_responsive_assets(self):
        for mode,width,asset in [("phone",390,"small.png"),("desktop",1100,"wide.png")]:
            context=configure_context(self.browser)
            try:
                page=context.new_page()
                source,missing=bundle(FILES,viewport=mode)
                self.assertEqual(missing,0)
                load_preview_page(page,source)
                frame=page.frames[1]
                frame.wait_for_load_state("load")
                self.assertEqual(frame.locator("#test").inner_text(),"Ready!")
                self.assertEqual(frame.evaluate("getComputedStyle(document.querySelector('#test')).color"),"rgb(21, 94, 117)")
                self.assertIn("data:image/png",frame.evaluate("getComputedStyle(document.querySelector('#test')).backgroundImage"))
                for ident in ("photo","art"):
                    self.assertEqual(frame.locator("#"+ident).evaluate("e=>e.currentSrc.split(',')[1]"),base64.b64encode(FILES[asset]).decode())
            finally:
                context.close()

    def test_select_edit_and_undo_without_clicking(self):
        from preview_design import Design
        from preview_capabilities import preview_action
        from container_preview import _validate_input
        ctx=configure_context(self.browser)
        try:
            page=ctx.new_page()
            src,_=bundle({"index.html":b'<body style="margin:0"><button style="height:60px;width:120px;color:blue">Click</button><input>'},viewport="phone")
            load_preview_page(page,src)
            editor=Design()
            def run(**data):
                return editor.apply(page,_validate_input(preview_action(data)))
            selected=run(kind="select",x=390,y=70)
            self.assertIn("button",selected["selector"])
            def color():
                return page.frames[1].locator("button").evaluate("b=>getComputedStyle(b).color")
            self.assertIn("#ff0000",run(kind="style",selection=selected["selection"],property="color",value="#ff0000")["css"])
            self.assertEqual(color(),"rgb(255, 0, 0)")
            self.assertEqual(run(kind="undo")["css"],"")
            self.assertEqual(color(),"rgb(0, 0, 255)")
            with self.assertRaises(ChatError):
                run(kind="style",property="color",selection=1,value="url(https://example.org/)")
            with self.assertRaises(ChatError):
                run(kind="style",property="padding",selection=9,value=20)
        finally:
            ctx.close()
