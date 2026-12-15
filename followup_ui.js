/* Trusted task input controls; quoted queue text never becomes markup. */
(() => {
  "use strict";
  const panel=el("section","note"), list=el("div"), progress=el("button","","Check progress"), status=el("span","caption");
  panel.id="task-followups";panel.setAttribute("aria-label","Running task follow-ups");
  progress.id="task-progress";status.setAttribute("role","status");
  panel.append(progress,status,list);$("attachments").before(panel);
  let scope=null, sequence=0, checking=false;
  progress.onclick=async()=>{
    if(!current||checking)return;
    checking=true;const chat=current, stamp=sequence;
    try{
      const value=await readAction(()=>api().task_progress(chat));
      if(!value||current!==chat||stamp!==sequence)return;
      const runs=value.evidence?.runs||[], latest=runs[0], steps=latest?.steps||[];
      const complete=steps.filter(step=>step.status==="complete").length;
      status.textContent=" "+(value.task?.activity||value.task?.status||"Ready")+" · "+complete+" recorded steps · "+(value.queued||[]).length+" follow-ups waiting";
    }finally{checking=false;progress.disabled=!state.connected||!current;}
  };
  function paint(){
    const who=(state.connected?(capabilities().account_scope||state.email):"")+":"+current;
    if(who!==scope){scope=who;sequence++;status.textContent="";}
    const rows=state.queued_followups||[];
    panel.hidden=!state.connected||!current||!!state.project_wait||(!state.busy&&!rows.length);
    progress.disabled=checking||!state.connected||!current;
    const active=(state.running_tasks||[]).find(task=>task.chat_id===current);
    const key=JSON.stringify([rows,state.busy,active?.id,scope]);
    if(list.dataset.key===key)return;list.dataset.key=key;list.replaceChildren();
    for(const row of rows){
      const currentRun=active&&row.run_id===active.id;
      const item=el("details"), label=currentRun?"Queued for the next task step":"Saved follow-up · waiting for explicit reuse";
      item.append(el("summary","",label),el("p","",row.body));
      if(row.forwarded)item.append(el("p","caption",row.forwarded===1?"Also delivered to the coding turn. Removing this queued text does not undo that direction.":"Delivery to the coding turn was attempted. Review its result before repeating this direction."));
      const remove=el("button","","Remove"), use=el("button","","Copy to composer");
      const chat=current, stamp=sequence;
      remove.onclick=()=>directAction(()=>api().discard_followup(chat,row.id));
      use.disabled=state.busy;
      use.onclick=()=>{
        if(chat!==current||stamp!==sequence||state.busy)return;
        const draft=$("input").value.trim();
        if(draft!==row.body)$("input").value=[draft,row.body].filter(Boolean).join("\n\n");
        $("input").focus();status.textContent=" Copied to the composer. The saved follow-up remains until you remove it.";paintControls();
      };
      item.append(remove,use);list.append(item);
    }
  }
  document.addEventListener("april:state",paint);paint();
})();
