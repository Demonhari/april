/* Trusted daily briefing preferences, local previews and reviewed schedules. */
(() => {
  "use strict";
  const dialog = el("dialog", "workspace-dialog"); dialog.id = "briefing-dialog";
  dialog.setAttribute("aria-labelledby", "briefing-heading");
  dialog.innerHTML = `<div class="dialog-head"><h2 id="briefing-heading">Daily briefing</h2><button id="briefing-close">Close</button></div>
    <div class="dialog-body"><p class="note">See what needs attention across your saved work, reminders and ongoing responsibilities. Choose a focus and preview the source records before asking APRIL for a briefing.</p>
    <div class="section-row"><button id="briefing-refresh">Refresh saved evidence</button><button id="briefing-draft">Draft in chat</button><button id="briefing-manage">Manage schedules</button></div>
    <p id="briefing-status" role="status" class="note"></p>
    <details id="briefing-settings"><summary>Briefing preferences</summary>
      <label class="stack-field">Title<input id="briefing-title" maxlength="160"></label>
      <label class="stack-field">Focus<textarea id="briefing-focus" maxlength="3000" rows="3"></textarea></label>
      <div class="field-grid"><label class="stack-field">Timezone<input id="briefing-timezone" maxlength="100" placeholder="Asia/Kolkata"></label>
      <label class="stack-field">Maximum preview items<select id="briefing-limit"><option>10</option><option selected>20</option><option>40</option></select></label></div>
      <div id="briefing-sections" class="section-row">
        <label class="check-label"><input type="checkbox" value="work">Work items</label>
        <label class="check-label"><input type="checkbox" value="reminders">Reminders</label>
        <label class="check-label"><input type="checkbox" value="responsibilities">Responsibilities</label>
        <label class="check-label"><input type="checkbox" value="schedules">Schedules</label>
      </div><p class="caption">Selected categories include new records added later. This preview reads saved metadata. Email, calendar and web information require separately selected tools when you send or schedule a briefing.</p>
      <div class="section-row"><button id="briefing-save">Save preferences</button><button id="briefing-reload-profile">Reload saved preferences</button></div>
    </details>
    <p id="briefing-coverage" class="caption"></p><div id="briefing-items"></div>
    <details id="briefing-schedule-settings"><summary>Schedule a daily briefing</summary>
      <label class="stack-field">Model<select id="briefing-model"></select></label>
      <label class="stack-field">Read-only apps<select id="briefing-apps"></select></label>
      <label class="check-label"><input id="briefing-web" type="checkbox">Allow web search</label>
      <label class="stack-field">First run (your local time)<input id="briefing-when" type="datetime-local"></label>
      <p class="caption">New schedules repeat at the equivalent clock time in the saved briefing timezone. Existing elapsed-time schedules keep their original rule until reviewed again. Your Mac must be awake, connected and signed in. Closing the window requires the separately enabled background agent. Review the exact scope before scheduling.</p>
      <button id="briefing-schedule" class="primary">Review and schedule</button>
    </details><div id="briefing-scheduled"></div></div>`;
  document.body.append(dialog);
  const open = el("button", "", "Daily briefing"); open.id = "briefing-open";
  document.querySelector(".workspace-nav").append(open);
  let identity = null, generation = 0, request = 0, data = null, dirty = false;
  let editRevision = null, editVersion = 0, editedFields = new Set();
  const scope = () => state.connected ? capabilities().account_scope || state.email : null;
  const valid = token => token === generation && !!scope() && dialog.open;
  const status = text => $("briefing-status").textContent = text;
  function spec() {
    return {title: $("briefing-title").value, focus: $("briefing-focus").value, timezone: $("briefing-timezone").value,
      max_items: Number($("briefing-limit").value), sections: [...$("briefing-sections").querySelectorAll("input:checked")].map(input => input.value)};
  }
  function fill(profile) {
    for (const key of ["title", "focus", "timezone"]) $("briefing-" + key).value = profile.spec[key];
    $("briefing-limit").value = String(profile.spec.max_items);
    for (const input of $("briefing-sections").querySelectorAll("input")) input.checked = profile.spec.sections.includes(input.value);
    dirty = false; editRevision = profile.revision; editedFields.clear();
  }
  function paint() {
    const who = scope();
    if (who !== identity) {
      identity = who; generation++; request++; data = null; dirty = false; editRevision = null; editVersion++; editedFields.clear(); dialog.close();
      for (const key of ["title", "focus", "timezone", "when"]) $("briefing-" + key).value = "";
      for (const id of ["briefing-items", "briefing-scheduled", "briefing-model", "briefing-apps"]) $(id).replaceChildren();
      $("briefing-coverage").textContent = ""; status("");
      for (const input of $("briefing-sections").querySelectorAll("input")) input.checked = false;
      $("briefing-web").checked = false;
    }
    const busy = !who || localBusy || state.busy;
    open.disabled = busy;
    for (const id of ["briefing-refresh", "briefing-manage"]) $(id).disabled = busy;
    $("briefing-save").disabled = busy || !data;
    $("briefing-reload-profile").disabled = busy || !data;
    $("briefing-draft").disabled = busy || !data || dirty;
    $("briefing-schedule").disabled = busy || !data?.profile.revision || dirty || (data?.schedules || []).some(row => row.enabled || row.state === "running");
    for (const button of $("briefing-items").querySelectorAll("button")) button.disabled = busy;
  }
  function render() {
    const items = $("briefing-items"); items.replaceChildren();
    $("briefing-coverage").textContent = `${data.local_date} · ${data.profile.spec.timezone} · ${data.shown} of ${data.total} matching items${data.truncated ? " · partial view" : ""}. ${data.note}`;
    const routes = {work: "work-board", reminders: "reminders", responsibilities: "responsibilities-open", schedules: "schedules"};
    for (const row of data.items) {
      const card = el("section", "section-card"), controls = el("div", "section-row"), inspect = el("button", "", "Open " + row.kind.replaceAll("_", " "));
      card.append(el("strong", "", row.title), el("p", "caption", row.kind + " · " + row.status.replaceAll("_", " ")), el("p", "note", row.detail));
      inspect.onclick = () => { dialog.close(); $(routes[row.kind])?.click(); }; controls.append(inspect);
      if (row.chat_id) {
        const result = el("button", "", "Open saved result");
        result.onclick = () => { dialog.close(); select(row.chat_id); }; controls.append(result);
      }
      card.append(controls); items.append(card);
    }
    if (!data.items.length) items.append(el("p", "caption", "No matching saved items. You can still ask for a briefing using the focus and tools you choose."));
    const schedules = $("briefing-scheduled"); schedules.replaceChildren();
    for (const row of data.schedules || []) {
      const line = el("p", "caption", row.title + " · " + row.state + " · " + (row.enabled ? "next run " + new Date(row.next_due * 1000).toLocaleString() : row.state === "complete" ? "no next run" : "not scheduled to run") + " · preferences revision " + row.profile_revision);
      schedules.append(line);
    }
    paint();
  }
  async function refresh({discard = false} = {}) {
    const token = generation, serial = ++request, startedEditing = editVersion;
    const value = await readAction(() => api().briefing_state());
    if (!value || !valid(token) || serial !== request) return;
    data = value;
    if (!dirty || discard && startedEditing === editVersion) {
      fill(value.profile);
      if (discard) status("Saved preferences reloaded. Review them before making changes.");
    }
    else if (editRevision === null) {
      // The first preview can arrive after typing starts. Fill untouched
      // fields, retaining only the owner's newer edits against this revision.
      const typed = spec(), changed = new Set(editedFields);
      fill({revision:value.profile.revision,spec:{...value.profile.spec,...Object.fromEntries([...changed].map(key => [key, typed[key]]))}});
      dirty = true; editedFields = changed;
    } else if (editRevision !== value.profile.revision) {
      status("Saved preferences changed while you were editing. Your draft still uses revision " + editRevision + ". Reload saved preferences before saving a new version.");
    }
    render();
  }
  open.onclick = async () => {
    generation++; data = null; dirty = false; editRevision = null; editVersion++; editedFields.clear(); status("");
    for (const key of ["title", "focus", "timezone"]) $("briefing-" + key).value = "";
    $("briefing-limit").value = "20";
    for (const input of $("briefing-sections").querySelectorAll("input")) input.checked = false;
    $("briefing-items").replaceChildren(); $("briefing-scheduled").replaceChildren();
    $("briefing-coverage").textContent = "Loading saved briefing preferences and evidence…";
    dialog.showModal();
    const models = $("briefing-model"); models.replaceChildren();
    for (const row of state.models || []) { const option = el("option", "", row.label || row.slug); option.value = row.slug; models.append(option); } models.value = model();
    const apps = $("briefing-apps"); apps.replaceChildren();
    for (const row of $("connector").options) { const option = el("option", "", row.textContent); option.value = row.value; option.disabled = row.disabled; apps.append(option); } apps.value = "";
    $("briefing-web").checked = false;
    const next = new Date(); next.setDate(next.getDate() + 1); next.setHours(8, 0, 0, 0);
    $("briefing-when").value = new Date(next.getTime() - next.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    paint(); await refresh();
    if (data && !data.profile.revision) $("briefing-settings").open = true;
  };
  $("briefing-close").onclick = () => dialog.close();
  dialog.addEventListener("close", () => { generation++; request++; });
  $("briefing-refresh").onclick = () => refresh();
  $("briefing-reload-profile").onclick = () => refresh({discard:true});
  $("briefing-manage").onclick = () => { dialog.close(); $("schedules").click(); };
  function preferencesEdited(event) {
    const key = {"briefing-title":"title","briefing-focus":"focus","briefing-timezone":"timezone","briefing-limit":"max_items"}[event.target.id];
    if (key) editedFields.add(key);
    else if (event.target.closest("#briefing-sections")) editedFields.add("sections");
    dirty = true; editVersion++; status("Unsaved preferences. Save them before drafting or scheduling."); paint();
  }
  $("briefing-settings").addEventListener("input", preferencesEdited);
  $("briefing-settings").addEventListener("change", preferencesEdited);
  $("briefing-save").onclick = async () => {
    if (!data) return;
    const token = generation, submitted = spec(), revision = editRevision;
    const value = await action(() => api().save_briefing_profile(submitted, revision), true);
    if (!value || !valid(token)) return;
    data.profile = value; editRevision = value.revision;
    if (JSON.stringify(spec()) === JSON.stringify(submitted)) { dirty = false; editedFields.clear(); }
    status(dirty ? "Earlier preferences saved. Save your newer edits before drafting." : "Preferences saved. Existing briefing schedules pause when the preferences change.");
    await refresh();
  };
  $("briefing-draft").onclick = async () => {
    if (!data || dirty) return;
    const token = generation, revision = data.profile.revision, evidence = data.evidence_digest;
    const value = await readAction(() => api().prepare_briefing_draft(revision, evidence));
    if (!value || !valid(token) || dirty || data?.profile.revision !== revision || data?.evidence_digest !== evidence) return;
    const composer = $("input"); composer.value = composer.value.trim() ? composer.value.trimEnd() + "\n\n" + value.prompt : value.prompt;
    composer.dispatchEvent(new Event("input", {bubbles: true})); dialog.close(); composer.focus();
  };
  $("briefing-schedule").onclick = async () => {
    if (!data || dirty) return;
    const date = new Date($("briefing-when").value);
    if (!Number.isFinite(date.getTime())) { status("Choose a valid first run time."); return; }
    const token = generation, result = await action(() => api().schedule_daily_briefing(data.profile.revision, $("briefing-model").value,
      $("briefing-apps").value, $("briefing-web").checked, date.toISOString()));
    if (!result || !valid(token)) return; status(result.note); await refresh();
  };
  document.addEventListener("april:state", paint); paint();
})();
