/* Only route names, spend estimates and connection booleans cross the bridge. */
(() => {
  "use strict";
  const panel=$("intel-panel"), open=$("intel-open"), route=$("intel-route"), choice=$("intel-model");
  const status=$("intel-status"), spend=$("intel-amount"), expiry=$("intel-expiry"), automatic=$("intel-auto");
  const header=document.querySelector("#main > header");
  header.querySelector(".header-spacer").before(open);
  const result=el("section","intel-local"), output=el("div","intel-answer");
  const details=el("div","intel-result-text"), prompt=el("div","intel-question");
  const actions=el("div","intel-result-actions"), copy=el("button","","Copy"), dismiss=el("button","","Dismiss");
  const localSource=el("span","intel-source","On this Mac");
  result.hidden=true;
  result.setAttribute("aria-label","Local result");
  output.setAttribute("role","status");
  output.tabIndex=0;
  copy.onclick=()=>copyNative(output.textContent,copy);
  function clearResult(){
    prompt.title=prompt.textContent=output.textContent="";
    result.hidden=true;
    $("main").classList.remove("has-local-result");
    paintHint();
  }
  dismiss.onclick=()=>{clearResult();$("input").focus();};
  details.append(localSource,prompt,output);
  actions.append(copy,dismiss);
  result.append(details,actions);
  document.querySelector(".composer").before(result);
  const captions={
    auto:"Local commands stay on this Mac. With API routing enabled, standalone public questions can use Free even in existing chats. Follow-ups can use Private credits. Check the destination before sending.",
    local:"Runs on the Mac without adding to chat history. Try 8 * 12, date, list reminders or remind me in 5 minutes to stretch.",
    free:"One public message at a time. OpenAI can use this text and the reply for training. No history, memory, attachments or tools. Overages and ineligible calls can cost credits.",
    private:"Uses APRIL API credits with chat context and selected local tools. This is a cloud request. Use ChatGPT for web, image generation, desktop or coding execution.",
    chatgpt:"Use the current ChatGPT sign-in and plan model. APRIL will never switch to an API project after a failure."
  };
  const titles={auto:"Auto",local:"Local",free:"Free · shared",private:"Private · credits",chatgpt:"ChatGPT"};
  let scope, activeChat, sequence=0, waiting=false;
  let pcRequest=0;
  function resetPC(){
    pcRequest++;
    $("pc-question").value="";
    $("pc-answer").textContent=$("pc-status").textContent="";
    $("pc-ask").disabled=false;
  }
  panel.addEventListener("close",resetPC);
  $("pc-clear").onclick=resetPC;
  $("pc-ask").onclick=async()=>{
    const question=$("pc-question").value.trim();
    if(!question||!regular()||!panel.open)return;
    const request=++pcRequest,account=scope;
    $("pc-ask").disabled=true;
    $("pc-answer").textContent="";
    $("pc-status").textContent="Waiting for april-local…";
    let reply;
    try { reply=await api().ask_ai_pc(account,question); } catch {}
    if(scope!==account||request!==pcRequest||!panel.open||!regular())return;
    $("pc-ask").disabled=false;
    $("pc-status").textContent=reply?.value?.text?
      (reply.value.truncated?"Output limit reached · partial response":"Answered by april-local"):
      reply?.error||"The AI PC did not respond.";
    $("pc-answer").textContent=reply?.value?.text||"";
  };
  $("pc-question").oninput=()=>{
    pcRequest++;
    $("pc-status").textContent=$("pc-answer").textContent="";
    $("pc-ask").disabled=false;
  };
  const money=v=>"$"+v.toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:6});
  const count=v=>v.toLocaleString();
  const date=v=>new Date(v*1000).toISOString().slice(0,10);
  const regular=()=>state.connected&&!state.private&&!state.private_chat&&!state.temporary;
  const mode=()=>regular()?route.value:"chatgpt";

  const notice=el("div","caption");
  notice.id="intel-next";
  notice.setAttribute("role","status");
  notice.hidden=true;
  document.querySelector(".composer").before(notice);
  let draft=null, timer;
  function showNotice(title="",detail=""){
    if(title&&notice.textContent===title+" · "+detail)return;
    notice.replaceChildren();
    if(title)notice.append(el("strong","",title),document.createTextNode(" · "+detail));
    notice.hidden=!title;
  }
  function describe(value){
    const warning=value.warnings?.length?" "+value.warnings.join(" "):"";
    const model=value.model?value.model.replace(/-\d{4}-\d{2}-\d{2}$/,"")+" · ":"";
    if(value.route==="free"){
      const hold=value.estimate?" Estimated hold "+money(value.estimate.hold)+".":"";
      showNotice("Free",model+"This message only. OpenAI may train on it and the reply. Charges possible."+hold+warning);
    }
    else if(value.route==="private")showNotice("Private",model+(value.focused?"Uses credits with relevant text and memory only. Est. ":"Uses credits with chat, memory, selected files and tools. Est. ")+money(value.left)+" left."+warning);
    else if(value.route==="local")showNotice("On this Mac","No API usage");
    else showNotice("ChatGPT","Uses your plan");
  }
  function previewDraft(text,options){
    const project=$("project-filter").value;
    const enabled=options.intelligence==="free"||options.intelligence==="private"||
      (options.intelligence==="auto"&&options.auto_route&&state.api_auto);
    const key=enabled&&JSON.stringify([scope,current,project,text,options,state.pending_files,state.pending_workspace,state.messages?.length]);
    if(key&&draft?.key===key)return draft;
    clearTimeout(timer);
    draft=null;
    showNotice();
    if(!key||(!text&&!state.pending_files?.length))return null;
    notice.hidden=false; // Reserve one line while typing so the composer stays put.
    // Only the local bridge sees drafts. Resolve the destination before sending,
    // and ignore delayed replies belonging to older text, accounts or chats.
    const chat=current;
    const item={key};
    item.load=()=>item.promise??=(async()=>{
      try{
        const reply=await api().intelligence_preview(chat,project,text,options);
        if(item!==draft)return;
        if(reply?.error){
          showNotice("Check destination",reply.error);
          return {error:reply.error};
        }
        if(reply?.value&&Object.prototype.hasOwnProperty.call(titles,reply.value.route)){
          describe(reply.value);
          return reply;
        }
      }catch{}
      return {error:"Couldn’t check the destination. Your draft was kept."};
    })();
    draft=item;
    timer=setTimeout(item.load,150);
    return item;
  }

  const hint=el("aside","agenda-hint"), label=el("span"), later=el("button","","In 15 min"), today=el("button","","Dismiss today");
  hint.hidden=true;
  hint.setAttribute("aria-label","Suggested next step");
  const view=el("button","","View");
  const destinations=new Map([["document","documents"],["reminder","reminders"],["task","work-board"],["monitor","schedules"],["responsibility","responsibilities-open"]]);
  view.onclick=()=>{
    const item=state.next_step?.item;
    if(!regular()||!shown||shown!==item?.key)return;
    if(item.kind==="conversation"&&item.chat_id)select(item.chat_id);
    else if(destinations.has(item.kind))$(destinations.get(item.kind))?.click();
  };
  hint.append(label,view,later,today);
  notice.before(hint);
  let shown=null;
  function paintHint(){
    const item=regular()&&state.next_step?.item;
    const visible=item&&!state.busy&&!localBusy&&result.hidden&&!$("input").value.trim();
    hint.hidden=!visible;
    shown=visible?item.key:null;
    view.hidden=!visible||(!destinations.has(item.kind)&&item.kind!=="conversation");
    label.textContent=label.title=visible?item.label+" · "+item.title:"";
  }
  function hideHint(mode){
    const key=shown;
    if(key)return action(()=>api().hide_next_step(key,mode));
  }
  later.onclick=()=>hideHint("later");
  today.onclick=()=>hideHint("today");
  $("input").addEventListener("input",paintHint);
  $("agenda-config").onsubmit=async event=>{
    event.preventDefault();
    const enabled=$("agenda-enabled").checked,start=$("agenda-from").valueAsNumber,end=$("agenda-until").valueAsNumber;
    const before=scope, message=$("agenda-status");
    if(start>=end){message.textContent="Choose an end hour later than the start.";return;}
    const reviews=$("agenda-reviews").checked;
    const followups=$("agenda-followups").checked;
    const saved=await action(()=>api().configure_next_steps(enabled,start,end,...(followups?[reviews,true]:reviews?[true]:[])));
    if(before===scope)message.textContent=saved?"Saved on this Mac.":uiError||"Couldn’t save preferences.";
  };

  function paint(){
    const next=state.connected?(capabilities().account_scope||state.email||accountGeneration):null;
    if(!regular()||scope!==next){resetPC();$("pc-panel").open=false;}
    if(scope!==next){
      scope=next;
      sequence++;
      waiting=false;
      if(panel.open)panel.close();
      for(const id of ["intel-keys","intel-meters","intel-breakdown","intel-recent"])$(id).replaceChildren();
      $("intel-config").reset();
      status.textContent="";
      route.value=choice.value="auto";
      clearResult();
    }
    if(activeChat!==current){
      if(activeChat || current===null){route.value=choice.value="auto";clearResult();}
      activeChat=current;
    }
    paintHint();
    $("agenda-save").disabled=!!localBusy||!!state.global_busy||!regular();
    if(state.project_wait){
      clearTimeout(timer);
      draft=null;
      showNotice("Waiting for Keychain",state.project_wait==="free"?"APRIL-FREE":"APRIL");
    }else if(!localBusy){
      const text=$("input").value.trim();
      previewDraft(text,regular()&&!state.busy?composerOptions(text):{});
    }
    open.hidden=!state.connected||!!state.private_chat||!!state.private;
    open.disabled=!!localBusy;
    const source=mode(), independent=["free","private","local"].includes(source);
    const profile=document.querySelector(".profile-text .caption");
    if(profile)profile.textContent=independent?titles[source]:"ChatGPT plan";
    open.textContent=titles[source];
    open.title="Intelligence & Usage · "+captions[source];
    open.dataset.source=source;
    route.disabled=!regular()||!!state.busy;
    choice.disabled=route.disabled||source==="local"||source==="chatgpt";
    $("intel-description").textContent=regular()?captions[source]:"Private vault and temporary chats keep their ChatGPT sign-in route.";
    document.body.classList.toggle("intel-independent",independent);
    $("intel-save").disabled=waiting||!!state.global_busy;
    if(independent){
      $("identity").textContent=state.email+" · "+titles[source];
      if(!state.busy)$("input").placeholder=source==="free"?"Public text only · shared with OpenAI":source==="local"?"Try 42 * 12 or list reminders":"Ask using APRIL credits";
    }
  }

  function meter(name,value,limit,format){
    const box=el("div","intel-pool"), line=el("div","intel-line"), bar=el("progress");
    const percent=limit?Math.round(value/limit*100):0;
    line.append(el("strong","",name),el("span","",format(value)+" / "+format(limit)));
    bar.max=Math.max(1,limit);bar.value=value;bar.setAttribute("aria-label",name);
    box.append(line,bar);
    if(percent>=80)box.append(el("div","intel-warn",value>=limit?"Limit reached. Requests will pause.":percent+"% used. Running low."));
    return box;
  }

  function draw(data,reset){
    const root=$("intel-meters"), pools=data.pools;
    root.replaceChildren(
      meter("Mini + Nano",pools.light.used,pools.light.limit,count),
      meter("Advanced",pools.advanced.used,pools.advanced.limit,count),
      el("p","caption","Daily token ceilings reset at 00:00 UTC on "+date(data.reset)+"."),
      meter("API credits",data.spent,data.cap,money),
      el("p",data.active?"caption":"intel-warn",data.active?
        money(data.left)+" estimated remaining until "+date(data.expires)+" UTC.": "Confirm the current grant and renewal date before using either API project."));
    if(data.settled_private!==undefined)root.append(el("p","caption",
      "Private · "+money(data.settled_private)+" estimated from usage · "+money(data.pending_private)+" reserved. "+
      "Free · "+money(data.eligible_value)+" estimated savings if eligible, excluding pending requests."));
    if(data.if_billed)root.append(el("p","caption",
      "Free assumes eligible traffic. If all those calls were billed, estimated standard cost would be "+money(data.if_billed)+". Check the API dashboard’s data sharing incentive tier."));
    const totals=(state.messages||[]).map(m=>m.intelligence).filter(Boolean);
    if(totals.length)root.append(el("p","caption","This chat · "+count(totals.reduce((v,t)=>v+t.calls,0))+
      " API requests · "+count(totals.reduce((v,t)=>v+t.tokens,0))+" tokens · "+money(totals.reduce((v,t)=>v+t.cost,0))+" estimated, including holds."));
    if(reset){
      spend.value=data.grant?(data.grant/100).toFixed(2):"";
      expiry.value=data.active?date(data.expires):"";
      automatic.checked=data.auto;
      state.api_auto=data.auto;
    }
    const keys=$("intel-keys");
    keys.replaceChildren();
    for(const name of ["private","free"]){
      const row=el("div","intel-line"), linked=data.connected[name];
      const label=el("span","intel-key-name",name==="private"?"APRIL":"APRIL-FREE");
      label.append(el("span",linked?"intel-linked":"",linked===null?"Checked on first use":linked?"Saved":"No key"));
      const connect=el("button","",linked===null?"Set key":linked?"Replace":"Connect");
      connect.onclick=()=>run(()=>api().intelligence_key(name,false),"Key saved.",false);
      row.append(label,connect);
      if(linked!==false){
        const remove=el("button","","Remove");
        remove.onclick=()=>run(()=>api().intelligence_key(name,true),"Local key removed.",false);
        row.append(remove);
      }
      keys.append(row);
    }
    const rows=$("intel-breakdown");
    rows.replaceChildren();
    for(const r of data.models){
      const entry=el("div","intel-entry");
      entry.append(el("strong","",r.model+" · "+titles[r.route]),el("div","caption",
        [count(r.calls)+" requests",count(r.input)+" in",count(r.output)+" out",count(r.reasoning)+" reasoning within output",money(r.cost)].join(" · ")));
      if(r.held)entry.append(el("div","intel-warn",r.held+" pending or unconfirmed. Estimated reservations retained."));
      rows.append(entry);
    }
    if(!data.models.length)rows.append(el("p","caption","No API turns recorded on this Mac."));
    $("intel-recent").replaceChildren(...data.recent.map(r=>el("p","caption",
      [new Date(r.at*1000).toLocaleString(),titles[r.route],r.model,count(r.tokens)+" tokens",money(r.cost),r.held?"estimated hold":""].filter(Boolean).join(" · "))));
  }

  async function run(update,success="",reset=true){
    if(waiting)return;
    const seq=++sequence;
    waiting=true;
    panel.setAttribute("aria-busy","true");
    status.textContent=update?"Waiting for native review…":"Loading local usage…";
    paint();
    try{
      if(update){
        const response=await update();
        if(seq!==sequence)return;
        if(!response?.value){status.textContent=response?.error||"No changes saved.";return;}
      }
      const answer=await api().intelligence_usage();
      if(seq!==sequence)return;
      if(!answer?.value?.pools){status.textContent=answer?.error||"Couldn’t load local API usage.";return;}
      draw(answer.value,reset);
      status.textContent=success;
    }catch{if(seq===sequence)status.textContent="Couldn’t refresh API settings. Check Keychain access.";}
    finally{if(seq===sequence){waiting=false;panel.removeAttribute("aria-busy");paint();}}
  }
  open.onclick=$("intel-usage").onclick=()=>{
    if(!state.connected)return;
    const prefs=state.next_step;
    $("agenda-enabled").checked=!!prefs?.enabled;
    $("agenda-reviews").checked=!!prefs?.reviews;
    $("agenda-followups").checked=!!prefs?.followups;
    $("agenda-from").value=prefs?.start??8;
    $("agenda-until").value=prefs?.end??21;
    $("agenda-status").textContent="";
    showDialog("intel-panel");
    panel.scrollTop=0;
    panel.querySelector(".dialog-body").scrollTop=0;
    void run();
  };
  $("intel-config").onsubmit=e=>{
    e.preventDefault();
    void run(()=>api().intelligence_budget(Math.round(Number(spend.value)*100),expiry.value,automatic.checked),"Saved on this Mac.");
  };
  $("intel-refresh").onclick=()=>run();
  route.onchange=choice.onchange=()=>{paintControls();};
  document.addEventListener("april:state",paint);
  window.aprilProjectRoute={
    label(item){
      const tag=el("div","caption");
      const parts=[titles[item.route],item.model];
      if(item.calls){
        parts.push(count(item.tokens)+" tokens");
        if(item.held)parts.push("Reserved "+money(item.cost));
        else if(item.route==="private")parts.push("Est. "+money(item.cost));
      }
      tag.textContent=parts.join(" · ");
      return tag;
    },
    independent:()=>["free","private","local"].includes(mode()),
    options:()=>regular()?{intelligence:route.value,api_model:choice.value}:{},
    async prepare(text,options){
      const item=previewDraft(text,options);
      if(!item)return;
      clearTimeout(timer);
      const reply=await item.load();
      if(item!==draft||!reply)return "The draft changed. Check it before sending.";
      if(reply.error){draft=null;return reply.error;}
      options.displayed_destination=[reply.value.route,reply.value.model??null];
    },
    invalidate(){clearTimeout(timer);draft=null;showNotice();},
    sent(response,text){
      if(response.local_result!==undefined){
        prompt.textContent=text;
        prompt.title=text;
        output.textContent=response.local_result;
        output.scrollTop=0;
        result.hidden=false;
        $("main").classList.add("has-local-result");
        paintHint();
      }else clearResult();
    },
    review(message){
      const i=state.messages.findIndex(row=>row.id===message.id);
      const previous=state.messages[i-1];
      if(previous?.role!=="user"||!regular())return;
      if($("input").value.trim()){uiError="Clear your current draft before reviewing another message.";paintControls();return;}
      route.value=message.intelligence.route;
      const name=message.intelligence.model;
      choice.value=name.includes("nano")?"nano":name.includes("mini")?"mini":"advanced";
      $("input").value=previous.body;
      $("input").dispatchEvent(new Event("input"));
      $("input").focus();
      paintControls();
    }
  };
  paint();
})();
