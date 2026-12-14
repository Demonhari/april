/* Trusted page-region feedback and a native-selected large workbook importer. */
(() => {
  "use strict";
  const who=()=>state.connected?(capabilities().account_scope||state.email):null;
  const style=el("style");style.textContent=`.artifact-feedback{padding:14px;border:1px solid var(--line);border-radius:10px;margin:12px 0}.artifact-feedback textarea{width:100%;min-height:65px}.artifact-region-stage{position:relative;display:inline-block;max-width:100%;touch-action:none}.artifact-region-stage img{display:block!important;margin:0!important;cursor:crosshair}.artifact-region-box{position:absolute;border:2px solid #2878b5;background:rgba(40,120,181,.12);pointer-events:none;box-sizing:border-box}.artifact-region-list{max-height:180px;overflow:auto}.artifact-region-item{display:flex;align-items:start;gap:12px;margin:9px 0}.artifact-region-item span{flex:1;white-space:pre-wrap;overflow-wrap:anywhere}.csv-preview{max-height:50vh;overflow:auto}.csv-preview table{border-collapse:collapse}.csv-preview td,.csv-preview th{border:1px solid var(--line);padding:7px;text-align:left;max-width:300px;overflow-wrap:anywhere}`;document.head.append(style);
  const reviewDialog=$("artifact-review-dialog"),panel=el("section","artifact-feedback");
  panel.innerHTML='<h3>Request a targeted revision</h3><p class="caption">Comment on a whole page, or drag a rectangle on a rendered page to identify a detail. Preparing feedback adds the reviewed pages to your next message.</p><div class="section-row"><label>Page <select id="artifact-feedback-page"></select></label><button id="artifact-feedback-whole">Whole page</button><span id="artifact-feedback-selection" class="caption"></span></div><label class="stack-field">Comment<textarea id="artifact-feedback-comment" maxlength="1200" placeholder="Describe what should change"></textarea></label><button id="artifact-feedback-add">Add comment</button><div id="artifact-feedback-comments" class="artifact-region-list"></div><label class="stack-field">Revision request<textarea id="artifact-feedback-request" maxlength="7000" placeholder="For example: Make the marked text easier to read and shorten page 3."></textarea></label><button id="artifact-feedback-prepare" class="primary">Use feedback in next message</button><p id="artifact-feedback-status" class="note" role="status"></p>';
  if(reviewDialog)reviewDialog.querySelector(".dialog-body").insertBefore(panel,$("artifact-review-pages"));
  const inspectionPanel=el("details","artifact-feedback");inspectionPanel.id="artifact-export-inspection";
  inspectionPanel.append(el("summary","","Export inspection and layout checks"));
  const inspectionBody=el("div");inspectionBody.id="artifact-export-inspection-body";inspectionPanel.append(inspectionBody);panel.prepend(inspectionPanel);
  let review=null,owner=null,comments=[],draft=null,drag=null,boxes=[],epoch=0;
  const note=value=>{$("artifact-feedback-status").textContent=value;};
  function selection(){
    $("artifact-feedback-selection").textContent=draft?"Selected region on page "+draft.page:"Whole-page comment";
    boxes.forEach(box=>{const show=draft&&Number(box.dataset.page)===draft.page;box.hidden=!show;if(show){box.style.left=(draft.x*100)+"%";box.style.top=(draft.y*100)+"%";box.style.width=(draft.width*100)+"%";box.style.height=(draft.height*100)+"%";}});
  }
  function list(){
    const root=$("artifact-feedback-comments");root.replaceChildren();comments.forEach((row,index)=>{
      const item=el("div","artifact-region-item"),remove=el("button","","Remove");
      item.append(el("span","",(index+1)+". Page "+row.page+("x" in row?" · marked region":" · whole page")+": "+row.comment),remove);
      remove.onclick=()=>{comments.splice(index,1);list();};root.append(item);
    });
  }
  function reset(){++epoch;review=null;owner=null;comments=[];draft=drag=null;boxes=[];list();inspectionBody.replaceChildren();$("artifact-feedback-page").replaceChildren();$("artifact-feedback-comment").value="";$("artifact-feedback-request").value="";note("");selection();}
  function inspect(result){
    inspectionBody.replaceChildren();const audit=result.export_inspection;
    if(audit){
      inspectionBody.append(el("p","caption",audit.note));
      const checks=el("ul");for(const check of audit.checks||[])checks.append(el("li","",check));inspectionBody.append(checks);
      const detail=el("details");detail.append(el("summary","","Actual export inventory"),el("pre","evidence-json",JSON.stringify(audit.inventory,null,2)));inspectionBody.append(detail);
    }
    for(const warning of result.layout_checks||[]){
      const line=el("div","artifact-region-item"),button=el("button","","Add check as comment");
      line.append(el("span","",(warning.location?warning.location+" · ":"")+(warning.page_exact===false?"Locate in rendered pages: ":"Page "+warning.page+": ")+warning.check),button);
      button.onclick=()=>{
        if(!review||review.review_id!==result.review_id||owner!==who()||localBusy||state.busy)return;
        const page=warning.page_exact===false?Number($("artifact-feedback-page").value):warning.page;
        if(!(review.rendered_in_session||[]).includes(page)){note("Render this check's page before commenting on it.");return;}
        if(comments.length>=12||new Set([...comments.map(row=>row.page),page]).size>3){note("Use at most twelve comments across three rendered pages in one request.");return;}
        const comment=("Please inspect this check and correct it if needed: "+(warning.location?warning.location+". ":"")+warning.check).slice(0,1200);
        if(comments.some(row=>row.page===page&&row.comment===comment)){note("This check is already included on that page.");return;}
        comments.push({page,comment});list();note("Added a check to page "+page+". Confirm it against the rendered page before preparing feedback.");
      };
      inspectionBody.append(line);
    }
    if(!audit&&!(result.layout_checks||[]).length)inspectionBody.append(el("p","caption","No automated export inspection is available for this review."));
  }
  function pageControls(result){
    const select=$("artifact-feedback-page");select.replaceChildren();
    for(const number of result.rendered_in_session||[]){const option=el("option","","Page "+number);option.value=String(number);select.append(option);}
    if(result.pages?.length)select.value=String(result.pages[0].number);
    boxes=[];
    [...$("artifact-review-pages").querySelectorAll("figure")].forEach((figure,index)=>{
      const page=result.pages?.[index],picture=figure.querySelector("img");if(!page||!picture)return;
      const stage=el("div","artifact-region-stage"),box=el("div","artifact-region-box");box.dataset.page=String(page.number);box.hidden=true;
      picture.after(stage);stage.append(picture,box);boxes.push(box);picture.draggable=false;
      const point=event=>{const rect=picture.getBoundingClientRect();return [Math.max(0,Math.min(1,(event.clientX-rect.left)/rect.width)),Math.max(0,Math.min(1,(event.clientY-rect.top)/rect.height))];};
      picture.onpointerdown=event=>{if(event.button!==0||localBusy||state.busy)return;event.preventDefault();picture.setPointerCapture(event.pointerId);drag={start:point(event),page:page.number};draft=null;select.value=String(page.number);selection();};
      picture.onpointermove=event=>{if(!drag||drag.page!==page.number)return;const [x,y]=drag.start,[a,b]=point(event);draft={page:page.number,x:Math.min(x,a),y:Math.min(y,b),width:Math.abs(a-x),height:Math.abs(b-y)};selection();};
      picture.onpointerup=event=>{if(!drag)return;drag=null;if(!draft||draft.width<.005||draft.height<.005){draft=null;note("Add a whole-page comment, or drag to select a larger region.");}else note("Region selected. Describe its change and add your comment.");if(picture.hasPointerCapture(event.pointerId))picture.releasePointerCapture(event.pointerId);selection();$("artifact-feedback-comment").focus();};
      picture.onpointercancel=()=>{drag=draft=null;selection();};
    });
  }
  document.addEventListener("april:artifact-review",event=>{
    const result=event.detail;
    if(!result){reset();return;}
    if(!result.review_id||result.chat_id!==current||!who())return;
    if(review?.review_id!==result.review_id||owner!==who()){reset();owner=who();}
    review=result;draft=drag=null;pageControls(result);inspect(result);selection();paint();
  });
  $("artifact-feedback-whole").onclick=()=>{draft=null;selection();};
  $("artifact-feedback-page").onchange=()=>{draft=null;selection();};
  $("artifact-feedback-add").onclick=()=>{
    const comment=$("artifact-feedback-comment").value.trim(),page=Number($("artifact-feedback-page").value);
    if(!review||!page||!comment){note("Choose a rendered page and write its comment.");return;}
    if(comments.length>=12){note("Use at most twelve comments in one request.");return;}
    if(new Set([...comments.map(row=>row.page),page]).size>3){note("Use up to three pages in one request. Send another request for additional pages.");return;}
    comments.push({...(draft?.page===page?draft:{page}),comment});draft=null;$("artifact-feedback-comment").value="";list();selection();note("Comment added.");
  };
  $("artifact-feedback-prepare").onclick=async()=>{
    if(!review||owner!==who()||review.chat_id!==current)return;
    if($("artifact-feedback-comment").value.trim()){note("Add the current comment before preparing feedback.");return;}
    const captured=review,scope=owner,generation=epoch;
    const instruction=$("artifact-feedback-request").value.trim()||"Revise this artifact using my page and region comments. Return the complete revised file and review its layout.";
    const result=await action(()=>api().prepare_artifact_feedback(captured.chat_id,captured.review_id,structuredClone(comments),instruction));
    if(!result||scope!==who()||generation!==epoch||current!==captured.chat_id){if(scope===who())note(uiError||"The revision could not be prepared.");return;}
    const input=$("input");input.value=(input.value.trim()?input.value.trim()+"\n\n":"")+result.prompt;input.dispatchEvent(new Event("input"));reviewDialog.close();input.focus();
  };
  function paint(){
    if(review&&(owner!==who()||review.chat_id!==current))reset();
    const busy=!review||!who()||localBusy||state.busy;
    for(const id of ["artifact-feedback-page","artifact-feedback-whole","artifact-feedback-comment","artifact-feedback-add","artifact-feedback-request","artifact-feedback-prepare"])$(id).disabled=busy;
  }
  document.addEventListener("april:state",paint);paint();
})();

