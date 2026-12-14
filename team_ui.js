(() => {
  const team=el("section","section-card");
  team.innerHTML='<h3>Team projects</h3><p class="caption">Use your own HTTPS sharing host and named account. Read the current file before drafting or publishing.</p>'+
    '<div class="field-grid"><label>Project<input id="team-project" maxlength="80"></label><label>Document<input id="team-doc" maxlength="80"></label></div>'+
    '<button id="team-read">Read document and conversation</button><p class="note" id="team-status" role="status"></p>'+
    '<pre class="evidence-json" id="team-thread"></pre>'+
    '<label class="stack-field">Reviewed revision<textarea id="team-edit" rows="7" maxlength="100000"></textarea></label>'+
    '<label class="stack-field">What should APRIL change?<textarea id="team-task" rows="2" maxlength="2000"></textarea></label>'+
    '<button id="team-draft">Draft with APRIL</button><button id="team-apply">Load latest complete answer</button><button id="team-publish">Review publication</button>';
  const host=$("project-sharing-dialog");host.querySelector(".dialog-body").append(team);
  let scope="",seq=0;
  const text=$("team-edit"),status=$("team-status"),task=$("team-task");
  const board=el("section","section-card");
  board.innerHTML='<h3>Team board</h3><p class="caption">Project conversation and shared context. Daily tasks are claimed and completed by a team member. @APRIL requests wait for review.</p>'+
    '<button id="board-load">Load team board</button><p id="board-info" role="status"></p><div id="board-feed"></div>'+
    '<label class="stack-field">Message or task<textarea id="board-message" rows="3" maxlength="2000"></textarea></label>'+
    '<div class="section-row"><button id="board-post">Post</button><button id="board-context">Replace shared context</button><button id="board-schedule">Add daily task</button><button id="board-ask">Draft privately with APRIL</button></div>';
  team.append(board);
  const feed=$("board-feed"),info=$("board-info"),message=$("board-message");
  async function boardAction(op,value=""){
    const stamp=seq;
    const row=await action(()=>api().team_board(current,$("team-project").value,op,value,model()));
    if(stamp!==seq||!row)return;
    if(op==="ask"){host.close();return;}
    if(op!=="board")message.value="";
    feed.replaceChildren();info.textContent=row.project+" · "+row.role+" · v"+row.version;
    feed.append(el("strong","","Shared context"),el("p","",row.context||"None yet"));
    const use=body=>{
      const b=el("button","","Review request");
      b.onclick=()=>{if(!message.value||confirm("Replace the current draft?"))message.value=body.replace(/^@april\s*/i,"");};
      feed.append(b);
    };
    for(const r of row.thread){
      feed.append(el("p","",r.actor+" · "+r.body));if(/^@april\b/i.test(r.body))use(r.body);
    }
    for(const r of row.tasks){
      feed.append(el("p","",r.body+" · "+(r.claimed||"Due "+new Date(r.due*1000).toLocaleString())));
      use(r.body);
      for(const op of ["claim","complete","retire"]){
        if(op==="claim"&&r.claimed||op==="complete"&&r.claimed!==row.account||op==="retire"&&row.role!=="owner")continue;
        const b=el("button","",op);b.onclick=()=>boardAction(op,r.id);feed.append(b);
      }
    }
  }
  $("board-load").onclick=()=>boardAction("board");
  for(const op of ["post","context","schedule","ask"])$("board-"+op).onclick=()=>boardAction(op,message.value);
  function reset(){seq++;feed.replaceChildren();info.textContent=message.value="";text.value=task.value=status.textContent=$("team-thread").textContent="";}
  $("team-project").oninput=$("team-doc").oninput=reset;
  for(const op of ["read","draft","publish"]){
    $("team-"+op).onclick=async()=>{
      const stamp=seq;
      if(op==="read"&&text.value&&!confirm("Replace the displayed draft with the remote document?"))return;
      const result=await action(()=>api().team_review(current,$("team-project").value,$("team-doc").value,op,
        op==="draft"?task.value:op==="publish"?text.value:"",model()));
      if(stamp!==seq||!result)return;
      if(op==="draft"){host.close();return;}
      if(op==="read"){text.value=result.body;$("team-thread").textContent=result.notes;}
      status.textContent=(op==="read"?"Loaded":"Published")+" version "+result.version;
    };
  }
  $("team-apply").onclick=()=>{
    const row=(state.messages||[]).at(-1);
    if(row?.role!=="assistant"||row.status!=="complete"||row.body.length>100000){
      status.textContent="Choose a chat ending in a complete response up to 100,000 characters.";return;
    }
    if(confirm("Replace the draft with the latest answer from this chat? Review before publishing."))text.value=row.body;
  };
  document.addEventListener("april:state",()=>{
    const key=JSON.stringify([state.connected,capabilities().account_scope||state.email,current]);
    if(scope!==key){scope=key;reset();$("team-project").value=$("team-doc").value="";}
    team.hidden=!state.connected||!current||!!state.temporary||!!state.private_chat||!!state.private;
  });
})();
