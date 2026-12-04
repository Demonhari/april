"""Offline interaction tests for memory review, work dependencies and monitoring."""
import importlib.util
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from tests import test_ui_workspace as ui

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT.joinpath("memory_work_ui.js").read_text()

MOCK = r'''
window.memoryRows=[{id:"m1",memory_key:"response style",content:"I prefer concise answers <img src=x onerror=alert(1)>.",category:"preference",state:"suggested",source_chat:"chat1",source_message:1,source_quote:"I prefer concise answers.",revision:1,conflicts:[]}];
uiState.settings.auto_memory=false;
uiState.capabilities.account_scope="first-account";
uiState.work_items.push({id:"work2",title:"Implement changes",mode:"code",status:"queued",chat_id:null,dependencies:[{id:"work1",title:"Review results",status:"awaiting_review"}],blocked_by:["work1"],ready:false});
uiState.capabilities.schedules=[{id:"schedule1",title:"CI monitor",prompt:"Check CI",state:"queued",enabled:true,next_due:1900000000,interval_seconds:3600,notify_mode:"always",match_text:"",last_error:""}];
const originalAPI=window.pywebview.api;
window.pywebview.api=new Proxy({}, {get:(_,name)=>async(...args)=>{
 const own=["memory_state","set_auto_memory","review_memory","save_memory","get_conversation_summary","get_resume_plan","set_work_dependencies","get_work_plan","resume_ready_work","configure_monitor","monitor_events"];
 if(!own.includes(name))return originalAPI[name](...args);
 uiCalls.push({name,args});
 if(name==="memory_state")return {value:{records:structuredClone(memoryRows),auto:uiState.settings.auto_memory,limit:300}};
 if(name==="set_auto_memory"){uiState.settings.auto_memory=args[0];return {value:true};}
 if(name==="review_memory"){const row=memoryRows.find(r=>r.id===args[0]);if(args[2]!==row.revision)return {error:"Memory changed."};if(args[1]==="delete")memoryRows=memoryRows.filter(r=>r.id!==args[0]);else {row.state=args[1]==="approve"?"active":"rejected";row.revision++;}return {value:true};}
 if(name==="save_memory"){memoryRows.push({id:"m2",memory_key:args[0],content:args[1],category:args[2],state:"active",revision:1,conflicts:[]});return {value:"m2"};}
 if(name==="get_conversation_summary")return {value:args[1]?{text:"User request [message 1]: Build APRIL.",source_ids:[1],through_message:1,method:"extractive"}:null};
 if(name==="get_resume_plan")return {value:{summary:"Reviewed sources",next_step:"Run tests",needs_provider_check:[{provider:"github",action:"create_pr"}],completed_actions:[],guidance:"Check uncertain outcomes."}};
 if(name==="set_work_dependencies"){const row=uiState.work_items.find(r=>r.id===args[0]);row.dependencies=uiState.work_items.filter(r=>args[1].includes(r.id)).map(r=>({id:r.id,title:r.title,status:r.status}));row.blocked_by=row.dependencies.filter(r=>r.status!=="complete").map(r=>r.id);row.ready=!row.blocked_by.length;return {value:true};}
 if(name==="resume_ready_work")return {value:"chat1"};
 if(name==="configure_monitor"){const row=uiState.capabilities.schedules[0];row.notify_mode=args[1];row.match_text=args[2];return {value:true};}
 if(name==="monitor_events")return {value:[{id:"e1",state:"baseline",description:"First evidence saved.",chat_id:"chat1",created:1900000000}]};
 return {value:true};
}});
'''


class MemoryWorkScriptTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is unavailable")
    def test_script_parses(self):
        result = subprocess.run([shutil.which("node"), "--check"], input=SCRIPT, text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(importlib.util.find_spec("playwright") or os.environ.get("APRIL_REQUIRE_UI_BROWSER")=="1", "Offline browser driver unavailable")
class MemoryWorkBrowserTests(ui.BrowserHarness):
    EXTRA_MOCK = MOCK

    def test_review_memory_and_add_explicit_memory_without_rendering_html(self):
        page = self.page
        page.locator("#memory-open").click()
        page.wait_for_function("document.querySelectorAll('[data-memory-id]').length===1 && !localBusy")
        self.assertEqual(page.locator("#memory-records img").count(), 0)
        self.assertIn("<img", page.locator("#memory-records").inner_text())
        page.get_by_role("button", name="Approve", exact=True).click()
        page.wait_for_function("memoryRows[0].state==='active' && !localBusy")
        page.locator("#memory-auto").check()
        page.wait_for_function("uiState.settings.auto_memory && !localBusy")
        page.locator("#memory-key").fill("units")
        page.locator("#memory-content").fill("Metric")
        page.locator("#memory-save").click()
        page.wait_for_function("memoryRows.length===2 && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='save_memory').args.slice(0,3)"), ["units", "Metric", "fact"])

    def test_prerequisites_disable_run_and_can_be_reviewed_and_removed(self):
        page = self.page
        page.locator("#work-board").click()
        self.assertTrue(page.locator("#work-list .connection-row").nth(1).get_by_role("button", name="Run", exact=True).is_disabled())
        page.locator('[data-edit-dependencies="work2"]').click()
        page.get_by_label("Review results · awaiting_review", exact=True).uncheck()
        page.locator("#dependency-save").click()
        page.wait_for_function("uiState.work_items[1].ready && !localBusy")
        self.assertFalse(page.locator("#work-next-ready").is_disabled())
        page.locator("#work-next-ready").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='resume_ready_work') && !localBusy")

    def test_monitor_rule_and_context_digest(self):
        page = self.page
        page.locator("#schedules").click()
        page.get_by_role("button", name="Notification rule", exact=True).click()
        page.wait_for_function("document.getElementById('monitor-history').textContent.includes('baseline') && !localBusy")
        page.locator("#monitor-mode").select_option("match")
        page.locator("#monitor-match").fill("failure")
        page.locator("#monitor-save").click()
        page.wait_for_function("uiState.capabilities.schedules[0].notify_mode==='match' && !localBusy")
        page.locator('[data-close="monitor-dialog"]').click()
        page.locator('[data-close="schedules-dialog"]').click()
        page.locator("#context-summary-open").click()
        page.locator("#context-summary-refresh").click()
        page.wait_for_function("document.getElementById('context-summary-text').textContent.includes('Build APRIL') && !localBusy")
        page.get_by_role("button", name="Show recovery plan", exact=True).click()
        page.wait_for_function("document.getElementById('context-recovery').textContent.includes('create_pr') && !localBusy")

    def test_same_email_account_switch_clears_memory_views_and_drafts(self):
        page = self.page
        page.locator("#memory-open").click()
        page.wait_for_function("document.querySelectorAll('[data-memory-id]').length===1 && !localBusy")
        page.locator("#memory-key").fill("Private first-account draft")
        page.locator("#memory-content").fill("Only for the first account")
        page.evaluate("uiState.capabilities.account_scope='second-account';refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='second-account'")
        self.assertFalse(page.locator("#memory-dialog").evaluate("node=>node.open"))
        self.assertEqual(page.locator("#memory-key").input_value(), "")
        self.assertEqual(page.locator("#memory-content").input_value(), "")
        self.assertEqual(page.locator("#memory-records").inner_text(), "")


if __name__ == "__main__":
    unittest.main()
