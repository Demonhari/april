(async()=>{
  const match=/^#([0-9a-f]{48})\.([0-9a-f]{64})$/.exec(location.hash);
  history.replaceState(null,"","/preview/");
  const state=document.querySelector("#state");
  try{
    const [,id,encoded]=match;
    const res=await fetch("/preview/"+id,{redirect:"error",credentials:"omit",cache:"no-store"});
    if(!res.ok||Number(res.headers.get("Content-Length"))>7500000)throw Error();
    const data=new Uint8Array(await res.arrayBuffer());
    const key=await crypto.subtle.importKey("raw",Uint8Array.from(encoded.match(/../g),b=>parseInt(b,16)),"AES-GCM",false,["decrypt"]);
    const html=await crypto.subtle.decrypt({name:"AES-GCM",iv:data.slice(0,12),additionalData:new TextEncoder().encode(id)},key,data.slice(12));
    const frame=document.querySelector("iframe");
    frame.srcdoc=new TextDecoder().decode(html);frame.hidden=false;state.hidden=true;
  }catch{state.textContent="This preview expired, was revoked, or the link is incomplete.";}
})();
