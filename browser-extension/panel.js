"use strict";
const by=id=>document.getElementById(id);
let origin="", thread="", ticket="", busy=false, lastReply="", replyOrigin="";
function lock(value){
  busy=value;
  for(const id of ["scan","control","activate","draft","describe","option","from-reply","plugin","clear","mark","read","question","excerpt","ask","fetch"])by(id).disabled=value;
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
  reset();thread=ticket=lastReply=replyOrigin="";by("notice").textContent="";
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
      replyOrigin=excerpt?origin:"";lastReply="";
      thread=result.thread;ticket=result.ticket;append("You",prompt+(excerpt?"\n"+origin+"\n"+excerpt:""));reset();
      by("notice").textContent="Started. Check the reply when ready, or open the chat in APRIL.";
    }else if(result.waiting)by("notice").textContent="Still working. Check again in a moment.";
    else if(result.text){lastReply=result.text.trim();append("APRIL",result.text);updateCopyButton();ticket="";by("notice").textContent="";}
  }catch{by("notice").textContent="Check pairing and the saved chat in APRIL before trying again.";}
  finally{lock(false);}
}
by("ask").onclick=by("fetch").onclick=exchange;

// Injected only into the active top-level document, in Chrome's isolated
// extension world. Keep exact element references there, never page selectors.
function navigation(nonce,index,text=""){
  const saved=globalThis.__aprilNavigation;
  delete globalThis.__aprilNavigation;
  const blocked=()=>location.protocol!=="https:"||location.username||location.password||
    /(^|\.)chatgpt\.com$/i.test(location.hostname)||document.hidden||
    document.querySelector('input[type=password i],[autocomplete*="cc-" i],[autocomplete*="one-time-code" i],[autocomplete*="password" i]');
  if(blocked())return;
  const fillLabel=/^((search|filter)( (issues|repositories|files|results|items|messages|projects|products|tasks|by name))?|title|issue title|subject)$/i;
  const selectLabel=/^(sort( by)?|order( by)?|filter( by status)?|(items|results) per page)$/i;
  const choiceLabel=/^(newest|oldest|most recent|recently updated|last updated|name|date|relevance|price|popularity|ascending|descending|low to high|high to low|a-z|z-a|open|closed|all|active|completed|10|20|25|30|50|100)$/i;
  const tabLabel=/^(overview|details|activity|history|description|comments|files|files changed|checks|issues|pull requests|all|open|closed|results|preview|summary|reviews|discussion|list|grid)$/i;
  const sensitive=/passw|passphrase|secret|token|api[ _-]?key|security|verification|access[ _-]?code|one.?time|(?:^|[^a-z])(otp|cvv|cvc|pin|ssn|iban|cc)(?:[^a-z]|$)|card|payment|billing|checkout|account|auth|login|e-?mail|phone|address|bank|routing|wallet/i;
  const describe=el=>{
    if(!el.isConnected||el.isContentEditable||el.shadowRoot||
       !el.matches(':enabled')||el.closest('dialog,a,[inert],[hidden],[aria-hidden],[aria-disabled],[contenteditable]')||
       el.matches('[popovertarget],[command],[form],[aria-labelledby],[formaction]')||
       !el.checkVisibility({opacityProperty:true,visibilityProperty:true}))return;
    const box=el.getBoundingClientRect();
    if(box.width<10||box.height<10||box.x<0||box.y<0||box.right>innerWidth||box.bottom>innerHeight||
       document.elementFromPoint(box.x+box.width/2,box.y+box.height/2)!==el)return;
    const bounds=[box.x,box.y,box.width,box.height];
    if(el.matches('button[type=button]')){
      if(el.form||el.childElementCount||el.closest('form'))return;
      const label=el.innerText.trim();
      if(el.hasAttribute("aria-label")&&el.getAttribute("aria-label")!==label)return;
      if(el.matches('[role=tab]')&&el.closest('[role=tablist]')&&
         el.getAttribute('aria-selected')==="false"&&tabLabel.test(label))
        return {action:"switch tab",label,box:bounds};
      if(el.closest('[role]')||
         !/^(next|previous|back|menu|(open|close) menu|expand|collapse|show more|show less|load more|more results|next page|previous page)$/i.test(label))return;
      return {action:"click",label,box:bounds};
    }
    if(!el.matches('input[type=text],input[type=search],input:not([type]),select')||
       el.readOnly||el.multiple||el.matches('[list],[pattern],[aria-readonly],[aria-autocomplete]')||
       el.closest('[role]:not([role=search],[role=searchbox])')||
       (el.autocomplete&&!["off","on"].includes(el.autocomplete))||
       (el.form&&(new URL(el.form.action,location.href).origin!==location.origin||
                  !["","_self"].includes(el.form.target))))return;
    // Only plain, unambiguous field labels. Never send existing field values,
    // form metadata, or option values to the panel, Mac or model.
    if(el.labels.length>1||el.labels[0]?.childElementCount)return;
    const labels=[el.getAttribute("aria-label"),el.labels[0]?.innerText,el.placeholder]
      .filter(Boolean).map(s=>s.trim());
    const label=labels[0];
    if(!label||labels.some(s=>s.toLowerCase()!==label.toLowerCase())||
       sensitive.test([el.id,el.name,el.title,el.inputMode,el.form?.id,el.form?.name,
                       el.form?.getAttribute("action"),el.getAttribute("aria-describedby")].join(" ")))return;
    if(el.localName==="input"){
      if(!fillLabel.test(label)||el.value||el.defaultValue||el.maxLength===0||
         !["","search","text"].includes(el.inputMode)||getComputedStyle(el).webkitTextSecurity!=="none")return;
      return {action:"fill",label,box:bounds};
    }
    if(!selectLabel.test(label)||el.options.length<2||el.options.length>40||el.size>1)return;
    const options=[];
    for(const option of el.options){
      if(option.matches(":disabled,[hidden]")||option.parentElement!==el)continue;
      const name=option.label.trim();
      if(!choiceLabel.test(name)||options.includes(name))return;
      options.push(name);
    }
    if(options.length)return {action:"select",label,box:bounds,options};
  };
  // Local references and identity metadata never leave the isolated world.
  const signature=el=>JSON.stringify([el.id,el.name,el.type,el.getAttribute("aria-controls"),
    el.form?.action,el.form?.method,el.form?.target,el.maxLength,el.selectedIndex]);
  if(index===null){
    const entries=["scroll down","scroll up"].map(action=>({data:{action,label:""}}));
    const controls=document.querySelectorAll("button,input,select");
    for(let i=0;i<Math.min(controls.length,300)&&entries.length<32;i++){
      const el=controls[i],data=describe(el);
      if(!data)continue;
      const options=data.options?Array.from(el.options,option=>({option,value:option.value})):null;
      entries.push({el,data,options,form:el.form,identity:signature(el)});
    }
    globalThis.__aprilNavigation={nonce,entries,href:location.href,started:performance.now()};
    setTimeout(()=>{if(globalThis.__aprilNavigation?.nonce===nonce)delete globalThis.__aprilNavigation;},60000);
    return {origin:location.origin,items:entries.map(item=>item.data)};
  }
  if(!saved||saved.nonce!==nonce||location.href!==saved.href||performance.now()-saved.started>=60000||
     !Number.isInteger(index)||typeof text!=="string")return;
  const item=saved.entries[index];
  if(!item)return;
  const {el,data,options}=item;
  if(!el){
    if(text)return;
    window.scrollBy({top:innerHeight*(index===0?1:-1),behavior:"instant"});
    return true;
  }
  if(el.form!==item.form||signature(el)!==item.identity||JSON.stringify(describe(el))!==JSON.stringify(data))return;
  if(data.action==="fill"){
    if(!text.trim()||text!==text.trim()||text.length>180||/[\u0000-\u001F\u007F]/.test(text)||
       (el.maxLength>=0&&text.length>el.maxLength))return;
    el.value=text;
    el.dispatchEvent(new Event("input",{bubbles:true}));
    return !blocked()&&el.isConnected&&el.value===text;
  }
  if(data.action==="select"){
    if(!data.options.includes(text)||options.length!==el.options.length||
       options.some(({option,value},i)=>option!==el.options[i]||option.value!==value))return;
    const target=options.findIndex(({option})=>option.parentElement===el&&
      option.label.trim()===text&&!option.matches(":disabled,[hidden]"));
    if(target<0||el.selectedIndex===target)return;
    el.selectedIndex=target;
    // A single change event. No button clicks, keystrokes or form submission.
    el.dispatchEvent(new Event("change",{bubbles:true}));
    return !blocked()&&el.isConnected&&el.selectedIndex===target&&el.options[target]===options[target].option;
  }
  if(text)return;
  el.click();
  return true;
}

