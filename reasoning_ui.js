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
