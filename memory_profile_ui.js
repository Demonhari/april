/* Model-assisted profile drafts: selected sources, actual responses, native approval. */
(() => {
  "use strict";
  const panel = el("dialog", "workspace-dialog"); panel.id = "memory-profile-dialog";
  panel.setAttribute("aria-labelledby", "memory-profile-title");
  panel.innerHTML = `<div class="dialog-head"><h2 id="memory-profile-title">Personal context profiles</h2><button id="memory-profile-close">Close</button></div>
    <div class="dialog-body"><p class="note">Summarize selected approved memories into a profile you can inspect and approve. Your original memories stay available.</p>
    <div class="section-row"><button id="memory-profile-refresh">Refresh profiles</button><button id="memory-profile-schedules">Open schedules</button></div>
    <p id="memory-profile-status" class="caption" role="status"></p><div id="memory-profile-approved"></div>
    <section class="section-card"><h3>Draft from selected memories</h3>
      <label class="stack-field">Project scope<select id="memory-profile-scope"></select></label>
      <div id="memory-profile-sources" style="max-height:30vh;overflow:auto"></div>
      <label class="stack-field">Model<select id="memory-profile-model"></select></label>
      <button id="memory-profile-start" class="primary">Review sources and draft profile</button>
      <details><summary>Recurring draft refresh</summary><p class="caption">Refreshes read current approved versions of these same memories. Each new profile needs separate approval. The Mac must be awake and signed in.</p>
        <div class="field-grid"><label>First refresh<input id="memory-profile-when" type="datetime-local"></label><label>Repeat every hours<input id="memory-profile-interval" type="number" min="1" max="8784" value="168"></label></div>
        <button id="memory-profile-schedule">Review refresh schedule</button></details>
    </section><h3>Drafts awaiting review</h3><div id="memory-profile-drafts"></div></div>`;
  document.body.append(panel);
  const review = el("dialog", "workspace-dialog"); review.id = "memory-profile-review-dialog";
  review.setAttribute("aria-labelledby", "memory-profile-review-title");
  review.innerHTML = '<div class="dialog-head"><h2 id="memory-profile-review-title">Review profile and citations</h2><button id="memory-profile-review-close">Close</button></div><div class="dialog-body"><p id="memory-profile-review-note" class="note"></p><div id="memory-profile-review-statements"></div><button id="memory-profile-approve" class="primary">Approve with native confirmation</button></div>';
  document.body.append(review);
  const open = el("button", "", "Personal context profiles"); open.id = "memory-profile-open";
  $("memory-dialog").querySelector(".dialog-body").prepend(open);
  let identity = null, generation = 0, request = 0, data = null, pending = null;
  const scope = () => state.connected && !state.private_chat ? capabilities().account_scope || state.email : null;
  const valid = token => token === generation && !!scope();
  const selected = () => [...$("memory-profile-sources").querySelectorAll("input:checked")].map(node => ({id: node.value, revision: Number(node.dataset.revision)}));
  const button = (label, handler) => { const value = el("button", "", label); value.onclick = handler; return value; };
  function clear() {
    generation++; request++; data = pending = null;
    panel.close(); review.close();
    for (const id of ["memory-profile-approved", "memory-profile-sources", "memory-profile-drafts", "memory-profile-review-statements", "memory-profile-scope", "memory-profile-model"]) $(id).replaceChildren();
    $("memory-profile-status").textContent = $("memory-profile-review-note").textContent = "";
  }
  function paint() {
    const who = scope(); if (who !== identity) { identity = who; clear(); }
    const busy = !who || localBusy || state.busy;
    open.disabled = busy;
    for (const id of ["memory-profile-refresh", "memory-profile-start", "memory-profile-schedule"]) $(id).disabled = busy || (id !== "memory-profile-refresh" && selected().length < 2);
    $("memory-profile-approve").disabled = busy || !pending;
    for (const node of panel.querySelectorAll("button[data-profile-action]")) node.disabled = busy;
  }
  function paintSources() {
    const project = $("memory-profile-scope").value, root = $("memory-profile-sources"); root.replaceChildren();
    for (const row of (data?.sources || []).filter(row => (row.scope_project || "") === project)) {
      const label = el("label", "check-label"), input = el("input"); input.type = "checkbox"; input.value = row.id; input.dataset.revision = row.revision;
      input.onchange = paint;
      label.append(input, document.createTextNode(row.memory_key + ": " + row.content)); root.append(label);
    }
    if (!root.childElementCount) root.append(el("p", "caption", "Approve at least two memories in this scope first."));
    paint();
  }
  function render() {
    $("memory-profile-status").textContent = data.note || "";
    const projects = [...new Set((data.sources || []).map(row => row.scope_project || ""))];
    const selectedScope = $("memory-profile-scope").value; $("memory-profile-scope").replaceChildren();
    for (const name of projects) { const option = el("option", "", name || "Personal · all projects when relevant"); option.value = name; $("memory-profile-scope").append(option); }
    if (projects.includes(selectedScope)) $("memory-profile-scope").value = selectedScope;
    const models = $("memory-profile-model"), chosen = models.value || model(); models.replaceChildren();
    for (const row of state.models || []) { const option = el("option", "", row.label || row.slug); option.value = row.slug; models.append(option); } models.value = chosen;
    paintSources();
    const approved = $("memory-profile-approved"); approved.replaceChildren();
    for (const row of data.profiles || []) {
      const card = el("section", "section-card"); card.append(el("h3", "", row.scope_project || "Personal profile"));
      card.append(el("p", "caption", "Revision " + row.revision + " · " + (!row.enabled ? "disabled" : row.current ? "current and approved" : "inactive: a source changed or expired")));
      for (const item of row.profile?.statements || []) card.append(el("p", "", item.section + ": " + item.text));
      if (row.enabled) {
        const disable = button("Disable this profile", async () => { const token = generation; const value = await action(() => api().disable_memory_profile(row.scope_project, row.revision), true); if (value && valid(token)) await refresh(); });
        disable.dataset.profileAction = "true"; card.append(disable);
      }
      approved.append(card);
    }
    const drafts = $("memory-profile-drafts"); drafts.replaceChildren();
    for (const row of data.drafts || []) {
      const card = el("section", "section-card"), controls = el("div", "section-row");
      card.append(el("strong", "", (row.scope_project || "Personal profile") + " · " + row.model), el("p", "caption", new Date(row.created * 1000).toLocaleString()), el("p", "note", row.note));
      controls.append(button("Open draft chat", () => { panel.close(); $("memory-dialog").close(); select(row.chat_id); }));
      if (row.state === "ready") {
        const inspect = button("Review profile", async () => {
          const token = generation; const value = await readAction(() => api().prepare_memory_profile(row.id));
          if (!value || !valid(token)) return; pending = value;
          $("memory-profile-review-note").textContent = value.note + (value.omitted_sources ? " " + value.omitted_sources + " selected memory record(s) were not used." : "");
          const root = $("memory-profile-review-statements"); root.replaceChildren();
          const sources = new Map((value.sources || []).map(source => [source.id, source]));
          for (const statement of value.profile?.statements || []) {
            const item = el("section", "section-card"); item.append(el("h3", "", statement.section), el("p", "", statement.text));
            for (const reference of statement.sources || []) {
              const source = sources.get(reference.id); item.append(el("p", "caption", (source?.memory_key || reference.id) + " · revision " + (source?.revision || "") + ": “" + reference.quote + "”"));
            }
            root.append(item);
          }
          review.showModal(); paint();
        }); inspect.dataset.profileAction = "true"; controls.append(inspect);
      }
      const discard = button("Remove draft entry", async () => { const token = generation; const value = await action(() => api().discard_memory_profile_draft(row.id), true); if (value && valid(token)) await refresh(); });
      discard.dataset.profileAction = "true"; controls.append(discard);
      card.append(controls); drafts.append(card);
    }
    if (!drafts.childElementCount) drafts.append(el("p", "caption", "No profile drafts yet. Draft from selected memories or review a recurring refresh."));
    paint();
  }
  async function refresh() {
    const token = generation, serial = ++request;
    const value = await readAction(() => api().memory_profile_state());
    if (!value || !valid(token) || serial !== request) return;
    data = value; render();
  }
  open.onclick = async () => { panel.showModal(); await refresh(); };
  $("memory-profile-close").onclick = () => panel.close();
  $("memory-profile-review-close").onclick = () => { pending = null; review.close(); };
  review.addEventListener("cancel", () => { pending = null; });
  $("memory-profile-refresh").onclick = refresh; $("memory-profile-scope").onchange = paintSources;
  $("memory-profile-schedules").onclick = () => { panel.close(); $("memory-dialog").close(); $("schedules").click(); };
  $("memory-profile-start").onclick = async () => {
    const token = generation, value = await action(() => api().start_memory_profile(selected(), $("memory-profile-model").value));
    if (!value || !valid(token)) return;
    $("memory-profile-status").textContent = "Drafting in a saved chat. Refresh after it completes, then review its wording and citations.";
    await refresh();
  };
  $("memory-profile-approve").onclick = async () => {
    if (!pending) return; const token = generation, id = pending.review_id; pending = null; paint();
    const value = await action(() => api().approve_memory_profile(id));
    if (valid(token)) { review.close(); if (value) await refresh(); }
  };
  $("memory-profile-schedule").onclick = async () => {
    const when = new Date($("memory-profile-when").value), hours = Number($("memory-profile-interval").value), token = generation;
    if (!Number.isFinite(when.getTime()) || !Number.isInteger(hours) || hours < 1 || hours > 8784) { $("memory-profile-status").textContent = "Choose a future time and a whole number of hours."; return; }
    const value = await action(() => api().schedule_memory_profile(selected(), $("memory-profile-model").value, when.toISOString(), hours * 3600));
    if (value && valid(token)) $("memory-profile-status").textContent = value.note;
  };
  const start = new Date(Date.now() + 3600000); start.setMinutes(start.getMinutes() - start.getTimezoneOffset()); $("memory-profile-when").value = start.toISOString().slice(0, 16);
  document.addEventListener("april:state", paint); paint();
})();
