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
  function reset(){seq++;text.value=task.value=status.textContent=$("team-thread").textContent="";}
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
