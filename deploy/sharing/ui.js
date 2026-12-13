"use strict";
const by=id=>document.getElementById(id);
const share=location.hash.slice(1), status=text=>by("status").textContent=text;
let version=0, changed=false, pending=null, working=false, ended=false;
if(share)history.replaceState(null,"","/");
async function post(op, data={}, secret=share||by("key").value){
  const r=await fetch("/"+op,{method:"POST",credentials:"omit",redirect:"error",
    headers:{"Content-Type":"application/json","Authorization":"Bearer "+secret},body:JSON.stringify(data)});
  const value=await r.json();
  if(!r.ok){if(r.status===404&&share){ended=true;by("save").disabled=true;}throw Error(value.error||"Request failed");}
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
function display(row){
  by("heading").textContent=row.title;
  by("meta").textContent="Revision "+row.version+" · Expires "+new Date(row.expires*1000).toLocaleString();
  by("editor").hidden=by("save").hidden=!row.editable;by("view").hidden=row.editable;
  if(row.editable)by("editor").value=row.body;else by("view").textContent=row.body;
  version=row.version;changed=false;pending=null;by("conflict").hidden=true;status("Up to date");
}
async function refresh(){
  if(ended||working||document.hidden)return;
  working=true;
  try{
    const row=await post("read",{version});
    if(row.body===undefined)return;
    if(!changed)display(row);
    else{
      pending=row;by("latest").textContent=row.body;by("conflict").hidden=false;
      status("Your draft is preserved. Compare changes before saving.");
    }
  }catch(e){status(e.message);}
  finally{working=false;}
}
by("editor").oninput=()=>{changed=true;status("Unsaved changes");};
by("load").onclick=()=>{if(pending&&confirm("Discard local edits?"))display(pending);};
by("keep").onclick=()=>{
  if(!pending)return;
  version=pending.version;pending=null;
  status("Merge the changes below into your draft before saving.");
};
run("save",async()=>{
  if(pending){status("Compare and resolve the newer version first.");return;}
  if(!version||!changed)return;
  const body=by("editor").value;
  const r=await post("update",{body,version});
  version=r.version;changed=body!==by("editor").value;by("conflict").hidden=true;
  by("meta").textContent="Revision "+version;status(changed?"New changes remain unsaved.":"Saved");
});
by("download").onclick=()=>{
  const text=by("editor").hidden?by("view").textContent:by("editor").value;
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([text],{type:"text/plain"}));
  a.download="shared-revision.md";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
};
if(share){by("page").hidden=false;refresh();setInterval(refresh,5000);}
else by("publish").hidden=false;
