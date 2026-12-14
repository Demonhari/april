"use strict";
const by=id=>document.getElementById(id);
function element(tag,text){
  const node=document.createElement(tag);
  node.textContent=text;
  return node;
}
let packages=[],generation=0;
async function request(path,payload,admin=false){
  const headers={};
  if(admin)headers.Authorization="Bearer "+by("key").value;
  if(payload)headers["Content-Type"]="application/json";
  const response=await fetch("/"+path,{method:payload?"POST":"GET",headers,
    redirect:"error",credentials:"omit",body:payload});
  const result=await response.json();
  if(!response.ok)throw Error(result.error||"Request failed");
  return result;
}
function action(button,id,fn){
  button.onclick=async()=>{
    button.disabled=true;by(id).textContent="";
    try{await fn();}catch(error){by(id).textContent=error.message;}
    finally{button.disabled=false;}
  };
}
function card(entry,publicListing){
  const m=entry.manifest;
  const article=element("article",""),info=element("details","");
  const source=m.id.startsWith("april.")?"Bundled":"Community";
  article.append(element("small",source+" · "+entry.category),
    element("h3",m.name),element("p",m.id+" · "+m.version),
    element("p",m.description),element("p","Suggested providers · "+(m.providers.join(", ")||"None")));
  if(m.assistant)article.append(element("strong","Custom assistant"),
    element("p","Recommended tools · "+(m.assistant.recommended_tools.join(", ")||"None")),
    element("pre","Knowledge notes · "+(m.assistant.knowledge||"None")));
  if(m.panel)article.append(element("strong","Interactive panel"),element("pre",JSON.stringify(m.panel,null,2)));
  if(m.integrations?.length)article.append(element("p","Integrations · "+m.integrations.join(", ")));
  for(const x of m.extensions||[])article.append(element("pre",JSON.stringify(x,null,2)));
  const text=element("pre",m.instructions);text.dir="auto";
  if(publicListing){
    info.append(element("summary","Inspect instructions"),text);
    const download=element("button","Download package");
    download.onclick=()=>{
      const link=element("a","");
      link.href=URL.createObjectURL(new Blob([JSON.stringify(m,null,2)],{type:"application/json"}));
      link.download=m.id+"-"+m.version+".json";link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    };
    article.append(info,download);
  }else article.append(text);
  return article;
}
function render(){
  const terms=by("search").value.toLowerCase().trim().split(/\s+/);
  const group=by("category").value;
  const matches=packages.filter(({manifest:m,category})=>{
    if(by("kind").value&&!m[by("kind").value])return false;
    const text=[category,...["assistant","panel"].filter(k=>m[k]),m.id,m.name,m.description,...m.providers,...(m.integrations||[]),...m.extensions.flatMap(x=>[x.name,...x.tools])].join(" ").toLowerCase();
    return (!group||category===group)&&terms.every(t=>text.includes(t));
  });
  by("cards").replaceChildren(...matches.map(entry=>card(entry,true)));
  by("count").textContent=matches.length+" of "+packages.length+" packages";
}
async function load(){
  try{
    const result=await request("catalog.json");
    packages=result.packages;
    const category=by("category"),current=category.value;
    category.replaceChildren(new Option("All categories",""));
    for(const name of [...new Set(packages.map(entry=>entry.category))].sort())
      category.append(new Option(name,name));
    category.value=current;render();
  }catch(error){by("count").textContent=error.message;}
}
by("kind").onchange=render;by("search").oninput=render;by("category").onchange=render;
by("file").onchange=async()=>{
  const file=by("file").files[0];by("manifest").value="";
  if(!file)return;
  if(file.size>131072){by("result").textContent="Choose a file under 128 KB.";return;}
  const text=await file.text();
  if(by("file").files[0]===file)by("manifest").value=text;
};
async function submit(op){
  const text=by("manifest").value,group=by("group");
  if(!group.reportValidity())return;
  try{JSON.parse(text);}catch{throw Error("Choose a valid JSON package.");}
  if(!confirm("Send this entire package to the curator for possible public distribution?"))return;
  // Keep the original JSON for duplicate-field validation on the server.
  const payload='{"category":'+JSON.stringify(group.value)+',"manifest":'+text+'}';
  const result=await request(op,payload,op==="revision");
  by(op==="revision"?"notice":"result").textContent="Queued for review · "+result.id;
}
action(by("send"),"result",()=>submit("submit"));
action(by("revision"),"notice",()=>submit("revision"));
async function review(){
  const token=++generation;
  by("queue").replaceChildren();
  const data=await request("pending","{}",true);
  if(token!==generation)return;
  for(const group of ["pending","published"]){
    by("queue").append(element("h2",(group==="pending"?"Pending":"Published")+" · "+data[group].length));
    for(const {id,digest,entry} of data[group]){
      const article=card(entry,false);
      article.append(element("p","SHA-256 · "+digest));
      for(const op of group==="pending"?["approve","reject"]:["withdraw"]){
        const label=op[0].toUpperCase()+op.slice(1),button=element("button",label);
        action(button,"notice",async()=>{
          if(token!==generation||!confirm(label+" "+entry.manifest.id+" "+entry.manifest.version+"?"))return;
          await request(op,JSON.stringify({id,digest}),true);
          if(token===generation)await review();
          await load();
        });
        article.append(button);
      }
      by("queue").append(article);
    }
  }
}
action(by("review"),"notice",review);
function forget(){
  generation++;by("queue").replaceChildren();by("notice").textContent="";
}
by("key").oninput=forget;
by("clear").onclick=()=>{by("key").value="";forget();};
window.addEventListener("pagehide",by("clear").onclick);
load();
