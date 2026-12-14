"""Saved-chat routing, expanded recall and observed usage. All traffic mocked."""
import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx
import context_sources
import usage_signals
from chat import chat_with_tools, ChatError, _stream_round
from connections import ConnectionError, turn_providers
from generation import generation_options
from tests import test_capability_integration as integration
from tests import test_context_preview as context
from work_continuation import safe_options


class AdaptiveWork(unittest.TestCase):
    setUp=integration.CapabilityIntegrationTests.setUp
    tearDown=integration.CapabilityIntegrationTests.tearDown
    send=integration.CapabilityIntegrationTests.send

    def test_named_apps_are_exact_and_reapproval_is_required(self):
        owner='owner'
        names=['github','gmail','slack']
        self.bridge.connection_state={n:True for n in names}
        for n in names:
            self.bridge.connections.set(owner,n,{"connection_id":n})
        settings={"auto_route":True,"guided_auto":True}
        observed=[]
        async def answer(account,model,prompt,delta,**kwargs):
            observed.append(kwargs['options'])
            delta("Reviewed.")
        approve=self.bridge._window.create_confirmation_dialog
        query='Find relevant issues in GitHub and Gmail'
        approve.return_value=False
        self.assertIn('error',self.send(query,settings,answer))
        self.assertFalse(observed)
        approve.return_value=True
        self.assertIn('value',self.send(query,settings,answer))
        self.assertEqual(observed[-1]['providers'],("github","gmail"))
        self.assertIn('GitHub, Gmail',approve.call_args.args[1])
        self.assertNotIn('Slack',approve.call_args.args[1])
        snapshot=safe_options(observed[-1])
        self.assertEqual(snapshot["connector"],"apps:github,gmail")
        self.assertIn('error',self.send('Hello',snapshot,answer))
        self.assertEqual(turn_providers(snapshot['connector'],self.bridge.connection_state),('github','gmail'))
        with self.assertRaises(ConnectionError):
            turn_providers(snapshot['connector'],{'gmail':True})
        approve.reset_mock()
        self.send("Don't use Gmail or GitHub",settings,answer)
        self.assertFalse(observed[-1]["providers"])
        self.send(query,dict(settings,connector='slack'),answer)
        self.assertEqual(observed[-1]["providers"],('slack',))
        approve.assert_not_called()
        def replace(*_):
            self.bridge.connections.set(owner,'github',{'connection_id':'changed'})
            return True
        approve.side_effect=replace
        self.assertIn("changed",self.send(query,settings,answer)["error"])
        self.assertEqual(len(observed),3)
        for bad in ('apps:github,github','apps:all,gmail','apps:github,unknown','apps:gmail,github'):
            with self.assertRaises(ChatError):
                generation_options({'connector':bad})

    def test_model_request_uses_evidence_without_expanding_grants(self):
        account=SimpleNamespace(access_token=AsyncMock(return_value='offline'))
        def run(effort,levels,failed=False):
            seen=[]
            events=[]
            async def model(token,name,context,delta,transport,tools,options,activity):
                seen.append(options['_effective_effort'])
                if len(seen)<3:
                    return [{'type':'function_call','call_id':str(len(seen)),
                             'namespace':'local','name':'calculate','arguments':'{}'}],0
                delta('Done.')
                return [],5
            options={'_model_capabilities':{'slug':'model','reasoning_levels':levels},
                     'auto_route':True,'adaptive_effort':True,'effort':effort,'_effective_effort':'low',
                     '_on_effort_change':events.append}
            with patch("chat._stream_round",model):
                asyncio.run(chat_with_tools(account,"model",[{"role":"user","content":"Hello"}],
                    lambda _:None,execute=AsyncMock(return_value={'error':'unavailable'} if failed else {'value':1}),
                    options=options))
            self.assertFalse(options.get("connector") or options.get("web"))
            self.assertEqual(len(events),len(set(seen))-1)
            return seen
        levels=['low','medium','high','max']
        self.assertEqual(run('auto',levels),['low','medium','medium'])
        self.assertEqual(run('auto',levels,True),['low','high','high'])
        self.assertEqual(run('auto',['low','max'],True),['low']*3)
        self.assertEqual(run('low',levels,True),['low']*3)

    def test_live_request_signal_is_private_and_never_guesses_plan_reset(self):
        store=self.bridge.store
        def submit(response):
            def log(status,retry):
                usage_signals.observe(store,"owner","model",status,retry,now=100)
            with self.assertRaises(ChatError):
                asyncio.run(_stream_round("offline","model",[],lambda _:None,
                    httpx.MockTransport(lambda _:response),options={"_on_plan_signal":log}))
            self.assertFalse(usage_signals.latest(store,"other",100))
            return usage_signals.latest(store,"owner",100)[0]
        row=submit(httpx.Response(429,headers={"retry-after":"60"}))
        self.assertEqual(row["status"],"rate_limited")
        self.assertEqual(row["retry_at"],160)
        body={"type":"response.failed","response":{"error":{
            "code":"subscription_sharing_usage_limit_exceeded","message":"Do not store this"}}}
        row=submit(httpx.Response(200,text='data: '+json.dumps(body)+'\n\n'))
        self.assertEqual(row,dict(status="limit",model="model",observed=100,retry_at=None))
        self.assertIsNone(self.bridge.usage_overview()['value']['snapshot'])
        self.assertEqual(usage_signals.latest(store,'owner',100+31*86400),[])
        for value in ('-2','1.25','n/a','9999999999999999999'):
            self.assertIsNone(usage_signals.retry_time(value,100))


