"use strict";
const by=id=>document.getElementById(id);
let origin="", thread="", ticket="", busy=false;
function lock(value){
  busy=value;
  for(const id of ["clear","read","question","excerpt","ask","fetch"])by(id).disabled=value;
  by("fetch").hidden=!ticket;
  by("ask").disabled=value||!!ticket;
}
function reset(){
  origin="";by("source").hidden=true;
  by("excerpt").value="";by("question").value="";
}
function append(label,text){
  const line=document.createElement("article"), head=document.createElement("strong");
  head.textContent=label;line.append(head,document.createTextNode("\n"+text));
  document.querySelector("main").append(line);line.scrollIntoView();
}
by("clear").onclick=()=>{
  reset();thread=ticket="";by("notice").textContent="";
  document.querySelector("main").replaceChildren();lock(false);
};
by("read").onclick=async()=>{
  lock(true);
  try{
    const [tab]=await chrome.tabs.query({active:true,currentWindow:true});
    const [frame]=await chrome.scripting.executeScript({target:{tabId:tab.id},func:()=>{
      if(location.protocol!=="https:"||document.activeElement?.closest("input,textarea,[contenteditable]"))return null;
      const s=getSelection();
      if(!s?.rangeCount||s.isCollapsed||s.getRangeAt(0).cloneContents().querySelector("input,textarea,[contenteditable]"))return null;
      return {origin:location.origin,text:s.toString().trim().slice(0,5000)};
    }});
    if(!frame?.result?.text)throw Error();
    origin=frame.result.origin;by("excerpt").value=frame.result.text;
    by("source").hidden=false;
    by("notice").textContent=origin+" · Review up to 5,000 characters before sending.";
  }catch{
    origin="";by("excerpt").value="";by("source").hidden=true;
    by("notice").textContent="Select page text and click APRIL in this tab’s toolbar to grant access.";
  }finally{lock(false);}
};
async function exchange(){
  if(busy)return;
  const prompt=by("question").value.trim(), excerpt=by("excerpt").value.trim();
  if(!ticket&&!prompt)return;
  lock(true);
  try{
    by("notice").textContent="Check APRIL on your Mac.";
    const result=await chrome.runtime.sendNativeMessage("local.april.sidechat",
      ticket?{op:"reply",ticket}:{op:"ask",thread,prompt,excerpt,origin:excerpt?origin:""});
    if(result.error){by("notice").textContent=result.error;return;}
    if(result.ticket){
      thread=result.thread;ticket=result.ticket;append("You",prompt+(excerpt?"\n"+origin+"\n"+excerpt:""));reset();
      by("notice").textContent="Started. Check the reply when ready, or open the chat in APRIL.";
    }else if(result.waiting)by("notice").textContent="Still working. Check again in a moment.";
    else if(result.text){append("APRIL",result.text);ticket="";by("notice").textContent="";}
  }catch{by("notice").textContent="Check pairing and the saved chat in APRIL before trying again.";}
  finally{lock(false);}
}
by("ask").onclick=by("fetch").onclick=exchange;