(() => {
  "use strict";
  const who=()=>state.connected?(capabilities().account_scope||state.email):null;
  const entry=el("section","section-card");entry.innerHTML='<h3>Large CSV workbooks</h3><p class="caption">Convert a selected CSV or TSV into an Excel workbook, with up to 100,000 rows, 100 columns and one million cells. The source stays on your Mac.</p><div class="section-row"><label>Delimiter <select id="csv-workbook-delimiter"><option value=",">Comma</option><option value="tab">Tab</option><option value=";">Semicolon</option><option value="|">Pipe</option></select></label><label class="check-label"><input id="csv-workbook-numbers" type="checkbox" checked> Convert ordinary numbers; preserve identifiers</label><button id="csv-workbook-open">Choose CSV or TSV</button></div>';
  $("capabilities-dialog").querySelector(".dialog-body").append(entry);
  const dialog=el("dialog","workspace-dialog");dialog.id="csv-workbook-dialog";
  dialog.innerHTML='<div class="dialog-head"><h2>Review Excel workbook</h2><button id="csv-workbook-close">Close</button></div><div class="dialog-body"><p id="csv-workbook-summary" class="note"></p><p id="csv-workbook-note" class="caption"></p><div id="csv-workbook-preview" class="csv-preview"></div><button id="csv-workbook-save" class="primary">Save this workbook</button><p id="csv-workbook-status" class="note" role="status"></p></div>';
  document.body.append(dialog);let prepared=null,scope=null,chat=null,epoch=0;
  $("csv-workbook-close").onclick=()=>dialog.close();
  $("csv-workbook-open").onclick=async()=>{
    const request=++epoch,owner=who(),selected=current,delimiter=$("csv-workbook-delimiter").value;
    const result=await action(()=>api().prepare_csv_workbook(selected,delimiter==="tab"?"\t":delimiter,$("csv-workbook-numbers").checked));
    if(!result||request!==epoch||owner!==who()||selected!==current)return;
    prepared=result;scope=owner;chat=selected;
    $("csv-workbook-summary").textContent=result.source_name+" · "+result.rows.toLocaleString()+" rows × "+result.columns+" columns · "+result.numeric_cells.toLocaleString()+" numeric cells. Workbook fingerprint "+result.sha256.slice(0,12)+".";
    $("csv-workbook-note").textContent=result.note+" Showing the first "+result.preview.length+" rows. The saved workbook contains every validated row.";
    const table=el("table"),body=el("tbody");
    result.preview.forEach((row,index)=>{const tr=el("tr");row.forEach(value=>tr.append(el(index?"td":"th","",String(value??""))));body.append(tr);});table.append(body);$("csv-workbook-preview").replaceChildren(table);$("csv-workbook-status").textContent="";dialog.showModal();paint();
  };
  $("csv-workbook-save").onclick=async()=>{
    if(!prepared||scope!==who()||chat!==current)return;
    const id=prepared.workbook_id,owner=scope;const result=await action(()=>api().save_csv_workbook(chat,id));
    if(result&&owner===who()&&prepared?.workbook_id===id)$("csv-workbook-status").textContent="Workbook saved.";
  };
  dialog.addEventListener("close",()=>{++epoch;prepared=null;scope=chat=null;$("csv-workbook-preview").replaceChildren();});
  function paint(){
    const busy=!state.connected||!current||localBusy||state.busy;
    for(const id of ["csv-workbook-delimiter","csv-workbook-numbers","csv-workbook-open"])$(id).disabled=busy;
    $("csv-workbook-save").disabled=busy||!prepared;
    if(dialog.open&&(scope!==who()||chat!==current))dialog.close();
  }
  document.addEventListener("april:state",paint);paint();
})();

