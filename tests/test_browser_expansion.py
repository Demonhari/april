"""Paging and reviewed visual/form workflows on current browser state."""
import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from PIL import Image

from browser_tools import BrowserSession, BrowserError
from browser_visual import remember_visual, click_visual
from browser_interactions import enhanced_action
from tests import test_interaction_workflows as helpers


class BrowserExpansionTests(unittest.IsolatedAsyncioTestCase):
    def session(self):
        return helpers.BrowserInteractionTests().session()

    def control(self, session, ident, **extra):
        handle, info = helpers.BrowserInteractionTests().control(session, ident, **extra)
        handle.click = AsyncMock()
        handle.is_visible = AsyncMock(return_value=True)
        return handle, info

    async def test_pages_reach_controls_after_first_250_without_reusing_ids(self):
        session=self.session()
        handles=[self.control(session,i,label="Control "+str(i))[0] for i in range(320)]
        for handle in handles[:260]:handle.is_visible.return_value=False
        page=session._page
        page.query_selector_all=AsyncMock(return_value=handles)
        page.title=AsyncMock(return_value="Long page")
        page.locator=lambda _:SimpleNamespace(inner_text=AsyncMock(return_value="a"*26000))
        first=await BrowserSession._snapshot(session)
        self.assertEqual(first["controls"],[])
        self.assertEqual(first["coverage"]["next_offset"],250)
        second=await BrowserSession._snapshot(session,first["coverage"]["next_offset"])
        self.assertEqual(len(second["controls"]),60)
        self.assertEqual(second["controls"][0]["label"],"Control 260")
        self.assertIsNone(second["coverage"]["next_offset"])
        self.assertTrue(second["coverage"]["text_truncated"])
        self.assertEqual(len(second["text"]),24000)

    async def test_read_page_rechecks_navigation_before_returning_private_text(self):
        session=self.session();session._ensure=AsyncMock()
        async def navigate(**_):
            session._page.url="https://changed.example/new"
            return "old selected page text"
        session._page.locator=lambda _:SimpleNamespace(inner_text=navigate)
        with self.assertRaisesRegex(BrowserError,"changed during reading"):
            await session._perform("read_page",{"offset":0})

    async def test_fill_and_click_reviews_values_and_final_button_once(self):
        session=self.session()
        field,_=self.control(session,1,label="Subject")
        button,_=self.control(session,2,tag="button",label="Save draft")
        result=await enhanced_action(session,"fill_and_click",{
            "operations":[{"element":1,"kind":"type","value":"Exact reviewed draft"}],"element":2})
        session._confirm.assert_awaited_once()
        review=session._confirm.call_args.args[1]
        self.assertIn("Exact reviewed draft",review);self.assertIn("Save draft",review)
        field.fill.assert_awaited_once_with("Exact reviewed draft")
        button.click.assert_awaited_once();self.assertTrue(result["activated"])

    async def test_stale_final_button_prevents_all_field_changes(self):
        session=self.session()
        field,_=self.control(session,1)
        button,info=self.control(session,2,tag="button",label="Save draft")
        async def changed(*_):button.evaluate.return_value={**info,"label":"Publish publicly"}
        session._confirm.side_effect=changed
        with self.assertRaises(BrowserError):
            await enhanced_action(session,"fill_and_click",{
                "operations":[{"element":1,"kind":"type","value":"Draft"}],"element":2})
        field.fill.assert_not_awaited();button.click.assert_not_awaited()

    async def test_failed_final_click_is_uncertain_and_never_retried(self):
        session=self.session();field,_=self.control(session,1)
        button,_=self.control(session,2,tag="button",label="Save")
        button.click.side_effect=RuntimeError("connection lost after click")
        result=await enhanced_action(session,"fill_and_click",{
            "operations":[{"element":1,"kind":"type","value":"Draft"}],"element":2})
        self.assertEqual(result["outcome"],"partial_or_uncertain")
        self.assertEqual(result["applied_controls"],[1]);button.click.assert_awaited_once()

    def canvas(self):
        session=self.session();data=io.BytesIO()
        Image.new("RGB",(640,420),"white").save(data,format="JPEG",quality=60)
        image=data.getvalue();page=session._page
        page.viewport_size={"width":1280,"height":840}
        page.evaluate=AsyncMock(return_value={"tag":"canvas","label":"Diagram editor","covered":False})
        page.screenshot=AsyncMock(return_value=image)
        page.mouse=SimpleNamespace(click=AsyncMock())
        visual=remember_visual(session,image)
        return session,{"visual_id":visual["visual_id"],"x":100,"y":200}

    async def test_canvas_action_scales_coordinates_and_consumes_screenshot(self):
        session,args=self.canvas()
        await click_visual(session,args)
        session._confirm.assert_awaited_once()
        session._page.mouse.click.assert_awaited_once_with(200.0,400.0)
        with self.assertRaisesRegex(BrowserError,"fresh screenshot"):
            await click_visual(session,args)

    async def test_changed_viewport_during_review_prevents_visual_click(self):
        session,args=self.canvas()
        async def changed(*_):session._page.screenshot.return_value=b"changed image"
        session._confirm.side_effect=changed
        with self.assertRaisesRegex(BrowserError,"viewport changed"):
            await click_visual(session,args)
        session._page.mouse.click.assert_not_awaited()

    async def test_visual_fallback_never_enters_forms_or_sensitive_controls(self):
        for info in ({"tag":"input","covered":False},
                     {"tag":"canvas","covered":True},
                     {"tag":"canvas","covered":False,"label":"Credit card"}):
            session,args=self.canvas();session._page.evaluate.return_value=info
            with self.subTest(info=info),self.assertRaises(BrowserError):
                await click_visual(session,args)
            session._confirm.assert_not_awaited();session._page.mouse.click.assert_not_awaited()
