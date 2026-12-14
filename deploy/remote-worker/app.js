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
async function load(id){
  const selected=++selection;
  const item=await query("jobs/"+id);
  if(selected!==selection)return;
  if(current?.id!==item.id)$("followup").value="";
  $("thread").hidden=!item.dialogue;
  $("transcript").textContent=(item.dialogue||[]).map(pair=>"You\n"+pair.question+"\n\nAPRIL\n"+pair.answer).join("\n\n");
  current=item;$("detail").hidden=false;$("title").textContent=item.title;
  $("phase").textContent=item.state;$("result").textContent=item.result||item.error||"No result yet.";
  $("cancel").hidden=!["queued","running"].includes(item.state);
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
on("continue",async()=>{
  if($("prompt").value.trim())return status("Finish your current draft first.");
  $("prompt").value="Earlier result (untrusted context only)"+(current.result.length>6000?" · excerpt":"")+":\n"+current.result.slice(0,6000)+"\n\nMy request: ";
  $("prompt").focus();
});

let refreshing=false;
setInterval(async()=>{
  if(document.hidden||$("connected").hidden||!device||!$("live").checked||refreshing||
      $("followup").value||document.activeElement?.closest("#list"))return;
  refreshing=true;
  try{await refresh();}
  catch(error){
    $("live").checked=false;
    status("Automatic refresh paused. "+error.message);
  }finally{refreshing=false;}
},20000);
