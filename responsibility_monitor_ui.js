/* Trusted recurring read-only checks for an explicitly reviewed objective. */
(() => {
  "use strict";
  const dialog = el("dialog", "workspace-dialog"); dialog.id = "responsibility-monitor-dialog";
  dialog.setAttribute("aria-labelledby", "responsibility-monitor-title");
  dialog.innerHTML = `<div class="dialog-head"><h2 id="responsibility-monitor-title">Schedule responsibility check</h2><button id="responsibility-monitor-close">Cancel</button></div>
    <div class="dialog-body"><p id="responsibility-monitor-objective" class="note"></p>
    <p id="responsibility-monitor-cadence" class="caption"></p>
    <label class="stack-field">Model<select id="responsibility-monitor-model"></select></label>
    <label class="stack-field">Read-only apps<select id="responsibility-monitor-apps" multiple size="4"></select></label>
    <p class="caption">Select one app or hold Command to select several. Include Gmail to enable an inbox arrival rule after scheduling.</p>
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
    const selected = [...$("responsibility-monitor-apps").selectedOptions].map(option => option.value).sort();
    if (selected.length > 1 && (selected.includes("") || selected.includes("all"))) {
      $("responsibility-monitor-result").textContent = "Choose specific apps, all apps or no apps separately.";
      return;
    }
    const connector = selected.length > 1 ? "apps:" + selected.join(",") : selected[0] || "";
    const row = pending, token = generation;
    const result = await action(() => api().monitor_responsibility(row.id, row.revision, row.review_digest,
      $("responsibility-monitor-model").value, connector,
      $("responsibility-monitor-web").checked, date.toISOString()));
    if (!result || token !== generation || !state.connected) return;
    pending = null; $("responsibility-monitor-result").textContent = result.note;
    document.dispatchEvent(new CustomEvent("april:responsibility-scheduled")); paint();
  };
  document.addEventListener("april:state", paint); paint();
})();

/* Schedule templates only populate a draft. Import never creates a schedule. */
(() => {
  "use strict";
  const list = $("schedule-list"), dialog = $("schedules-dialog");
  const box = el("details", "section-card"), heading = el("summary", "", "Import a schedule template");
  const info = el("p", "caption"), field = el("textarea"), note = el("p", "note");
  const copy = el("button", "", "Copy reviewed template"), load = el("button", "", "Review as new schedule");
  field.rows = 8; field.maxLength = 50000;
  field.setAttribute("aria-label", "Schedule template JSON"); note.setAttribute("role", "status");
  box.append(heading, info, field, copy, load, note); list.before(box);
  let scope, serial = 0;
  function clear() {
    serial++; box.open = false; note.textContent = ""; field.value = ""; copy.hidden = true;
    heading.textContent = "Import a schedule template";
    info.textContent = "Paste a template from someone you trust. Review the instructions before selecting your own model, apps and start time.";
  }
  function paint() {
    const account = state.connected && !state.private_chat ? capabilities().account_scope || state.email : null;
    if (account !== scope) { scope = account; clear(); }
    const busy = !scope || localBusy || state.busy;
    box.hidden = !scope;
    load.disabled = copy.disabled = busy;
    Array.from(list.children).forEach((card, index) => {
      const row = (capabilities().schedules || [])[index];
      if (!row || !card.classList.contains("section-card")) return;
      let share = card.querySelector("[data-share-schedule]");
      if (!share) {
        share = el("button", "", "Prepare shareable template");
        share.dataset.shareSchedule = row.id;
        card.append(share);
        share.onclick = async () => {
          clear(); const token = serial;
          const value = await readAction(() => api().schedule_template("export", row.id));
          if (serial !== token || !scope || !dialog.open) return;
          box.open = true;
          if (value) {
            heading.textContent = "Review schedule template";
            info.textContent = "Remove private details before copying. Automatic filtering can miss sensitive information. Only the title, instructions, interval and watch limit are included. Match text, app access, first run and permissions stay here.";
            field.value = value; copy.hidden = false;
          } else note.textContent = uiError || "This schedule cannot be shared.";
          box.scrollIntoView({block:"nearest"});
        };
      }
      share.disabled = busy;
    });
  }
  async function checked() {
    const token = serial, text = field.value;
    const value = await readAction(() => api().schedule_template("import", text));
    if (serial !== token || !scope || !dialog.open || field.value !== text) return null;
    note.textContent = value ? "" : uiError || "Check the template format.";
    return value;
  }
  copy.onclick = async () => {
    const value = await checked();
    if (value) await copyNative(JSON.stringify(value, null, 2), copy);
  };
  load.onclick = async () => {
    const value = await checked(); if (!value) return;
    const repeat = $("schedule-repeat");
    if ($("schedule-title").value || $("schedule-prompt").value) {
      note.textContent = "Save or clear your existing schedule draft before loading this one.";
      return;
    }
    for (const option of repeat.querySelectorAll("[data-template]")) option.remove();
    if (![...repeat.options].some(option => Number(option.value) === value.interval_seconds)) {
      const custom = new Option("Every " + value.interval_seconds + " seconds", String(value.interval_seconds));
      custom.dataset.template = "1"; repeat.add(custom);
    }
    $("schedule-title").value = value.title; $("schedule-prompt").value = value.prompt;
    repeat.value = String(value.interval_seconds);
    $("schedule-when").value = ""; $("schedule-connector").value = ""; $("schedule-web").checked = false;
    $("watch-limit").value = String(value.watch_limit); $("watch-match").value = "";
    $("watch-limit").closest("details").open = value.watch_limit > 0;
    $("schedule-title").closest("details").open = true;
    note.textContent = "Draft only. Choose a first run, model and app access. For finite watches, add a new match or leave blank to stop on change.";
    $("schedule-title").focus();
  };
  field.addEventListener("input", () => { serial++; note.textContent = ""; });
  dialog.addEventListener("close", clear);
  document.addEventListener("april:state", paint);
  $("schedules").addEventListener("click", paint);
  paint();
})();