let choices=null;
function discardChoices(){
  choices=null;
  by("choices").hidden=true;
  by("scope").textContent=by("draft").value="";
  by("option").replaceChildren();
  by("control").replaceChildren();
}
function updateCopyButton(){
  by("from-reply").hidden=by("entry").hidden||!lastReply||lastReply.length>180||
    /[\r\n]/.test(lastReply)||choices?.origin!==replyOrigin;
}
function updateAction(){
  const data=choices?.items[by("control").selectedIndex];
  by("entry").hidden=data?.action!=="fill";
  updateCopyButton();
  by("selection").hidden=data?.action!=="select";
  by("draft").value="";
  by("option").replaceChildren();
  if(data?.options){
    by("option").append(new Option("Choose an option",""));
    for(const label of data.options)by("option").append(new Option(label,label));
  }
}
by("control").onchange=updateAction;
by("from-reply").onclick=()=>{
  if(!busy&&!by("from-reply").hidden)by("draft").value=lastReply;
};
by("describe").onclick=()=>{
  if(busy||!choices)return;
  const list=choices.items.map(({action,label,options})=>
    action+(label?" · "+label:"")+(options?" ("+options.join(", ")+")":"")).join("\n");
  origin=choices.origin;
  by("source").hidden=false;
  by("excerpt").value=("Supported actions at scan time. No field values included.\n"+list).slice(0,5000);
  if(!by("question").value.trim())by("question").value="Suggest a next step using these controls. I will review any changes myself.";
  by("notice").textContent=origin+" · Review these labels before sharing. Describe what you want to do.";
  by("question").focus();
};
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
    by("scope").textContent=origin;
    updateAction();
    by("choices").hidden=false;
    by("notice").textContent=origin+" · Choose an action within one minute.";
    setTimeout(()=>{if(choices?.nonce===nonce)discardChoices();},60000);
  }catch{by("notice").textContent="Open APRIL from the toolbar on a supported HTTPS page.";}
  finally{lock(false);}
};
by("activate").onclick=async()=>{
  if(busy||!choices)return;
  const {nonce,tabId,documentId,origin,items}=choices,index=by("control").selectedIndex;
  const {action,label,box}=items[index];
  const text=action==="fill"?by("draft").value.trim():action==="select"?by("option").value:"";
  if(["fill","select"].includes(action)&&!text){
    by("notice").textContent="Enter a draft or choose an option first.";return;
  }
  lock(true);discardChoices();
  try{
    const position=box?box.slice(0,2).map(Math.round).join(", "):"";
    const active=async()=>(await chrome.tabs.query({active:true,currentWindow:true}))[0]?.id===tabId;
    if(!await active())throw Error();
    by("notice").textContent="Review this tab action on your Mac.";
    const request={op:"tab_action",nonce,origin,action,label,position};
    if(["fill","select","switch tab"].includes(action))Object.assign(request,{op:"tab_input",text});
    const result=await chrome.runtime.sendNativeMessage("local.april.sidechat",request);
    if(result.error){by("notice").textContent=result.error;return;}
    if(result.approved!==nonce||!await active())throw Error();
    const [frame]=await chrome.scripting.executeScript({target:{tabId,documentIds:[documentId]},func:navigation,args:[nonce,index,text]});
    if(frame?.result!==true)throw Error();
    by("notice").textContent="Action issued. Check the tab for the result.";
  }catch{by("notice").textContent="Could not confirm the action. Check the tab before trying again.";}
  finally{lock(false);}
};
