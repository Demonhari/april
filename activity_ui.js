(() => {
  const open=el("button","","Work history");open.id="demonstration-open";
  document.querySelector(".workspace-nav").append(open);
  const dialog=el("dialog","workspace-dialog");dialog.id="demonstration-panel";
  dialog.innerHTML='<div class="dialog-body"><div class="section-row"><h2 class="grow">Work history</h2><button id="demonstration-close">Close</button></div>'+
    '<p class="caption">Opt in to record selected app switches, completed desktop action types and your notes in this conversation for up to eight hours. Keep APRIL running. No screenshots or keystrokes.</p>'+
    '<label class="stack-field">App names<input id="demonstration-apps" maxlength="500" value="Xcode, Terminal, Safari, zoom.us, Microsoft Teams, FaceTime"></label>'+
    '<label><input id="demo-titles" type="checkbox"> Include editor window titles (may contain filenames)</label>'+
    '<label><input id="demo-labels" type="checkbox" disabled> Include visible headings and static labels from supported editors</label>'+
    '<label><input id="demonstration-clicks" type="checkbox"> Estimate button clicks in supported Mac editors (Accessibility)</label>'+
    '<label><input id="demonstration-memory" type="checkbox"> Remember app sequence for seven days when I press Stop</label>'+
    '<div class="section-row"><button id="demonstration-start" >Start demonstration</button><button id="demonstration-stop">Stop</button><button id="demonstration-refresh">Refresh</button><button id="demonstration-clear">Clear history</button></div>'+
    '<div class="section-row"><input id="demonstration-note" class="grow" placeholder="Describe a step or decision" maxlength="300"><button id="demonstration-add">Add step</button></div>'+
    '<p class="note" id="demonstration-result" role="status"></p><p class="caption" id="demonstration-suggestions"></p>'+
    '<label class="stack-field">Find in history<input type="search" id="demo-search" placeholder="App, document or step"></label><label class="stack-field">Recorded workflow<select id="demonstration-session"></select></label>'+
    '<label class="stack-field">Review and refine the steps<textarea id="demonstration-steps" rows="9" maxlength="20000"></textarea></label>'+
    '<input id="demonstration-title" placeholder="Skill name" maxlength="100"><div class="section-row"><button id="demonstration-save">Save as skill</button><button id="demonstration-use">Draft replay in chat</button><button id="demo-guide">Guide step by step</button></div>'+
    '<label class="stack-field">Goal for this run<input id="demo-goal" maxlength="500" placeholder="Describe the result to verify"></label><button id="demo-run">Review and run in selected Mac apps</button>'+
    '<section id="demo-replay" class="section-card" hidden><p class="note" id="demo-progress" role="status"></p><p id="demo-current"></p><button id="demo-draft">Draft this step in chat</button> <button id="demo-done">Mark complete</button> <button id="demo-cancel">End guide</button></section></div>';
  document.body.append(dialog);
  const status=$("demonstration-result"),sessions=$("demonstration-session"),steps=$("demonstration-steps");
  let active=false,rows=[],scope="",seq=0;
  const ready=()=>state.connected&&current&&!state.private_chat&&!state.private&&!state.temporary;
  const paint=value=>{
    active=!!value;open.textContent=active?"● Recording workflow":"Work history";
    $("demonstration-stop").disabled=$("demonstration-add").disabled=!active;
    $("demonstration-start").disabled=active;
  };
  let guide=[],index=0;
  function guideEnd(){
    guide=[];index=0;$("demo-replay").hidden=true;$("demo-current").textContent=$("demo-progress").textContent="";
  }
  function guidePaint(){
    if(index>=guide.length){guideEnd();status.textContent="All steps marked complete.";return;}
    $("demo-replay").hidden=false;$("demo-current").textContent=guide[index];
    $("demo-progress").textContent="Step "+(index+1)+" of "+guide.length+" · Check the current target and result before continuing.";
  }
  $("demo-guide").onclick=()=>{
    if(active){status.textContent="Stop recording before starting the guide.";return;}
    guide=steps.value.split("\n").map(t=>t.trim()).filter(Boolean);index=0;
    if(guide.length)guidePaint();else status.textContent="Choose or enter a workflow first.";
  };
  $("demo-cancel").onclick=guideEnd;
  $("demo-done").onclick=()=>{if(guide.length){index++;guidePaint();}};
  $("demo-draft").onclick=()=>{
    if(!guide.length||$("input").value.trim()){status.textContent="Use a blank chat draft.";return;}
    $("input").value="Help with this demonstrated step. Check the live target and ask for approval before acting.\n\n"+guide[index];
    $("input").dispatchEvent(new Event("input"));dialog.close();
  };
  steps.oninput=guideEnd;
  sessions.onchange=()=>{
    guideEnd();
    steps.value=rows.filter(row=>row.session===sessions.value).map(row=>
      new Date(row.at*1000).toLocaleTimeString()+" · "+row.step).join("\n");
  };
  async function run(op,value=""){
    const stamp=seq;
    const r=await action(()=>api().activity_log(current,op,value,$("demonstration-clicks").checked,$("demonstration-memory").checked,$("demo-titles").checked,$("demo-labels").checked),true);
    if(!r||stamp!==seq)return;
    if(op==="stop"){paint(false);return run("list");}
    if(op==="note")$("demonstration-note").value="";
    paint(r.active);rows=r.steps;
    status.textContent=active?"Recording selected app changes. Refresh to see new steps.":"Recording is off.";
    $("demonstration-suggestions").textContent=r.patterns.length?"Consider making a skill for repeated steps · "+r.patterns.join(", "):"";
    if(r.summary)status.textContent+=" "+r.summary;
    if(active&&$("demonstration-clicks").checked)status.textContent+=r.sampling?" Sampling clicks.":" Click sampling unavailable or starting.";
    filterSessions();
  }
  $("demo-titles").onchange=()=>{$("demo-labels").disabled=!$("demo-titles").checked;$("demo-labels").checked=false;};
  $("demo-run").onclick=async()=>{
    const stamp=seq;
    const ok=await action(()=>api().run_demonstration(current,steps.value,model(),$("demo-goal").value));
    if(ok&&stamp===seq)dialog.close();
  };
  $("demo-search").oninput=filterSessions;
  function filterSessions(){
    const query=$("demo-search").value.trim().toLowerCase();
    sessions.replaceChildren();const seen=new Set();
    for(const row of rows)if(!seen.has(row.session)&&row.step.toLowerCase().includes(query)){
      seen.add(row.session);sessions.add(new Option(new Date(row.at*1000).toLocaleString(),row.session));
    }
    sessions.selectedIndex=sessions.length-1;sessions.onchange();
  }
  open.onclick=()=>{dialog.showModal();if(!guide.length)run("list");};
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
      if(r.value.call){
        open.textContent="Possible call · Review meeting notes";
        status.textContent="A meeting app is active and your microphone is in use. Open Voice to start notes with consent.";
      }else if(r.value.meeting){
        status.textContent="A meeting app is active. Open Voice to review meeting capture.";
        open.textContent="Meeting app active · Work history";
      }
    }catch{paint(false);}
  },5000);
  document.addEventListener("april:state",()=>{
    const key=JSON.stringify([state.connected,capabilities().account_scope||state.email,current,!!ready()]);
    if(scope!==key){
      scope=key;seq++;if(active)api().activity_log(null,"stop","").catch(()=>{});
      $("demo-titles").checked=$("demonstration-memory").checked=$("demonstration-clicks").checked=false;
      $("demo-titles").onchange();$("demo-search").value=$("demo-goal").value="";
      guideEnd();rows=[];paint(false);dialog.close();sessions.replaceChildren();
      for(const id of ["demonstration-title","demonstration-note","demonstration-steps"])$(id).value="";
      $("demonstration-suggestions").textContent=status.textContent="";
    }
    open.disabled=!ready();
  });
})();
