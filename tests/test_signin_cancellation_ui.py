"""Sign-in recovery actions remain usable during a pending native call."""
from test_ui_workspace import BrowserHarness


SIGNIN_MOCK = r'''
const signinBase=window.pywebview.api;
window.pywebview.api=new Proxy(signinBase,{get:(target,name)=>{
 if(!["connect","reopen_sign_in","cancel_sign_in"].includes(name))return target[name];
 return async (...args)=>{
  uiCalls.push({name,args});
  if(name==="connect"){
   uiState.busy=true;uiState.signing_in=true;
   const result=await new Promise(resolve=>{uiPendingActions.connect=resolve;});
   delete uiPendingActions.connect;
   uiState.busy=false;uiState.signing_in=false;uiState.error=result.error;
   return result;
  }
  if(name==="cancel_sign_in")uiPendingActions.connect({error:"Sign-in cancelled."});
  return {value:true};
 };
}});
'''


class SignInBrowserTests(BrowserHarness):
    EXTRA_MOCK = SIGNIN_MOCK
    EXPANDED_SHELL = False

    def test_pending_sign_in_can_reopen_and_cancel_in_compact_shell(self):
        page = self.page
        page.evaluate("uiState.connected=false;uiState.models=[];uiState.chats=[];uiState.messages=[];refreshState();")
        page.wait_for_function("!state.connected && !localBusy")
        self.assertFalse(page.locator("#signin-actions").is_visible())
        page.locator("#connect").click()
        # Do not manually refresh: the normal polling loop must reveal the controls.
        page.wait_for_function("state.signing_in && localBusy")
        self.assertEqual(page.locator("#hint").inner_text(), "Finish signing in with ChatGPT in your browser…")
        reopen = page.get_by_role("button", name="Open sign-in page again", exact=True)
        cancel = page.locator("#signin-cancel")
        for button in (reopen, cancel):
            self.assertTrue(button.is_visible())
            self.assertTrue(button.is_enabled())
        for ident in ("#connect", "#new", "#input", "#send", "#model", "#refresh"):
            self.assertTrue(page.locator(ident).is_disabled(), ident)
        reopen.click()
        page.wait_for_function("uiCalls.some(c=>c.name==='reopen_sign_in')")
        self.assertTrue(page.evaluate("localBusy && !!uiPendingActions.connect"))
        cancel.click()
        page.wait_for_function("!state.signing_in && !localBusy && !state.busy")
        self.assertEqual(page.evaluate("uiCalls.filter(c=>c.name==='cancel_sign_in').map(c=>c.args)"), [[]])
        self.assertFalse(page.locator("#signin-actions").is_visible())
        self.assertTrue(page.locator("#connect").is_enabled())
        self.assertEqual(page.locator("#error").inner_text(), "Sign-in cancelled.")
