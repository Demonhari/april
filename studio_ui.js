/* Preview pixels only. The document runs in the separate offline container. */
(() => {
  "use strict";
  const trigger=el("button","","GitHub studio");
  trigger.id="studio-open";document.querySelector(".workspace-nav").append(trigger);
  const css=el("style");
  css.textContent="#studio{width:clamp(410px,46vw,1000px);flex:none;box-sizing:border-box;height:100vh;overflow:auto;background:var(--bg);border-left:1px solid var(--line);padding:18px}#studio input,#studio select{min-width:0;width:100%;box-sizing:border-box}#studio img{width:100%;border:1px solid var(--line);cursor:crosshair;box-sizing:border-box}#studio .section-row{flex-wrap:wrap}#studio pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}#studio .diff-line{width:100%;text-align:left;font:12px monospace;white-space:pre-wrap;overflow-wrap:anywhere;padding:3px}#studio .addition{background:#24945721}#studio .removal{background:#c33b3520}#studio summary{cursor:pointer;overflow-wrap:anywhere;padding:8px 0}@media(max-width:1080px){#studio{position:fixed;right:0;top:0;z-index:20;width:min(94vw,600px);box-shadow:-8px 0 30px #0002}}";
  css.textContent+=".composer #composer-recording{width:auto;border-radius:10px;font-size:12px;padding:0 6px}.composer textarea{min-width:0}#studio .stack-field,#studio .field-grid{margin:10px 0}#studio hr{border:0;border-top:1px solid var(--line);margin:22px 0}#studio .diff-line{border-radius:2px}#studio .section-row{gap:6px}#studio button[aria-pressed=true]{background:var(--btn);color:var(--bg)}#studio input,#studio select{margin-top:4px}body:has(#studio:not([hidden])) .composer{flex-wrap:wrap}body:has(#studio:not([hidden])) .composer textarea{order:-1;flex:0 0 100%;width:100%;box-sizing:border-box}body:has(#studio:not([hidden])) #voice-open{margin-left:auto}";
  document.head.append(css);
  const panel=el("section");panel.id="studio";panel.hidden=true;panel.setAttribute("aria-label","Repository workspace");
  panel.innerHTML='<div class="section-row"><h2 class="grow">GitHub studio</h2><button id="studio-close">Close</button></div>'+
    '<label class="stack-field">Repository<input id="studio-repo" placeholder="owner/project" maxlength="201"></label>'+
    '<div class="field-grid"><label>Branch<input id="studio-branch" value="main"></label><label>Project folder<input id="studio-root" placeholder="Optional, e.g. web"></label></div>'+
    '<label>Website source<select id="studio-build"><option value="">Static index.html</option><option value="dist">npm run build → dist</option><option value="build">npm run build → build</option><option value="out">npm run build → out</option></select></label>'+
    '<label>Preview width<select id="studio-width"><option value="desktop">Desktop · 1100 px</option><option value="tablet">Tablet · 768 px</option><option value="phone">Phone · 390 px</option></select></label>'+
    '<label><input type="checkbox" id="studio-backend"> Run april_api.py in a separate offline container</label><label><input type="checkbox" id="studio-keep"> Save API and SQLite data for this revision on this Mac</label><button id="studio-forget">Clear this chat’s saved API data</button>'+
    '<p class="caption">Loads a verified copy of the latest commit. Preview requires the isolated container. Builds require Local work and a compatible toolchain.</p>'+
    '<div class="section-row"><button id="studio-run" class="primary">Preview latest commit</button><button id="studio-local">Watch local build</button><button id="studio-stop" hidden>Cancel</button></div>'+
    '<details><summary>Developer tools</summary><button id="dev-report">Inspect preview</button><p class="caption">For an already running development server, enable localhost in Browser. Open its URL and interact with the page, then refresh measurements.</p>'+
    '<input id="dev-url" placeholder="http://localhost:5173"><button id="dev-open">Open local app</button><button id="dev-refresh">Inspect local tab</button><pre id="dev-output" style="white-space:pre-wrap"></pre></details>'+
    '<p id="studio-note" class="caption" role="status"></p><div id="studio-screen" hidden><div id="studio-revision" class="caption"></div><img alt="Offline website preview" id="studio-image">'+
    '<div class="section-row"><button id="studio-annotate" aria-pressed="false">Comment on a point</button><button id="studio-record">Record demo</button><button id="studio-up">Scroll up</button><button id="studio-down">Scroll down</button></div>'+
    '<details id="studio-design"><summary>Design and annotate</summary><p class="caption">Select an element, adjust its appearance and send the CSS to chat. Edits last until the preview reloads. To mark a region, drag across the preview.</p>'+
    '<div class="section-row"><button id="design-select" aria-pressed="false">Select element</button><button id="design-undo">Undo style</button></div><p id="design-target" class="caption" style="overflow-wrap:anywhere"></p>'+
    '<label>Property<select id="design-prop"><option>color</option><option>background-color</option><option>font-size</option><option>padding</option><option>gap</option><option>border-radius</option></select></label>'+
    '<div class="section-row"><input id="design-color" aria-label="Color" type="color" value="#176859"><input id="design-pixels" aria-label="Pixels" type="number" min="0" max="200" value="18" hidden><button id="design-apply">Apply to preview</button></div>'+
    '<textarea id="design-css" aria-label="Reviewed CSS" readonly></textarea><button id="design-send">Add CSS to message</button></details>'+
    '<label>Text for focused field<input id="studio-text" maxlength="2000"></label><button id="studio-type">Insert text</button></div>'+
    '<hr><h3>Pull requests</h3><div class="section-row"><button id="studio-open-prs">Repository</button><button id="studio-review">Requested from me</button><button id="studio-mine">Authored by me</button></div>'+
    '<div class="section-row"><button id="studio-team">Team requests</button><button id="studio-pins">Pinned</button><button id="studio-gitlab">GitLab requests</button></div>'+
    '<div class="section-row"><select id="studio-watch-hours" aria-label="Repository watch duration"><option value="1">1 hour</option><option value="8">8 hours</option><option value="24">24 hours</option></select><button id="studio-auto">Watch repository</button><button id="studio-end-auto">Stop reviews</button></div>'+
    '<p class="caption">First 50 results. Open a request to check for merge markers, focused tests and formatting issues. Select a right-side line for a reviewed comment.</p><div id="studio-prs"></div>';
  $("main").after(panel);
  const note=$("studio-note"), image=$("studio-image"), prs=$("studio-prs");
  let seq=0, scope="", active=null, running=false, recording=false, refresh=false;
  window.aprilStudioBusy=()=>!panel.hidden&&(running||!!active||recording||!!$("studio-text").value.trim());
  const feedback=(on)=>{$("studio-annotate").setAttribute("aria-pressed",String(on));image.style.cursor=on?"crosshair":"pointer";};
  let picking=false, selected=0, drag=null, dragged=false;
  const design=$("studio-design"), prop=$("design-prop"), rules=$("design-css");
  function pick(on){
    picking=on; feedback(false); $("design-select").setAttribute("aria-pressed",String(on));
    image.style.cursor=on?"crosshair":"pointer";
  }
  function clearDesign(){pick(false);selected=0;rules.value=$("design-target").textContent="";drag=null;dragged=false;}
  async function edit(control){
    const a=active;if(!a)return;
    const r=await api().preview_input(a.session_id,control);
    if(a!==active)return;
    if(!r.value?.selector){note.textContent=r.error||"Select a page element first.";return;}
    selected=r.value.selection;rules.value=r.value.css;
    $("design-target").textContent=r.value.selector;
    note.textContent=control.kind==="select"?"Selected "+r.value.selector.split(" > ").at(-1):"Preview updated. Source files are unchanged.";
  }
  prop.onchange=()=>{$("design-color").hidden=!prop.value.endsWith("color");$("design-pixels").hidden=!$("design-color").hidden;};
  $("design-select").onclick=()=>pick(!picking);
  $("design-apply").onclick=()=>edit({kind:"style",selection:selected,property:prop.value,value:prop.value.endsWith("color")?$("design-color").value:$("design-pixels").valueAsNumber});
  $("design-undo").onclick=()=>edit({kind:"undo"});
  function addDesign(value){
    const field=$("input");
    field.value+=(field.value?"\n":"")+value;
    field.dispatchEvent(new Event("input"));field.focus();
  }
  $("design-send").onclick=()=>{if(active&&rules.value)addDesign("Apply the following preview edits to "+active.repository+" at "+active.commit+". Match the intended elements in source.\n"+rules.value);};
  image.draggable=false;
  const band=el("div");
  band.style.cssText="position:fixed;z-index:99;outline:2px solid #2b88ff;background:#2b88ff26;pointer-events:none";
  band.hidden=true;document.body.append(band);
  const point=e=>{const r=image.getBoundingClientRect();return [Math.max(0,Math.min(1099,Math.floor((e.clientX-r.left)*1100/r.width))),Math.max(0,Math.min(759,Math.floor((e.clientY-r.top)*760/r.height)))];};
  image.onpointerdown=e=>{
    dragged=false;
    if(design.open&&active&&!picking&&e.button===0){
      drag={a:active,x:e.clientX,y:e.clientY,from:point(e),frame:image.src};image.setPointerCapture(e.pointerId);
    }
  };
  image.onpointermove=e=>{
    if(!drag)return;
    const w=Math.abs(e.clientX-drag.x),h=Math.abs(e.clientY-drag.y);
    if(w<5||h<5)return;
    dragged=true;band.hidden=false;
    Object.assign(band.style,{left:Math.min(drag.x,e.clientX)+"px",top:Math.min(drag.y,e.clientY)+"px",width:w+"px",height:h+"px"});
  };
  image.onpointercancel=()=>{drag=null;band.hidden=true;};
  image.onpointerup=async e=>{
    const d=drag;drag=null;band.hidden=true;
    if(!dragged||!d||d.a!==active)return;
    const end=point(e),comment=await dialog("Comment on this region","Attach this frame with coordinates to an unsent message.","");
    if(comment&&active===d.a&&await action(()=>api().import_gesture_image(current,d.frame.split(",")[1]))&&active===d.a)
      addDesign("In "+d.a.repository+" at "+d.a.commit+", region "+d.from+" to "+end+" of 1100 × 760. "+comment);
  };
  function reset(){
    clearDesign();band.hidden=true;$("dev-output").textContent=$("dev-url").value="";
    seq++;
    if(running)api().cancel_repository_preview().catch(()=>{});
    if(active)api().close_interactive_preview(active.session_id).catch(()=>{});
    running=false;active=null;recording=false;feedback(false);image.removeAttribute("src");
    $("studio-screen").hidden=$("studio-stop").hidden=true;
    $("studio-record").textContent="Record demo";$("studio-run").disabled=false;
    $("studio-text").value=note.textContent=$("studio-revision").textContent="";
  }
  function close(){panel.hidden=true;reset();prs.replaceChildren();}
  function openStudio(){panel.hidden=false;
    if(!$("studio-repo").value){
      const text=$("input").value.trim()||[...(state.messages||[])].reverse().find(m=>m.role==="user")?.body||"";
      const repo=text.match(/(?:https:\/\/github\.com\/|\b(?:github|repo|repository)\s+)([a-z0-9][a-z0-9-]{0,99}\/[a-z0-9_.-]{1,100})/i);
      $("studio-repo").value=repo?repo[1].replace(/\.git$|\.$/i,""):$("coding-publish-repo").value;
    }
    $("studio-repo").focus();}
  trigger.onclick=()=>{if(!panel.hidden){close();return;}if(window.aprilOpenDock)window.aprilOpenDock(panel,openStudio);else openStudio();};
  $("studio-close").onclick=close;$("studio-stop").onclick=reset;
  for(const id of ["dev-open","dev-refresh","dev-report"]){
    $(id).onclick=async()=>{
      const token=seq;
      if(id==="dev-report"&&!active){note.textContent="Open a preview first.";return;}
      const r=await action(()=>api().development_report(id==="dev-report"?active.session_id:"",id==="dev-open"?$("dev-url").value.trim():""));
      if(r&&token===seq)$("dev-output").textContent=[
        ...Object.entries(r.metrics).map(([k,v])=>k+" "+v),
        ...(r.layout?.length?["", "Visible layout and computed styles",...r.layout]:[]),
        ...(r.profile?["", "CPU samples over 500 ms",...(r.profile.length?r.profile:["No active scripts sampled."])]:[]),
        ...(r.events.length?["", "Console and network",...r.events.map(e=>e.ms+"ms · "+e.kind+" · "+e.detail)]:[])
      ].join("\n")||"No measurements yet.";
    };
  }
  $("studio-forget").onclick=async()=>{
    if(active||running){note.textContent="Close the active preview before clearing saved API data.";return;}
    if(await action(()=>api().forget_preview_data(current)))note.textContent="Saved API data cleared for this chat.";
  };
  $("studio-keep").disabled=true;
  $("studio-backend").onchange=()=>{$("studio-keep").disabled=!$("studio-backend").checked;$("studio-keep").checked=false;};
  $("studio-run").onclick=()=>start(false);
  $("studio-local").onclick=()=>start(true);
  async function start(local){
    if(!current||state.temporary||state.private_chat||state.private){note.textContent="Open a saved conversation first.";return;}
    reset();const stamp=seq;running=true;$("studio-stop").hidden=false;$("studio-run").disabled=true;
    note.textContent=local?"Choose the static output directory inside your coding workspace.":"Checking out and preparing the latest commit…";
    try{
      const r=local?await api().local_site_preview(current,"",$("studio-width").value,$("studio-backend").checked):await api().repository_preview(current,$("studio-repo").value.trim(),$("studio-branch").value.trim(),$("studio-root").value.trim(),$("studio-build").value,model(),$("studio-backend").checked,$("studio-width").value,$("studio-keep").checked);
      if(seq!==stamp){if(r.value?.session_id)api().close_interactive_preview(r.value.session_id);return;}
      if(!r.value?.session_id){note.textContent=r.error||"Preview cancelled.";return;}
      active=r.value;
      $("studio-revision").textContent=active.repository+" · "+active.branch+" · "+active.commit.slice(0,12)+" · "+active.count+" files · "+active.omitted+" excluded";
      $("studio-run").textContent=active.local?"Preview latest commit":"Refresh from branch";
      note.textContent=active.local?"Watching for local changes every five seconds. Closing Studio stops the watch.":active.missing?active.missing+" resources unavailable in this offline preview.":"Offline preview. Click to interact or mark an edit.";
      $("studio-screen").hidden=false;
    }catch{if(stamp===seq)note.textContent="Could not open this checkout.";}
    finally{if(stamp===seq){running=false;$("studio-stop").hidden=true;$("studio-run").disabled=false;}}
  };
  setInterval(async()=>{
    if(!active||refresh||document.hidden)return;
    refresh=true;const a=active;
    try{
      if(a.local&&!recording&&Date.now()>=(a.next||0)){
        a.next=Date.now()+5000;
        const change=await api().local_site_preview(current,a.session_id);
        if(a!==active){
          if(change.value?.session_id)api().close_interactive_preview(change.value.session_id).catch(()=>{});
          return;
        }
        if(change.error){reset();note.textContent=change.error;return;}
        if(change.value?.session_id){
          clearDesign();active=change.value;active.next=Date.now()+5000;
          $("studio-revision").textContent="Local build · "+active.branch+" · "+active.commit.slice(0,12)+" · "+active.count+" files";
          note.textContent=active.missing?active.missing+" unavailable resources.":"Local build refreshed.";
          image.removeAttribute("src");feedback(false);return;
        }
      }
      const r=await api().preview_frame(a.session_id);
      if(a!==active)return;
      if(!/^data:image\/(png|jpeg);base64,/.test(r.value?.data_url||"")){reset();note.textContent=r.error||"Preview expired.";return;}
      image.src=r.value.data_url;
      if(recording){
        const f=await api().preview_demo(a.session_id,"frame");
        if(a===active&&recording)$("studio-record").textContent="Save demo · "+(f.value||0)+"/30";
      }
    }catch{if(a===active){reset();note.textContent="Preview stopped.";}}
    finally{refresh=false;}
  },500);
  async function input(value){
    const a=active;if(!a)return;
    const r=await api().preview_input(a.session_id,value);
    if(r.error&&active===a)note.textContent=r.error;
  }
  $("studio-up").onclick=()=>input({kind:"wheel",dx:0,dy:-520});
  $("studio-down").onclick=()=>input({kind:"wheel",dx:0,dy:520});
  $("studio-type").onclick=()=>{const field=$("studio-text");if(field.value)input({kind:"text",value:field.value});field.value="";};
  $("studio-annotate").onclick=()=>{const on=$("studio-annotate").getAttribute("aria-pressed")!=="true";pick(false);feedback(on);};
  image.onclick=async e=>{
    const a=active;if(!a)return;
    const b=image.getBoundingClientRect(),x=Math.min(1099,Math.floor((e.clientX-b.x)*1100/b.width)),y=Math.min(759,Math.floor((e.clientY-b.y)*760/b.height));
    if(dragged){dragged=false;return;}
    if(picking){pick(false);return edit({kind:"select",x,y});}
    if($("studio-annotate").getAttribute("aria-pressed")!=="true")return input({kind:"click",x,y});
    feedback(false);
    const data=image.src, comment=await dialog("Describe this change","The selected preview can be attached to an unsent message.","");
    if(!comment||active!==a)return;
    const attached=await action(()=>api().import_gesture_image(current,data.split(",")[1]));
    if(!attached||active!==a)return;
    const field=$("input");
    field.value+=(field.value?"\n":"")+"In "+a.repository+" at "+a.commit+" ("+(a.root||"/")+"), preview position "+x+", "+y+" of 1100 × 760: "+comment;
    field.dispatchEvent(new Event("input"));field.focus();
  };
  $("studio-record").onclick=async()=>{
    const a=active;if(!a)return;
    const save=recording;recording=false;
    const r=await api().preview_demo(a.session_id,save?"save":"begin");
    if(a!==active)return;
    recording=!r.error&&(save?!r.value:true);
    $("studio-record").textContent=recording?"Save demo":"Record demo";
    note.textContent=r.error||(recording?"Capturing up to 30 preview frames.":"Demo saved.");
  };
  async function inbox(repo,number=0,mode="open"){
    const stamp=seq;
    const gitlab=mode==="gitlab";
    const value=await action(()=>mode==="pins"?api().review_marks():api().pull_requests(repo,number,mode));
    if(!value||stamp!==seq)return;
    prs.replaceChildren();
    function link(row){
      const b=el("button","",row.repository+" #"+row.number+" · "+row.title);
      b.onclick=()=>inbox(row.repository,row.number,gitlab?"gitlab":"open");prs.append(b);
    }
    if(value.items){value.items.forEach(link);if(!value.items.length)prs.textContent="No matching open requests.";return;}
    prs.append(el("h3","","#"+value.number+" · "+value.title),el("p","caption",value.head.slice(0,12)+" → "+value.base),
      el("p","caption",value.checks.join(" · ")||"No check runs reported."));
    const review=el("button","","Review diff with APRIL"),watch=el("button","","Review new revisions"),end=el("button","","Stop reviews");
    async function reviewPull(operation){
      if(seq!==stamp)return;
      const result=await action(()=>gitlab&&operation!=="stop"
        ?api().gitlab_review(current,value.repository,value.number,value.head,model(),operation)
        :api().watch_pull(current,value.repository,value.number,value.head,model(),operation),true);
      if(stamp!==seq)return;
      note.textContent=result?(operation==="stop"?"Automatic reviews stopped.":operation==="watch"?"Reviewing this revision and checking for changes for an hour.":"Review started in chat."):uiError||"Review cancelled.";
    }
    review.onclick=()=>reviewPull("once");watch.onclick=()=>reviewPull("watch");end.onclick=()=>reviewPull("stop");
    let marks;
    const mark=(path="",enabled=null)=>api().review_marks(value.repository,value.number,value.head,path,enabled);
    prs.append(review,watch,end);
    if(gitlab){
      const field=el("textarea"),post=el("button","","Review and post note");
      field.maxLength=4000;field.placeholder="GitLab review note";field.setAttribute("aria-label",field.placeholder);
      post.onclick=async()=>{
        if(stamp!==seq||!field.value.trim())return;
        const result=await action(()=>api().gitlab_review(current,value.repository,value.number,value.head,model(),"note",field.value));
        if(result?.note&&stamp===seq){field.value="";note.textContent="Posted note "+result.note;}
      };
      prs.append(field,post);
    }else{
      marks=(await mark()).value;
      if(stamp!==seq)return;
      if(marks){
        const pin=el("button");
        let pinned=marks.items.some(x=>x.repository===value.repository&&x.number===value.number);
        const render=()=>{pin.textContent=pinned?"Unpin":"Pin request";};
        pin.onclick=async()=>{if((await mark("",!pinned)).value){pinned=!pinned;render();}};
        render();prs.append(pin);
      }
    }
    if(value.related.length){prs.append(el("strong","","Related branches"));value.related.forEach(link);}
    if(!value.comments)prs.append(el("p","","Inline comments unavailable."));
    for(const file of value.files){
      const box=el("details");
      const issues=file.rows.filter(r=>r.finding).length;
      box.append(el("summary","",file.path+(file.partial?" · partial":"")+(issues?" · "+issues+" checks to review":"")));
      if(marks){
        const label=el("label"),seen=el("input");seen.type="checkbox";seen.checked=marks.viewed.includes(file.path);
        seen.onchange=async()=>{if(!(await mark(file.path,seen.checked)).value)seen.checked=!seen.checked;};
        label.append(seen,document.createTextNode(" Viewed at this revision"));box.append(label);
      }
      for(const row of file.rows){
        const line=el(row.line&&!gitlab?"button":"div","diff-line "+(row.text[0]==="+"?"addition":row.text[0]==="-"?"removal":""),(row.line||"")+"  "+row.text);
        if(row.line&&!gitlab)line.onclick=async()=>{
          const body=await dialog("Review line "+row.line,file.path+"\n"+row.text,"");
          if(!body||stamp!==seq)return;
          const spec={provider:"github",action:"line_review",arguments:{repository:value.repository,number:value.number,head_sha:value.head,path:file.path,line:row.line,body}};
          const r=await action(()=>api().prepare_external_action(spec,current));
          if(r&&stamp===seq){activeExternalReview=r.id;$("external-review-title").textContent=r.label;
            $("external-review-payload").textContent=r.preview;$("external-review-dialog").showModal();}
        };
        box.append(line);
        if(row.finding)box.append(el("p","caption",row.finding));
        if(row.line)for(const c of value.comments||[])if(c.path===file.path&&c.line===row.line)box.append(el("p","note",c.author+" · "+c.body));
      }
      prs.append(box);
    }
  }
  $("studio-team").onclick=async()=>{const team=await dialog("Review requests","GitHub organization/team-slug","");if(team)inbox(team.trim(),0,"team");};
  $("studio-pins").onclick=()=>inbox("",0,"pins");
  $("studio-gitlab").onclick=()=>inbox($("studio-repo").value.trim(),0,"gitlab");
  for(const op of ["repository","stop"]){
    $(op==="repository"?"studio-auto":"studio-end-auto").onclick=async()=>{
      if(await action(()=>api().watch_pull(current,$("studio-repo").value.trim(),0,"",model(),op,Number($("studio-watch-hours").value)),true))
        note.textContent=op==="stop"?"Automatic reviews stopped.":"Watching open requests for "+$("studio-watch-hours").value+" hour(s), up to "+4*Number($("studio-watch-hours").value)+" reviews.";
    };
  }
  $("studio-open-prs").onclick=()=>inbox($("studio-repo").value.trim());
  $("studio-mine").onclick=()=>inbox("",0,"authored");$("studio-review").onclick=()=>inbox("",0,"assigned");
  document.addEventListener("april:state",()=>{
    const key=JSON.stringify([accountGeneration,current,state.connected,!!state.private_chat,!!state.temporary]);
    if(key!==scope){scope=key;close();$("studio-backend").checked=false;$("studio-backend").onchange();$("studio-repo").value=$("studio-root").value="";$("studio-branch").value="main";}
    trigger.disabled=!state.connected||!!state.private_chat||!!state.temporary;
  });
})();
