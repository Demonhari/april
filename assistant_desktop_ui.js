/* Desktop actions always operate on the active account and explicit input. */
(() => {
  "use strict";
  const styles = el("style");
  styles.textContent = '.chat-row .tiny{padding:4px;min-width:20px}.chat-row button[aria-pressed=true]{color:var(--ink)}#input.drop-ready{outline:2px solid var(--ink)}.local-analysis{overflow:auto;max-height:310px}.local-analysis td,.local-analysis th{white-space:nowrap;text-align:right;padding:5px 9px}.local-analysis th:first-child,.local-analysis td:first-child{text-align:left}.rule-editor{display:flex;gap:8px;flex-wrap:wrap}.rule-editor input{flex:1;min-width:90px}';
  document.head.append(styles);
  const prompt=$("input"), message=el("div","caption");
  message.setAttribute("role","status"); $("attachments").after(message);
  const suggestions=el("div","rule-editor");
  message.after(suggestions);
  let hintKey="";
  function recommend(){
    const allowed=state.connected&&!state.temporary&&!state.private_chat&&!state.private&&!localBusy&&!state.busy;
    const query=" "+prompt.value.slice(0,16000).toLowerCase().replace(/[^\p{L}\p{N}]+/gu," ")+" ";
    const matches=allowed?(capabilities().extensions||[]).filter(item=>{
      const name=String(item.name||"").toLowerCase().replace(/[^\p{L}\p{N}]+/gu," ").trim();
      return name.length>=3&&!selectedExtensions.has(item.id)&&query.includes(" "+name+" ");
    }).slice(0,3):[];
    const key=JSON.stringify([accountGeneration,current,matches]);if(key===hintKey)return;
    hintKey=key;suggestions.replaceChildren();
    for(const item of matches){
      const button=el("button","","Use "+item.name+" for this message");
      button.onclick=()=>{
        const option=Array.from($("turn-extension-list").querySelectorAll("input")).find(input=>input.dataset.extension===item.id);
        if(!option||option.checked||option.disabled)return;
        option.click();recommend();
      };
      suggestions.append(button);
    }
  }
  prompt.addEventListener("input",recommend);
  document.addEventListener("april:state",recommend);
  prompt.addEventListener("dragover",e=>{
    if(e.dataTransfer.types.includes("Files")){e.preventDefault();prompt.classList.add("drop-ready");}
  });
  prompt.addEventListener("dragleave",()=>prompt.classList.remove("drop-ready"));
  for (const kind of ["paste","drop"]) prompt.addEventListener(kind,async e=>{
    prompt.classList.remove("drop-ready");
    const transfer=e.clipboardData||e.dataTransfer;
    if(!transfer?.files.length)return;
    e.preventDefault();
    const file=transfer.files[0], id=current, seq=accountGeneration;
    if(!e.isTrusted||!state.connected||state.temporary||state.private_chat||state.private||localBusy||state.busy){
      message.textContent="Use an idle ordinary chat to import files.";return;
    }
    const files=Array.from(transfer.files);
    if(files.length>10||files.reduce((n,f)=>n+f.size,0)>32*1024*1024){
      message.textContent="Choose up to ten files totalling 32 MiB.";return;
    }
    if(files.length!==1||!["image/png","image/jpeg","image/webp"].includes(file.type)){
      try{
        const items=await Promise.all(files.map(f=>new Promise((resolve,reject)=>{
          const reader=new FileReader();
          reader.onload=()=>resolve({name:f.name,data:reader.result.split(",")[1]});
          reader.onerror=reject;reader.readAsDataURL(f);
        })));
        if(seq!==accountGeneration||id!==current)return;
        const saved=await action(()=>api().import_gesture_files(id,items));
        if(seq===accountGeneration&&id===current)message.textContent=saved?"Saved and attached "+items.length+" files.":uiError||"";
      }catch{message.textContent="Could not read those files.";}
      return;
    }
    const reader=new FileReader();
    reader.onerror=()=>{message.textContent="Could not read that image.";};
    reader.onload=async()=>{
      if(id!==current||seq!==accountGeneration)return;
      const value=await action(()=>api().import_gesture_image(id,reader.result.split(",")[1]));
      if(seq===accountGeneration&&id===current)message.textContent=value?"Saved in Library and attached.":"";
    };
    reader.readAsDataURL(file);
  });
  const section=el("section","section-card");
  section.innerHTML='<h3>Automatic skills</h3><label class="check-label"><input type="checkbox" id="skill-match-enabled">Match my saved phrases for this session</label><p class="caption">Separate alternatives with | and prefix a phrase with ~ to include similar meaning on supported Macs. Matches ordinary messages only. A changed skill needs a new approval. Connected apps and extensions still need your selection.</p><button id="manage-skill-rules">Manage matching phrases</button><div id="skill-rules"></div>';
  $("turn-skill-list").after(section);
  window.aprilUseSkillRules=()=>!!($("skill-match-enabled").checked&&!state.temporary&&!state.private_chat&&!state.private);
  $("manage-skill-rules").onclick=async()=>{
    const seq=accountGeneration, rows=await action(()=>api().skill_triggers());
    if(!Array.isArray(rows)||seq!==accountGeneration)return;
    const list=$("skill-rules");list.replaceChildren();
    if(!rows.length)list.append(el("p","caption","Install or create a skill first."));
    for(const rule of rows){
      const field=el("input"), row=el("div","rule-editor"), save=el("button","","Save"), remove=el("button","","Remove");
      field.placeholder="Phrase or alternatives separated by |";field.maxLength=90;field.value=rule.phrase||"";field.setAttribute("aria-label","Phrase for "+rule.title);
      const update=async v=>{
        if(seq!==accountGeneration)return;
        if(await action(()=>api().set_skill_trigger(rule.id,rule.revision,v)))$("manage-skill-rules").click();
      };
      save.onclick=()=>{if(field.value.trim())update(field.value.trim());};
      remove.disabled=!rule.phrase;remove.onclick=()=>update("");
      row.append(field,save,remove);
      list.append(el("p","",rule.title+(rule.phrase&&rule.approved!==rule.revision?" · Changed, review again":"")),row);
    }
  };
  const view=el("div","local-analysis"), status=el("p","caption");
  $("analytics-datasets").after(view,status);
  $("quick-analysis").onclick=async()=>{
    const seq=accountGeneration,chat=current;
    const data=await action(()=>api().analyze_columns(window.aprilAnalysisSelection()));
    if(!Array.isArray(data)||seq!==accountGeneration||chat!==current)return;
    view.replaceChildren();
    for(const d of data){
      const table=el("table"),head=el("tr");
      const fields=["column","numeric","missing","other","minimum","mean","median","maximum","q1","q3","deviation","outliers"];
      for(const name of fields)head.append(el("th","",name));
      table.append(head);
      for(const c of d.columns){
        const row=el("tr");
        for(const key of fields)row.append(el("td","",typeof c[key]==="number"?c[key].toLocaleString(undefined,{maximumSignificantDigits:8}):c[key]??"—"));
        table.append(row);
      }
      view.append(el("h4","",d.name+" · "+d.rows+" rows"),table,el("p","caption","Outliers are outside the quartiles by more than 1.5 times the interquartile range."));
    }
  };
  const oneOff=el("details");
  oneOff.innerHTML='<summary>One-time Python analysis with Local work</summary>'+
    '<p class="caption">Use your restricted Codex runtime and Python standard library on copies of selected tables. No Docker image needed.</p>'+
    '<label class="stack-field">Question<textarea id="table-question" rows="3" maxlength="4000"></textarea></label>'+
    '<button id="table-run">Review and analyze</button><button id="table-cancel" hidden>Cancel</button>'+
    '<pre class="evidence-json" id="table-report"></pre>';
  view.after(oneOff);
  let analysisSeq=0;
  function stopTable(){
    analysisSeq++;
    if($("table-run").disabled)api().stop_analysis_copy().catch(()=>{});
    $("table-run").disabled=false;$("table-cancel").hidden=true;
    $("table-report").textContent="";
  }
  $("table-cancel").onclick=stopTable;
  $("table-run").onclick=async()=>{
    const stamp=++analysisSeq, report=$("table-report");
    $("table-run").disabled=true;$("table-cancel").hidden=false;report.textContent="Waiting for analysis…";
    try{
      const r=await api().restricted_analysis(current,window.aprilAnalysisSelection(),model(),$("table-question").value);
      if(stamp!==analysisSeq)return;
      report.textContent=r.value?"Observed successful exit · "+r.value.digest.slice(0,12)+"\n\n"+r.value.report+"\n\n"+r.value.code:r.error||"Cancelled.";
    }catch{if(stamp===analysisSeq)report.textContent="Analysis interrupted.";}
    finally{if(stamp===analysisSeq){$("table-run").disabled=false;$("table-cancel").hidden=true;}}
  };
  let timer, key="", context="";
  $("prepare-python").onclick=async()=>{
    const seq=accountGeneration;
    async function check(start){
      const result=await action(()=>api().prepare_analytics_runtime(start));
      if(seq!==accountGeneration)return;
      if(result)status.textContent=result.status;
      $("prepare-python").disabled=!!result?.running;
      if(result?.running)timer=setTimeout(()=>check(false),3500);
    }
    clearTimeout(timer);await check(true);
  };
  document.addEventListener("april:state",()=>{
    const who=state.connected?capabilities().account_scope||state.email:"";
    if(key!==who){
      key=who;clearTimeout(timer);$("skill-match-enabled").checked=false;$("skill-rules").replaceChildren();status.textContent="";$("prepare-python").disabled=false;$("sort-chats").value="recent";
    }
    const newContext=JSON.stringify([key,current,(capabilities().datasets||[]).map(d=>d.id)]);
    if(context!==newContext){context=newContext;stopTable();$("table-question").value="";view.replaceChildren();message.textContent="";}
    $("prepare-python").hidden=!!capabilities().analytics?.available;
    $("skill-match-enabled").disabled=!!(state.temporary||state.private_chat||state.private);
  });
})();
