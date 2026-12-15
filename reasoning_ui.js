/* Trusted model catalog drives the effort picker; unknown options never map. */
(() => {
  "use strict";
  const labels = Object.freeze({none:"No extra reasoning",minimal:"Minimal",low:"Low",medium:"Medium",high:"High",xhigh:"Extra high",max:"Max"});
  function available(row) {
    const levels = Array.isArray(row?.reasoning_levels) ? row.reasoning_levels : [];
    return Object.keys(labels).filter(level => levels.includes(level));
  }
  window.APRILReasoningCapabilities = {available};
  const picker = document.getElementById("effort"), modelPicker = document.getElementById("model");
  if (!picker || !modelPicker) return;
  const note = document.createElement("div"); note.id = "reasoning-guidance"; note.className = "caption";
  note.setAttribute("role","status"); picker.parentElement.append(note);
  let previousKey = "";
  function render() {
    const row = (state.models || []).find(entry => entry.slug === modelPicker.value);
    const levels = available(row), key = JSON.stringify([row?.slug,levels,state.connected]);
    if (key !== previousKey) {
      const selected = picker.value; picker.replaceChildren();
      const automatic = document.createElement("option"); automatic.value = "auto"; automatic.textContent = "Auto effort"; picker.append(automatic);
      for (const level of levels) {
        const option = document.createElement("option"); option.value = level; option.textContent = labels[level]; picker.append(option);
      }
      picker.value = levels.includes(selected) ? selected : "auto";
      note.textContent = levels.length ? "Choose the thinking level for this model. Higher levels can take longer and use more of your plan." : "This model has not supplied supported thinking levels. Auto uses the model's default.";
      previousKey = key;
    }
    picker.disabled = !state.connected || !!(localBusy || state.busy) || !levels.length;
  }
  const previousModels = paintModels; paintModels = function(){previousModels();render();};
  const previousControls = paintControls; paintControls = function(){previousControls();render();};
  modelPicker.addEventListener("change",render); render();
})();

// The native controller selects from the approved pair only on new saved turns.
(() => {
  "use strict";
  if (!document.getElementById("pair-options")) return;
  const primary=$("pair-everyday"), deep=$("pair-complex"), status=$("model-pair-status");
  let signature="", scope="", last=null;
  function refreshPair(){
    const blocked=!state.connected||state.private_chat||state.private||state.temporary;
    const key=JSON.stringify([accountGeneration,current,!!blocked]);
    if(scope!==key){scope=key;last=null;}
    const active=!blocked && state.model_pair;
    const catalog=blocked?[]:state.models||[];
    const next=JSON.stringify([accountGeneration,catalog,active]);
    if(next!==signature){
      signature=next;last=null;
      for(const field of [primary,deep]){
        field.replaceChildren();
        for(const m of catalog){
          const option=el("option","",m.label||m.slug);option.value=m.slug;field.append(option);
        }
      }
      primary.value=active?.everyday||model();
      deep.value=active?.complex||catalog.find(m=>m.slug!==primary.value)?.slug||"";
    }
    const disabled=!!(blocked||localBusy||state.busy);
    primary.disabled=deep.disabled=disabled;
    $("pair-save").disabled=disabled||!primary.value||!deep.value||primary.value===deep.value;
    $("pair-clear").disabled=disabled||!active;
    $("pair-adjust").disabled=disabled;
    const enabled=active&&model()===active.everyday&&$("experience").value==="auto"&&$("effort").value==="auto";
    const available=enabled&&catalog.some(m=>m.slug===active.complex);
    status.textContent=blocked?"Open a regular saved chat.":catalog.length<2&&!active?
      "Two available models are needed.":!active?"Switching is off.":
      !catalog.some(m=>m.slug===active.everyday)?"Everyday model unavailable. Change or clear the saved pair.":!enabled?
      "Select "+active.everyday+", Auto and Auto effort to use the saved pair.":available?
      "Switching is enabled for this account.":"Second model unavailable. Refresh the catalog or change the pair.";
    $("auto-picker").hidden=!enabled;
    $("pair-selection").textContent=!enabled?"":!available?"Using "+model()+" · second model unavailable":
      last?"Last selection · "+last.selected+" · "+last.effort+" effort":"Auto · "+active.everyday+" / "+active.complex;
  }
  window.aprilModelSelection=selection=>{refreshPair();last=selection||null;refreshPair();};
  $("pair-save").onclick=async()=>{
    const everyday=primary.value, complex=deep.value;
    if(await action(()=>api().set_model_pair(everyday,complex))){
      $("model").value=everyday;$("model").dispatchEvent(new Event("change"));
      $("experience").value="auto";$("effort").value="auto";
      $("experience").dispatchEvent(new Event("change"));refreshPair();
    }
  };
  $("pair-clear").onclick=()=>action(()=>api().set_model_pair("",""));
  $("pair-adjust").onclick=()=>{$("turn-options-dialog").showModal();$("effort").focus();};
  for(const field of [primary,deep,$("model"),$("experience"),$("effort")]){
    field.addEventListener("change",refreshPair);
  }
  document.addEventListener("april:state",refreshPair);
  refreshPair();
})();
