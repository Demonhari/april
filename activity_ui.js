(() => {
  const open=el("button","","Work history");open.id="demonstration-open";
  document.querySelector(".workspace-nav").append(open);
  const dialog=el("dialog","workspace-dialog");dialog.id="demonstration-panel";
  dialog.innerHTML='<div class="dialog-body"><div class="section-row"><h2 class="grow">Work history</h2><button id="demonstration-close">Close</button></div>'+
    '<p class="caption">Opt in to record selected app switches, completed desktop action types and your notes in this conversation for up to eight hours. Keep APRIL running. No screen contents or keystrokes.</p>'+
    '<label class="stack-field">App names<input id="demonstration-apps" maxlength="500" value="Xcode, Terminal, Safari, zoom.us, Microsoft Teams, FaceTime"></label>'+
    '<div class="section-row"><button id="demonstration-start">Start demonstration</button><button id="demonstration-stop">Stop</button><button id="demonstration-refresh">Refresh</button><button id="demonstration-clear">Clear history</button></div>'+
    '<div class="section-row"><input id="demonstration-note" class="grow" placeholder="Describe a step or decision" maxlength="300"><button id="demonstration-add">Add step</button></div>'+
    '<p class="note" id="demonstration-result" role="status"></p><p class="caption" id="demonstration-suggestions"></p>'+
    '<label class="stack-field">Recorded workflow<select id="demonstration-session"></select></label>'+
    '<label class="stack-field">Review and refine the steps<textarea id="demonstration-steps" rows="9" maxlength="20000"></textarea></label>'+
    '<input id="demonstration-title" placeholder="Skill name" maxlength="100"><div class="section-row"><button id="demonstration-save">Save as skill</button><button id="demonstration-use">Draft replay in chat</button></div></div>';
  document.body.append(dialog);
  const status=$("demonstration-result"),sessions=$("demonstration-session"),steps=$("demonstration-steps");
  let active=false,rows=[],scope="",seq=0;
  const ready=()=>state.connected&&current&&!state.private_chat&&!state.private&&!state.temporary;
  const paint=value=>{
    active=!!value;open.textContent=active?"● Recording workflow":"Work history";
    $("demonstration-stop").disabled=$("demonstration-add").disabled=!active;
    $("demonstration-start").disabled=active;
  };
  sessions.onchange=()=>{
    steps.value=rows.filter(row=>row.session===sessions.value).map(row=>
      new Date(row.at*1000).toLocaleTimeString()+" · "+row.step).join("\n");
  };
  async function run(op,value=""){
    const stamp=seq;
    const r=await action(()=>api().activity_log(current,op,value),true);
    if(!r||stamp!==seq)return;
    if(op==="stop"){paint(false);return run("list");}
    if(op==="note")$("demonstration-note").value="";
    paint(r.active);rows=r.steps;
    status.textContent=active?"Recording selected app changes. Refresh to see new steps.":"Recording is off.";
    $("demonstration-suggestions").textContent=r.patterns.length?"Consider making a skill for repeated steps · "+r.patterns.join(", "):"";
    sessions.replaceChildren();const seen=new Set();
    for(const row of rows)if(!seen.has(row.session)){
      seen.add(row.session);sessions.add(new Option(new Date(row.at*1000).toLocaleString(),row.session));
    }
    sessions.selectedIndex=sessions.length-1;sessions.onchange();
  }
  open.onclick=()=>{dialog.showModal();run("list");};
  $("demonstration-close").onclick=()=>dialog.close();
  $("demonstration-start").onclick=()=>run("start",$("demonstration-apps").value);
  $("demonstration-stop").onclick=()=>run("stop");
  $("demonstration-add").onclick=()=>run("note",$("demonstration-note").value);
  $("demonstration-clear").onclick=()=>run("clear");$("demonstration-refresh").onclick=()=>run("list");
  $("demonstration-save").onclick=async()=>{
    const stamp=seq;
    if(await action(()=>api().workflow_skill(current,$("demonstration-title").value,steps.value))&&stamp===seq)
      status.textContent="Saved. Select the skill when you want to run it.";
  };
  $("demonstration-use").onclick=()=>{
    if(!steps.value.trim()||$("input").value.trim()||steps.value.length>15000){
      status.textContent="Use a blank draft and select up to 15,000 characters of reviewed steps.";return;
    }
    $("input").value="Guide me through this workflow. Check each current target and ask me for missing inputs and approvals.\n\n"+steps.value;
    $("input").dispatchEvent(new Event("input"));dialog.close();
  };
  setInterval(async()=>{
    if(!active||!ready())return;
    const stamp=seq;
    try{
      const r=await api().activity_log(current,"tick","");
      if(stamp!==seq||!r?.value)return;
      paint(r.value.active);
      if(r.value.meeting){
        status.textContent="A meeting app is active. Open Voice to review meeting capture.";
        open.textContent="Meeting app active · Work history";
      }
    }catch{paint(false);}
  },5000);
  document.addEventListener("april:state",()=>{
    const key=JSON.stringify([state.connected,capabilities().account_scope||state.email,current,!!ready()]);
    if(scope!==key){
      scope=key;seq++;if(active)api().activity_log(null,"stop","").catch(()=>{});
      rows=[];paint(false);dialog.close();sessions.replaceChildren();
      for(const id of ["demonstration-title","demonstration-note","demonstration-steps"])$(id).value="";
      $("demonstration-suggestions").textContent=status.textContent="";
    }
    open.disabled=!ready();
  });
})();
