"use strict";
const by=id=>document.getElementById(id);
let origin="", thread="", ticket="", busy=false;
function lock(value){
  busy=value;
  for(const id of ["plugin","clear","mark","read","question","excerpt","ask","fetch"])by(id).disabled=value;
  by("fetch").hidden=!ticket;
  by("ask").disabled=value||!!ticket;
}
function reset(){
  origin="";by("source").hidden=true;
  by("plugin").value="";by("excerpt").value="";by("question").value="";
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
by("mark").onclick=async()=>{
  if(busy)return;
  lock(true);
  by("notice").textContent="Click a non-editable element on the website. Escape cancels. No password or form content is read.";
  try{
    const [tab]=await chrome.tabs.query({active:true,currentWindow:true});
    const [frame]=await chrome.scripting.executeScript({target:{tabId:tab.id},func:()=>{
      if(location.protocol!=="https:")return null;
      return new Promise(resolve=>{
        const stop=value=>{
          window.removeEventListener("click",select,true);
          window.removeEventListener("keydown",cancel,true);
          clearTimeout(timer);resolve(value);
        };
        const cancel=e=>{if(e.key==="Escape")stop(null);};
        const select=e=>{
          if(!e.isTrusted)return;
          e.preventDefault();e.stopImmediatePropagation();
          const node=e.composedPath()[0];
          if(!(node instanceof HTMLElement)||node.closest("input,textarea,select,form,[contenteditable],[role=textbox],iframe"))return stop(null);
          const box=node.getBoundingClientRect();
          // Include geometry and basic computed appearance, never hidden text,
          // attributes, URLs, form values, or HTML.
          const css=getComputedStyle(node),style=[css.fontSize,css.color,css.backgroundColor,css.padding].join(", ");
          stop({origin:location.origin,text:node.localName+" at "+[box.x,box.y,box.width,box.height].map(Math.round).join(", ")+
            " (x, y, width, height) within "+innerWidth+" × "+innerHeight+". Font size, color, background, padding: "+style});
        };
        const timer=setTimeout(()=>stop(null),20000);
        window.addEventListener("click",select,true);
        window.addEventListener("keydown",cancel,true);
      });
    }});
    if(!frame?.result)throw Error();
    origin=frame.result.origin;by("source").hidden=false;by("excerpt").value=frame.result.text.slice(0,5000);
    by("notice").textContent=origin+" · Review the element details and describe the change.";
  }catch{by("notice").textContent="Selection cancelled or unavailable. Reopen from the toolbar on an HTTPS page.";}
  finally{lock(false);}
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
      ticket?{op:"reply",ticket}:{op:"ask",thread,prompt,excerpt,...(by("plugin").value.trim()?{plugin:by("plugin").value.trim()}:{}),origin:excerpt?origin:""});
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