class ExpandedContext(unittest.TestCase):
    setUp=context.ContextPreview.setUp
    tearDown=context.ContextPreview.tearDown
    preview=context.ContextPreview.preview
    message=context.ContextPreview.message

    def test_ranking_changes_only_eligible_sources_in_this_project(self):
        early=self.message('Quartz milestone changed to March')
        for _ in range(250):
            self.message('Scope information')
        for i in range(12):
            self.message('Quartz instruction '+str(i))
        self.assertEqual(len(self.preview()),6)
        confirm=self.bridge._window.create_confirmation_dialog
        confirm.return_value=False
        self.assertFalse(self.bridge.set_context_depth(True)['value'])
        confirm.return_value=True
        self.assertTrue(self.bridge.set_context_depth(True)['value'])
        rows=self.preview()
        self.assertEqual(len(rows),13)
        item=next(row for row in rows if row['id']=='m'+str(early))
        self.assertTrue(self.bridge.rank_context_source(self.chat,'Quartz','',item['digest'],1)['value'])
        self.assertEqual(self.preview()[0]['id'],item['id'])
        grant=context_sources.scope(self.store,"owner",self.chat,self.bridge.connections,[])
        token=context_sources.active.set(grant)
        try:
            prompt=context_sources.brief(self.store,'owner',self.chat,'','Quartz')
            self.assertNotIn(item['digest'],prompt)
            self.assertNotIn('"weight"',prompt)
        finally:
            context_sources.active.reset(token)
        self.store.archive('owner',self.prior,True)
        self.assertFalse(self.preview())
        self.assertIn('error',self.bridge.rank_context_source(self.chat,'Quartz','',item['digest'],0))
        self.assertTrue(self.bridge.set_context_sources(False)['value'])
        self.assertFalse(context_sources.expanded(self.store,'owner'))
        self.assertFalse(self.store.db.execute("SELECT * FROM context_ranking").fetchall())

    def test_recaps_refresh_and_respect_opt_out(self):
        self.message("We decided to complete the move by Sunday.")
        self.message("Do not remember our deadline for Friday.")
        self.message("Deadline on Saturday",role='assistant')
        self.assertFalse(self.preview('Catch me up'))
        self.assertTrue(self.bridge.set_context_depth(True)['value'])
        self.assertEqual(len(self.preview('Catch me up')),1)
        self.message('The deadline moved to Monday.')
        self.assertIn('Monday',self.preview('Catch me up')[0]['excerpt'])
        self.assertEqual(self.preview('Do not remember. Catch me up'),[])


