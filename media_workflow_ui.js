/* Trusted image iteration, actual file previews and explicit profile transfers. */
(() => {
  "use strict";
  const style=el("style");
  style.textContent=`.rendered-page{margin:18px 0;padding:12px;border:1px solid var(--line);border-radius:10px}.rendered-page img{display:block;max-width:100%;max-height:70vh;margin:10px auto;object-fit:contain}.rendered-page label{display:flex;gap:8px;align-items:center}.rendered-page input{width:auto}.profile-content{white-space:pre-wrap;overflow-wrap:anywhere;max-height:55vh;overflow:auto}.media-settings-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}.media-settings-grid label{display:flex;flex-direction:column;gap:6px}@media(max-width:600px){.media-settings-grid{grid-template-columns:1fr}}`;
  document.head.append(style);
  const dialogNode=(id,title)=>{
    const node=el("dialog","workspace-dialog");node.id=id;
    const head=el("div","dialog-head"),close=el("button","","Close");close.onclick=()=>node.close();
    head.append(el("h2","",title),close);const body=el("div","dialog-body");node.append(head,body);document.body.append(node);return {node,body};
  };
  const imageSection=el("section","section-card");
  imageSection.innerHTML=`<h3>Image defaults</h3><p class="caption">Reuse saved images directly in follow-up requests. Each new image or edit shows its settings and separate API billing before you approve it.</p><div class="media-settings-grid"><label>Shape<select id="media-size"><option value="1024x1024">Square · 1024 × 1024</option><option value="1536x1024">Landscape · 1536 × 1024</option><option value="1024x1536">Portrait · 1024 × 1536</option></select></label><label>Quality<select id="media-quality"><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option><option value="auto">Automatic</option></select></label><label>Background<select id="media-background"><option value="auto">Automatic</option><option value="opaque">Opaque</option><option value="transparent">Transparent</option></select></label></div><div class="dialog-actions"><button id="media-settings-save">Save image defaults</button><span id="media-settings-status" class="caption" role="status"></span></div><p id="media-renderer-status" class="caption"></p>`;
  $("capabilities-dialog").querySelector(".dialog-body").append(imageSection);
  let identity=null,generation=0,settingsDirty=false,layout=null,layoutRequest=null,profile=null;
  const who=()=>state.connected?(capabilities().account_scope||state.email):null;
  for(const id of ["media-size","media-quality","media-background"])$(id).onchange=()=>{settingsDirty=true;$("media-settings-status").textContent="Unsaved image defaults";};
  $("media-settings-save").onclick=async()=>{
    const scope=who(),value={size:$("media-size").value,quality:$("media-quality").value,background:$("media-background").value};
    const result=await action(()=>api().save_image_preferences(value));
    if(scope!==who())return;
    if(result){settingsDirty=false;$("media-settings-status").textContent="Image defaults saved";paint();}
  };

  const rendered=dialogNode("rendered-export-dialog","Rendered file preview");
  const renderedNote=el("p","note"),pageInput=el("input"),refresh=el("button","","Show pages"),attach=el("button","primary","Use selected pages in a message"),pagesRoot=el("div");
  pageInput.placeholder="For example: 1, 2, 3";pageInput.setAttribute("aria-label","Page numbers to render");pageInput.maxLength=80;
  const controls=el("div","section-row");controls.append(pageInput,refresh,attach);rendered.body.append(renderedNote,controls,pagesRoot);
  async function showLayout(spec,messageId=null,selectedPages=null){
    const request=++generation,scope=who(),chat=current;
    layout=null;layoutRequest={spec,messageId,chat,scope};pagesRoot.replaceChildren();renderedNote.textContent="Rendering the exported file locally…";attach.disabled=true;
    rendered.node.showModal();
    const result=await action(()=>api().preview_exported_artifact(spec,chat,messageId,selectedPages));
    if(request!==generation||scope!==who()||chat!==current)return;
    if(!result){renderedNote.textContent=uiError||"A rendered preview is unavailable. You can still preview the contents or save the file.";return;}
    layout=result;renderedNote.textContent=result.note+" Showing "+result.pages.length+" of "+result.page_count+" pages.";
    pageInput.value=result.pages.map(page=>page.number).join(", ");
    for(const page of result.pages){
      if(typeof page.data_url!=="string"||!/^data:image\/jpeg;base64,[A-Za-z0-9+/=]+$/.test(page.data_url))continue;
      const figure=el("figure","rendered-page"),label=el("label"),check=el("input"),image=el("img");
      check.type="checkbox";check.dataset.page=String(page.number);check.checked=pagesRoot.children.length<5;
      label.append(check,document.createTextNode("Page "+page.number));image.src=page.data_url;image.alt="Rendered page "+page.number+" of "+result.title;
      figure.append(label,image);pagesRoot.append(figure);
    }
    attach.disabled=false;
  }
  refresh.onclick=()=>{
    if(!layoutRequest||layoutRequest.scope!==who()||layoutRequest.chat!==current)return;
    const pages=pageInput.value.split(",").map(value=>Number(value.trim()));
    if(!pages.length||pages.length>8||pages.some(page=>!Number.isInteger(page)||page<1)||new Set(pages).size!==pages.length){renderedNote.textContent="Enter up to eight different page numbers.";return;}
    showLayout(layoutRequest.spec,layoutRequest.messageId,pages);
  };
  attach.onclick=async()=>{
    if(!layout||!layoutRequest||layoutRequest.scope!==who()||layoutRequest.chat!==current)return;
    const pages=[...pagesRoot.querySelectorAll("input:checked")].map(input=>Number(input.dataset.page));
    const scope=who(),id=layout.id;
    const result=await action(()=>api().attach_artifact_preview(id,pages));
    if(result&&scope===who()){
      const input=$("input");if(!input.value.trim())input.value="Inspect these rendered pages for clipping, layout, readability and mistakes. Explain any changes needed.";
      input.dispatchEvent(new Event("input"));rendered.node.close();input.focus();
    }
  };
  const priorDecorator=window.aprilDecorateResponse;
  window.aprilDecorateResponse=(body,message)=>{
    if(priorDecorator)priorDecorator(body,message);
    for(const save of body.querySelectorAll(".artifact-save")){
      let spec;try{spec=JSON.parse(save.dataset.spec);}catch(_){continue;}
      if(!["pdf","docx","xlsx","pptx"].includes(spec.format))continue;
      const button=el("button","artifact-render","Preview exported layout");button.disabled=message.status!=="complete"||localBusy||state.busy;
      button.onclick=()=>showLayout(spec,message.id);save.after(button);
    }
  };
  rendered.node.addEventListener("close",()=>{++generation;pagesRoot.replaceChildren();layout=null;layoutRequest=null;});

  const profileSection=el("section","section-card");
  profileSection.innerHTML=`<h3>Account profile backup</h3><p class="caption">Transfer custom instructions, approved memories, appearance and reusable skills between your Macs with an encrypted backup. Existing conflicts are preserved for review. Provider connections and permissions stay on each Mac.</p><div class="dialog-actions"><button id="profile-export">Export encrypted profile</button><button id="profile-import">Review profile backup</button><button id="profile-conflicts">Review retained conflicts</button></div><p id="profile-transfer-status" class="note" role="status"></p>`;
  $("project-sharing-dialog").querySelector(".dialog-body").append(profileSection);
  const profileDialog=dialogNode("profile-review-dialog","Review account profile"),profileNote=el("p","note"),profileContent=el("div","profile-content"),apply=el("button","primary","Merge reviewed profile");
  profileDialog.body.append(profileNote,profileContent,apply);
  function profileText(title,text){const section=el("section","section-card");section.append(el("h3","",title),el("p","",text));profileContent.append(section);}
  $("profile-export").onclick=async()=>{const scope=who();if(await action(()=>api().export_account_profile())&&scope===who())$("profile-transfer-status").textContent="Encrypted account profile saved.";};
  $("profile-import").onclick=async()=>{
    const scope=who(),result=await action(()=>api().review_account_profile());if(!result||scope!==who())return;
    profile={id:result.id,scope};profileContent.replaceChildren();profileNote.textContent=result.note;apply.hidden=false;
    profileText("Custom instructions",result.content.preferences.instructions||"None");profileText("Memory notes",result.content.preferences.memory||"None");profileText("Appearance",result.content.preferences.theme);
    for(const memory of result.content.memories)profileText("Memory · "+memory.key,memory.content);
    for(const skill of result.content.skills)profileText("Skill · "+skill.title,skill.description+"\n\n"+skill.instructions);
    profileDialog.node.showModal();
  };
  apply.onclick=async()=>{
    if(!profile||profile.scope!==who())return;
    const scope=who(),id=profile.id;profile=null;
    const result=await action(()=>api().apply_account_profile(id));if(!result||scope!==who())return;
    $("profile-transfer-status").textContent="Profile merged: "+result.memories_added+" memories, "+result.skills_added+" skills; "+result.memories_pending+" memories await review and "+result.conflicts+" preferences were retained as conflicts.";
    profileDialog.node.close();
  };
  $("profile-conflicts").onclick=async()=>{
    const scope=who(),rows=await action(()=>api().profile_import_conflicts());if(!Array.isArray(rows)||scope!==who())return;
    profile=null;profileContent.replaceChildren();profileNote.textContent=rows.length?"Your current settings were preserved. Review these incoming values and edit Personalization if you want to use them.":"No retained preference conflicts.";apply.hidden=true;
    for(const row of rows)profileText(row.title,"Current value:\n"+row.current+"\n\nIncoming value:\n"+row.incoming);
    profileDialog.node.showModal();
  };
  profileDialog.node.addEventListener("close",()=>{profile=null;profileContent.replaceChildren();});

  function paint(){
    const scope=who(),cap=capabilities(),busy=localBusy||state.busy||!state.connected;
    if(scope!==identity){identity=scope;++generation;settingsDirty=false;layout=profile=layoutRequest=null;pagesRoot.replaceChildren();profileContent.replaceChildren();$("profile-transfer-status").textContent="";$("media-settings-status").textContent="";if(rendered.node.open)rendered.node.close();if(profileDialog.node.open)profileDialog.node.close();}
    if(!settingsDirty&&cap.image_preferences){$("media-size").value=cap.image_preferences.size;$("media-quality").value=cap.image_preferences.quality;$("media-background").value=cap.image_preferences.background;}
    for(const id of ["media-size","media-quality","media-background","media-settings-save","profile-export","profile-import","profile-conflicts"])$(id).disabled=busy;
    $("media-renderer-status").textContent=cap.artifact_rendering?"Actual layout previews: "+(cap.artifact_rendering.pdf?"PDF ready":"PDF renderer unavailable")+"; "+(cap.artifact_rendering.office?"Office renderer installed":"Office previews need LibreOffice")+".":"";
    apply.disabled=busy||!profile;attach.disabled=busy||!layout;refresh.disabled=busy||!layoutRequest;
    const images=cap.generated_images||[];
    [...document.querySelectorAll("#generated-images .image-card")].forEach((card,index)=>{
      const image=images[index];if(!image)return;let button=card.querySelector(".image-reuse");
      if(!button){button=el("button","image-reuse","Use in next message");card.append(button);}
      button.disabled=busy;button.onclick=async()=>{const account=who(),chat=current;const result=await action(()=>api().attach_generated_image(chat,image.id));if(result&&account===who()&&chat===current)$("input").focus();};
    });
  }
  document.addEventListener("april:state",paint);paint();
})();
