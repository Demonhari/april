/* Independent saved tasks. Review every launch and keep drafts in the current account. */
(() => {
  "use strict";
  const modal=$("running-tasks-dialog"), body=modal.querySelector(".dialog-body");
  const panel=el("details","section-card");
  panel.innerHTML=`<summary>Run parallel chats</summary>
    <p class="caption">Give each chat a separate request. Open a chat to steer it while the others keep working. Each uses the selected model and your plan.</p>
    <label class="stack-field">Overall goal<textarea rows="2" maxlength="6000" id="parallel-goal"></textarea></label>
    <button id="parallel-split">Draft independent tasks</button>
    <div id="parallel-prompts"></div>
    <label class="check-label"><input type="checkbox" id="parallel-web">Use web search with the domains from Turn options</label>
    <button id="parallel-start">Review and start</button> <button id="parallel-refresh">Show recent groups</button>
    <p id="parallel-note" role="status"></p><div id="parallel-results"></div>`;
  const fields=[1,2,3].map(n=>{
    const label=el("label","stack-field","Task "+n+(n===3?" (optional)":"")), input=el("textarea");
    input.maxLength=2000;input.rows=2;label.append(input);panel.querySelector("#parallel-prompts").append(label);return input;
  });
  body.append(panel);
  const note=text=>{$("parallel-note").textContent=text;};
  $("parallel-split").onclick=async()=>{
    const stamp=accountGeneration,goal=$("parallel-goal").value,old=fields.map(f=>f.value);
    if(old.some(Boolean)&&!confirm("Replace the draft requests?"))return;
    const rows=await action(()=>api().draft_research_plan(goal,model(),true));
    if(stamp!==accountGeneration||!rows||goal!==$("parallel-goal").value||fields.some((f,i)=>f.value!==old[i]))return;
    fields.forEach((f,i)=>f.value=rows[i]||"");note("Review each request before starting the group.");
  };
  let request=0;
  async function recent(){
    const before=accountGeneration, ticket=++request;
    const rows=await readAction(()=>api().parallel_chats());
    if(ticket!==request||!Array.isArray(rows)||before!==accountGeneration||!state.connected)return;
    const root=$("parallel-results");root.replaceChildren();
    for(const batch of new Set(rows.map(r=>r.batch))){
      const group=el("section","section-card");
      for(const row of rows.filter(r=>r.batch===batch)){
        const open=el("button","",row.title);
        open.onclick=()=>{modal.close();select(row.chat_id);};group.append(open);
      }
      const draft=el("button","","Combine completed replies");
      draft.onclick=async()=>{
        const chat=current, input=$("input");
        if(input.value.trim()||state.busy||state.private_chat||state.temporary){note("Open an idle saved chat with an empty composer.");return;}
        const value=await readAction(()=>api().parallel_chats(batch));
        if(typeof value!=="string"){note(uiError||"Wait for completed replies.");return;}
        if(before!==accountGeneration||chat!==current||input.value.trim()||state.busy||state.private_chat||state.temporary)return;
        input.value=value;input.dispatchEvent(new Event("input"));modal.close();input.focus();
      };
      group.append(draft);root.append(group);
    }
    if(!rows.length)note("No saved groups yet.");
  }
  $("parallel-refresh").onclick=recent;
  $("parallel-start").onclick=async()=>{
    const before=accountGeneration, prompts=fields.map(input=>input.value.trim()).filter(Boolean), web=$("parallel-web").checked;
    const value=await action(()=>api().start_parallel_chats(prompts,model(),web,web?genOptions().research_domains:[]),true);
    if(before!==accountGeneration)return;
    if(!value?.results){note(uiError||"No chats started.");return;}
    fields.forEach(field=>field.value="");$("parallel-web").checked=false;
    note(value.results.find(row=>row.error)?.error||"Started "+value.results.length+" chats.");
    await recent();
  };

  const plan=el("button","","Draft plan from my message"), status=el("p","caption");
  plan.id="research-draft";$("research-plan").parentElement.after(plan,status);
  plan.onclick=async()=>{
    const before=accountGeneration, chat=current, q=$("input").value.trim(), previous=$("research-plan").value;
    if(previous.trim()){status.textContent="Clear the plan before requesting a new draft.";return;}
    status.textContent="Waiting for review and a text-only draft…";
    const draft=await action(()=>api().draft_research_plan(q,model()));
    if(before!==accountGeneration||chat!==current||$("input").value.trim()!==q||$("research-plan").value!==previous)return;
    if(draft)$("research-plan").value=draft;
    status.textContent=draft?"Edit this plan before you send. No search has run.":uiError||"No draft created.";
  };
  const refine=el("details","section-card");
  refine.innerHTML=`<summary>Adjust an active web search</summary>
    <label class="stack-field">Task<select id="research-target"></select></label>
    <label class="stack-field">Allowed domains, blank for all<input id="research-new-domains" maxlength="2000"></label>
    <label class="stack-field">Updated focus<textarea id="research-new-focus" maxlength="4000"></textarea></label>
    <button id="research-update">Review search changes</button><p id="research-status" role="status"></p>`;
  body.append(refine);
  const picker=$("research-target");
  const targets=()=>(state.running_tasks||[]).filter(t=>Array.isArray(t.web_domains)&&t.accepting_input&&!t.stopping);
  function resetDomains(){
    $("research-new-domains").value=targets().find(t=>t.id===picker.value)?.web_domains.join(", ")||"";
    $("research-new-focus").value="";
  }
  picker.onchange=resetDomains;
  $("research-update").onclick=async()=>{
    const t=targets().find(task=>task.id===picker.value);if(!t)return;
    const domains=$("research-new-domains").value.split(/[,\s]+/).filter(Boolean);
    const ok=await action(()=>api().revise_research(t.chat_id,t.id,domains,$("research-new-focus").value),true);
    $("research-status").textContent=ok?"Queued for the next task boundary.":uiError||"No changes made.";
    if(ok)$("research-new-focus").value="";
  };
  let generation=-1, key="";
  document.addEventListener("april:state",()=>{
    if(generation!==accountGeneration){
      generation=accountGeneration;$("parallel-goal").value="";fields.forEach(f=>f.value="");note("");status.textContent="";
      $("parallel-web").checked=false;$("parallel-results").replaceChildren();$("research-status").textContent="";
      key="";picker.replaceChildren();resetDomains();
    }
    plan.disabled=localBusy||state.busy||!state.connected||!!state.private_chat;
    const rows=targets();refine.hidden=!rows.length;
    const fresh=JSON.stringify(rows.map(r=>r.id));if(fresh===key)return;
    const old=picker.value;key=fresh;picker.replaceChildren();
    for(const row of rows)picker.append(new Option((state.chats||[]).find(c=>c.id===row.chat_id)?.title||"Web task",row.id));
    if(rows.some(row=>row.id===old))picker.value=old;else resetDomains();
  });
})();
