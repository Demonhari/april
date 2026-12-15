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
      const button=el("button","artifact-render","Preview exported layout");button.aprilEligible=()=>message.status==="complete";button.disabled=localBusy||state.busy||!button.aprilEligible();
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

/* The canvas is a preview only. Native code validates geometry and creates masks. */
(() => {
  "use strict";
  const style=el("style");style.textContent=`#image-editor-dialog{width:min(1060px,96vw)}.image-editor-toolbar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:12px 0}.image-editor-toolbar label{display:flex;gap:6px;align-items:center}.image-editor-toolbar input{width:80px}.image-editor-stage{max-height:58vh;overflow:auto;background:#e7e7e7;border-radius:10px;border:1px solid var(--line)}#image-edit-canvas{display:block;width:100%;height:auto;touch-action:none;cursor:crosshair}.image-edit-comment{display:flex;gap:8px;margin-top:10px}.image-edit-comment textarea{min-height:60px;flex:1}.image-edit-regions{max-height:150px;overflow:auto}.image-edit-region{display:flex;gap:8px;align-items:center;margin:8px 0}.image-edit-region span{flex:1;white-space:pre-wrap;overflow-wrap:anywhere}`;document.head.append(style);
  const entry=el("section","section-card");entry.innerHTML='<h3>Visual image editing</h3><p class="caption">Click or drag a region to comment, paint an edit area, or draw a sketch. Your marks become a native PNG mask or image reference when you send the next message. A separate API billing review appears before generation.</p><div class="dialog-actions"><button id="image-edit-file">Edit a selected image</button><button id="image-new-sketch">Draw a reference sketch</button></div>';
  $("capabilities-dialog").querySelector(".dialog-body").append(entry);
  const dialog=el("dialog","workspace-dialog");dialog.id="image-editor-dialog";
  dialog.innerHTML='<div class="dialog-head"><h2>Image regions and sketch</h2><button id="image-editor-close">Close</button></div><div class="dialog-body"><p id="image-editor-status" class="note" role="status"></p><div class="image-editor-toolbar"><label>Mark type<select id="image-edit-mode"><option value="comment">Region comment</option><option value="mask">Paint edit area</option><option value="sketch">Sketch reference</option></select></label><label>Brush size<input id="image-edit-brush" type="range" min="2" max="120" value="24"></label><label>Sketch color<input id="image-edit-color" type="color" value="#e24545"></label><button id="image-edit-undo">Undo mark</button><button id="image-edit-clear">Clear marks</button></div><div class="image-editor-stage"><canvas id="image-edit-canvas" aria-label="Image preview. Click or drag to select a region; use paint or sketch mode to draw."></canvas></div><div class="image-edit-comment"><textarea id="image-edit-comment-text" maxlength="1200" placeholder="Select a region above, then describe its change" aria-label="Region comment"></textarea><button id="image-edit-add-comment">Add region comment</button></div><div id="image-edit-regions" class="image-edit-regions"></div><label class="stack-field">Overall request<textarea id="image-edit-request" maxlength="7000" placeholder="For example: Make the selected plant pot terracotta and keep the rest of the scene."></textarea></label><p class="caption">Colored overlays preview your marks. The provider receives the original pixels, a matching transparent mask, and your comments. An edit may extend beyond the marked area.</p><button id="image-edit-prepare" class="primary">Use edit in next message</button></div>';
  document.body.append(dialog);
  let source=null,scope=null,chat=null,epoch=0,image=null,draft=null,drag=null,marks={annotations:[],mask:[],sketch:[]},history=[];
  const account=()=>state.connected?(capabilities().account_scope||state.email):null;
  const canvas=$("image-edit-canvas"),context=canvas.getContext("2d");
  const mode=()=>$("image-edit-mode").value;
  const note=text=>{$("image-editor-status").textContent=text;};
  const point=event=>{const rect=canvas.getBoundingClientRect();return [Math.max(0,Math.min(1,(event.clientX-rect.left)/rect.width)),Math.max(0,Math.min(1,(event.clientY-rect.top)/rect.height))];};
  function stroke(row,color){context.strokeStyle=color;context.fillStyle=color;context.lineWidth=row.width*Math.min(canvas.width,canvas.height);context.lineCap="round";context.lineJoin="round";context.beginPath();row.points.forEach(([x,y],i)=>i?context.lineTo(x*canvas.width,y*canvas.height):context.moveTo(x*canvas.width,y*canvas.height));context.stroke();if(row.points.length===1){context.beginPath();context.arc(row.points[0][0]*canvas.width,row.points[0][1]*canvas.height,context.lineWidth/2,0,Math.PI*2);context.fill();}}
  function rectangle(row,number){context.fillStyle="rgba(40,122,238,.15)";context.strokeStyle="#287aee";context.lineWidth=Math.max(2,canvas.width/500);context.fillRect(row.x*canvas.width,row.y*canvas.height,row.width*canvas.width,row.height*canvas.height);context.strokeRect(row.x*canvas.width,row.y*canvas.height,row.width*canvas.width,row.height*canvas.height);if(number){context.fillStyle="#174ea6";context.font=`bold ${Math.max(14,canvas.width/45)}px sans-serif`;context.fillText(String(number),row.x*canvas.width+6,row.y*canvas.height+Math.max(20,canvas.width/40));}}
  function draw(){if(!image)return;context.clearRect(0,0,canvas.width,canvas.height);context.drawImage(image,0,0,canvas.width,canvas.height);for(const row of marks.sketch)stroke(row,row.color);for(const row of marks.mask)stroke(row,"rgba(222,65,150,.48)");marks.annotations.forEach((row,i)=>rectangle(row,i+1));if(draft)rectangle(draft);if(drag?.kind!=="comment"&&drag?.row)stroke(drag.row,drag.kind==="mask"?"rgba(222,65,150,.48)":drag.row.color);}
  function regions(){const root=$("image-edit-regions");root.replaceChildren();marks.annotations.forEach((row,index)=>{const item=el("div","image-edit-region"),remove=el("button","","Remove");item.append(el("span","","Region "+(index+1)+": "+row.text),remove);remove.onclick=()=>{marks.annotations.splice(index,1);history=[];regions();draw();};root.append(item);});}
  async function open(imageId=null,blank=false){
    const request=++epoch,owner=account(),selected=current;if(!owner||!selected)return;
    const result=await action(()=>api().open_image_editor(selected,imageId,blank));
    if(!result||request!==epoch||account()!==owner||current!==selected)return;
    if(typeof result.data_url!=="string"||result.data_url.length>12000000||!/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(result.data_url)||!Number.isInteger(result.width)||!Number.isInteger(result.height)||result.width<1||result.height<1||result.width>2048||result.height>2048){uiError="The native image preview was invalid.";paintControls();return;}
    source=result;scope=owner;chat=selected;marks={annotations:[],mask:[],sketch:[]};history=[];draft=drag=null;
    canvas.width=result.width;canvas.height=result.height;$("image-edit-mode").value=blank?"sketch":"comment";$("image-edit-comment-text").value="";$("image-edit-request").value="";regions();
    image=new Image();image.onload=()=>{if(request===epoch)draw();};image.src=result.data_url;
    note(blank?"Draw a sketch, then describe the image you want.":"Click a detail or drag a rectangle, then add a region comment. Pink brush marks select edit areas.");dialog.showModal();paint();
  }
  $("image-edit-file").onclick=()=>open();$("image-new-sketch").onclick=()=>open(null,true);$("image-editor-close").onclick=()=>dialog.close();
  canvas.onpointerdown=event=>{if(!source||event.button!==0||localBusy||state.busy)return;event.preventDefault();canvas.setPointerCapture(event.pointerId);const p=point(event),kind=mode();if(kind==="comment"){drag={kind,start:p};draft=null;}else{if(marks.mask.length+marks.sketch.length>=80){note("Use at most 80 brush strokes.");return;}drag={kind,row:{points:[p],width:Number($("image-edit-brush").value)/1000,...(kind==="sketch"?{color:$("image-edit-color").value}:{})}};}draw();};
  canvas.onpointermove=event=>{if(!drag)return;const p=point(event);if(drag.kind==="comment"){const [x,y]=drag.start;draft={x:Math.min(x,p[0]),y:Math.min(y,p[1]),width:Math.abs(x-p[0]),height:Math.abs(y-p[1])};}else{const points=drag.row.points,last=points[points.length-1];if(points.length<1200&&Math.hypot(p[0]-last[0],p[1]-last[1])>.0015)points.push(p);}draw();};
  canvas.onpointerup=event=>{if(!drag)return;const currentDrag=drag;drag=null;if(currentDrag.kind==="comment"){if(!draft||draft.width<.006||draft.height<.006){const [x,y]=point(event);draft={x:Math.max(0,Math.min(.92,x-.04)),y:Math.max(0,Math.min(.92,y-.04)),width:.08,height:.08};}$("image-edit-comment-text").focus();note("Write the change for the selected blue region, then add its comment.");}else{const total=[...marks.mask,...marks.sketch,currentDrag.row].reduce((n,row)=>n+row.points.length,0);if(total>6000)note("The drawing limit is 6,000 points. Undo or simplify a stroke.");else{marks[currentDrag.kind].push(currentDrag.row);history.push(currentDrag.kind);}}if(canvas.hasPointerCapture(event.pointerId))canvas.releasePointerCapture(event.pointerId);draw();};
  canvas.onpointercancel=()=>{drag=null;draw();};
  $("image-edit-add-comment").onclick=()=>{const text=$("image-edit-comment-text").value.trim();if(!draft||!text){note("Select a region and enter its comment first.");return;}if(marks.annotations.length>=24){note("Use at most 24 region comments.");return;}marks.annotations.push({...draft,text});history.push("annotations");draft=null;$("image-edit-comment-text").value="";regions();draw();note("Comment added. Select another region, paint an edit area, or prepare the message.");};
  $("image-edit-undo").onclick=()=>{const kind=history.pop();if(kind)marks[kind].pop();draft=drag=null;regions();draw();};
  $("image-edit-clear").onclick=()=>{marks={annotations:[],mask:[],sketch:[]};history=[];draft=drag=null;regions();draw();};
  $("image-edit-prepare").onclick=async()=>{
    if(!source||scope!==account()||chat!==current)return;
    if(draft&&$("image-edit-comment-text").value.trim()){note("Add your current region comment before preparing the message.");return;}
    const owner=scope,selected=chat,request=epoch,text=$("image-edit-request").value.trim()||(source.blank?"Create an image using my attached sketch and the prepared visual edit.":"Apply my prepared image edit, including the region comments and painted edit areas.");
    const result=await action(()=>api().prepare_image_edit(selected,source.id,structuredClone(marks)));
    if(!result||request!==epoch||owner!==account()||selected!==current){if(owner===account())note(uiError||"The edit could not be prepared.");return;}
    const input=$("input");input.value=(input.value.trim()?input.value.trim()+"\n\n":"")+text;input.dispatchEvent(new Event("input"));if(capabilities().images)$("tool-images").checked=true;paintTurnOptions();dialog.close();$("capabilities-dialog").close();input.focus();
  };
  dialog.addEventListener("close",()=>{++epoch;source=image=draft=drag=null;marks={annotations:[],mask:[],sketch:[]};history=[];context.clearRect(0,0,canvas.width,canvas.height);regions();});
  function paint(){
    const busy=localBusy||state.busy||!state.connected||!current||state.temporary;
    if(dialog.open&&(scope!==account()||chat!==current))dialog.close();
    $("image-edit-file").disabled=$("image-new-sketch").disabled=busy;$("image-edit-prepare").disabled=busy||!source;
    const rows=capabilities().generated_images||[];
    [...document.querySelectorAll("#generated-images .image-card")].forEach((card,index)=>{const row=rows[index];if(!row)return;let button=card.querySelector(".image-edit");if(!button){button=el("button","image-edit","Edit regions");card.append(button);}button.disabled=busy;button.onclick=()=>open(row.id);});
  }
  document.addEventListener("april:state",paint);paint();
})();
