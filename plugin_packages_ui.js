/* Local, data-only package management. Import never connects or selects tools. */
(() => {
  "use strict";
  const section=el("section","section-card"),dialog=el("dialog","workspace-dialog");
  section.innerHTML='<h3>Plugin packages</h3><p class="caption">Install versioned instruction skills and connection setup guides from a JSON package.</p><button id="plugin-packages-open">Manage plugin packages</button>';
  $("capabilities-dialog").querySelector(".dialog-body").append(section);
  dialog.id="plugin-packages-dialog";
  dialog.innerHTML='<div class="dialog-head"><h2>Plugin packages</h2><button id="plugin-packages-close">Close</button></div><div class="dialog-body"><p class="note">Packages contain instructions and setup hints. Select the installed skill and any connected tools for each message.</p><div class="section-row"><button id="plugin-package-create">Create plugin</button><button id="plugin-package-import">Import package</button><button id="plugin-package-template">Save example package</button><button id="plugin-package-refresh">Refresh local status</button></div><section class="section-card" id="plugin-draft" hidden><h3>Plugin editor</h3><p class="caption">Instructions and setup recommendations only. No scripts, credentials, automatic actions or permission grants. For changed installed instructions use a new version.</p><div class="field-grid"><label>Package ID<input id="plugin-draft-id" maxlength="100" placeholder="personal.research"></label><label>Version<input id="plugin-draft-version" maxlength="40" placeholder="1.0.0"></label></div><label>Name<input id="plugin-draft-name" maxlength="100"></label><label>Description<textarea id="plugin-draft-description" maxlength="500" rows="2"></textarea></label><label>Instructions<textarea id="plugin-draft-instructions" maxlength="24000" rows="8"></textarea></label><label>Suggested built-in provider IDs (comma separated)<input id="plugin-draft-providers" maxlength="400" placeholder="github, gmail"></label><p class="caption">Provider IDs and optional connections are validated locally before review.</p><div id="plugin-draft-extensions"></div><div class="section-row"><button id="plugin-draft-add-connection">Add MCP recommendation</button><button id="plugin-draft-review" class="primary">Review plugin</button><button id="plugin-draft-cancel">Discard draft</button></div></section><div id="plugin-package-review" hidden></div><p id="plugin-package-status" class="note" role="status"></p><div id="plugin-package-list"></div></div>';
  document.body.append(dialog);
  let identity=null,generation=0,pending=null,draftRequest=0,draftBusy=false;
  const account=()=>state.connected?(capabilities().account_scope||state.email):null;
  const valid=saved=>saved===generation&&!!account();
  const status=text=>$("plugin-package-status").textContent=text;
  const draftFields=["id","version","name","description","instructions","providers"];
  function clearDraft(){draftRequest++;draftBusy=false;$("plugin-draft").hidden=true;for(const key of draftFields)$("plugin-draft-"+key).value="";$("plugin-draft-extensions").replaceChildren();}
  function addConnection(value={}){
    const root=$("plugin-draft-extensions");if(root.children.length>=6)return;
    const card=el("section","section-card");
    const fields={};
    for(const [key,labelText,max] of [["id","Connection ID",100],["name","Connection name",80],["endpoint","HTTPS MCP endpoint",1000],["tools","Suggested tool names (comma separated)",2000]]){
      const label=el("label","stack-field",labelText),input=el("input");
      input.maxLength=max;input.value=key==="tools"?(value.tools||[]).join(", "):value[key]||"";input.dataset.draftField=key;fields[key]=input;label.append(input);card.append(label);
    }
    const label=el("label","stack-field","Authentication"),select=el("select");
    select.dataset.draftField="authentication";
    for(const [id,name] of [["none","None"],["bearer","Bearer (setup separately)"],["oauth","OAuth (setup separately)"]]){const option=el("option","",name);option.value=id;select.append(option);}
    select.value=value.authentication||"none";label.append(select);card.append(label);
    const remove=el("button","","Remove recommendation");remove.onclick=()=>{card.remove();draftRequest++;review(null);paint();};card.append(remove);root.append(card);paint();
  }
  const commaList=value=>value.split(",").map(item=>item.trim()).filter(Boolean);
  function openDraft(manifest={}){
    clearDraft();review(null);status("");
    $("plugin-draft").hidden=false;
    for(const key of draftFields)$("plugin-draft-"+key).value=key==="providers"?(manifest.providers||[]).join(", "):key==="version"?(manifest.version||"1.0.0"):(manifest[key]||"");
    for(const connection of manifest.extensions||[])addConnection(connection);
    $("plugin-draft-id").focus();paint();
  }
  function draftManifest(){
    const result={schema_version:1};
    for(const key of draftFields)result[key]=key==="providers"?commaList($("plugin-draft-"+key).value):$("plugin-draft-"+key).value;
    result.extensions=[...$("plugin-draft-extensions").children].map(card=>Object.fromEntries([...card.querySelectorAll("[data-draft-field]")].map(input=>[input.dataset.draftField,input.dataset.draftField==="tools"?commaList(input.value):input.value])));
    return result;
  }
  $("plugin-package-create").onclick=()=>openDraft();
  $("plugin-draft-add-connection").onclick=()=>{draftRequest++;review(null);addConnection();};
  $("plugin-draft-cancel").onclick=()=>{clearDraft();review(null);status("");paint();};
  $("plugin-draft").addEventListener("input",()=>{draftRequest++;review(null);});
  $("plugin-draft").addEventListener("change",()=>{draftRequest++;review(null);});
  $("plugin-draft-review").onclick=async()=>{
    const saved=generation,request=++draftRequest,manifest=draftManifest();
    draftBusy=true;paint();
    try{const value=await action(()=>api().review_plugin_draft(manifest));if(valid(saved)&&request===draftRequest&&dialog.open&&!$("plugin-draft").hidden){review(value||null);if(!value)status(uiError||"Review the package fields.");}}
    finally{if(valid(saved)){draftBusy=false;paint();}}
  };
  async function refresh(){const saved=generation,rows=await readAction(()=>api().plugin_packages_list());if(!rows||!valid(saved))return;render(rows);}
  function review(value){
    pending=value;const root=$("plugin-package-review");root.replaceChildren();root.hidden=!value;if(!value)return;
    const m=value.manifest,card=el("section","section-card");
    card.append(el("h3","",m.name+" · "+m.version),el("p","caption",m.description),el("p","caption","ID: "+m.id+" · SHA-256: "+value.digest),
      el("p","note",(value.previous_version?"Update from "+value.previous_version:"New installation")+" · Changed: "+(value.changed_fields.join(", ")||"none")));
    const instructions=el("pre","artifact-prose",m.instructions);instructions.style.maxHeight="260px";instructions.style.overflow="auto";
    card.append(el("strong","","Instructions"),instructions);
    for(const ext of m.extensions)card.append(el("p","caption",ext.name+" · "+ext.endpoint+" · "+ext.authentication+" · Suggested tools: "+(ext.tools.join(", ")||"none")));
    if(m.providers.length)card.append(el("p","caption","Suggested providers: "+m.providers.join(", ")));
    card.append(el("p","note",value.notice));
    const apply=el("button","primary","Install reviewed package"),cancel=el("button","","Dismiss");
    apply.id="plugin-package-install";
    apply.disabled=["locally_edited","missing"].includes(value.skill_status);
    if(apply.disabled)card.append(el("p","note","The managed skill was edited or removed. Remove the installed package before importing; edited skills are kept."));
    apply.onclick=async()=>{const saved=generation,id=pending?.review_id;if(!id)return;const installed=await action(()=>api().install_plugin_package(id));if(!valid(saved))return;review(null);if(installed){clearDraft();status("Installed "+installed.manifest.name+" "+installed.manifest.version+". Select its skill in Tools for a message.");await refresh();}};
    cancel.onclick=()=>review(null);const actions=el("div","section-row");actions.append(apply,cancel);card.append(actions);root.append(card);
  }
  function render(rows){
    const root=$("plugin-package-list");root.replaceChildren();
    if(!rows.length)root.append(el("p","caption","No plugin packages installed. Import a package or save the editable example."));
    for(const row of rows){
      const m=row.manifest,card=el("section","section-card"),buttons=el("div","section-row");
      card.append(el("h3","",m.name+" · "+m.version),el("p","caption",m.description),el("p","caption","Revision "+row.revision+" · Skill "+row.skill_status.replaceAll("_"," ")));
      const details=el("details"),summary=el("summary","","View installed instructions");details.append(summary,el("pre","artifact-prose",m.instructions));card.append(details);
      for(const ext of row.readiness.extensions){
        const line=el("div","section-card");line.append(el("strong","",ext.name),el("p","caption",ext.endpoint),el("p","caption",ext.state.replaceAll("_"," ")+(ext.missing_tools.length?" · Missing tools: "+ext.missing_tools.join(", "):"")+(ext.disabled_tools.length?" · Disabled tools: "+ext.disabled_tools.join(", "):"")));
        const setup=el("button","",ext.connection_id?"Review allowed tools":"Set up connection");
        setup.onclick=()=>{dialog.close();showDialog("capabilities-dialog");if(ext.connection_id){$("extension-manage-choice").value=ext.connection_id;$("extension-manage-open").click();}else{$("extension-name").value=ext.name;$("extension-endpoint").value=ext.endpoint;$("extension-token").checked=ext.authentication==="bearer";$("extension-name").closest("details").open=true;$("extension-name").focus();status("");}};
        line.append(setup);if(ext.authentication==="oauth")line.append(el("p","caption","Use Connect with OAuth in Capabilities after registering the service's public client."));card.append(line);
      }
      for(const provider of row.readiness.providers){const line=el("p","caption",provider.id+" · "+(provider.connected?"connected":"setup needed"));card.append(line);}
      if(m.providers.length){const setup=el("button","","Open provider setup");setup.onclick=()=>{dialog.close();$("capabilities-dialog").close();$("setup-open").click();};buttons.append(setup);}
      const history=el("button","","Version history"),exporter=el("button","","Export package"),remove=el("button","","Remove"),historyRoot=el("div");
      history.onclick=async()=>{const saved=generation,entries=await readAction(()=>api().plugin_package_history(m.id));if(!entries||!valid(saved))return;historyRoot.replaceChildren();for(const item of entries){const line=el("div","section-row"),restore=el("button","","Review restore");line.append(el("span","grow",item.version+" · Revision "+item.revision));restore.disabled=item.revision===row.revision;restore.onclick=async()=>{const token=generation,value=await action(()=>api().review_plugin_restore(m.id,item.revision));if(value&&valid(token))review(value);};line.append(restore);historyRoot.append(line);}};
      exporter.onclick=()=>action(()=>api().export_plugin_package(m.id));
      remove.onclick=async()=>{const saved=generation,value=await action(()=>api().remove_plugin_package(m.id,row.revision));if(value&&valid(saved)){status(value.edited_skill_kept?"Package removed. Its locally edited skill was kept.":"Package and managed skill removed.");review(null);await refresh();}};
      const edit=el("button","","Edit plugin");edit.onclick=()=>openDraft(m);buttons.append(edit,history,exporter,remove);card.append(buttons,historyRoot,el("p","caption",row.readiness.notice));root.append(card);
    }
  }
  $("plugin-packages-open").onclick=()=>{$("capabilities-dialog").close();dialog.showModal();refresh();};
  $("plugin-packages-close").onclick=()=>dialog.close();
  $("plugin-package-refresh").onclick=refresh;
  $("plugin-package-import").onclick=async()=>{clearDraft();review(null);const saved=generation,value=await action(()=>api().review_plugin_package());if(valid(saved)&&dialog.open)review(value||null);};
  $("plugin-package-template").onclick=()=>action(()=>api().export_plugin_package());
  dialog.addEventListener("close",()=>{clearDraft();review(null);});
  function paint(){const who=account();if(who!==identity){identity=who;generation++;clearDraft();review(null);status("");$("plugin-package-list").replaceChildren();if(dialog.open)dialog.close();}
    const busy=!who||localBusy||state.busy||draftBusy;
    for(const id of ["plugin-packages-open","plugin-package-create","plugin-package-import","plugin-package-template","plugin-package-refresh","plugin-draft-review"])$(id).disabled=busy;
    $("plugin-draft-add-connection").disabled=busy||$("plugin-draft-extensions").children.length>=6;
    for(const input of $("plugin-draft").querySelectorAll("input,textarea,select"))input.disabled=busy;
  }
  document.addEventListener("april:state",paint);paint();
})();
