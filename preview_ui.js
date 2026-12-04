/* HTML runs only through the native isolated preview service, never this DOM. */
(() => {
  "use strict";
  const prior=window.aprilDecorateResponse;
  window.aprilDecorateResponse=(body,message)=>{
    if(prior)prior(body,message);
    let index=0;
    for(const code of body.querySelectorAll("code.language-html, code.language-htm")){
      const block=index++,head=code.closest(".code-shell")?.querySelector(".code-head");
      if(!head)continue;
      const button=el("button","","Interactive preview");
      button.disabled=message.status!=="complete"||state.busy||localBusy;
      button.title="Open self-contained HTML in a separate offline browser";
      button.onclick=async()=>{
        const scope=capabilities().account_scope,chat=current;
        const opened=await action(()=>api().open_interactive_preview(chat,message.id,block));
        if(scope!==capabilities().account_scope||chat!==current)return;
        if(opened)notice.textContent="Preview opened in a separate offline window. You can interact with it there.";
      };
      head.append(button);
    }
  };
  const section=el("section","section-card"),notice=el("p","caption"),close=el("button","","Close interactive preview");
  notice.id="interactive-preview-status";
  section.append(el("h3","","Interactive HTML previews"),el("p","note","Use Interactive preview beside a completed HTML block to try its controls. Previews use a separate offline window; network resources, saved website data and APRIL account access are disabled."),notice,close);
  $("capabilities-dialog").querySelector(".dialog-body").append(section);
  close.onclick=async()=>{if(await action(()=>api().close_interactive_preview()))notice.textContent="Preview closed.";};
  let identity=null;
  function paint(){
    const scope=state.connected?(capabilities().account_scope||state.email):null;
    if(scope!==identity){identity=scope;notice.textContent="";}
    const preview=capabilities().interactive_preview;
    if(preview&&!preview.session?.active)notice.textContent=preview.reason||"";
    close.disabled=!state.connected||state.busy||localBusy;
  }
  document.addEventListener("april:state",paint);paint();
})();