class AutoPreference(unittest.TestCase):
    setUp=integration.CapabilityIntegrationTests.setUp
    tearDown=integration.CapabilityIntegrationTests.tearDown

    def test_default_is_owner_scoped_and_never_saves_permissions(self):
        self.assertFalse(self.bridge._guided_default())
        self.bridge._window.create_confirmation_dialog.return_value=False
        self.assertFalse(self.bridge.set_guided_default(True)["value"])
        self.assertFalse(self.bridge._guided_default())
        self.bridge._window.create_confirmation_dialog.return_value=True
        self.assertTrue(self.bridge.set_guided_default(True)["value"])
        self.assertTrue(self.bridge.state(self.chat)["guided_default"])
        self.bridge.owner="other"
        self.assertFalse(self.bridge._guided_default())
        self.bridge.owner="owner"
        self.assertTrue(self.bridge._guided_default())
        self.assertFalse(any(self.bridge.connection_state.values()))
        self.assertTrue(self.bridge.set_guided_default(False)["value"])
        self.assertFalse(self.bridge._guided_default())

    def test_running_followup_changes_effort_without_enabling_new_tools(self):
        from reasoning_profile import adapt_to_followup
        changes=[]
        settings=dict(auto_route=True,adaptive_effort=True,effort="auto",_effective_effort="low",
                      _model_capabilities={"slug":"model","reasoning_levels":["low","medium","high"]},
                      _on_effort_change=changes.append,providers=(),mode="chat",web=False)
        adapt_to_followup(settings,"Fix the repository and run its tests")
        self.assertEqual(changes[-1]['effort'],'high')
        self.assertEqual((settings["mode"],settings["providers"],settings["web"]),("chat",(),False))
        settings["effort"]="high"
        adapt_to_followup(settings,"Hello")
        self.assertEqual(len(changes),1)


class AdaptiveWorkUI(context.BrowserHarness):
    EXTRA_MOCK=context.MOCK+"""
    let expanded=false;
    window.pywebview.api=new Proxy(window.pywebview.api,{get:(target,name)=>{
      if(name==="set_guided_default")return async value=>{
        uiState.guided_default=value;
        return {value:true};
      };
      if(name==="memory_state")return async()=>({value:{records:[],combined_context:true,expanded_context:expanded}});
      if(name==="set_context_depth")return async value=>{expanded=value;return {value:true};};
      if(name==="preview_context_sources")return async()=>({value:{sources:[
          {id:'m123',source:'Message 123',excerpt:'A reviewed goal',digest:'d'.repeat(64),weight:0}]}});
      if(name==="rank_context_source")return async(...args)=>{uiCalls.push({name,args});return {value:true};};
      return target[name];
    }});
    """

    def test_saved_default_never_enables_temporary_turns(self):
        page=self.page
        page.set_default_timeout(5000)
        page.evaluate('$("turn-options-dialog").showModal()')
        page.locator("#guided-default").check()
        page.wait_for_function('!localBusy&&$("guided-auto").checked')
        page.evaluate('uiState.temporary=true;refreshState()')
        page.wait_for_function('$("guided-default").disabled&&!$("guided-auto").checked')
        page.evaluate('uiState.temporary=false;refreshState()')
        page.wait_for_function('$("guided-auto").checked&&!$("guided-auto").disabled')
        self.assertFalse(page.evaluate('genOptions().web||genOptions().connector'))

    def test_rank_preview_is_bound_to_the_current_draft(self):
        page=self.page
        page.set_default_timeout(5000)
        page.locator('#input').fill("Quartz")
        page.locator('#memory-open').click()
        page.locator('#memory-expanded').check()
        page.wait_for_function('!localBusy&&$("memory-expanded").checked')
        page.locator('#memory-source-preview').click()
        page.locator('#memory-source-result select').select_option('1')
        page.wait_for_function("uiCalls.some(c=>c.name==='rank_context_source') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='rank_context_source').args"),
                         ['chat1','Quartz','','d'*64,1])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))
