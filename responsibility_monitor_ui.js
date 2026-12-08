/* Trusted recurring read-only checks for an explicitly reviewed objective. */
(() => {
  "use strict";
  const dialog = el("dialog", "workspace-dialog"); dialog.id = "responsibility-monitor-dialog";
  dialog.setAttribute("aria-labelledby", "responsibility-monitor-title");
  dialog.innerHTML = `<div class="dialog-head"><h2 id="responsibility-monitor-title">Schedule responsibility check</h2><button id="responsibility-monitor-close">Cancel</button></div>
    <div class="dialog-body"><p id="responsibility-monitor-objective" class="note"></p>
    <p id="responsibility-monitor-cadence" class="caption"></p>
    <label class="stack-field">Model<select id="responsibility-monitor-model"></select></label>
    <label class="stack-field">Read-only apps<select id="responsibility-monitor-apps"></select></label>
    <label class="check-label"><input id="responsibility-monitor-web" type="checkbox">Allow web search for each check</label>
    <label class="stack-field">First check (your local time)<input id="responsibility-monitor-when" type="datetime-local"></label>
    <p class="caption">Each run uses current saved evidence from the approved links. Objective, cadence, or source changes pause the schedule. Your Mac must be awake and signed in. Review the exact setup in the native confirmation.</p>
    <p id="responsibility-monitor-result" role="status" class="note"></p>
    <button id="responsibility-monitor-create" class="primary">Review and schedule</button></div>`;
  document.body.append(dialog);
  let pending = null, identity = null, generation = 0;
  function paint() {
    const who = state.connected ? capabilities().account_scope || state.email : null;
    if (who !== identity) { identity = who; generation++; pending = null; dialog.close(); $("responsibility-monitor-objective").textContent = ""; $("responsibility-monitor-result").textContent = ""; }
    $("responsibility-monitor-create").disabled = !pending || !state.connected || localBusy || state.busy;
  }
  document.addEventListener("april:responsibility-monitor", event => {
    if (!state.connected || state.busy || localBusy) return;
    pending = event.detail; generation++;
    $("responsibility-monitor-objective").textContent = pending.title + ": " + pending.objective;
    $("responsibility-monitor-cadence").textContent = "Repeat every " + (pending.cadence_seconds / 3600) + " hours, matching this responsibility's reviewed cadence.";
    $("responsibility-monitor-result").textContent = "";
    $("responsibility-monitor-web").checked = false;
    const models = $("responsibility-monitor-model"); models.replaceChildren();
    for (const row of state.models || []) { const option = el("option", "", row.label || row.slug); option.value = row.slug; models.append(option); }
    models.value = model();
    const apps = $("responsibility-monitor-apps"); apps.replaceChildren();
    for (const row of $("connector").options) { const option = el("option", "", row.textContent); option.value = row.value; option.disabled = row.disabled; apps.append(option); }
    apps.value = "";
    const date = new Date(Date.now() + 300000); date.setMinutes(date.getMinutes() - date.getTimezoneOffset());
    $("responsibility-monitor-when").value = date.toISOString().slice(0, 16);
    paint(); dialog.showModal();
  });
  $("responsibility-monitor-close").onclick = () => { pending = null; generation++; dialog.close(); };
  dialog.addEventListener("cancel", () => { pending = null; generation++; });
  $("responsibility-monitor-create").onclick = async () => {
    if (!pending) return;
    const date = new Date($("responsibility-monitor-when").value);
    if (!Number.isFinite(date.getTime())) { $("responsibility-monitor-result").textContent = "Choose a valid first check time."; return; }
    const row = pending, token = generation;
    const result = await action(() => api().monitor_responsibility(row.id, row.revision, row.review_digest,
      $("responsibility-monitor-model").value, $("responsibility-monitor-apps").value,
      $("responsibility-monitor-web").checked, date.toISOString()));
    if (!result || token !== generation || !state.connected) return;
    pending = null; $("responsibility-monitor-result").textContent = result.note;
    document.dispatchEvent(new CustomEvent("april:responsibility-scheduled")); paint();
  };
  document.addEventListener("april:state", paint); paint();
})();
