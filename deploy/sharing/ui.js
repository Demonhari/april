"use strict";
const by=id=>document.getElementById(id);
const named=location.hash.startsWith("#team.");
const share=location.hash.slice(named?6:1), status=text=>by("status").textContent=text;
let identityKey="",version=0, changed=false, pending=null, working=false, ended=false;
if(share)history.replaceState(null,"","/");
async function post(op, data={}, secret=share||by("key").value){
  const r=await fetch("/"+op,{method:"POST",credentials:"omit",redirect:"error",
    headers:{"Content-Type":"application/json","Authorization":"Bearer "+secret,...(identityKey?{"X-April-Account":identityKey}:{})},body:JSON.stringify(data)});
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
by("restricted").onchange=()=>{by("edit").disabled=by("restricted").checked;};
run("create",async()=>{
  const data={title:by("title").value,body:by("source").value,hours:Number(by("hours").value),restricted:by("restricted").checked,edit:by("edit").checked};
  if(!confirm(data.restricted?"Save this copy for individual team invitations?":"Publish this text as a copy on this server? Anyone with the link can read it."))return;
  const r=await post("create",data);by("links").replaceChildren();
  if(r.restricted){await list();status("Open Sharing permissions and invite a team account.");return;}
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
    p.textContent=row.title+(row.restricted?" · Team accounts only · ":" · ")+new Date(row.expires*1000).toLocaleString()+" ";
    revoke.textContent="Revoke";
    revoke.onclick=async()=>{
      if(!confirm("Delete this shared copy and invalidate both links?"))return;
      try{await post("revoke",{id:row.id});await list();}catch(e){status(e.message);}
    };
    const manage=document.createElement("summary"), box=document.createElement("div"), permissions=document.createElement("details");
    manage.textContent="Sharing permissions";
    permissions.ontoggle=async()=>{
      if(!permissions.open)return;
      try{
        const result=await post("members",{id:row.id});box.replaceChildren();
        for(const member of result.items){
          const line=document.createElement("p"),remove=document.createElement("button");
          line.textContent=member.name+" · "+member.role+" ";remove.textContent="Remove";
          remove.onclick=async()=>{try{if(confirm("Revoke this person's link?")){await post("remove",{id:row.id,member:member.id});line.remove();}}catch(e){status(e.message);}};
          line.append(remove);box.append(line);
        }
        const name=document.createElement("input"),role=document.createElement("select"),invite=document.createElement("button");
        name.maxLength=64;name.placeholder=row.restricted?"Exact team account name":"Invitation label";role.append(...["view","comment","edit"].map(r=>new Option(r,r)));
        invite.textContent="Create individual link";
        invite.onclick=async()=>{
          invite.disabled=true;
          try{
            const data=await post("invite",{id:row.id,role:role.value,name:name.value});
            const link=document.createElement("p");link.textContent=(row.restricted?"Requires this team account. ":"Keep this private. Anyone holding the link has this role. ")+location.origin+"/#"+(row.restricted?"team.":"")+data.token;
            box.append(link);name.value="";
          }catch(e){status(e.message);}finally{invite.disabled=false;}
        };
        box.append(name,role,invite);
      }catch(e){status(e.message);}
    };
    p.append(revoke);permissions.append(manage,box);by("pages").append(p,permissions);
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
function structure(text,editable){
  const root=by("structure");
  root.replaceChildren();root.hidden=true;
  if(text.length>120000||!text.trimStart().startsWith("{"))return;
  let data;
  try{data=JSON.parse(text);}catch{return;}
  const fields=[];
  function add(object,key,label){
    if(!object||fields.length>=250||!["string","number"].includes(typeof object[key]))return;
    const input=document.createElement("input"),box=document.createElement("label");
    box.textContent=label;input.value=String(object[key]);input.disabled=!editable;box.append(input);
    if(typeof object[key]==="number"){input.type="number";input.step="any";}
    fields.push([object,key,input]);root.append(box);
  }
  if(data.format==="xlsx"&&Array.isArray(data.sheets)){
    for(const sheet of data.sheets.slice(0,10)){
      if(!Array.isArray(sheet?.rows))continue;
      sheet.rows.slice(0,100).forEach((r,y)=>{
        if(Array.isArray(r))r.slice(0,30).forEach((_,x)=>add(r,x,String(sheet.name)+" · Row "+(y+1)+" · Column "+(x+1)));
      });
    }
  }else if(data.format==="pptx"&&Array.isArray(data.slides)){
    data.slides.slice(0,50).forEach((slide,i)=>{
      for(const key of ["title","subtitle","body","notes"])add(slide,key,"Slide "+(i+1)+" · "+key);
      if(Array.isArray(slide?.bullets))slide.bullets.slice(0,24).forEach((_,j)=>add(slide.bullets,j,"Slide "+(i+1)+" · Point "+(j+1)));
    });
  }
  if(!fields.length)return;
  root.hidden=false;
  const hint=document.createElement("p");hint.textContent="Structured fields · up to 250 shown. Full content below.";
  root.prepend(hint);
  for(const [object,key,input] of fields){
    input.oncompositionstart=()=>{composing=true;clearTimeout(timer);};
    input.oncompositionend=()=>{composing=false;queue();};
    input.oninput=()=>{
      if(input.type==="number"&&!Number.isFinite(input.valueAsNumber))return;
      object[key]=input.type==="number"?input.valueAsNumber:input.value;
      const value=JSON.stringify(data,null,2);
      if(value.length>120000){status("Shorten the field before saving.");return;}
      editor.value=value;changed=value!==baseline;status("Unsaved field changes");queue();
    };
  }
}
function display(row){
  by("heading").textContent=row.title;
  editor.hidden=by("save").hidden=by("live-controls").hidden=!row.editable;
  by("view").hidden=row.editable;
  if(row.editable)replaceText(row.body);else by("view").textContent=row.body;
  structure(row.body,row.editable);
  revision(row);changed=false;pending=null;by("conflict").hidden=true;
  live.disabled=ended;status("Up to date");
}
function queue(){
  clearTimeout(timer);
  if(live.checked&&changed&&!composing&&!pending&&!ended)timer=setTimeout(sync,350);
}
// Compare by field, not byte offset. In particular, two insertions in the
// same cell must never concatenate into an unintended number or formula.
function structuredMerge(original,local,remote){
  const a=JSON.parse(original),b=JSON.parse(local),c=JSON.parse(remote);
  if(!["xlsx","pptx"].includes(a.format)||b.format!==a.format||c.format!==a.format)throw Error("Different document formats.");
  function merge(base,mine,theirs,depth){
    if(depth>18)throw Error("Document is too deeply nested.");
    if(base===mine)return theirs;
    if(base===theirs||mine===theirs)return mine;
    if(!base||!mine||!theirs||![base,mine,theirs].every(v=>typeof v==="object"&&Array.isArray(v)===Array.isArray(base)))
      throw Error("Overlapping changes.");
    const keys=Object.keys(base);
    for(const data of [mine,theirs]){
      if(Object.keys(data).length!==keys.length||!keys.every(k=>Object.hasOwn(data,k)))throw Error("Document layout changed.");
    }
    for(const k of keys)theirs[k]=merge(base[k],mine[k],theirs[k],depth+1);
    return theirs;
  }
  const merged=JSON.stringify(merge(a,b,c,0),null,2);
  if(merged.length>120000)throw Error("Document is too long.");
  return merged;
}
async function structuredSave(body){
  try{
    return {...await post("update",{version,body}),body,expires:expiry,editable:true};
  }catch(e){
    if(e.code!==409)throw e;
    const current=await post("read",{version:0});
    if(!current.editable||body!==editor.value||composing)throw e;
    let merged;
    try{merged=structuredMerge(baseline,body,current.body);}catch{throw e;}
    // Only a definite conflict allows a new version-conditional save.
    return {...await post("update",{version:current.version,body:merged}),body:merged,expires:current.expires,merged:true,editable:true};
  }
}
async function save(){
  if(pending){status("Compare and resolve the newer version first.");return;}
  if(!version||!changed||composing||ended)return;
  const body=editor.value, streaming=live.checked;
  if(!body){pause();status("Keep at least one character before saving.");return;}
  try{
    const row=streaming&&!by("structure").hidden?await structuredSave(body):streaming?
      await post("splice",{version,...difference(baseline,body),session,request:randomId()}):
      {...await post("update",{body,version}),body,expires:expiry,editable:true};
    // Never replace keystrokes entered during an in-flight merge or IME composition.
    if(row.body!==body&&(body!==editor.value||composing)){conflict(row);return;}
    if(row.body!==body){replaceText(row.body);structure(row.body,true);}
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
  if((named&&!identityKey)||ended||working||composing||document.hidden||pending||(!changed&&by("structure").contains(document.activeElement)))return;
  working=true;
  try{
    if(live.checked&&changed){await save();return;}
    lastRead=Date.now();
    const row=await post("read",live.checked?{version,session}:{version});
    if(ended)return;
    expiry=row.expires;activity(row);
    by("discussion").hidden=!row.comments;
    by("reply").hidden=!row.can_comment;
    if(row.comments){
      by("comments").replaceChildren(...row.comments.map(c=>{
        const line=document.createElement("p");line.textContent=c.name+" · revision "+c.version+" · "+c.note;return line;
      }));
    }
    if(row.body===undefined||composing)return;
    if(!changed)display(row);
    else if(!live.checked)conflict(row);
    // A live edit typed while reading is submitted against its original base.
  }catch(e){pause();status(e.message);}
  finally{working=false;}
}
editor.oninput=()=>{structure(editor.value,true);changed=editor.value!==baseline;status(changed?"Unsaved changes":"Up to date");queue();};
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
run("comment",async()=>{
  if(pending||changed||!version){status("Save or resolve local edits first.");return;}
  const note=by("note").value;
  await post("comment",{version,note});
  if(by("note").value===note)by("note").value="";
  lastRead=0;status("Comment saved.");
});
run("save",async()=>{await save();if(!pending&&!changed)live.disabled=ended;});
by("download").onclick=()=>{
  const text=editor.hidden?by("view").textContent:editor.value;
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([text],{type:"text/plain"}));
  a.download="shared-revision.md";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
};
if(share){
  if(named){
    by("identity").hidden=false;
    by("identify").onclick=async()=>{
      if(working)return;
      const key=by("identity-key").value;by("identity-key").value="";
      if(!/^[A-Za-z0-9_-]{43}$/.test(key)){status("Check your team account key.");return;}
      identityKey=key;
      await sync();
      if(!version){identityKey="";return;}
      by("identity").hidden=true;by("page").hidden=false;status("Invitation opened.");
    };
    window.addEventListener("pagehide",()=>{identityKey="";ended=true;by("page").remove();});
  }else{by("page").hidden=false;sync();}
  setInterval(()=>{if(Date.now()-lastRead>=(live.checked||editor.hidden?800:5000))sync();},900);
  document.addEventListener("visibilitychange",sync);
  window.addEventListener("beforeunload",event=>{
    if(changed){event.preventDefault();event.returnValue=true;}
  });
}else by("publish").hidden=false;

if(!share){
  by("team").hidden=false;
  let accountKey="",loaded="",revision=0,dirty=false;
  const folder=by("team-project"),nameField=by("team-name"),bodyField=by("team-body");
  const team=(action,data={})=>post("team",{action,project:folder.value,...data},accountKey);
  const resetTeam=()=>{
    revision=0;loaded="";dirty=false;
    for(const id of ["team-name","team-body","team-file","team-note","team-version"])by(id).value="";
    for(const id of ["team-chat","team-old","team-files"])by(id).replaceChildren();
  };
  function clearAccount(){
    resetTeam();accountKey="";by("team-key").value="";folder.replaceChildren();by("team-work").hidden=true;
  }
  function showThread(r){
    by("team-chat").textContent=r.thread.map(t=>"v"+t.version+" · "+t.actor+" · "+t.kind+"\n"+t.body).join("\n\n");
  }
  async function readFile(file){
    if(dirty&&!confirm("Discard your unsaved draft?"))return;
    const r=await team("read",{file});
    if(r.project!==folder.value)return;
    loaded=nameField.value=file;bodyField.value=r.body;revision=r.version;dirty=false;showThread(r);
    by("team-old").textContent="";by("team-note").value="";
    status(r.role+" · "+file+" · v"+revision);
  }
  async function list(){
    const p=folder.value,r=await team("list");
    if(p!==folder.value)return;
    by("team-files").replaceChildren();
    for(const row of r.files){
      const button=document.createElement("button");button.textContent=row.file+" · v"+row.version;
      button.onclick=async()=>{try{await readFile(row.file);}catch(e){status(e.message);}};
      by("team-files").append(button);
    }
    status(r.role+" · "+folder.value);
  }
  run("team-login",async()=>{
    const candidate=by("team-key").value;clearAccount();
    const result=await post("team",{action:"projects"},candidate);accountKey=candidate;
    for(const [project,role] of Object.entries(result.projects))folder.add(new Option(project+" · "+role,project));
    by("team-work").hidden=!folder.value;
    if(folder.value)await list();
  });
  run("team-out",async()=>{clearAccount();status("Signed out.");});
  folder.onchange=()=>{resetTeam();by("team-list").click();};
  bodyField.oninput=()=>{dirty=true;};
  by("team-file").onchange=async()=>{
    const file=by("team-file").files[0];if(!file)return;
    if(file.size>100000){status("Choose a text file up to 100 KB.");return;}
    if(dirty&&!confirm("Replace the unsaved draft with this file?"))return;
    bodyField.value=await file.text();nameField.value=file.name;dirty=true;
  };
  run("team-list",list);
  run("team-history",async()=>{
    const r=await team("read",{file:loaded,revision:by("team-version").valueAsNumber});
    if(r.file===loaded&&r.project===folder.value)by("team-old").textContent="v"+r.version+" · "+r.actor+"\n"+r.body;
  });
  run("team-save",async()=>{
    const file=nameField.value,body=bodyField.value,p=folder.value;
    if(!confirm("Save this text for the members of "+p+"?"))return;
    const result=await team("save",{file,body,version:file===loaded?revision:0});
    if(p===folder.value&&file===nameField.value){loaded=file;revision=result.version;dirty=bodyField.value!==body;await list();}
  });
  for(const [id,op] of [["team-comment","message"],["team-request","request"]])run(id,async()=>{
    if(loaded!==nameField.value||dirty||!revision)throw Error("Save or open the current document first.");
    const body=by("team-note").value;
    await team(op,{file:loaded,version:revision,body});
    if(by("team-note").value===body)by("team-note").value="";
    showThread(await team("read",{file:loaded}));
  });
  setInterval(async()=>{
    if(!accountKey||!loaded||document.hidden||working)return;
    const k=accountKey;
    try{
      const r=await team("read",{file:loaded});
      if(k!==accountKey||r.file!==loaded||folder.value!==r.project)return;
      showThread(r);
      if(r.version!==revision)status("A new revision is available. Reopen it to compare before saving.");
    }catch(e){if(e.code===403&&k===accountKey)clearAccount();status(e.message);}
  },7000);
  window.addEventListener("pagehide",clearAccount);
}