/* The existing document editor owns revisions. The article editor holds a local copy until accepted. */
(() => {
  "use strict";
  const body=$("document-body");
  if(!body)return;
  const start=el("button","","Edit LaTeX");start.id="latex-open";
  $("document-export").before(start);
  const dialog=el("dialog","workspace-dialog");dialog.id="latex-article";
  dialog.innerHTML=`<div class="dialog-head"><h2>LaTeX article</h2><button id="latex-close">Cancel</button></div>
    <div class="dialog-body">
      <p class="caption">Local article subset. Use title, author, sections, bold, italic and basic math. Keep headings and display equations on separate lines. Fractions render inline. Packages, macros and file access are disabled.</p>
      <div class="document-preview-grid show-preview">
        <textarea id="latex-source" aria-label="LaTeX source" spellcheck="false" maxlength="32000" rows="22"></textarea>
        <div class="document-rendered"><img id="latex-picture" alt="PDF page preview" hidden></div>
      </div>
      <div class="section-row"><button id="latex-back">Previous</button><span id="latex-page"></span><button id="latex-next">Next</button></div>
      <p id="latex-status" role="status"></p>
      <div class="dialog-actions"><button id="latex-tex">Save .tex</button><button id="latex-pdf">Save PDF</button><button id="latex-use" class="primary">Use source in document</button></div>
    </div>`;
  const css=el("style");
  css.textContent="#latex-article{width:min(1120px,96vw)}#latex-source{width:100%;font:14px/1.5 ui-monospace,monospace;resize:vertical}#latex-picture{width:100%}";
  document.head.append(css);document.body.append(dialog);
  const sample=String.raw`\documentclass{article}
\title{A short article}
\author{Author}
\begin{document}
\maketitle
\section{Introduction}
Write here. Use \textbf{bold}, \emph{emphasis} or inline math like $x^2$.

\[ a^2 + b^2 = c^2 \]
\end{document}`;
  const source=$("latex-source"),picture=$("latex-picture"),note=$("latex-status");
  const scope=()=>state.connected?[who(),current,editor?.id,editor?.revision]:[];
  const who=()=>capabilities().account_scope||state.email;
  let owner=null,original="",generation=0,timer=null,page=1;
  const active=()=>dialog.open&&owner===JSON.stringify(scope())&&original===body.value;
  function invalidate(){
    clearTimeout(timer);++generation;
    picture.hidden=true;picture.removeAttribute("src");
    $("latex-page").textContent="";
    for(const id of ["latex-back","latex-next","latex-pdf","latex-tex"])$(id).disabled=true;
  }
  async function preview(target=1){
    invalidate();
    const id=generation;
    note.textContent="Preparing PDF…";
    try{
      const result=await api().latex_preview(source.value,target);
      if(id!==generation||!active())return;
      if(!result?.value){note.textContent=result?.error||"The preview is unavailable.";return;}
      const value=result.value;
      picture.src=value.image;picture.hidden=false;
      page=value.page;
      $("latex-page").textContent="Page "+page+" of "+value.count;
      $("latex-back").disabled=page===1;
      $("latex-next").disabled=page===value.count;
      $("latex-pdf").disabled=$("latex-tex").disabled=false;
      note.textContent="Preview ready. Use the source in your document to keep a revision.";
    }catch{
      if(id===generation&&active())note.textContent="The preview is unavailable.";
    }
  }
  start.onclick=()=>{
    if(!state.connected)return;
    owner=JSON.stringify(scope());original=body.value;source.value=original||sample;
    dialog.showModal();preview();
  };
  source.oninput=()=>{invalidate();note.textContent="Editing…";timer=setTimeout(()=>preview(),550);};
  $("latex-next").onclick=()=>preview(page+1);
  $("latex-back").onclick=()=>preview(page-1);
  $("latex-close").onclick=()=>dialog.close();
  dialog.onclose=()=>{invalidate();owner=null;source.value=original=note.textContent="";};
  $("latex-use").onclick=()=>{
    if(!active())return;
    body.value=source.value;body.dispatchEvent(new Event("input"));dialog.close();
  };
  for(const fmt of ["pdf","tex"]){
    $("latex-"+fmt).onclick=async()=>{
      if(!active()||localBusy||state.busy)return;
      const id=generation;
      const result=await action(()=>api().latex_export(source.value,fmt));
      if(active()&&generation===id)note.textContent=result?"Article saved.":uiError||"Save cancelled.";
    };
  }
  document.addEventListener("april:state",()=>{
    start.disabled=!state.connected||localBusy||state.busy;
    if(dialog.open&&!active())dialog.close();
  });
})();
