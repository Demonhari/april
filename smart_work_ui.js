/* Usage is local to saved chats. Provider allowance is a dated owner entry. */
(() => {
  "use strict";
  const dialog=$("usage-detail"), guided=$("guided-auto"), form=$("usage-edit");
  const autoDefault=$("guided-default");
  const number=n=>n.toLocaleString(), date=n=>new Date(n*1000).toLocaleString();
  let scope=null, account=null;
  function refresh(){
    const nextAccount=state.connected?(capabilities().account_scope||state.email||accountGeneration):null;
    const blocked=!state.connected||state.private_chat||state.private||state.temporary;
    const next=JSON.stringify([nextAccount,current,!!blocked]);
    autoDefault.checked=!blocked&&!!state.guided_default;
    autoDefault.disabled=!!blocked||localBusy||state.busy;
    if(next!==scope){scope=next;guided.checked=autoDefault.checked;}
    guided.disabled=!!blocked||localBusy||state.busy||$("experience").value!=="auto";
    if(account!==nextAccount){
      account=nextAccount;
      if(dialog.open)dialog.close();
      form.reset();
      for(const id of ["usage-counts","usage-balance","usage-snapshot","usage-signal","usage-status"])$(id).replaceChildren();
    }
  }
  function show(data){
    const root=$("usage-counts");
    root.replaceChildren();
    for(const row of data.periods){
      const name=row.days===1?"Today":"Last "+row.days+" days";
      root.append(el("p","",name+" · "+number(row.rounds)+" requests · "+number(row.input)+" input and "+number(row.output)+" output tokens"));
      if(row.measured<row.rounds)root.append(el("p","caption",number(row.rounds-row.measured)+" requests had no token count."));
    }
    for(const row of data.models)root.append(el("p","caption",row.model+" today · "+number(row.rounds)+" requests · "+number(row.tokens)+" tokens"));
    $("usage-target").value=data.budget;
    $("usage-balance").textContent=data.budget?number(data.left)+" tokens left against your target based on reported usage. Resets "+date(data.reset_at)+".":"Daily target is off.";
    const signals=$("usage-signal");
    signals.replaceChildren();
    const labels={rate_limited:"Request rate limited",limit:"Usage limit reported for this integration",unavailable:"Usage information unavailable",completed:"Request completed"};
    for(const item of data.signals||[]){
      const retry=item.retry_at>Date.now()/1000?" · Provider suggests retrying after "+date(item.retry_at):"";
      signals.append(el("span","",item.model+" · "+labels[item.status]+" · "+date(item.observed)+retry),el("br"));
    }
    const item=data.snapshot;
    $("usage-snapshot").textContent=item?item.remaining+"% remaining when you recorded it on "+date(item.recorded)+". Resets "+date(item.reset)+".":"No current entry.";
    $("usage-remaining").value=item?.remaining??"";
    const reset=item?new Date(item.reset*1000):null;
    $("usage-reset").value=reset?new Date(reset.getTime()-reset.getTimezoneOffset()*60000).toISOString().slice(0,16):"";
  }
  $("usage").onclick=async()=>{
    const data=await action(()=>api().usage_overview());
    if(!data||!state.connected)return;
    show(data);$("usage-status").textContent="";
    if(!dialog.open)dialog.showModal();
  };
  $("usage-clear").onclick=()=>{
    $("usage-reset").value=$("usage-remaining").value="";
    $("usage-status").textContent="Save to clear your recorded allowance.";
  };
  form.onsubmit=async event=>{
    event.preventDefault();
    const remaining=$("usage-remaining").value, reset=$("usage-reset").value;
    const settings={budget:Number($("usage-target").value),remaining:remaining===""?null:Number(remaining),
      reset:reset?Math.floor(new Date(reset).getTime()/1000):null};
    $("usage-save").disabled=true;
    try{
      const data=await action(()=>api().usage_overview(settings));
      if(!dialog.open)return;
      if(data)show(data);
      $("usage-status").textContent=data?"Saved.":uiError||"Could not save. Try again.";
    }finally{$("usage-save").disabled=false;}
  };
  autoDefault.onchange=async()=>{
    const oldScope=scope, value=autoDefault.checked;
    const saved=await action(()=>api().set_guided_default(value));
    if(saved&&oldScope===scope){
      guided.checked=value;
      paintTurnOptions();
    }
    refresh();
  };
  guided.onchange=()=>paintTurnOptions();
  $("experience").addEventListener("change",refresh);
  document.addEventListener("april:state",refresh);
  refresh();
})();
