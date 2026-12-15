/* Only verified raster images enter this view. Generated code runs elsewhere. */
(() => {
  "use strict";
  const width=1100,height=760,frameLimit=8*1024*1024,interval=500;
  const panel=el("dialog","workspace-dialog"),head=el("div","dialog-head"),body=el("div","dialog-body");
  panel.id="interactive-preview-dialog";panel.style.width="min(1144px,96vw)";
  panel.setAttribute("aria-labelledby","interactive-preview-title");
  const title=el("h2","","Interactive preview"),dismiss=el("button","","Close preview");
  title.id="interactive-preview-title";dismiss.id="interactive-preview-close";head.append(title,dismiss);
  const note=el("p","caption","Click the image to use the preview. To type, click a field, enter text below, then choose Insert text. Closing this view stops the isolated preview.");
  const stage=el("div"),image=el("img"),status=el("p","status-label");
  stage.id="interactive-preview-stage";stage.tabIndex=0;stage.setAttribute("aria-label","Preview image controls");
  image.id="interactive-preview-image";image.alt="Current isolated preview";image.draggable=false;
  image.style.cssText="width:100%;height:auto;background:white;cursor:pointer;user-select:none";
  image.hidden=true;stage.append(image);status.id="interactive-preview-feedback";status.setAttribute("role","status");
  const textLabel=el("label","stack-field","Text for the selected preview field"),text=el("textarea"),insert=el("button","","Insert text");
  text.id="interactive-preview-text";text.maxLength=2000;text.rows=2;text.spellcheck=false;
  text.setAttribute("autocomplete","off");text.setAttribute("autocapitalize","off");textLabel.append(text);
  insert.id="interactive-preview-insert";
  const controls=el("div","section-row"),keyChoice=el("select"),keySend=el("button","","Send key");
  keyChoice.id="interactive-preview-key";keyChoice.setAttribute("aria-label","Key for preview");
  for(const key of ["Enter","Tab","Backspace","Delete","Escape","ArrowUp","ArrowDown","ArrowLeft","ArrowRight","Home","End","PageUp","PageDown","Space"]){
    const option=el("option","",key);option.value=key;keyChoice.append(option);
  }
  keySend.id="interactive-preview-send-key";
  const up=el("button","","Scroll up"),down=el("button","","Scroll down");
  up.id="interactive-preview-scroll-up";down.id="interactive-preview-scroll-down";
  const workspace=el("div"),sidebar=el("div");
  workspace.style.cssText="display:grid;grid-template-columns:minmax(0,1fr) minmax(180px,230px);gap:16px;align-items:start";
  sidebar.style.cssText="display:flex;flex-direction:column;gap:12px";text.style.minHeight="54px";
  controls.append(insert,keyChoice,keySend,up,down);sidebar.append(status,textLabel,controls);workspace.append(stage,sidebar);
  body.append(note,workspace);panel.append(head,body);document.body.append(panel);

  const section=el("section","section-card"),notice=el("p","caption"),close=el("button","","Close interactive preview");
  notice.id="interactive-preview-status";close.id="interactive-preview-capability-close";
  section.append(el("h3","","Interactive HTML previews"),el("p","note","Use Interactive preview beside a completed HTML block. Its local isolated container has no network or access to host files and accounts. APRIL displays the rendered image and sends only your selected controls."),notice,close);
  $("capabilities-dialog").querySelector(".dialog-body").append(section);

  let session=null,timer=null,pendingFrame=false,pendingInput=false,nextFrame=0,identity=null;
  const scope=()=>state.connected?(capabilities().account_scope||state.email||null):null;
  const focused=()=>!!session&&panel.open&&scope()===session.scope&&current===session.chat&&
    document.visibilityState!=="hidden"&&document.hasFocus()&&panel.contains(document.activeElement);
  function stopTimer(){if(timer!==null){clearTimeout(timer);timer=null;}}
  function clearLocal(){
    session=null;stopTimer();pendingInput=false;image.hidden=true;image.removeAttribute("src");text.value="";
    if(panel.open)panel.close();
  }
  async function stopPreview(){
    const old=session;clearLocal();
    if(!old)return;
    try{
      const result=await api().close_interactive_preview(old.id);
      if(scope()===old.scope)notice.textContent=result?.error||"Preview closed.";
    }catch(_){if(scope()===old.scope)notice.textContent="Preview close could not be confirmed. Close APRIL to stop its worker.";}
  }
  function schedule(){
    stopTimer();
    if(focused()&&!pendingFrame)timer=setTimeout(poll,Math.max(0,nextFrame-performance.now()));
  }
  function validFrame(frame){
    return frame&&frame.width===width&&frame.height===height&&Number.isSafeInteger(frame.sequence)&&frame.sequence>=0&&
      typeof frame.data_url==="string"&&frame.data_url.length<=frameLimit&&/^data:image\/(png|jpeg);base64,[A-Za-z0-9+/]+={0,2}$/.test(frame.data_url);
  }
  async function previewFailed(message){
    const account=scope();await stopPreview();
    if(account===scope()){notice.textContent=message;uiError=message;paintControls();}
  }
  async function poll(){
    timer=null;if(!focused()||pendingFrame)return;
    const active=session;pendingFrame=true;nextFrame=performance.now()+interval;
    try{
      const result=await api().preview_frame(active.id);
      if(session!==active||scope()!==active.scope||current!==active.chat)return;
      if(result?.error){await previewFailed(result.error);return;}
      if(!validFrame(result?.value)){await previewFailed("The preview returned an unsupported image. It was closed.");return;}
      if(!focused())return;
      if(result.value.sequence>=active.sequence){
        active.sequence=result.value.sequence;image.src=result.value.data_url;image.hidden=false;status.textContent="Preview ready";
      }
    }catch(_){if(session===active)await previewFailed("The preview image is unavailable. Open it again to retry.");}
    finally{pendingFrame=false;schedule();}
  }
  function controlState(){
    const disabled=!session||pendingInput;
    if(session&&pendingInput&&panel.contains(document.activeElement))stage.focus({preventScroll:true});
    for(const element of [insert,keyChoice,keySend,up,down,text])element.disabled=disabled;
    insert.disabled=disabled||!text.value;
  }
  async function send(control){
    if(!focused()||pendingInput)return false;
    const active=session;pendingInput=true;controlState();
    try{
      const result=await api().preview_input(active.id,control);
      if(session!==active||scope()!==active.scope||current!==active.chat)return false;
      if(result?.error){status.textContent=result.error;return false;}
      status.textContent="Control sent";schedule();return true;
    }catch(_){if(session===active)status.textContent="The preview control could not be sent.";return false;}
    finally{if(session===active){pendingInput=false;controlState();}}
  }
  image.onclick=event=>{
    if(image.hidden)return;
    const rect=image.getBoundingClientRect();if(!rect.width||!rect.height)return;
    const x=Math.min(width-1,Math.max(0,Math.floor((event.clientX-rect.left)*width/rect.width)));
    const y=Math.min(height-1,Math.max(0,Math.floor((event.clientY-rect.top)*height/rect.height)));
    stage.focus({preventScroll:true});
    send({kind:"click",x,y});
  };
  image.addEventListener("wheel",event=>{
    if(image.hidden||!session)return;
    event.preventDefault();stage.focus({preventScroll:true});const scale=event.deltaMode===1?16:event.deltaMode===2?height:1;
    const bounded=value=>Math.max(-2000,Math.min(2000,Math.round(value*scale)));
    send({kind:"wheel",dx:bounded(event.deltaX),dy:bounded(event.deltaY)});
  },{passive:false});
  insert.onclick=async()=>{const value=text.value;if(value&&await send({kind:"text",value})){text.value="";controlState();}};
  keySend.onclick=()=>send({kind:"press",key:keyChoice.value});
  up.onclick=()=>send({kind:"wheel",dx:0,dy:-500});down.onclick=()=>send({kind:"wheel",dx:0,dy:500});
  text.oninput=controlState;dismiss.onclick=stopPreview;close.onclick=async()=>{
    if(session){await stopPreview();return;}
    try{const result=await api().close_interactive_preview();notice.textContent=result?.error||"Preview closed.";}catch(_){notice.textContent="Preview close could not be confirmed.";}
  };
  panel.addEventListener("close",()=>{if(!panel.open)stopPreview();});panel.addEventListener("focusin",schedule);
  window.addEventListener("focus",schedule);window.addEventListener("blur",stopTimer);
  document.addEventListener("visibilitychange",()=>document.visibilityState==="hidden"?stopTimer():schedule());

  const prior=window.aprilDecorateResponse;
  window.aprilDecorateResponse=(root,message)=>{
    if(prior)prior(root,message);
    let index=0;
    for(const code of root.querySelectorAll("pre code[class]")){
      if(!Array.from(code.classList).some(name=>/^language-(html|htm)$/i.test(name)))continue;
      const block=index++,heading=code.closest(".code-shell")?.querySelector(".code-head");
      if(!heading)continue;
      const button=el("button","interactive-preview-open","Interactive preview");button.dataset.complete=String(message.status==="complete");
      paintButton(button,capabilities().interactive_preview);
      const openPreview=async()=>{
        const account=scope(),chat=current;
        const opened=await action(()=>api().open_interactive_preview(chat,message.id,block));
        if(!opened)return;
        if(account!==scope()||chat!==current){
          if(typeof opened.session_id==="string")api().close_interactive_preview(opened.session_id).catch(()=>{});
          return;
        }
        if(!opened.active||typeof opened.session_id!=="string"||!opened.session_id){notice.textContent="The isolated preview did not start.";return;}
        clearLocal();session={id:opened.session_id,scope:account,chat,sequence:-1};nextFrame=0;
        status.textContent="Loading preview image…";
        const showControls=()=>{stage.focus();controlState();schedule();};
        if(!window.aprilDockDialog?.(panel,stopPreview,showControls)){panel.showModal();showControls();}
      };
      button.onclick=()=>{
        const studio=$("studio");
        // Studio shares the preview worker. Ask before replacing its session.
        if(studio&&!studio.hidden&&window.aprilOpenDock)return window.aprilOpenDock(panel,openPreview);
        return openPreview();
      };
      heading.append(button);
    }
    paint();
  };
  function paint(){
    const account=scope(),preview=capabilities().interactive_preview;
    if(account!==identity){identity=account;clearLocal();notice.textContent="";}
    if(session&&current!==session.chat)stopPreview();
    if(session&&preview?.session&&(preview.session.session_id!==session.id||!preview.session.active)){
      clearLocal();notice.textContent="Preview closed or expired.";
    }
    for(const button of document.querySelectorAll(".interactive-preview-open"))paintButton(button,preview);
    if(!session)notice.textContent=preview?.reason||"The local preview runtime is unavailable.";
    close.disabled=!account||(!session&&!preview?.session?.active);controlState();
  }
  function paintButton(button,preview){
    button.disabled=!scope()||button.dataset.complete!=="true"||!preview?.available||state.busy||localBusy;
    button.title=preview?.available?"Open this block in an isolated local preview":preview?.reason||"The local preview runtime is unavailable.";
  }
  document.addEventListener("april:state",paint);paint();
})();
