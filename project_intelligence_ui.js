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
  }
  dismiss.onclick=()=>{clearResult();$("input").focus();};
  details.append(localSource,prompt,output);
  actions.append(copy,dismiss);
  result.append(details,actions);
  document.querySelector(".composer").before(result);
  const captions={
    auto:"Local calculations, time and reminders. Other messages use ChatGPT unless you allow API suggestions below. Only a fresh standalone question can prompt for Free.",
    local:"Runs on the Mac without adding to chat history. Try 8 * 12, date, list reminders or remind me in 5 minutes to stretch.",
    free:"One public message at a time. OpenAI can use this text and the reply for training. No history, memory, attachments or tools. Overages and ineligible calls can cost credits.",
    private:"Uses APRIL API credits with chat context and selected local tools. This is a cloud request. Use ChatGPT for web, image generation, desktop or coding execution.",
    chatgpt:"Use the current ChatGPT sign-in and plan model. APRIL will never switch to an API project after a failure."
  };
  const titles={auto:"Auto",local:"Local",free:"Free · shared",private:"Private · credits",chatgpt:"ChatGPT"};
  let scope, activeChat, sequence=0, waiting=false;
  const money=v=>"$"+v.toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:6});
  const count=v=>v.toLocaleString();
  const date=v=>new Date(v*1000).toISOString().slice(0,10);
  const regular=()=>state.connected&&!state.private&&!state.private_chat&&!state.temporary;
  const mode=()=>regular()?route.value:"chatgpt";

  function paint(){
    const next=state.connected?(capabilities().account_scope||state.email||accountGeneration):null;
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
    if(data.if_billed)root.append(el("p","caption",
      "Free assumes eligible traffic. If all those calls were billed, estimated standard cost would be "+money(data.if_billed)+". Check the API dashboard’s data sharing incentive tier."));
    const totals=(state.messages||[]).map(m=>m.intelligence).filter(Boolean);
    if(totals.length)root.append(el("p","caption","This chat · "+count(totals.reduce((v,t)=>v+t.calls,0))+
      " API requests · "+count(totals.reduce((v,t)=>v+t.tokens,0))+" tokens · "+money(totals.reduce((v,t)=>v+t.cost,0))+" estimated, including holds."));
    if(reset){
      spend.value=data.grant?(data.grant/100).toFixed(2):"";
      expiry.value=data.active?date(data.expires):"";
      automatic.checked=data.auto;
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
    sent(response,text){
      if(response.local_result!==undefined){
        prompt.textContent=text;
        prompt.title=text;
        output.textContent=response.local_result;
        output.scrollTop=0;
        result.hidden=false;
        $("main").classList.add("has-local-result");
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
