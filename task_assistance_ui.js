/* Optional local task matching and effort suggestions; no tool grants. */
(() => {
  "use strict";
  const panel = el("section", "section-card"); panel.id = "task-assistance";
  panel.innerHTML = '<h3>Task assistance</h3><label class="check-label"><input id="task-semantic" type="checkbox">Use on-device semantic task matching when available</label><label class="check-label"><input id="task-effort" type="checkbox">Choose a supported thinking effort for this request</label><p class="caption">Task matching uses installed Mac language models and local multilingual fallback. Effort recommendations apply only with Auto selected. These controls do not enable any app or tool.</p><button id="task-preview">Preview task choices</button><div id="task-preview-result" class="note" role="status"></div>';
  $("turn-options-dialog").querySelector(".dialog-body").append(panel);
  let identity = null, request = 0, conversation = null;
  window.aprilPlanningOptions = () => ({semantic_planning: $("task-semantic").checked, adaptive_effort: $("task-effort").checked});
  $("task-preview").onclick = async () => {
    const session = ++request, owner = identity, chat = current, text = $("input").value, model = $("model").value, options = genOptions();
    const guided = () => options.auto_route && $("guided-auto").checked;
    const guidedAtStart=guided();
    const original = JSON.stringify(options);
    if(guided())options.adaptive_effort=true;
    const value = await readAction(() => api().preview_task_settings(text, model, options));
    if (!value || session !== request || owner !== identity || chat !== current || text !== $("input").value || model !== $("model").value || guidedAtStart!==guided() || original !== JSON.stringify(genOptions())) return;
    const root = $("task-preview-result"); root.replaceChildren();
    root.append(el("p", "", "Detected work: " + value.intents.join(", ") + "."));
    if (value.routing) root.append(el("p", "", "Workflow: " + value.routing.mode + ". " + value.routing.reason));
    root.append(el("p", "", "Thinking: " + value.reasoning.effort + ". " + value.reasoning.reason));
    if(guided() && !options.connector && value.routing?.suggested_apps?.length)
      root.append(el("p","caption","Apps mentioned · "+value.routing.suggested_apps.join(", ")+". Review available suggestions when sending."));
    if (value.request?.items?.length) { const list = el("ul"); root.append(el("h4", "", "Your requested outcomes and constraints")); for (const item of value.request.items) list.append(el("li", "", item.quote + (item.truncated ? "…" : ""))); root.append(list); if(value.request.truncated)root.append(el("p","caption","This request checklist is bounded; refer to the full request for remaining requirements.")); }
    for (const step of value.workflow?.steps || []) { root.append(el("p", step.status === "blocked" ? "inline-error" : "note", step.phase + ": " + (step.blocker || step.done_when))); }
    if(value.scope_note)root.append(el("p","caption",value.scope_note));
    root.append(el("p", "caption", value.matching + ". " + (value.semantic?.reason || "") + " No request was sent."));
  };
  for (const id of ["task-semantic", "task-effort", "guided-auto"]) $(id).addEventListener("change",()=>{ request++; $("task-preview-result").replaceChildren(); });
  function paint() {
    const who = state.connected ? capabilities().account_scope || state.email : null;
    if (conversation !== current) { conversation = current; request++; $("task-preview-result").replaceChildren(); }
    if (who !== identity) {
      identity = who; request++;
      $("task-semantic").checked = false; $("task-effort").checked = false;
      $("task-preview-result").replaceChildren();
    }
    for (const id of ["task-semantic", "task-effort", "task-preview"]) $(id).disabled = !who || localBusy || state.busy;
  }
  document.addEventListener("april:state", paint); paint();
})();
