"""Briefing preview, draft and schedule flows remain distinct owner actions."""
from test_ui_workspace import BrowserHarness


BRIEFING_MOCK = r'''
uiState.capabilities.account_scope="owner-a";
window.briefingData={profile:{revision:1,spec:{title:"Morning briefing",focus:"Prioritize today's work",timezone:"Asia/Kolkata",sections:["work","reminders"],max_items:20}},
 local_date:"2026-12-10",shown:1,total:1,truncated:false,note:"Saved metadata only",evidence_digest:"source-one",schedules:[],
 items:[{kind:"work",id:"work1",title:"<script>window.briefingRan=true</script> Review release",status:"awaiting_review",detail:"Evidence ready",chat_id:"chat1"}]};
const briefingMethods=new Set(["briefing_state","save_briefing_profile","prepare_briefing_draft","schedule_daily_briefing"]);
const briefingBase=window.pywebview.api;
window.pywebview.api=new Proxy(briefingBase,{get:(target,name)=>!briefingMethods.has(name)?target[name]:async(...args)=>{
 uiCalls.push({name,args});
 if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>uiPendingActions[name]=resolve);delete uiPendingActions[name];if(result)return result;}
 if(name==="briefing_state")return {value:structuredClone(briefingData)};
 if(name==="save_briefing_profile"){if(args[1]!==briefingData.profile.revision)return {error:"The briefing preferences changed. Reload them before saving."};briefingData.profile={revision:args[1]+1,spec:structuredClone(args[0])};return {value:structuredClone(briefingData.profile)};}
 if(name==="prepare_briefing_draft")return {value:{prompt:"Prepare this briefing using the reviewed saved metadata.",evidence_digest:"source-one"}};
 if(name==="schedule_daily_briefing"){briefingData.schedules=[{id:"daily1",title:"Morning briefing",state:"queued",enabled:true,next_due:2000000000,profile_revision:args[0]}];return {value:{schedule_id:"daily1",note:"Briefing scheduled every 24 hours."}};}
}});
'''


