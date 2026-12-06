"""Search current controls without replaying a stale reviewed action."""
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from browser_tools import BrowserSession, BrowserError
from tests import test_browser_expansion as helpers


class RediscoveryTests(unittest.IsolatedAsyncioTestCase):
    def fixture(self, labels):
        helper=helpers.BrowserExpansionTests();session=helper.session();session._ensure=AsyncMock()
        session._snapshot=BrowserSession._snapshot.__get__(session)
        handles=[helper.control(session,number,label=label,tag="button",disabled=False)[0] for number,label in enumerate(labels)]
        session._page.query_selector_all=AsyncMock(return_value=handles)
        session._page.title=AsyncMock(return_value="Current page")
        session._page.locator=lambda _:SimpleNamespace(inner_text=AsyncMock(return_value="Untrusted page text"))
        return session,handles
    async def test_rediscovery_invalidates_old_ids_and_never_clicks_a_match(self):
        session,handles=self.fixture(["Save draft","Publish","Save draft"])
        first=await BrowserSession._snapshot(session)
        old={row["id"] for row in first["controls"]}
        found=await session._perform("find_controls",{"query":"save DRAFT","offset":0})
        self.assertEqual(found["matches_in_range"],2)
        self.assertTrue(all(row["ambiguous"] for row in found["controls"]))
        self.assertFalse(old & set(session._elements))
        session._confirm.assert_not_awaited()
        for handle in handles:handle.click.assert_not_awaited()
        with self.assertRaises(BrowserError):await session._perform("click",{"element":next(iter(old))})
    async def test_exact_label_ranks_first_without_activating_a_control(self):
        session,handles=self.fixture(["Autosave draft","Save draft","Save"])
        found=await session._perform("find_controls",{"query":"save","offset":0})
        self.assertEqual([row["label"] for row in found["controls"]],["Save","Save draft","Autosave draft"])
        session._confirm.assert_not_awaited()
        for handle in handles:handle.click.assert_not_awaited()

    async def test_search_is_bounded_and_pages_without_claiming_absence(self):
        session,handles=self.fixture(["Other"]*260+["Target"])
        first=await session._perform("find_controls",{"query":"Target","offset":0})
        self.assertEqual(first["matches_in_range"],0);self.assertEqual(first["coverage"]["next_offset"],250)
        second=await session._perform("find_controls",{"query":"Target","offset":250})
        self.assertEqual(second["matches_in_range"],1)
        with self.assertRaises(BrowserError):await session._perform("find_controls",{"query":"","offset":0})
    async def test_disabled_match_is_visible_but_cannot_request_a_click(self):
        session,handles=self.fixture(["Save"])
        info={**handles[0].evaluate.return_value,"disabled":True};handles[0].evaluate.return_value=info
        found=await session._perform("find_controls",{"query":"save","offset":0})
        with self.assertRaisesRegex(BrowserError,"disabled"):
            await session._perform("click",{"element":found["controls"][0]["id"]})
        session._confirm.assert_not_awaited();handles[0].click.assert_not_awaited()
    async def test_navigation_during_title_read_invalidates_entire_snapshot(self):
        session,_=self.fixture(["Save"])
        async def navigate():session._page.url="https://other.example/";return "Other"
        session._page.title=navigate
        with self.assertRaisesRegex(BrowserError,"changed during the read"):
            await BrowserSession._snapshot(session,query="save")
        self.assertEqual(session._elements,{})
