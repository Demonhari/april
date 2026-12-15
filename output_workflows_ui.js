/* Trusted response layouts, numeric scenarios, repair copies and browser handoff. */
(() => {
  "use strict";
  const style=el("style");
  style.textContent=`.response-layout{margin:18px 0}.response-layout-grid{display:grid;gap:14px;align-items:start}.response-layout-1{grid-template-columns:minmax(0,1fr)}.response-layout-2{grid-template-columns:repeat(2,minmax(0,1fr))}.response-layout-cell{min-width:0}.response-layout-cell>.rich-card{margin:0;height:100%}.scenario-inputs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin:14px 0}.scenario-inputs label{display:flex;flex-direction:column;gap:5px}.scenario-inputs input{width:100%;min-width:0}.scenario-results{display:block;margin:12px 0;white-space:pre-wrap}.scenario-result-row{display:flex;justify-content:space-between;gap:15px;padding:8px 0;border-bottom:1px solid var(--line)}.scenario-result-row strong{font-variant-numeric:tabular-nums}.layout-repair-changes{padding-left:22px}.layout-repair-preview{max-height:35vh;overflow:auto;border:1px solid var(--line);padding:12px;border-radius:10px}.layout-repair-pages figure{margin:16px 0}.layout-repair-pages img{max-width:100%;max-height:65vh;display:block;object-fit:contain;margin:auto}.browser-handoff-banner{margin:0 20px 8px;padding:12px 15px;border:1px solid var(--line);border-radius:12px;background:var(--side)}.browser-handoff-banner p{margin:5px 0}.browser-handoff-banner .section-row{justify-content:space-between}@media(max-width:720px){.response-layout-2,.scenario-inputs{grid-template-columns:minmax(0,1fr)}}`;
  document.head.append(style);
  const who=()=>state.connected?(capabilities().account_scope||state.email):null;
  const edits=new Map();let identity=null,repair=null,repairEpoch=0;
  const dataViews=new Map();
  function remember(key,value){if(edits.size>=150&&!edits.has(key))edits.delete(edits.keys().next().value);edits.set(key,value);}
  function presentResults(section,result){
    const output=section.querySelector(".scenario-results");output.replaceChildren();
    for(const row of result.outputs||[]){
      const line=el("div","scenario-result-row");line.append(el("span","",row.label),el("strong","",row.formatted+(row.unit?" "+row.unit:"")));output.append(line);
    }
    output.append(el("p","caption",result.note||"Calculated locally from the displayed inputs and formulas."));
  }
  function decorateScenario(section,message,index){
    let spec;try{spec=JSON.parse(section.dataset.spec);}catch(_){return;}
    const owner=who(),chat=current,key=owner+":"+chat+":"+message.id+":"+index+":"+section.dataset.spec;
    const inputs=[...section.querySelectorAll(".scenario-input")],calculate=section.querySelector(".scenario-calculate"),reset=section.querySelector(".scenario-reset"),output=section.querySelector(".scenario-results");
    const saved=edits.get(key);
    if(saved){for(const input of inputs)if(Object.prototype.hasOwnProperty.call(saved.values,input.dataset.input))input.value=saved.values[input.dataset.input];if(saved.result)presentResults(section,saved.result);}
    calculate.disabled=reset.disabled=message.status!=="complete";let revision=0;
    const values=()=>Object.fromEntries(inputs.map(input=>[input.dataset.input,input.value]));
    for(const input of inputs){
      input.disabled=message.status!=="complete";
      input.oninput=()=>{++revision;remember(key,{values:values()});output.textContent="Inputs changed. Calculate again to update the result.";};
    }
    calculate.onclick=async()=>{
      if(!owner||owner!==who()||chat!==current||message.status!=="complete")return;
      if(inputs.some(input=>!input.value.trim()||!input.reportValidity())){output.textContent="Enter a valid number for every input.";return;}
      const numeric=Object.fromEntries(inputs.map(input=>[input.dataset.input,Number(input.value)]));
      if(Object.values(numeric).some(value=>!Number.isFinite(value))){output.textContent="Use finite numeric inputs.";return;}
      const turn=++revision;calculate.disabled=true;output.textContent="Calculating locally…";
      try{
        const result=await api().evaluate_scenario(spec,numeric);
        if(owner!==who()||chat!==current||turn!==revision||!section.isConnected)return;
        if(result?.error||!Array.isArray(result?.value?.outputs)){output.textContent=result?.error||"This calculation could not be completed.";return;}
        remember(key,{values:values(),result:result.value});presentResults(section,result.value);
      }catch(_){if(owner===who()&&chat===current&&turn===revision&&section.isConnected)output.textContent="This calculation could not be completed.";}
      finally{if(section.isConnected)calculate.disabled=message.status!=="complete";}
    };
    reset.onclick=()=>{++revision;for(const input of inputs)input.value=String(spec.inputs.find(row=>row.id===input.dataset.input).value);remember(key,{values:values()});output.textContent="Default inputs restored. Choose Calculate to see results.";};
  }

  const dialog=el("dialog","workspace-dialog"),head=el("div","dialog-head"),body=el("div","dialog-body"),close=el("button","","Close");
  dialog.id="layout-repair-dialog";head.append(el("h2","","Review a layout repair"),close);close.onclick=()=>dialog.close();
  const note=el("p","note"),changes=el("ul","layout-repair-changes"),warnings=el("div"),preview=el("div","layout-repair-preview"),pages=el("div","layout-repair-pages"),status=el("p","note");status.id="layout-repair-status";status.setAttribute("role","status");
  const render=el("button","","Review exported pages"),next=el("button","","Render next pages"),save=el("button","primary","Save proposed copy");
  render.id="layout-repair-render";next.id="layout-repair-next";save.id="layout-repair-save";
  const controls=el("div","section-row");controls.append(render,next,save);body.append(note,changes,warnings,preview,controls,status,pages);dialog.append(head,body);document.body.append(dialog);
  async function showRepairs(spec,message){
    const owner=who(),chat=current,epoch=++repairEpoch;
    repair=null;changes.replaceChildren();warnings.replaceChildren();preview.replaceChildren();pages.replaceChildren();note.textContent="";status.textContent="Checking the artifact layout…";dialog.showModal();paint();
    const result=await action(()=>api().propose_artifact_layout(spec));
    if(owner!==who()||chat!==current||epoch!==repairEpoch||!dialog.open)return;
    if(!result){status.textContent=uiError||"The layout proposal could not be prepared.";return;}
    repair={owner,chat,messageId:message.id,result,review:null};note.textContent=result.note;
    for(const item of result.changes||[])changes.append(el("li","",item.location+": "+item.description));
    if(!result.changed)changes.append(el("li","","No supported automatic layout changes were found. You can use the page review comments for a targeted revision."));
    for(const warning of result.checks_after||[])warnings.append(el("p","caption",(warning.location?warning.location+" · ":"")+warning.check));
    preview.innerHTML=result.preview_html||"";status.textContent="Proposed layout prepared locally. No file has been replaced or saved.";paint();
  }
  function same(active,epoch){return repair===active&&active.owner===who()&&active.chat===current&&epoch===repairEpoch&&dialog.open;}
  function showReview(result){
    repair.review=result;pages.replaceChildren();
    for(const page of result.pages||[]){
      if(typeof page.data_url!=="string"||!/^data:image\/(png|jpeg);base64,[A-Za-z0-9+/]+={0,2}$/.test(page.data_url))continue;
      const figure=el("figure"),image=el("img");image.src=page.data_url;image.alt="Proposed copy, page "+page.number;figure.append(el("figcaption","caption","Page "+page.number),image);pages.append(figure);
    }
    status.textContent=(result.rendered_in_session||[]).length+" of "+result.page_count+" pages rendered from this exact proposed copy. "+((result.remaining_pages||[]).length?"Inspect these images, then render the remaining pages.":"Inspect the page images before saving.")+" File fingerprint "+result.sha256.slice(0,12)+".";paint();
  }
  render.onclick=async()=>{
    const active=repair,epoch=repairEpoch;if(!active||active.owner!==who()||active.chat!==current)return;
    status.textContent="Rendering the proposed copy from actual exported bytes…";
    const result=await action(()=>api().start_artifact_review(active.chat,active.result.spec,active.messageId));
    if(!same(active,epoch))return;
    if(result)showReview(result);else status.textContent=uiError||"Actual layout rendering is unavailable. The content preview remains available.";
  };
  next.onclick=async()=>{
    const active=repair,epoch=repairEpoch;if(!active?.review||active.owner!==who()||active.chat!==current)return;
    const result=await action(()=>api().next_artifact_review(active.chat,active.review.review_id));
    if(same(active,epoch)&&result)showReview(result);
  };
  save.onclick=async()=>{
    const active=repair,epoch=repairEpoch;if(!active||active.owner!==who()||active.chat!==current)return;
    const result=active.review?await action(()=>api().save_reviewed_artifact(active.chat,active.review.review_id)):
      await action(()=>api().export_file(active.result.spec,active.chat,active.messageId));
    if(same(active,epoch)&&result)status.textContent="Proposed copy saved to the destination you chose.";
  };
  function clearRepair(){++repairEpoch;repair=null;changes.replaceChildren();warnings.replaceChildren();preview.replaceChildren();pages.replaceChildren();note.textContent=status.textContent="";}
  dialog.addEventListener("close",clearRepair);

  const banner=el("section","browser-handoff-banner"),bannerTitle=el("strong","","Browser waiting for you"),bannerReason=el("p"),bannerNote=el("p","caption"),resume=el("button","primary","Resume browser");
  banner.id="browser-handoff-banner";resume.id="browser-handoff-resume";banner.setAttribute("aria-live","polite");banner.hidden=true;
  const managers=el("div","section-row");
  managers.id="browser-managers";
  let launching=false;
  for(const [id,title] of [["passwords","Open Apple Passwords"],["1password","Open 1Password"],["keepassxc","Open KeePassXC"]]){
    const button=el("button","",title);
    button.dataset.manager=id;
    button.onclick=async()=>{
      if(launching||resuming||!handoff||handoff.owner!==who())return;
      const active=handoff;
      launching=true;paint();
      try{
        const result=await api().open_browser_password_manager(active.id,id);
        if(active.owner!==who()||handoff?.id!==active.id)return;
        bannerNote.textContent=result?.error||result?.value?.note||"Check the manager on your private desktop.";
        await refreshState();
      }catch(_){if(active.owner===who()&&handoff?.id===active.id)bannerNote.textContent="Check your desktop before trying again.";}
      finally{launching=false;paint();}
    };
    managers.append(button);
  }
  banner.append(bannerTitle,bannerReason,bannerNote,managers,resume);$("scroll").before(banner);
  let handoff=null,resuming=false;
  resume.onclick=async()=>{
    if(!handoff||resuming||handoff.owner!==who())return;
    const active=handoff;resuming=true;resume.disabled=true;
    try{
      const result=await api().resume_browser_handoff(active.id);
      if(active.owner!==who()||handoff?.id!==active.id)return;
      if(result?.error){bannerNote.textContent=result.error;return;}
      bannerNote.textContent=result?.value?.note||"Browser assistance resumed. Submit a follow-up to continue.";
      await refreshState();
    }catch(_){if(active.owner===who())bannerNote.textContent="Browser assistance could not resume. Check the current browser session.";}
    finally{resuming=false;paint();}
  };
  const previous=window.aprilDecorateResponse;
  window.aprilDecorateResponse=(root,message)=>{
    if(previous)previous(root,message);
    [...root.querySelectorAll(".data-presentation")].forEach((section,index)=>{
      const key=who()+":"+current+":"+message.id+":"+index;
      const show=view=>{
        for(const name of ["chart","table"]){const region=section.querySelector(".data-view-"+name);if(region)region.hidden=name!==view;}
        for(const control of section.querySelectorAll("button[data-data-view]"))control.setAttribute("aria-pressed",String(control.dataset.dataView===view));
      };
      const chart=section.querySelector(".data-view-chart");show(chart?(dataViews.get(key)||section.dataset.defaultView):"table");
      for(const control of section.querySelectorAll("button[data-data-view]"))control.onclick=()=>{
        if(dataViews.size>=150&&!dataViews.has(key))dataViews.delete(dataViews.keys().next().value);
        dataViews.set(key,control.dataset.dataView);show(control.dataset.dataView);
      };
    });
    [...root.querySelectorAll(".scenario-block")].forEach((section,index)=>decorateScenario(section,message,index));
    for(const original of root.querySelectorAll(".artifact-save")){
      let spec;try{spec=JSON.parse(original.dataset.spec);}catch(_){continue;}
      if(!["pdf","docx","pptx","xlsx"].includes(spec.format))continue;
      const button=el("button","artifact-repair","Suggest layout fixes");button.aprilEligible=()=>message.status==="complete";button.disabled=localBusy||state.busy||!button.aprilEligible();
      button.onclick=()=>showRepairs(spec,message);original.after(button);
    }
  };
  function paint(){
    const owner=who();
    if(identity!==owner){identity=owner;edits.clear();dataViews.clear();clearRepair();if(dialog.open)dialog.close();}
    if(repair&&(repair.owner!==owner||repair.chat!==current)){if(dialog.open)dialog.close();else repair=null;}
    const busy=!owner||localBusy||state.busy||!repair;
    render.disabled=save.disabled=busy||!repair?.result?.changed;next.disabled=busy||!(repair?.review?.remaining_pages||[]).length;next.hidden=!repair?.review;
    const row=capabilities().browser_session?.handoff;
    if(owner&&row&&typeof row.handoff_id==="string"){
      const changed=handoff?.id!==row.handoff_id||handoff?.owner!==owner;
      handoff={id:row.handoff_id,owner};banner.hidden=false;
      bannerReason.textContent=row.reason+(row.origin?" · "+row.origin:"");
      if(changed)bannerNote.textContent="Complete the manual step in APRIL's visible browser. APRIL cannot read or act on its pages until you resume.";
      const session=capabilities().browser_session;
      managers.hidden=!!row.manager_used||!row.origin?.startsWith("https://")||
        (session.hosted&&!(session.interactive&&session.managed_host&&session.host_connected));
      for(const button of managers.children){
        button.hidden=button.dataset.manager===(session.hosted?"passwords":"keepassxc");
        button.disabled=launching||resuming||localBusy;
      }
      resume.disabled=resuming||localBusy||launching;
    }else{handoff=null;banner.hidden=true;bannerReason.textContent=bannerNote.textContent="";}
  }
  document.addEventListener("april:state",paint);paint();
})();
