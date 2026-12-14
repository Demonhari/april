"use strict";
const by=id=>document.getElementById(id);
let origin="", thread="", ticket="", busy=false;
function lock(value){
  busy=value;
  for(const id of ["scan","control","activate","plugin","clear","mark","read","question","excerpt","ask","fetch"])by(id).disabled=value;
  by("fetch").hidden=!ticket;
  by("ask").disabled=value||!!ticket;
}
function reset(){
  discardChoices();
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

// Injected only into the active top-level document, in Chrome's isolated
// extension world. Keep exact element references there, never page selectors.
function navigation(nonce,index){
  const saved=globalThis.__aprilNavigation;
  delete globalThis.__aprilNavigation;
  if(location.protocol!=="https:"||location.username||location.password||
     document.hidden||document.querySelector('input[type=password],[autocomplete^=cc-],[autocomplete=one-time-code]'))return;
  const describe=el=>{
    if(!el.isConnected||el.form||el.isContentEditable||el.childElementCount||el.shadowRoot||
       !el.matches('button[type=button]:enabled')||
       el.closest('form,dialog,a,[role],[inert],[hidden],[aria-hidden],[aria-disabled],[contenteditable]')||
       el.matches('[popovertarget],[command],[form],[aria-labelledby],[formaction]')||
       !el.checkVisibility({opacityProperty:true,visibilityProperty:true}))return;
    const box=el.getBoundingClientRect();
    if(box.width<10||box.height<10||box.x<0||box.y<0||box.right>innerWidth||box.bottom>innerHeight||
       document.elementFromPoint(box.x+box.width/2,box.y+box.height/2)!==el)return;
    const label=el.innerText.trim();
    if(!/^(next|previous|back|menu|(open|close) menu|expand|collapse|show more|show less|load more|more results|next page|previous page)$/i.test(label)||
       (el.hasAttribute("aria-label")&&el.getAttribute("aria-label")!==label))return;
    return {action:"click",label,box:[box.x,box.y,box.width,box.height]};
  };
  if(index===null){
    const entries=["scroll down","scroll up"].map(action=>({data:{action,label:""}}));
    const buttons=document.getElementsByTagName("button");
    for(let i=0;i<Math.min(buttons.length,200)&&entries.length<22;i++){
      const el=buttons[i],data=describe(el);
      if(data)entries.push({el,data});
    }
    globalThis.__aprilNavigation={nonce,entries,href:location.href,started:performance.now()};
    setTimeout(()=>{if(globalThis.__aprilNavigation?.nonce===nonce)delete globalThis.__aprilNavigation;},60000);
    return {origin:location.origin,items:entries.map(item=>item.data)};
  }
  if(saved?.nonce!==nonce||location.href!==saved.href||performance.now()-saved.started>=60000)return;
  const item=saved.entries[index];
  if(!item)return;
  if(item.el){
    if(JSON.stringify(describe(item.el))!==JSON.stringify(item.data))return;
    item.el.click();
  }else window.scrollBy({top:innerHeight*(index===0?1:-1),behavior:"instant"});
  return true;
}

let choices=null;
function discardChoices(){
  choices=null;
  by("choices").hidden=true;
  by("control").replaceChildren();
}
by("scan").onclick=async()=>{
  if(busy)return;
  lock(true);discardChoices();
  try{
    const [tab]=await chrome.tabs.query({active:true,currentWindow:true});
    const nonce=crypto.randomUUID().replaceAll("-","");
    const [frame]=await chrome.scripting.executeScript({target:{tabId:tab.id},func:navigation,args:[nonce,null]});
    if(!frame?.documentId||!frame.result)throw Error();
    const {origin,items}=frame.result;
    choices={nonce,tabId:tab.id,documentId:frame.documentId,origin,items};
    for(const {action,label,box} of items){
      const option=document.createElement("option");
      option.textContent=box?action+" “"+label+"” at "+box.slice(0,2).map(Math.round).join(", "):action;
      by("control").append(option);
    }
    by("choices").hidden=false;
    by("notice").textContent=origin+" · Choose an action within one minute.";
  }catch{by("notice").textContent="Open APRIL from the toolbar on a supported HTTPS page.";}
  finally{lock(false);}
};
by("activate").onclick=async()=>{
  if(busy||!choices)return;
  const {nonce,tabId,documentId,origin,items}=choices,index=by("control").selectedIndex;
  lock(true);discardChoices();
  try{
    const {action,label,box}=items[index];
    const position=box?box.slice(0,2).map(Math.round).join(", "):"";
    const active=async()=>(await chrome.tabs.query({active:true,currentWindow:true}))[0]?.id===tabId;
    if(!await active())throw Error();
    by("notice").textContent="Review this tab action on your Mac.";
    const result=await chrome.runtime.sendNativeMessage("local.april.sidechat",{op:"tab_action",nonce,origin,action,label,position});
    if(result.error){by("notice").textContent=result.error;return;}
    if(result.approved!==nonce||!await active())throw Error();
    const [frame]=await chrome.scripting.executeScript({target:{tabId,documentIds:[documentId]},func:navigation,args:[nonce,index]});
    if(frame?.result!==true)throw Error();
    by("notice").textContent="Action issued. Check the tab for the result.";
  }catch{by("notice").textContent="Could not confirm the action. Check the tab before trying again.";}
  finally{lock(false);}
};
