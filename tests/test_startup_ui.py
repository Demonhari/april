"""Run the composed app with WebKit-shaped JSON promises and no generated API."""
from pathlib import Path
from unittest.mock import Mock, patch

from app import Bridge
from cocoa_bridge import CocoaTransport
from test_capability_integration import Connections, Keychain
from test_ui_workspace import BrowserHarness
from ui_bundle import load_ui


class StartupBrowserTests(BrowserHarness):
    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1240, "height": 852})
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.route("**/*", lambda route: route.abort())
        with patch("app.Connections", lambda: Connections(Keychain())), patch("app.MacOSKeychain", Mock), \
                patch("app.Speaker"), patch("app.ChatGPTAccount") as account:
            account.return_value.read.return_value = None
            self.bridge = Bridge(Path(self.ui_temporary.name))
        self.addCleanup(self.bridge.store.db.close)
        self.addCleanup(self.bridge.temporary.db.close)
        self.addCleanup(self.bridge.close_capabilities)
        self.transport = CocoaTransport(self.bridge)
        self.html = load_ui(channel=self.transport.channel)
        self.page.evaluate("""() => {
          window.calls=[];
          window.startupState = null;
          window.installTransport=()=>{
            window.webkit={messageHandlers:{april:{postMessage:async raw=>{
              const [channel,method,args]=JSON.parse(raw);
              calls.push({channel,method,args});
              if(method==="state")return JSON.stringify(window.startupState);
              if(method==="connect"){
                startupState.busy=true;startupState.signing_in=true;
                return new Promise(resolve=>window.resumeConnect=resolve);
              }
              if(method==="cancel_sign_in"){
                startupState.busy=false;startupState.signing_in=false;
                window.resumeConnect(JSON.stringify({error:"Sign-in cancelled."}));
              }
              return JSON.stringify({value:true});
            }}}};
          };
        }""")
        self.page.evaluate("s=>window.startupState=s", self.transport.api.state(None, ""))

    def test_cold_start_without_ready_event_preserves_csp_and_can_cancel(self):
        page = self.page
        page.evaluate("window.installTransport()")
        page.set_content(self.html)
        page.wait_for_function("()=>window.calls.some(c=>c.method==='report_ui_status'&&c.args[0]==='ready')", timeout=5000)
        self.assertNotIn("unsafe-eval", self.html)
        self.assertTrue(page.evaluate("()=>typeof window.pywebview==='undefined'"))
        self.assertTrue(page.evaluate("channel=>calls.every(c=>c.channel===channel)", self.transport.channel))
        self.assertTrue(page.locator("#load-problem").is_hidden())
        page.locator("#connect").click()
        page.locator("#signin-cancel").wait_for(timeout=4000)
        page.locator("#signin-cancel").click()
        page.wait_for_function("()=>!localBusy&&!state.signing_in", timeout=4000)
        self.assertEqual(page.locator("#error").inner_text(), "Sign-in cancelled.")
        self.assertTrue(page.locator("#connect").is_enabled())

    def test_missing_transport_recovers_without_replaying_actions(self):
        page = self.page
        page.set_content(self.html)
        page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        page.locator("#retry-load").wait_for(timeout=3000)
        self.assertTrue(page.locator("#input").is_disabled())
        page.evaluate("window.installTransport()")
        page.locator("#retry-load").click()
        page.wait_for_function("()=>loadedState", timeout=3000)
        self.assertTrue(page.locator("#load-problem").is_hidden())
        self.assertEqual(page.locator("#error").inner_text(), "")
        self.assertTrue(page.evaluate("()=>calls.every(c=>['state','report_ui_status'].includes(c.method))"))
        self.assertTrue(page.evaluate("()=>calls.some(c=>c.args[0]==='recovered')"))

    def test_invalid_first_payload_does_not_poison_later_polls(self):
        page = self.page
        page.evaluate("window.installTransport();window.startupState={error:'private failure'}")
        page.set_content(self.html)
        page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        page.locator("#retry-load").wait_for(timeout=3000)
        self.assertNotIn("private failure", page.locator("#load-problem").inner_text())
        page.evaluate("s=>window.startupState=s", self.transport.api.state(None, ""))
        page.wait_for_function("()=>loadedState", timeout=3000)
        self.assertTrue(page.locator("#retry-load").is_hidden())
        self.assertEqual(page.locator("#error").inner_text(), "")

    def test_stalled_first_read_times_out_and_late_response_is_ignored(self):
        page = self.page
        page.evaluate("""() => {
            window.installTransport();
            const handler=window.webkit.messageHandlers.april, send=handler.postMessage;
            let held=false;
            handler.postMessage=raw=>{
                if(JSON.parse(raw)[1]==="state"&&!held){
                    held=true;
                    return new Promise(resolve=>window.releaseFirst=resolve);
                }
                return send(raw);
            };
        }""")
        page.set_content(self.html)
        page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        page.wait_for_function("()=>calls.some(c=>c.args[0]==='state-timeout')", timeout=15000)
        page.wait_for_function("()=>loadedState", timeout=3000)
        page.evaluate("releaseFirst(JSON.stringify({...startupState,connected:true,email:'stale'}))")
        self.assertFalse(page.evaluate("state.connected"))
        self.assertTrue(page.locator("#connect").is_enabled())
        self.assertTrue(page.locator("#load-problem").is_hidden())
