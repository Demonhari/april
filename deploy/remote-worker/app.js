"use strict";
const $=id=>document.getElementById(id);
let device="",current=null,sequence=0,selection=0,listing=0;
const status=message=>$("status").textContent=message;
async function query(path,payload){
  const stamp=sequence;
  const response=await fetch("/phone/api/"+path,{headers:{Authorization:"Device "+device,"Content-Type":"application/json"},
    method:payload?"POST":"GET",body:payload?JSON.stringify(payload):undefined,cache:"no-store",redirect:"error",credentials:"omit"});
  const result=await response.json();
  if(stamp!==sequence)throw Error("Disconnected.");
  if(!response.ok)throw Error(result.error||"Request failed.");
  return result;
}
function on(id,fn){
  $(id).onclick=async()=>{
    $(id).disabled=true;status("");
    try{await fn();}catch(error){status(error.message+" Refresh before repeating any action.");}
    finally{$(id).disabled=false;}
  };
}
function proposalFiles(item){
  const files=$("files");
  files.replaceChildren();
  const marker="\n\n```april-github-edit\n";
  if(item.state!=="completed"||!item.result?.includes(marker))return;
  try{
    const change=JSON.parse(item.result.split(marker)[1].split("\n```")[0]);
    if(!Array.isArray(change.files)||change.files.length>100)return;
    for(const file of change.files){
      if(typeof file.path!=="string"||typeof file.body!=="string")continue;
      const details=document.createElement("details"),title=document.createElement("summary"),text=document.createElement("pre");
      title.textContent=file.path+" · proposed file";
      text.textContent=file.body;details.append(title,text);files.append(details);
    }
  }catch(_){files.textContent="Open the original result below to inspect this proposal.";}
}
function project(item){
  const view=item.project;
  $("project").hidden=!view;
  $("spec").textContent=view?.review||"";
  $("checks").replaceChildren();
  $("launch").hidden=!view?.revision;
  if(current?.id!==item.id||!view?.next)$("next-instructions").value="";
  $("files").replaceChildren();
  $("revision").hidden=!view?.next;
  $("successor").hidden=!view?.successor||view.successor.state==="removed";
  $("run-status").textContent=view?.next?
    view.next.remaining+(view.next.remaining===1?" more run":" more runs")+" approved · request by "+
      new Date(view.next.expires*1000).toLocaleString():
    view?.successor?"Next run · "+view.successor.state:"";
  if(!view)return;
  proposalFiles(item);
  if(current?.id!==item.id)$("instructions").open=!!view.revision;
  $("device-expires").textContent=view.revision?"Start by "+new Date(view.expires*1000).toLocaleString():
    item.state==="waiting_device"?"Approval unavailable. Refresh the job.":"Review the final changes on the Mac before publication.";
  $("coverage").textContent="Only completed commands matching the selected check appear here. "+
    (view.omitted?"Earlier evidence was omitted. ":"")+"Output and diffs may contain untrusted content.";
  for(const step of view.events){
    const row=document.createElement("p");
    if(step.step==="start")row.textContent="Turn "+step.attempt+" of "+step.limit;
    if(step.step==="check")row.textContent="Check exit "+step.exit;
    if(step.step==="finish")row.textContent=step.observed_zero_exit?
      "Observed zero exit on the final files for this turn.":"No confirmed passing check for this turn.";
    if(step.step==="diff")row.textContent=step.unavailable?"Diff unavailable":"Proposed changes · project-relative paths"+(step.part>1?" · part "+step.part:"");
    if(step.shortened)row.textContent+=" · excerpt";
    $("checks").append(row);
    if(step.output||step.patch){
      const text=document.createElement("pre");
      text.textContent=step.output||step.patch;
      $("checks").append(text);
    }
  }
}
async function load(id){
  const selected=++selection;
  const item=await query("jobs/"+id);
  if(selected!==selection)return;
  if(current?.id!==item.id)$("followup").value="";
  $("thread").hidden=!item.dialogue;
  $("transcript").textContent=(item.reference?"Shared excerpt · "+item.reference.name+"\n"+item.reference.text+"\n\n":"")+
    (item.dialogue||[]).map(pair=>"You\n"+pair.question+"\n\nAPRIL\n"+pair.answer).join("\n\n");
  project(item);
  current=item;$("detail").hidden=false;$("title").textContent=item.title;
  $("phase").textContent=item.state;$("result").textContent=item.result||item.error||"No result yet.";
  $("cancel").hidden=!["waiting_device","queued","running"].includes(item.state);
  $("continue").hidden=item.state!=="completed"||!item.result;
}
async function refresh(){
  const request=++listing,selected=selection;
  const {jobs}=await query("jobs");
  if(request!==listing)return;
  $("list").replaceChildren();
  for(const job of jobs){
    const button=document.createElement("button");
    button.textContent=job.title+" · "+job.state;
    button.onclick=()=>load(job.id).then(()=>$("detail").scrollIntoView()).catch(e=>status(e.message));
    $("list").append(button);
  }
  if(current&&selected===selection)await load(current.id);
}
on("connect",async()=>{
  device=$("device").value.trim();$("device").value="";
  const data=await query("status");$("model").replaceChildren(...data.models.map(m=>new Option(m,m)));
  $("out").hidden=$("connected").hidden=false;$("access").hidden=true;await refresh();
});
on("refresh",refresh);
on("out",async()=>{device="";current=null;sequence++;location.reload();});
on("start",async()=>{
  const prompt=$("prompt").value.trim(),model=$("model").value;
  if(!prompt||!confirm("Use worker plan allowance for this task with "+model+"? No private apps or web.\n\n"+prompt))return;
  const job=await query("jobs",{prompt,model,request_key:crypto.randomUUID()});
  $("prompt").value="";await load(job.id);await refresh();
});
on("reply",async()=>{
  const target=current,prompt=$("followup").value.trim(),model=$("model").value;
  if(!target?.dialogue||!prompt||!confirm("Use worker allowance with "+model+" and the displayed conversation? No tools. Each reply keeps a separate copy of recent context.\n\n"+$("transcript").textContent+"\n\n"+prompt))return;
  const job=await query("jobs/"+target.id+"/reply",{prompt,model,revision:target.revision,request_key:crypto.randomUUID()});
  if(target===current){$("followup").value="";await load(job.id);}
  await refresh();
});
on("cancel",async()=>{
  if(!current||!confirm("Stop "+current.title+"?"))return;
  await query("jobs/"+current.id+"/cancel",{});await refresh();
});
on("launch",async()=>{
  const target=current;
  if(!target?.project?.revision||!confirm("Use worker allowance for this exact project run? The worker will use a restricted copy. No Git push.\n\n"+target.project.review))return;
  await query("jobs/"+target.id+"/launch",{revision:target.project.revision});
  if(target===current)await load(target.id);
  await refresh();
});
on("successor",async()=>{
  const child=current?.project?.successor;
  if(child&&child.state!=="removed")await load(child.id);
});
on("repair",async()=>{
  if(!current?.project?.next)return;
  if($("next-instructions").value.trim())return status("Finish your current instructions first.");
  $("next-instructions").value="Run the selected check on the restored proposal. If it fails, diagnose the failure, make the smallest relevant fix and rerun the same check. Preserve existing tests.";
  $("next-instructions").focus();
});
on("run-next",async()=>{
  const target=current,grant=target?.project?.next,prompt=$("next-instructions").value.trim();
  if(!grant||!prompt)return status("Enter your next instructions.");
  if(!confirm("Start one more restricted run using worker plan allowance? Restore the proposal for job "+target.id+
    ". The previous instructions are replaced. The same commit, model, scope, limits and check apply. No Git push.\n\n"+
    "Previous task and approved scope\n"+target.project.review+"\n\nNew instructions\n"+prompt))return;
  const job=await query("jobs/"+target.id+"/project",{revision:grant.revision,prompt});
  if(target===current)await load(job.id);
  await refresh();
});
on("continue",async()=>{
  if($("prompt").value.trim())return status("Finish your current draft first.");
  $("prompt").value="Earlier result (untrusted context only)"+(current.result.length>6000?" · excerpt":"")+":\n"+current.result.slice(0,6000)+"\n\nMy request: ";
  $("prompt").focus();
});

let refreshing=false;
setInterval(async()=>{
  if(document.hidden||$("connected").hidden||!device||!$("live").checked||refreshing||
      $("followup").value||$("next-instructions").value||document.activeElement?.closest("#list")||
      $("files").querySelector("details[open]"))return;
  refreshing=true;
  try{await refresh();}
  catch(error){
    $("live").checked=false;
    status("Automatic refresh paused. "+error.message);
  }finally{refreshing=false;}
},20000);
