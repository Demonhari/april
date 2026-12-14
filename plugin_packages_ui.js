/* Local, data-only package management. Import never connects or selects tools. */
(() => {
  "use strict";
  const section=el("section","section-card"),dialog=el("dialog","workspace-dialog");
  section.innerHTML='<h3>Plugin packages</h3><p class="caption">Install versioned instruction skills and connection setup guides from a JSON package.</p><button id="plugin-packages-open">Manage plugin packages</button>';
  $("capabilities-dialog").querySelector(".dialog-body").append(section);
  dialog.id="plugin-packages-dialog";
  dialog.innerHTML='<div class="dialog-head"><h2>Plugin packages</h2><button id="plugin-packages-close">Close</button></div><div class="dialog-body"><p class="note">Packages contain instructions and setup hints. Select the installed skill and any connected tools for each message.</p><div class="section-row"><button id="plugin-package-create">Create plugin</button><button id="plugin-package-import">Import package</button><button id="plugin-package-template">Save example package</button><button id="plugin-package-refresh">Refresh local status</button></div><section class="section-card" id="plugin-draft" hidden><h3>Plugin editor</h3><p class="caption">Instructions and setup recommendations only. No scripts, credentials, automatic actions or permission grants. For changed installed instructions use a new version.</p><div class="field-grid"><label>Package ID<input id="plugin-draft-id" maxlength="100" placeholder="personal.research"></label><label>Version<input id="plugin-draft-version" maxlength="40" placeholder="1.0.0"></label></div><label>Name<input id="plugin-draft-name" maxlength="100"></label><label>Description<textarea id="plugin-draft-description" maxlength="500" rows="2"></textarea></label><label>Instructions<textarea id="plugin-draft-instructions" maxlength="24000" rows="8"></textarea></label><label>Suggested built-in provider IDs (comma separated)<input id="plugin-draft-providers" maxlength="400" placeholder="github, gmail"></label><p class="caption">Provider IDs and optional connections are validated locally before review.</p><div id="plugin-draft-extensions"></div><div class="section-row"><button id="plugin-draft-add-connection">Add MCP recommendation</button><button id="plugin-draft-review" class="primary">Review plugin</button><button id="plugin-draft-cancel">Discard draft</button></div></section><div id="plugin-package-review" hidden></div><p id="plugin-package-status" class="note" role="status"></p><div id="plugin-package-list"></div></div>';
  document.body.append(dialog);
  const draftsSection=el("section","section-card");draftsSection.id="plugin-saved-drafts";
  draftsSection.append(el("h3","","Saved drafts"),el("p","caption","Saved locally for this account. A draft grants no tools and does not install or select instructions."),el("div"));
  draftsSection.lastChild.id="plugin-saved-draft-list";$("plugin-draft").before(draftsSection);
  const saveDraftButton=el("button","","Save draft"),draftNote=el("p","caption");saveDraftButton.id="plugin-draft-save";draftNote.id="plugin-draft-note";
  $("plugin-draft-review").before(saveDraftButton);$("plugin-draft").append(draftNote);$("plugin-draft-cancel").textContent="Discard changes";
  const discovery=el("section","section-card");discovery.id="plugin-discovery";discovery.hidden=true;
  discovery.innerHTML='<h3>Discover workflow templates</h3><p id="plugin-discovery-notice" class="caption"></p><div class="field-grid"><label>Find a workflow<input id="plugin-discovery-search" type="search" maxlength="160" placeholder="Research, writing, GitHub…"></label><label>Category<select id="plugin-discovery-category"><option value="all">All categories</option></select></label></div><p id="plugin-discovery-count" class="caption" role="status"></p><div id="plugin-discovery-list"></div>';
  $("plugin-draft").before(discovery);
  const catalogControls=el("details");catalogControls.id="plugin-catalog-controls";
  catalogControls.innerHTML='<summary>Load or share a plugin catalog</summary><p class="caption">Load a JSON catalog from a file or a public raw GitHub/Gist URL. The exact URL needs native approval before one download. An independent fingerprint verifies a signed catalog. Review each package before installing it. Loading a catalog never connects providers or selects tools.</p><button id="plugin-workspace">Load signed workspace catalog</button><label>Require a trusted signing key (optional)<input id="plugin-pin" maxlength="64" placeholder="SHA-256 fingerprint from publisher"></label><label>Public raw catalog URL<input id="plugin-catalog-url" type="url" maxlength="2000" placeholder="https://raw.githubusercontent.com/owner/repo/main/catalog.json"></label><div class="section-row"><button id="plugin-catalog-fetch">Review catalog download</button><button id="plugin-catalog-import">Load catalog file</button><button id="plugin-catalog-export">Save catalog</button><button id="plugin-catalog-clear">Clear loaded catalog</button></div><p class="caption">Save catalog exports the loaded catalog, or your installed packages if none is loaded. Catalogs contain instruction packages and setup recommendations; no executable downloads or grants.</p>';
  const marketplace=el("details","section-card"),marketURL=el("input"),marketOpen=el("button","","Open marketplace in browser");
  const label=el("label","stack-field","Marketplace HTTPS origin");
  marketURL.id="plugin-market-url";marketURL.type="url";marketURL.maxLength=255;
  marketURL.autocomplete="off";marketURL.placeholder="https://market.example.org";
  label.append(marketURL);marketOpen.id="plugin-market-open";
  marketplace.append(el("summary","","Community marketplace"),el("p","caption",
    "Use an independently hosted marketplace you trust. Download a package for Import package, or a complete snapshot for Load catalog file. No account information is forwarded."),label,marketOpen);
  const marketLoad=el("button","","Browse configured marketplace in APRIL");
  marketLoad.onclick=()=>loadCatalog(()=>api().plugin_marketplace(publisher()||null));
  const directoryNote=el("p","caption"),directorySave=el("button","","Save directory"),directoryRefresh=el("button","primary","Check for updates"),directoryForget=el("button","","Forget directory");
  const pinField=el("input"),pinLabel=el("label","stack-field","Publisher SHA-256 fingerprint (optional)");
  pinField.id="directory-pin";pinField.maxLength=64;pinField.autocomplete="off";pinField.placeholder="Required for signed catalogs";pinLabel.append(pinField);
  directorySave.id="directory-save";directoryRefresh.id="directory-refresh";directoryForget.id="directory-forget";
  directorySave.onclick=()=>loadCatalog(()=>api().plugin_directory("save",marketURL.value.trim(),pinField.value.trim().toLowerCase()||null));
  directoryRefresh.onclick=()=>loadCatalog(()=>api().plugin_directory("refresh"));
  directoryForget.onclick=()=>loadCatalog(()=>api().plugin_directory("forget"));
  marketplace.append(pinLabel,directorySave,directoryNote,directoryRefresh,directoryForget,
    el("p","caption","Save one directory per account. Check its signing key independently. Refreshes download a public catalog. Each installation needs your approval."),
    marketLoad,el("p","caption","The configured marketplace uses APRIL_MARKETPLACE_ORIGIN independently of your saved directory."));
  const changes=el("input"),changeLabel=el("label","check-row");
  changes.type="checkbox";changes.onchange=()=>renderDiscovery();
  changeLabel.append(changes,document.createTextNode("Show updates and changed packages only"));
  $("plugin-discovery-count").before(changeLabel);
  discovery.querySelector("h3").after(marketplace,catalogControls);
  const hookFields=new Map();
  for(const [name,description] of [["require_connections","Before sending, require the recommended connections"],["count_links","After completion, record the number of unique HTTPS links"],["browser_panel","Make this skill available by ID in the browser panel"]]){
    const field=el("input"),label=el("label","check-row");
    field.type="checkbox";field.onchange=changedDraft;
    label.append(field,document.createTextNode(description));hookFields.set(name,field);
    $("plugin-draft-extensions").before(label);
  }
  const discoverButton=el("button","","Discover workflows");discoverButton.id="plugin-package-discover";$("plugin-package-create").before(discoverButton);
  let discoveryRows=[],discoveryRequest=0;
  let identity=null,generation=0,pending=null,draftRequest=0,draftBusy=false,draftId=null,draftRevision=0,draftDirty=false,draftsRequest=0;
  const account=()=>state.connected?(capabilities().account_scope||state.email):null;
  const valid=saved=>saved===generation&&!!account();
  const status=text=>$("plugin-package-status").textContent=text;
  const draftFields=["id","version","name","description","instructions","providers"];
  const panels=window.aprilPluginPanels({manager:dialog,status,canLeaveDraft,changedDraft,valid,generation:()=>generation});
  const special=el("select"),typeLabel=el("label","stack-field","Package type");
  for(const [value,label] of [["","All packages"],["assistant","Assistants"],["panel","Interactive panels"]])special.append(new Option(label,value));
  typeLabel.append(special);$("plugin-discovery-count").before(typeLabel);special.onchange=renderDiscovery;
  function noteDraft(){draftNote.textContent=draftDirty?"Unsaved changes. Save draft to resume later, or discard changes before closing.":draftId?"Saved draft · Revision "+draftRevision+". Review and install separately when ready.":"This new draft is not saved yet.";}
  function canLeaveDraft(){if(draftDirty&&!$("plugin-draft").hidden){status("Save this draft or choose Discard changes before leaving the editor.");$("plugin-draft").scrollIntoView({block:"nearest"});return false;}return true;}
  function renderDiscovery(){
    const root=$("plugin-discovery-list"),terms=$("plugin-discovery-search").value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean),category=$("plugin-discovery-category").value;
    root.replaceChildren();
    const matching=discoveryRows.filter(row=>{
      if(special.value&&!row.manifest[special.value])return false;
      if(changes.checked&&!["Update available","Changed at same version"].includes(row.comparison))return false;
      const m=row.manifest,haystack=[m.name,m.description,row.category,row.comparison,m.id,...m.providers,...["assistant","panel"].filter(k=>m[k]),...(m.integrations||[]),...m.extensions.flatMap(x=>[x.name,...x.tools])].join(" ").toLocaleLowerCase();
      return (category==="all"||row.category===category)&&terms.every(term=>haystack.includes(term));
    });
    $("plugin-discovery-count").textContent=matching.length+" of "+discoveryRows.length+" available workflows";
    if(!matching.length)root.append(el("p","caption","No matching workflow. Create a package or load a JSON catalog to discover more."));
    for(const row of matching){
      const m=row.manifest,card=el("section","section-card"),preview=el("details"),use=el("button","","Edit template");
      card.append(el("h4","",m.name),el("p","caption",m.description),el("p","caption",row.category+" · "+(row.installed?"Installed "+row.installed_version:"Not installed")));
      if(row.installed){
        card.append(el("p","note",(row.comparison||"Installed")+" · candidate "+m.version+
          (row.instructions_changed?" · instructions changed":"")+(row.added_providers?.length?" · new providers "+row.added_providers.join(", "):"")));
      }
      preview.append(el("summary","","Inspect template instructions"),el("pre","artifact-prose",m.instructions));panels.describe(preview,m);card.append(preview);
      if(row.origin==="external"){
        card.append(el("p","caption","External catalog: "+row.catalog_title+" · "+row.catalog_source),el("p","caption","Catalog SHA-256: "+row.catalog_digest+(row.signing_fingerprint?" · Matched signing key "+row.signing_fingerprint:" · Contents and publisher identity unverified.")));
        const inspect=el("button","primary","Review catalog package");
        inspect.onclick=async()=>{if(!account()||localBusy||state.busy||draftBusy||!canLeaveDraft())return;const saved=generation;clearDraft();review(null);const value=await action(()=>api().review_catalog_package(m.id,row.catalog_digest));if(valid(saved)&&dialog.open){review(value||null);if(value)$("plugin-package-review").scrollIntoView({block:"nearest"});}};
        card.append(inspect);use.textContent="Edit package";
      }else if(row.origin==="bundled"){
        const install=el("button","primary","Review template");
        install.onclick=async()=>{
          if(!account()||localBusy||state.busy||draftBusy||!canLeaveDraft())return;
          const saved=generation;clearDraft();review(null);
          const value=await action(()=>api().review_plugin_draft(m));
          if(valid(saved)&&dialog.open){review(value||null);if(value)$("plugin-package-review").scrollIntoView({block:"nearest"});}
        };
        card.append(install);
      }
      if(m.integrations?.length)card.append(el("p","caption","Integrations · "+m.integrations.join(", ")));
      for(const provider of row.readiness.providers||[])card.append(el("p","caption",provider.id+" · "+(provider.connected?"credential configured locally; live access unverified":"separate setup required")));
      if(!m.providers.length&&!m.extensions.length)card.append(el("p","caption","Can use supplied content without a connected provider. Available model and tools still depend on your setup."));
      use.onclick=()=>{if(!account()||localBusy||state.busy||draftBusy)return;openDraft(m);$("plugin-draft").scrollIntoView({block:"nearest"});};card.append(use);root.append(card);
    }
  }
  async function discover(){
    const saved=generation,request=++discoveryRequest;discovery.hidden=false;$("plugin-discovery-count").textContent="Loading bundled workflows…";
    const result=await readAction(()=>api().plugin_packages_discover());
    if(!valid(saved)||request!==discoveryRequest||!dialog.open)return;
    if(!result||!Array.isArray(result.items)){$("plugin-discovery-count").textContent=uiError||"Bundled workflows are unavailable.";return;}
    const config=await readAction(()=>api().plugin_directory("inspect"));
    if(!valid(saved)||request!==discoveryRequest||!dialog.open)return;
    directoryNote.textContent=config?.origin?"Saved directory · "+config.origin+" · "+(config.pin||"Unverified publisher"):"No saved directory.";
    directoryRefresh.hidden=directoryForget.hidden=!config?.origin;
    marketURL.value=config?.origin||"";pinField.value=config?.pin||"";
    discoveryRows=result.items;$("plugin-discovery-notice").textContent=result.notice;
    const category=$("plugin-discovery-category"),selected=category.value;category.replaceChildren();
    for(const value of ["all",...(result.categories||[])]){const option=el("option","",value==="all"?"All categories":value);option.value=value;category.append(option);}
    category.value=["all",...(result.categories||[])].includes(selected)?selected:"all";renderDiscovery();
  }
  discoverButton.onclick=discover;$("plugin-discovery-search").oninput=renderDiscovery;$("plugin-discovery-category").onchange=renderDiscovery;
  async function loadCatalog(method){
    if(!account()||localBusy||state.busy||draftBusy||!canLeaveDraft())return;
    const saved=generation;discoveryRequest++;const result=await action(method);
    if(!result||!valid(saved)||!dialog.open)return;
    clearDraft();review(null);status(result.notice||"Loaded catalog cleared. Installed packages are kept.");await discover();
  }
  marketOpen.onclick=()=>{
    if(!account()||localBusy||state.busy||draftBusy)return;
    const input=marketURL.value.trim();
    if(!/^https:\/\/[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+\/?$/.test(input)){
      status("Enter just the HTTPS origin of a trusted marketplace.");return;
    }
    return action(()=>api().open_link(input));
  };
  $("plugin-workspace").onclick=()=>loadCatalog(()=>api().plugin_catalog_fetch("workspace"));
  const publisher=()=>$("plugin-pin").value.trim().toLowerCase();
  $("plugin-catalog-import").onclick=()=>loadCatalog(()=>publisher()?api().plugin_catalog_import(publisher()):api().plugin_catalog_import());
  $("plugin-catalog-fetch").onclick=()=>{const input=$("plugin-catalog-url");if(!input.value.trim()||!input.reportValidity()){status("Enter a complete public raw GitHub or Gist catalog URL.");return;}const url=input.value.trim();return loadCatalog(()=>publisher()?api().plugin_catalog_fetch(url,publisher()):api().plugin_catalog_fetch(url));};
  $("plugin-catalog-clear").onclick=()=>loadCatalog(()=>api().plugin_catalog_clear());
  $("plugin-catalog-export").onclick=()=>action(()=>api().plugin_catalog_export());
  function clearDraft(){panels.edit();for(const field of hookFields.values())field.checked=false;draftRequest++;draftBusy=false;draftId=null;draftRevision=0;draftDirty=false;$("plugin-draft").hidden=true;for(const key of draftFields)$("plugin-draft-"+key).value="";$("plugin-draft-extensions").replaceChildren();noteDraft();}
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
    const remove=el("button","","Remove recommendation");remove.onclick=()=>{if(!account()||localBusy||state.busy||draftBusy)return;card.remove();changedDraft();paint();};card.append(remove);root.append(card);paint();
  }
  const commaList=value=>value.split(",").map(item=>item.trim()).filter(Boolean);
  function openDraft(manifest={},savedDraft=null){
    if(!canLeaveDraft())return;
    clearDraft();review(null);status("");
    $("plugin-draft").hidden=false;
    for(const key of draftFields)$("plugin-draft-"+key).value=key==="providers"?(manifest.providers||[]).join(", "):key==="version"?(manifest.version||"1.0.0"):(manifest[key]||"");
    panels.edit(manifest);
    for(const [key,field] of hookFields)field.checked=(manifest.integrations||[]).includes(key);
    for(const connection of manifest.extensions||[])addConnection(connection);
    if(savedDraft){draftId=savedDraft.id;draftRevision=savedDraft.revision;draftDirty=false;}
    noteDraft();$("plugin-draft-id").focus();paint();
  }
  function draftManifest(){
    const result={schema_version:1,...panels.draft()};
    for(const key of draftFields)result[key]=key==="providers"?commaList($("plugin-draft-"+key).value):$("plugin-draft-"+key).value;
    const hooks=[...hookFields].filter(([,field])=>field.checked).map(([key])=>key);
    if(hooks.length)result.integrations=hooks;
    result.extensions=[...$("plugin-draft-extensions").children].map(card=>Object.fromEntries([...card.querySelectorAll("[data-draft-field]")].map(input=>[input.dataset.draftField,input.dataset.draftField==="tools"?commaList(input.value):input.value])));
    return result;
  }
  $("plugin-package-create").onclick=()=>openDraft();
  function changedDraft(){draftRequest++;draftDirty=true;review(null);noteDraft();}
  $("plugin-draft-add-connection").onclick=()=>{changedDraft();addConnection();};
  $("plugin-draft-cancel").onclick=()=>{clearDraft();review(null);status("");paint();};
  $("plugin-draft").addEventListener("input",changedDraft);
  $("plugin-draft").addEventListener("change",changedDraft);
  async function refreshDrafts(){
    const saved=generation,request=++draftsRequest,rows=await readAction(()=>api().plugin_drafts_list());
    if(!valid(saved)||request!==draftsRequest||!dialog.open)return;
    const root=$("plugin-saved-draft-list");root.replaceChildren();
    if(!Array.isArray(rows)||!rows.length){root.append(el("p","caption","No saved drafts yet."));return;}
    for(const row of rows){
      const card=el("section","section-card"),buttons=el("div","section-row"),resume=el("button","","Resume draft"),remove=el("button","","Remove saved draft");
      card.append(el("strong","",row.name||row.package_id||"Untitled draft"),el("p","caption",(row.package_id||"Package ID pending")+" · "+(row.version||"Version pending")+" · Revision "+row.revision),el("p","caption",row.valid?"Valid package form; not installed.":"Needs work: "+row.validation_error));
      resume.onclick=async()=>{if(!account()||localBusy||state.busy||draftBusy||!canLeaveDraft())return;const saved=generation,value=await readAction(()=>api().plugin_draft_get(row.id));if(value&&valid(saved)&&dialog.open)openDraft(value.manifest,value);};
      remove.onclick=async()=>{if(!account()||localBusy||state.busy||draftBusy||(draftId===row.id&&!canLeaveDraft()))return;const saved=generation,value=await action(()=>api().remove_plugin_draft(row.id,row.revision));if(value&&valid(saved)&&dialog.open){if(draftId===row.id)clearDraft();status("Saved draft removed.");await refreshDrafts();}};
      buttons.append(resume,remove);card.append(buttons);root.append(card);
    }
    paint();
  }
  saveDraftButton.onclick=async()=>{
    if(!account()||localBusy||state.busy||draftBusy)return;
    const saved=generation,request=++draftRequest,manifest=draftManifest(),id=draftId,revision=draftRevision;
    draftBusy=true;review(null);paint();
    try{const value=await action(()=>api().save_plugin_draft(manifest,id,revision));if(value&&valid(saved)&&request===draftRequest&&dialog.open&&!$("plugin-draft").hidden){draftId=value.id;draftRevision=value.revision;draftDirty=false;noteDraft();status(value.valid?"Draft saved. Review and install when ready.":"Draft saved. Before installation: "+value.validation_error);await refreshDrafts();}}
    finally{if(valid(saved)){draftBusy=false;paint();}}
  };
  $("plugin-draft-review").onclick=async()=>{
    const saved=generation,request=++draftRequest,manifest=draftManifest();
    draftBusy=true;paint();
    try{const value=await action(()=>api().review_plugin_draft(manifest));if(valid(saved)&&request===draftRequest&&dialog.open&&!$("plugin-draft").hidden){review(value||null);if(!value)status(uiError||"Review the package fields.");}}
    finally{if(valid(saved)){draftBusy=false;paint();}}
  };
  async function refresh(){const saved=generation,rows=await readAction(()=>api().plugin_packages_list());if(!rows||!valid(saved))return;render(rows);await refreshDrafts();if(!discovery.hidden&&dialog.open)await discover();}
  function review(value){
    pending=value;const root=$("plugin-package-review");root.replaceChildren();root.hidden=!value;if(!value)return;
    const m=value.manifest,card=el("section","section-card");
    card.append(el("h3","",m.name+" · "+m.version),el("p","caption",m.description),el("p","caption","ID: "+m.id+" · SHA-256: "+value.digest),
      el("p","note",(value.previous_version?"Update from "+value.previous_version:"New installation")+" · Changed: "+(value.changed_fields.join(", ")||"none")));
    const instructions=el("pre","artifact-prose",m.instructions);instructions.style.maxHeight="260px";instructions.style.overflow="auto";
    card.append(el("strong","","Instructions"),instructions);panels.describe(card,m);
    if(value.previous_version&&Array.isArray(value.field_changes)){
      const changes=el("details");changes.append(el("summary","","Inspect exact field changes"));
      for(const change of value.field_changes){const group=el("section","section-card");group.append(el("strong","",change.field));for(const [label,item] of [["Before",change.before],["After",change.after]]){const block=el("pre","artifact-prose",typeof item==="string"?item:JSON.stringify(item,null,2));block.style.maxHeight="220px";block.style.overflow="auto";group.append(el("p","caption",label),block);}changes.append(group);}card.append(changes);
    }
    for(const ext of m.extensions)card.append(el("p","caption",ext.name+" · "+ext.endpoint+" · "+ext.authentication+" · Suggested tools: "+(ext.tools.join(", ")||"none")));
    if(m.integrations?.length)card.append(el("p","caption","Integrations · "+m.integrations.join(", ")));
    if(m.providers.length)card.append(el("p","caption","Suggested providers: "+m.providers.join(", ")));
    card.append(el("p","note",value.notice));
    if(value.catalog_source)card.append(el("p","caption",(value.catalog_source.publisher?"Signed catalog · ":"Unverified catalog: ")+value.catalog_source.title+" · "+value.catalog_source.source),el("p","caption","Catalog SHA-256: "+value.catalog_source.digest));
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
      if(row.origin){card.append(el("p","caption","Origin: "+row.origin.kind.replaceAll("_"," ")+(row.origin.source?" · "+row.origin.source:"")+(row.origin.restored_revision?" · restored revision "+row.origin.restored_revision:"")),el("p","caption","Package SHA-256: "+row.digest+(row.origin.signing_fingerprint?" · Matched signing key "+row.origin.signing_fingerprint:" · Publisher identity is unverified.")));if(row.origin.catalog_digest)card.append(el("p","caption","Source catalog SHA-256: "+row.origin.catalog_digest));}
      const details=el("details"),summary=el("summary","","View installed instructions");details.append(summary,el("pre","artifact-prose",m.instructions));panels.describe(details,m);card.append(details);panels.installed(row,buttons);
      for(const ext of row.readiness.extensions){
        const line=el("div","section-card");line.append(el("strong","",ext.name),el("p","caption",ext.endpoint),el("p","caption",ext.state.replaceAll("_"," ")+(ext.missing_tools.length?" · Missing tools: "+ext.missing_tools.join(", "):"")+(ext.disabled_tools.length?" · Disabled tools: "+ext.disabled_tools.join(", "):"")));
        const setup=el("button","",ext.connection_id?"Review allowed tools":"Set up connection");
        setup.onclick=()=>{if(localBusy||state.busy||draftBusy||!canLeaveDraft())return;dialog.close();showDialog("capabilities-dialog");if(ext.connection_id){$("extension-manage-choice").value=ext.connection_id;$("extension-manage-open").click();}else{$("extension-name").value=ext.name;$("extension-endpoint").value=ext.endpoint;$("extension-token").checked=ext.authentication==="bearer";$("extension-name").closest("details").open=true;$("extension-name").focus();status("");}};
        line.append(setup);if(ext.authentication==="oauth")line.append(el("p","caption","Use Connect with OAuth in Capabilities after registering the service's public client."));card.append(line);
      }
      if(m.integrations?.length)card.append(el("p","caption","Integrations · "+m.integrations.join(", ")));
      for(const provider of row.readiness.providers){const line=el("p","caption",provider.id+" · "+(provider.connected?"connected":"setup needed"));card.append(line);}
      if(m.providers.length){const setup=el("button","","Open provider setup");setup.onclick=()=>{if(localBusy||state.busy||draftBusy||!canLeaveDraft())return;dialog.close();$("capabilities-dialog").close();$("setup-open").click();};buttons.append(setup);}
      const history=el("button","","Version history"),exporter=el("button","","Export package"),remove=el("button","","Remove"),historyRoot=el("div");
      history.onclick=async()=>{const saved=generation,entries=await readAction(()=>api().plugin_package_history(m.id));if(!entries||!valid(saved))return;historyRoot.replaceChildren();for(const item of entries){const line=el("div","section-row"),restore=el("button","","Review restore");line.append(el("span","grow",item.version+" · Revision "+item.revision));restore.disabled=item.revision===row.revision;restore.onclick=async()=>{if(localBusy||state.busy||draftBusy||!canLeaveDraft())return;const token=generation,value=await action(()=>api().review_plugin_restore(m.id,item.revision));if(value&&valid(token))review(value);};line.append(restore);historyRoot.append(line);}};
      exporter.onclick=()=>action(()=>api().export_plugin_package(m.id));
      remove.onclick=async()=>{const saved=generation,value=await action(()=>api().remove_plugin_package(m.id,row.revision));if(value&&valid(saved)){status(value.edited_skill_kept?"Package removed. Its locally edited skill was kept.":"Package and managed skill removed.");review(null);await refresh();}};
      const edit=el("button","","Edit plugin");edit.onclick=()=>openDraft(m);buttons.append(edit,history,exporter,remove);card.append(buttons,historyRoot,el("p","caption",row.readiness.notice));root.append(card);
    }
  }
  const browseAssistants=el("button","","Browse assistant marketplace");
  document.querySelector("#assistants-dialog .dialog-head").append(browseAssistants);
  browseAssistants.onclick=()=>{
    if(!account()||state.busy||localBusy||dialog.open)return;
    // Keep the assistant editor beneath this dialog so unsaved work survives a visit.
    special.value="assistant";changes.checked=false;
    $("plugin-discovery-category").value="all";$("plugin-discovery-search").value="";
    discovery.hidden=false;dialog.showModal();refresh();
  };
  $("plugin-packages-open").onclick=()=>{special.value="";$("capabilities-dialog").close();dialog.showModal();refresh();};
  $("plugin-packages-close").onclick=()=>{if(canLeaveDraft())dialog.close();};
  $("plugin-package-refresh").onclick=refresh;
  $("plugin-package-import").onclick=async()=>{if(!canLeaveDraft())return;clearDraft();review(null);const saved=generation,value=await action(()=>api().review_plugin_package());if(valid(saved)&&dialog.open)review(value||null);};
  $("plugin-package-template").onclick=()=>action(()=>api().export_plugin_package());
  dialog.addEventListener("cancel",event=>{if(!canLeaveDraft())event.preventDefault();});
  dialog.addEventListener("close",()=>{discoveryRequest++;draftsRequest++;clearDraft();review(null);});
  function paint(){const who=account();if(who!==identity){identity=who;generation++;panels.clearSharing();special.value="";clearDraft();review(null);status("");$("plugin-package-list").replaceChildren();$("plugin-saved-draft-list").replaceChildren();$("plugin-catalog-url").value=$("plugin-pin").value="";marketURL.value=pinField.value="";directoryNote.textContent="";changes.checked=false;if(dialog.open)dialog.close();}
    const busy=!who||localBusy||state.busy||draftBusy;panels.paint(busy);browseAssistants.disabled=busy;
    if(!who||!dialog.open){discoveryRows=[];discovery.hidden=true;$("plugin-discovery-list").replaceChildren();$("plugin-discovery-search").value="";}
    discoverButton.disabled=busy;directorySave.disabled=directoryRefresh.disabled=directoryForget.disabled=pinField.disabled=busy;
    for(const id of ["plugin-packages-open","plugin-package-create","plugin-package-import","plugin-package-template","plugin-package-refresh","plugin-draft-review","plugin-draft-save","plugin-draft-cancel","plugin-catalog-url","plugin-catalog-fetch","plugin-catalog-import","plugin-catalog-export","plugin-catalog-clear","plugin-market-url","plugin-market-open"])$(id).disabled=busy;
    for(const button of $("plugin-saved-draft-list").querySelectorAll("button"))button.disabled=busy;
    $("plugin-draft-add-connection").disabled=busy||$("plugin-draft-extensions").children.length>=6;
    for(const input of $("plugin-draft").querySelectorAll("input,textarea,select"))input.disabled=busy;
    for(const button of $("plugin-draft-extensions").querySelectorAll("button"))button.disabled=busy;
  }
  document.addEventListener("april:state",paint);paint();
})();
