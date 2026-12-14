/* All markup comes from APRIL. Package values only enter text nodes and form values. */
window.aprilPluginPanels = context => {
  "use strict";
  const {manager,status,canLeaveDraft,changedDraft,valid,generation}=context;
  const label=(title,control)=>{
    control.setAttribute("aria-label",title);
    const node=el("label",control.type==="checkbox"?"check-label":"stack-field");
    if(control.type==="checkbox")node.append(control,document.createTextNode(title));
    else node.append(document.createTextNode(title),control);
    return node;
  };
  const field=(type="text",limit=100)=>{
    const node=el(type==="paragraph"?"textarea":"input");
    if(type!=="paragraph")node.type=type;
    node.maxLength=limit;node.autocomplete="off";node.spellcheck=false;
    return node;
  };
  const dropdown=items=>{
    const node=el("select");
    for(const [value,name] of items)node.append(new Option(name,value));
    return node;
  };
  const preview=value=>{
    const node=el("pre","artifact-prose",JSON.stringify(value,null,2));
    node.style.cssText="max-height:270px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere";
    return node;
  };
  function describe(card,manifest){
    if(manifest.panel)card.append(el("strong","","Side panel and file access"),preview(manifest.panel));
    if(manifest.assistant)card.append(el("strong","","Assistant template · notes and suggestions"),preview(manifest.assistant));
  }

  // A separate draft of the structure never contains values entered into a running panel.
  const editor=el("details","section-card"),items=el("div"),add=el("button","","Add form field");
  const permission=dropdown([["none","No files"],["view","View text"],["edit","Edit a text copy"]]);
  const declaration=el("div");
  let assistant=null;
  editor.append(el("summary","","Interactive panel"),label("Local file mode",permission),items,add);
  $("plugin-draft-extensions").before(editor,declaration);
  function addField(source={}){
    if(items.children.length>=12)return;
    const row=el("section","section-card"),id=field("text",32),title=field(),required=field("checkbox");
    const type=dropdown([["text","Short text"],["paragraph","Long text"],["choice","Choice"],
      ["integer","Whole number"],["toggle","Checkbox"]]);
    id.value=source.id||"";title.value=source.label||"";required.checked=!!source.required;
    type.value=source.type||"text";
    const options=field("paragraph",2100),optionLabel=label("Options, one per line",options);
    options.value=(source.choices||[]).join("\n");
    const update=()=>{optionLabel.style.display=type.value==="choice"?"":"none";};
    type.onchange=update;update();
    const remove=el("button","","Remove field");
    remove.onclick=()=>{if(localBusy||state.busy||add.disabled)return;row.remove();changedDraft();};
    row.append(label("ID, e.g. target",id),label("Label",title),label("Control",type),
      optionLabel,label("Required",required),remove);
    row.readField=()=>({id:id.value,label:title.value,type:type.value,required:required.checked,
      ...(type.value==="choice"?{choices:options.value.split("\n").map(x=>x.trim()).filter(Boolean)}:{})});
    items.append(row);
  }
  add.onclick=()=>{addField();changedDraft();};
  function edit(manifest={}){
    items.replaceChildren();declaration.replaceChildren();
    permission.value=manifest.panel?.file||"none";
    for(const spec of manifest.panel?.fields||[])addField(spec);
    editor.open=!!manifest.panel;
    assistant=manifest.assistant||null;
    if(assistant){
      const remove=el("button","","Remove assistant template");
      remove.onclick=()=>{assistant=null;declaration.replaceChildren();changedDraft();};
      declaration.append(el("strong","","Assistant template included"),preview(assistant),remove);
    }
  }
  function draft(){
    const fields=[...items.children].map(row=>row.readField());
    return {...(fields.length||permission.value!=="none"?{panel:{file:permission.value,fields}}:{}),
      ...(assistant?{assistant}:{})};
  }

  let active=null;
  function dismiss(){if(active){active.node.remove();active=null;}}
  const regular=()=>state.connected&&!state.temporary&&!state.private_chat&&!state.private;
  function open(row){
    if(!regular()||localBusy||state.busy||!canLeaveDraft())return;
    if(document.querySelector("#assistants-dialog").open){
      status("Close Assistants and open this panel from Capabilities to use it beside your chat.");return;
    }
    if(active){status("Close the current side panel before opening another one.");return;}
    const saved=generation(),chat=current,panel=row.manifest.panel;
    const node=el("aside","section-card"),close=el("button","","Close panel");
    node.id="plugin-panel";
    node.style.cssText="width:clamp(240px,30vw,410px);max-width:55vw;overflow:auto;background:var(--bg);flex-shrink:0";
    node.setAttribute("aria-label","Plugin panel");
    const note=el("p","caption"),controls=new Map(),area=field("paragraph",32768),include=field("checkbox");
    const output=el("div"),prepare=el("button","primary","Review chat draft");
    note.setAttribute("role","status");
    let epoch=0;
    const visible=()=>active?.node===node&&valid(saved)&&chat===current&&regular();
    const reset=()=>{epoch++;output.replaceChildren();note.textContent="";};
    const call=(op,values=null,text=null)=>action(()=>api().plugin_panel(op,row.id,row.revision,row.digest,values,text));
    close.onclick=dismiss;
    node.append(close,el("h3","",row.manifest.name),el("p","caption",
      "Publisher-defined labels. Keep credentials and private details out of this form. Changing chats clears this panel. Select skills separately."));
    for(const f of panel.fields){
      const input=f.type==="choice"?dropdown([["","Choose…"],...f.choices.map(s=>[s,s])]):
        f.type==="toggle"?field("checkbox"):f.type==="paragraph"?field("paragraph",2400):field("text",200);
      if(f.type==="integer")input.inputMode="numeric";
      input.required=f.required;
      controls.set(f.id,input);node.append(label(f.label+(f.required?" *":""),input));
    }
    if(panel.file!=="none"){
      const picker=el("button","","Open TXT, MD or JSON"),remove=el("button","","Clear text");
      area.readOnly=panel.file==="view";area.rows=9;
      picker.onclick=async()=>{
        if(area.value){note.textContent="Clear the current text before opening another file.";return;}
        const stamp=epoch,result=await call("open");
        if(!visible()||epoch!==stamp)return;
        if(!result){note.textContent=uiError||"No file opened.";return;}
        reset();area.value=result.text;include.checked=false;
      };
      remove.onclick=()=>{area.value="";include.checked=false;reset();};
      node.append(picker,label(area.readOnly?"Read-only text":"Edit a copy",area),remove,
        label("Include this text in the chat draft",include));
      if(!area.readOnly){
        const save=el("button","","Review copy");
        save.onclick=()=>{
          const value=area.value,stamp=epoch,write=el("button","primary","Choose new file");
          if(!value){note.textContent="Enter text before saving a copy.";return;}
          const literal=preview({text:value});literal.textContent=value;
          output.replaceChildren(el("strong","","Review the exact copy"),literal,write);
          write.onclick=async()=>{
            if(!visible()||stamp!==epoch||value!==area.value)return;
            const result=await call("save",null,value);
            if(visible()&&stamp===epoch)note.textContent=result?"Saved a separate file.":uiError||"Copy cancelled.";
          };
        };
        node.append(save);
      }
    }
    const payload=()=>[Object.fromEntries([...controls.entries()].map(([key,n])=>[key,n.type==="checkbox"?n.checked:n.value])),
                       include.checked?area.value:null];
    prepare.onclick=async()=>{
      reset();
      const stamp=epoch,args=payload(),data=await call("preview",...args);
      if(!visible()||stamp!==epoch)return;
      if(!data){note.textContent=uiError||"Check the fields.";return;}
      const literal=preview({});literal.textContent=data.draft;
      const insert=el("button","","Add to message");
      output.replaceChildren(literal,insert);
      insert.onclick=async()=>{
        if(!visible()||stamp!==epoch||state.busy||localBusy)return;
        const checked=await call("preview",...payload());
        if(!visible()||stamp!==epoch)return;
        const target=$("input");
        if(!checked||checked.draft!==data.draft||target.disabled||state.busy){
          note.textContent=uiError||"Review the draft again when the chat is ready.";return;
        }
        const next=(target.value?target.value+"\n\n":"")+data.draft;
        if(target.maxLength>0&&next.length>target.maxLength){note.textContent="Shorten the draft first.";return;}
        target.value=next;target.dispatchEvent(new Event("input",{bubbles:true}));target.focus();
        reset();note.textContent="Added to the message box. Review before sending.";
      };
    };
    node.addEventListener("input",reset);
    node.append(prepare,note,output);
    manager.close();active={node,chat,saved};document.body.append(node);close.focus();
  }

  function installed(row,buttons){
    if(row.skill_status!=="managed")return;
    if(row.manifest.panel){
      const button=el("button","primary","Open side panel");
      button.onclick=()=>open(row);buttons.append(button);
    }
    if(row.manifest.assistant){
      const button=el("button","","Create local assistant");
      button.onclick=async()=>{
        const saved=generation();
        const result=await action(()=>api().assistant_package("create",row.id,row.revision,null,row.digest));
        if(valid(saved)&&manager.open)status(result?"Created "+result.title+". Select it under Assistants.":uiError||"Cancelled.");
      };
      buttons.append(button);
    }
  }

  const exportButton=el("button","","Share an assistant"),box=el("section","section-card");
  $("plugin-package-create").after(exportButton);
  $("plugin-draft").before(box);box.hidden=true;
  let sharing=0;
  function clearSharing(){sharing++;box.hidden=true;box.replaceChildren();}
  manager.addEventListener("close",clearSharing);
  exportButton.onclick=async()=>{
    if(!canLeaveDraft()||state.busy||localBusy)return;
    clearSharing();
    const request=sharing,saved=generation();
    const currentView=()=>valid(saved)&&request===sharing&&manager.open;
    const result=await readAction(()=>api().list_assistants());
    if(!currentView())return;
    if(!result?.assistants?.length){status("Save an assistant under Assistants first.");return;}
    const choose=dropdown(result.assistants.map(r=>[r.id,r.title+" · r"+r.revision]));
    const id=field("text",80),version=field("text",40),knowledge=field("checkbox");
    const inspect=el("button","","Review public package"),cancel=el("button","","Cancel sharing");
    id.placeholder="personal.study";version.value="1.0.0";
    const review=el("div"),statusLine=el("p","caption");
    const invalidate=()=>{review.replaceChildren();statusLine.textContent="";};
    box.oninput=invalidate;
    choose.onchange=()=>{knowledge.checked=false;invalidate();};
    const options=()=>({package_id:id.value.trim(),version:version.value.trim(),include_knowledge:knowledge.checked});
    inspect.onclick=async()=>{
      const opts=options(),source=result.assistants.find(r=>r.id===choose.value);
      const unchanged=()=>currentView()&&choose.value===source.id&&JSON.stringify(opts)===JSON.stringify(options());
      invalidate();
      const data=await action(()=>api().assistant_package("preview",source.id,source.revision,opts));
      if(!unchanged())return;
      if(!data){statusLine.textContent=uiError||"Review the fields.";return;}
      const exportFile=el("button","primary","Save assistant package");
      exportFile.onclick=async()=>{
        if(!unchanged())return;
        const done=await action(()=>api().assistant_package("export",source.id,source.revision,opts,data.digest));
        if(unchanged())statusLine.textContent=done?"Saved locally. Submit this JSON through your marketplace for curator review.":uiError||"Cancelled.";
      };
      review.append(preview(data.manifest),el("p","caption","SHA-256 "+data.digest),exportFile);
    };
    cancel.onclick=clearSharing;
    box.hidden=false;
    box.append(el("h3","","Share an assistant"),el("p","caption",
      "Inspect the name, instructions and notes for sensitive details. Saving creates an unencrypted local JSON file. To publish it, open Community marketplace in Discover workflows and submit the file for review."),
      label("Assistant",choose),label("Public package ID",id),label("Version",version),
      label("Include knowledge notes in the public package",knowledge),inspect,review,statusLine,cancel);
    box.scrollIntoView({block:"nearest"});
  };
  function paint(busy){
    if(active&&(!regular()||active.chat!==current||!valid(active.saved)))dismiss();
    if(active)for(const n of active.node.querySelectorAll("button,input,textarea,select"))n.disabled=busy;
    for(const n of [...box.querySelectorAll("button,input,select"),...editor.querySelectorAll("button"),
                    ...declaration.querySelectorAll("button"),exportButton])n.disabled=busy;
  }
  return {describe,installed,paint,draft,edit,clearSharing};
};
