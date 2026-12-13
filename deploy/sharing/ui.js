"use strict";
const by=id=>document.getElementById(id);
const share=location.hash.slice(1), status=text=>by("status").textContent=text;
let version=0, changed=false, pending=null, working=false, ended=false;
if(share)history.replaceState(null,"","/");
async function post(op, data={}, secret=share||by("key").value){
  const r=await fetch("/"+op,{method:"POST",credentials:"omit",redirect:"error",
    headers:{"Content-Type":"application/json","Authorization":"Bearer "+secret},body:JSON.stringify(data)});
  const value=await r.json();
  if(!r.ok){if(r.status===404&&share){ended=true;by("save").disabled=true;}throw Object.assign(Error(value.error||"Request failed"),{code:r.status});}
  return value;
}
function run(id, fn){
  by(id).onclick=async()=>{
    if(working){status("A refresh is in progress. Try again in a moment.");return;}
    working=true;by(id).disabled=true;
    try{await fn();}catch(error){status(error.message);}
    finally{working=false;by(id).disabled=id==="save"&&ended;}
  };
}
by("file").onchange=async()=>{
  const file=by("file").files[0];if(!file)return;
  if(file.size>480000){status("Choose a smaller text file.");return;}
  const text=await file.text();
  if(text.length>120000||text.includes("\0")){status("Keep the file under 120,000 text characters.");return;}
  by("source").value=text;by("title").value=file.name.slice(0,180);
};
run("create",async()=>{
  const data={title:by("title").value,body:by("source").value,hours:Number(by("hours").value),edit:by("edit").checked};
  if(!confirm("Publish this text as a copy on this server? Anyone with the link can read it."))return;
  const r=await post("create",data);by("links").replaceChildren();
  for(const role of ["view","edit"])if(r[role]){
    const a=document.createElement("a");a.target="_blank";a.rel="noreferrer";
    a.href=location.origin+"/#"+r[role];a.textContent=role.toUpperCase()+" · "+a.href;
    by("links").append(a,document.createElement("br"));
  }
  status("Keep the appropriate link. Links cannot be recovered from the server.");
});
async function list(){
  const {pages}=await post("list");by("pages").replaceChildren();
  for(const row of pages){
    const p=document.createElement("p"), revoke=document.createElement("button");
    p.textContent=row.title+" · "+new Date(row.expires*1000).toLocaleString()+" ";
    revoke.textContent="Revoke";
    revoke.onclick=async()=>{
      if(!confirm("Delete this shared copy and invalidate both links?"))return;
      try{await post("revoke",{id:row.id});await list();}catch(e){status(e.message);}
    };
    p.append(revoke);by("pages").append(p);
  }
  status(pages.length+" active copies");
}
run("list",list);
const editor=by("editor"), live=by("live");
const randomId=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,"0")).join("");
let baseline="", session="", composing=false, timer, lastRead=0;
function activity(row){
  by("activity").textContent=live.checked&&row.editors?
    row.editors+" active editing "+(row.editors===1?"tab":"tabs"):"";
}
function pause(){
  clearTimeout(timer);live.checked=false;activity({});
}
function conflict(row){
  pause();pending=row;live.disabled=true;
  by("latest").textContent=row.body;by("conflict").hidden=false;
  status("Your draft is preserved. Compare changes before saving.");
}
// Splice offsets are Unicode code points. Browser selection offsets are UTF-16.
function difference(original,revised){
  const a=Array.from(original),b=Array.from(revised);
  let start=0,tail=0;
  while(start<a.length&&a[start]===b[start])start++;
  while(tail<Math.min(a.length,b.length)-start&&a[a.length-tail-1]===b[b.length-tail-1])tail++;
  return {start,remove:a.length-start-tail,text:b.slice(start,b.length-tail).join("")};
}
function replaceText(next){
  const old=editor.value;
  if(old===next)return;
  const {start,remove,text}=difference(old,next),points=Array.from(old);
  const from=points.slice(0,start).join("").length,to=from+points.slice(start,start+remove).join("").length;
  const move=pos=>pos<=from?pos:pos<=to?from+text.length:pos+text.length-(to-from);
  const a=move(editor.selectionStart),b=move(editor.selectionEnd),direction=editor.selectionDirection;
  const scroll=editor.scrollTop;
  editor.value=next;editor.setSelectionRange(a,b,direction);editor.scrollTop=scroll;
}
function revision(row){
  version=row.version;baseline=row.body;
  by("meta").textContent="Revision "+version+" · Expires "+new Date(row.expires*1000).toLocaleString();
  activity(row);
}
function display(row){
  by("heading").textContent=row.title;
  editor.hidden=by("save").hidden=by("live-controls").hidden=!row.editable;
  by("view").hidden=row.editable;
  if(row.editable)replaceText(row.body);else by("view").textContent=row.body;
  revision(row);changed=false;pending=null;by("conflict").hidden=true;
  live.disabled=ended;status("Up to date");
}
function queue(){
  clearTimeout(timer);
  if(live.checked&&changed&&!composing&&!pending&&!ended)timer=setTimeout(sync,350);
}
async function save(){
  if(pending){status("Compare and resolve the newer version first.");return;}
  if(!version||!changed||composing||ended)return;
  const body=editor.value, streaming=live.checked;
  if(!body){pause();status("Keep at least one character before saving.");return;}
  try{
    const row=streaming?
      await post("splice",{version,...difference(baseline,body),session,request:randomId()}):
      {...await post("update",{body,version}),body,expires:expiry,editable:true};
    // Never replace keystrokes entered during an in-flight merge or IME composition.
    if(row.body!==body&&(body!==editor.value||composing)){conflict(row);return;}
    if(row.body!==body)replaceText(row.body);
    revision(row);changed=editor.value!==row.body;by("conflict").hidden=true;
    status(changed?"New changes remain unsaved.":row.merged?"Changes merged":"Saved");
    queue();
  }catch(error){
    pause();
    if(error.code===409){conflict(await post("read",{version:0}));return;}
    status(error.message+" Live editing paused. Check the latest revision before saving.");
  }
}
let expiry=0;
async function sync(){
  if(ended||working||composing||document.hidden||pending)return;
  working=true;
  try{
    if(live.checked&&changed){await save();return;}
    lastRead=Date.now();
    const row=await post("read",live.checked?{version,session}:{version});
    if(ended)return;
    expiry=row.expires;activity(row);
    if(row.body===undefined||composing)return;
    if(!changed)display(row);
    else if(!live.checked)conflict(row);
    // A live edit typed while reading is submitted against its original base.
  }catch(e){pause();status(e.message);}
  finally{working=false;}
}
editor.oninput=()=>{changed=editor.value!==baseline;status(changed?"Unsaved changes":"Up to date");queue();};
editor.oncompositionstart=()=>{composing=true;clearTimeout(timer);};
editor.oncompositionend=()=>{composing=false;queue();};
live.onchange=()=>{
  if(!live.checked){pause();status(changed?"Unsaved changes":"Live editing paused");return;}
  if(baseline.includes("\r")){
    pause();changed=true;status("Save the normalized line breaks before turning on live editing.");return;
  }
  session=session||randomId();if(changed)queue();else sync();
};
by("load").onclick=()=>{if(pending&&confirm("Discard local edits?"))display(pending);};
by("keep").onclick=()=>{
  if(!pending)return;
  revision(pending);pending=null;changed=editor.value!==baseline;
  live.disabled=true;
  status("Merge the saved changes into your draft, then save for everyone.");
};
run("save",async()=>{await save();if(!pending&&!changed)live.disabled=ended;});
by("download").onclick=()=>{
  const text=editor.hidden?by("view").textContent:editor.value;
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([text],{type:"text/plain"}));
  a.download="shared-revision.md";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
};
if(share){
  by("page").hidden=false;sync();
  setInterval(()=>{if(Date.now()-lastRead>=(live.checked||editor.hidden?800:5000))sync();},900);
  document.addEventListener("visibilitychange",sync);
  window.addEventListener("beforeunload",event=>{
    if(changed){event.preventDefault();event.returnValue=true;}
  });
}else by("publish").hidden=false;