class DailyBriefingUITests(BrowserHarness):
    EXTRA_MOCK = BRIEFING_MOCK

    def test_initial_preview_result_does_not_overwrite_newer_preferences(self):
        page = self.page
        page.evaluate("uiHoldActions.push('briefing_state')")
        page.locator("#briefing-open").click()
        page.wait_for_function("!!uiPendingActions.briefing_state")
        page.locator("#briefing-settings summary").click()
        page.locator("#briefing-focus").fill("New focus typed while the preview loads")
        page.evaluate("uiPendingActions.briefing_state({value:structuredClone(briefingData)})")
        page.wait_for_function("document.querySelectorAll('#briefing-items .section-card').length===1")
        self.assertEqual(page.locator("#briefing-focus").input_value(), "New focus typed while the preview loads")
        self.assertEqual(page.locator("#briefing-title").input_value(), "Morning briefing")
        self.assertTrue(page.locator("#briefing-draft").is_disabled())
        self.assertTrue(page.locator("#briefing-schedule").is_disabled())

    def test_dirty_refresh_keeps_original_edit_revision_until_explicit_reload(self):
        page = self.page
        self.open_preview()
        page.locator("#briefing-settings summary").click()
        page.locator("#briefing-focus").fill("My draft based on revision one")
        page.evaluate("briefingData.profile.revision=2;briefingData.profile.spec.focus='Externally updated preferences'")
        page.locator("#briefing-refresh").click()
        page.wait_for_function("document.getElementById('briefing-status').textContent.includes('revision 1')")
        self.assertEqual(page.locator("#briefing-focus").input_value(), "My draft based on revision one")
        page.locator("#briefing-save").click()
        page.wait_for_function("uiCalls.some(row=>row.name==='save_briefing_profile') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(row=>row.name==='save_briefing_profile').args[1]"), 1)
        self.assertEqual(page.evaluate("briefingData.profile.revision"), 2)
        page.locator("#briefing-reload-profile").click()
        page.wait_for_function("document.getElementById('briefing-focus').value==='Externally updated preferences'")
        page.locator("#briefing-focus").fill("Revised after reading version two")
        page.locator("#briefing-save").click()
        page.wait_for_function("briefingData.profile.revision===3 && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.filter(row=>row.name==='save_briefing_profile').at(-1).args[1]"), 2)

    def test_reopening_merges_pending_edits_with_current_untouched_preferences(self):
        page = self.page
        self.open_preview()
        page.locator("#briefing-close").click()
        page.evaluate("briefingData.profile.revision=2;briefingData.profile.spec.title='Updated saved title';uiHoldActions.push('briefing_state')")
        page.locator("#briefing-open").click()
        page.wait_for_function("!!uiPendingActions.briefing_state")
        self.assertEqual(page.locator("#briefing-focus").input_value(), "")
        page.locator("#briefing-settings summary").click()
        page.locator("#briefing-focus").fill("New focus while reopening")
        page.evaluate("uiHoldActions=[];uiPendingActions.briefing_state({value:structuredClone(briefingData)})")
        page.wait_for_function("document.getElementById('briefing-title').value==='Updated saved title'")
        self.assertEqual(page.locator("#briefing-focus").input_value(), "New focus while reopening")
        page.locator("#briefing-save").click()
        page.wait_for_function("briefingData.profile.revision===3 && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(row=>row.name==='save_briefing_profile').args[1]"), 2)

    def test_default_first_run_preserves_eight_am_across_spring_dst(self):
        page = self.page
        self.context.new_cdp_session(page).send("Emulation.setTimezoneOverride", {"timezoneId": "America/Los_Angeles"})
        page.evaluate("""() => {
            const NativeDate=Date;const fixed=NativeDate.parse('2027-03-13T20:00:00Z');
            window.Date=class extends NativeDate {constructor(...args){super(...(args.length?args:[fixed]));}static now(){return fixed;}};
        }""")
        self.open_preview()
        self.assertEqual(page.locator("#briefing-when").input_value(), "2027-03-14T08:00")

    def open_preview(self):
        self.page.locator("#briefing-open").click()
        self.page.wait_for_function("document.querySelectorAll('#briefing-items .section-card').length===1")

    def test_preview_escapes_content_and_draft_never_sends_or_schedules(self):
        page = self.page
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='briefing_state')"))
        self.open_preview()
        self.assertIn("<script>", page.locator("#briefing-items").inner_text())
        self.assertFalse(page.evaluate("!!window.briefingRan"))
        self.assertIn("Asia/Kolkata", page.locator("#briefing-coverage").inner_text())
        page.locator("#briefing-draft").click()
        page.wait_for_function("!document.getElementById('briefing-dialog').open")
        self.assertIn("reviewed saved metadata", page.locator("#input").input_value())
        self.assertEqual(page.evaluate("uiCalls.find(row=>row.name==='prepare_briefing_draft').args"), [1, "source-one"])
        self.assertFalse(page.evaluate("uiCalls.some(row=>['send','run_work_item','schedule_daily_briefing'].includes(row.name))"))

    def test_unsaved_preferences_block_scheduling_and_scope_is_explicit(self):
        page = self.page
        self.open_preview()
        page.locator("#briefing-settings summary").click()
        page.locator("#briefing-focus").fill("Inspect my calendar and pending reviews")
        self.assertTrue(page.locator("#briefing-draft").is_disabled())
        self.assertTrue(page.locator("#briefing-schedule").is_disabled())
        page.locator("#briefing-sections input[value=work]").uncheck()
        page.locator("#briefing-save").click()
        page.wait_for_function("uiCalls.some(row=>row.name==='save_briefing_profile') && !localBusy && !document.getElementById('briefing-draft').disabled")
        self.assertEqual(page.evaluate("uiCalls.find(row=>row.name==='save_briefing_profile').args[0].sections"), ["reminders"])
        page.locator("#briefing-schedule-settings summary").click()
        page.locator("#briefing-when").fill("2026-12-11T08:00")
        page.locator("#briefing-schedule").click()
        page.wait_for_function("uiCalls.some(row=>row.name==='schedule_daily_briefing') && !localBusy")
        args = page.evaluate("uiCalls.find(row=>row.name==='schedule_daily_briefing').args")
        self.assertEqual(args[:4], [2, "model1", "", False])
        page.wait_for_function("document.getElementById('briefing-schedule').disabled")
        self.assertIn("queued", page.locator("#briefing-scheduled").inner_text())

    def test_late_draft_is_discarded_after_account_switch(self):
        page = self.page
        self.open_preview()
        page.evaluate("uiHoldActions.push('prepare_briefing_draft')")
        page.locator("#briefing-draft").click()
        page.wait_for_function("!!uiPendingActions.prepare_briefing_draft")
        page.evaluate("uiState.email='other@example.invalid';uiState.capabilities.account_scope='owner-b';refreshState();")
        page.wait_for_function("!document.getElementById('briefing-dialog').open")
        page.evaluate("uiPendingActions.prepare_briefing_draft({value:{prompt:'Private prior-account briefing'}})")
        page.wait_for_function("!uiPendingActions.prepare_briefing_draft")
        self.assertNotIn("Private prior-account", page.locator("#input").input_value())
        self.assertEqual(page.locator("#briefing-items").inner_text(), "")

    def test_refresh_preserves_unsaved_focus(self):
        page = self.page
        self.open_preview()
        page.locator("#briefing-settings summary").click()
        page.locator("#briefing-focus").fill("Unsaved focused request")
        page.locator("#briefing-refresh").click()
        page.wait_for_function("uiCalls.filter(row=>row.name==='briefing_state').length===2")
        self.assertEqual(page.locator("#briefing-focus").input_value(), "Unsaved focused request")
        self.assertTrue(page.locator("#briefing-draft").is_disabled())
