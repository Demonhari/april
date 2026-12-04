/* Reviewed memory, dependency-aware work and evidence-change monitors. */
(() => {
  "use strict";
  if (document.getElementById("memory-work-root")) return;
  const root = el("div"); root.id = "memory-work-root"; document.body.append(root);
  const isBusy = () => localBusy || state.busy || !state.connected;
  const accountScope = () => state.connected ? (capabilities().account_scope || state.email || "") : "";
  let identity = accountScope();
  const button = (label, fn, cls = "") => { const node = el("button", cls, label); node.type = "button"; node.onclick = fn; return node; };
  const field = (label, node) => { const wrap = el("label", "stack-field", label); wrap.append(node); return wrap; };
  const input = (id, tag = "input", max = 2000) => { const node = el(tag); node.id = id; node.maxLength = max; return node; };
  const options = (node, values) => { for (const [value, label] of values) { const option = el("option", "", label); option.value = value; node.append(option); } };
  const makeDialog = (id, title) => {
    const node = el("dialog", "workspace-dialog"); node.id = id;
    const heading = el("h2", "", title); heading.id = id + "-title"; node.setAttribute("aria-labelledby", heading.id);
    const head = el("div", "dialog-head"), body = el("div", "dialog-body"), error = el("div", "inline-error");
    error.setAttribute("role", "status"); error.dataset.memoryError = "true";
    const close = button("Close", () => node.close()); close.dataset.close = id;
    head.append(heading, close); body.append(error); node.append(head, body); root.append(node);
    return {node, body, error};
  };

  let memoryData = {records: [], auto: false}, editing = null, dependencyTask = null, monitoredSchedule = null, summaryChat = null, recoveryPlan = null;
  const memory = makeDialog("memory-dialog", "Memory");
  const memoryOpen = button("Memory", async () => { memory.node.showModal(); await loadMemories(); });
  memoryOpen.id = "memory-open"; $("account-actions").append(memoryOpen);
  memory.body.append(el("p", "note", "Approved memories are used in future messages for this account. Automatic suggestions stay private to this review list until you approve them."));
  const auto = input("memory-auto"); auto.type = "checkbox";
  const autoLabel = el("label", "check-label"); autoLabel.append(auto, document.createTextNode(" Suggest memories from my explicit preferences"));
  const filter = el("select"); filter.id = "memory-filter"; filter.setAttribute("aria-label", "Filter memories");
  options(filter, [["current", "Active and suggested"], ["active", "Approved"], ["suggested", "Needs review"], ["all", "All memories"]]);
  const reload = button("Reload", loadMemories), memoryControls = el("div", "section-row"); memoryControls.append(filter, reload);
  const memoryCount = el("div", "caption"), records = el("div"); records.id = "memory-records";
  memory.body.append(autoLabel, el("p", "caption", "Local extraction recognizes a small set of names, response preferences, time zones and software choices. It skips obvious credentials, sensitive topics, quoted text and code. You can add any other memory yourself."), memoryCount, memoryControls, records);
  const editor = el("section", "section-card"), editorTitle = el("h3", "", "Add memory");
  const key = input("memory-key", "input", 120), content = input("memory-content", "textarea", 2000), category = el("select"); category.id = "memory-category";
  options(category, [["fact", "Fact"], ["preference", "Preference"], ["project", "Project"]]);
  const replace = input("memory-replace"); replace.type = "checkbox";
  const replaceLabel = el("label", "check-label"); replaceLabel.append(replace, document.createTextNode(" Replace other active memories with this key"));
  const cancelEdit = button("New memory", resetEditor);
  const save = button("Save approved memory", async () => {
    const value = await action(() => api().save_memory(key.value, content.value, category.value, editing?.id || null, editing?.revision ?? null, replace.checked));
    if (value) { resetEditor(); await loadMemories(); }
  }, "primary"); save.id = "memory-save";
  const editorActions = el("div", "section-row"); editorActions.append(cancelEdit, save);
  editor.append(editorTitle, field("Memory key", key), field("What APRIL should remember", content), field("Category", category), replaceLabel, editorActions); memory.body.append(editor);
  auto.onchange = async () => { const scope = accountScope(), selected = auto.checked; const result = await action(() => api().set_auto_memory(selected)); if (scope !== accountScope()) return; if (result) memoryData.auto = selected; auto.checked = !!memoryData.auto; };
  filter.onchange = renderMemories;
  function resetEditor() { editing = null; key.value = content.value = ""; category.value = "fact"; replace.checked = false; editorTitle.textContent = "Add memory"; }
  async function loadMemories() {
    const scope = accountScope();
    const result = await action(() => api().memory_state());
    if (scope !== accountScope()) return;
    if (result && Array.isArray(result.records)) { memoryData = result; auto.checked = !!result.auto; renderMemories(); }
  }
  function renderMemories() {
    records.replaceChildren();
    const selected = memoryData.records.filter(row => filter.value === "all" || filter.value === "current" && ["active", "suggested"].includes(row.state) || row.state === filter.value);
    memoryCount.textContent = memoryData.records.filter(row => row.state === "active").length + " approved · " + memoryData.records.filter(row => row.state === "suggested").length + " suggestions · " + memoryData.records.length + " / 300 total";
    for (const row of selected) {
      const card = el("section", "section-card"), head = el("div", "section-row"), actions = el("div", "section-row"); card.dataset.memoryId = row.id;
      head.append(el("strong", "grow", row.memory_key), el("span", "pill", row.state)); card.append(head, el("p", "note", row.content));
      const origin = row.source_message ? "User message " + row.source_message : row.source_quote ? "Original conversation was removed" : "Owner entry";
      card.append(el("p", "caption", origin + " · revision " + row.revision));
      if (row.source_chat) actions.append(button("Open source", () => { memory.node.close(); select(row.source_chat); }));
      if ((row.conflicts || []).length) card.append(el("p", "inline-error", "Conflicts with: " + row.conflicts.map(item => item.content).join(" · ")));
      if (row.state === "suggested") {
        actions.append(button("Approve", async () => {
          let resolveConflict = false;
          if ((row.conflicts || []).length) {
            resolveConflict = !!(await dialog("Replace conflicting memory?", "Approve: " + row.content + "\n\nThis supersedes: " + row.conflicts.map(item => item.content).join("\n"), null));
            if (!resolveConflict) return;
          }
          const result = await action(() => api().review_memory(row.id, "approve", row.revision, resolveConflict)); if (result) await loadMemories();
        }, "primary"));
        actions.append(button("Reject", async () => { if (await action(() => api().review_memory(row.id, "reject", row.revision, false))) await loadMemories(); }));
      }
      actions.append(button("Edit", () => { editing = row; key.value = row.memory_key; content.value = row.content; category.value = row.category; replace.checked = false; editorTitle.textContent = "Edit memory · revision " + row.revision; key.focus(); }));
      actions.append(button("Delete", async () => { if (await action(() => api().review_memory(row.id, "delete", row.revision, false))) { if (editing?.id === row.id) resetEditor(); await loadMemories(); } }));
      card.append(actions); records.append(card);
    }
    if (!selected.length) records.append(el("p", "help-empty", "No memories in this view."));
    paint();
  }

  const summary = makeDialog("context-summary-dialog", "Conversation context");
  const summaryOpen = button("Context", async () => { summaryChat = current; summary.node.showModal(); await loadSummary(false); await loadRecovery(); }); summaryOpen.id = "context-summary-open";
  $("activity-open").parentElement.append(summaryOpen);
  const summaryText = el("pre", "evidence-json"), summaryMeta = el("p", "caption"), recovery = el("div"); summaryText.id = "context-summary-text"; recovery.id = "context-recovery";
  const refreshSummary = button("Create or refresh digest", () => loadSummary(true)); refreshSummary.id = "context-summary-refresh";
  async function loadRecovery() {
    const scope = accountScope(), chat = summaryChat;
    const plan = await action(() => api().get_resume_plan(chat)); if (!plan || scope !== accountScope() || chat !== summaryChat) return;
    recoveryPlan = plan;
    recovery.replaceChildren(el("h3", "", "Recovery plan"), el("p", "note", plan.summary || "No saved work checkpoint."), el("p", "note", plan.next_step || "No next step recorded."), el("p", "caption", plan.guidance || ""));
    if (plan.budget) recovery.append(el("p", "caption", "Segment " + (plan.segment || 1) + " / " + (plan.max_segments || 12) + " · " + plan.budget.calls_executed + " / " + plan.budget.call_limit + " tool calls · " + plan.budget.rounds_used + " / " + plan.budget.round_limit + " rounds. Continuing starts one bounded segment."));
    if (plan.selection) {
      const selected = [plan.selection.connector ? "apps: " + plan.selection.connector : "", ...["web", "execute", "browser", "desktop", "images", "parallel"].filter(key => plan.selection[key])].filter(Boolean);
      recovery.append(el("p", "caption", "Saved selection: " + (selected.join(", ") || "standard tools") + ". Existing reviews and grants still apply."));
    }
    for (const item of plan.needs_provider_check || []) recovery.append(el("p", "inline-error", "Check outcome before retrying: " + item.provider + " · " + item.action));
    for (const item of plan.completed_actions || []) recovery.append(el("p", "note", "Already succeeded: " + item.provider + " · " + item.action));
    paint();
  }
  const recoveryButton = button("Show recovery plan", loadRecovery);
  const continueSaved = button("Continue saved work", async () => {
    const scope = accountScope(), chat = summaryChat;
    if (!recoveryPlan?.can_continue || !chat) return;
    const started = await action(() => api().resume_work(chat, model()));
    if (scope !== accountScope() || chat !== summaryChat) return;
    if (started) { recoveryPlan = null; resetTurnTools(); summary.node.close(); select(chat); }
  }, "primary"); continueSaved.id = "context-continue-work"; continueSaved.disabled = true;
  const summaryActions = el("div", "section-row"); summaryActions.append(refreshSummary, recoveryButton, continueSaved);
  summary.body.append(el("p", "note", "The digest keeps attributed goals, choices, requirements and outstanding work. Assistant claims remain unverified, and excerpts may omit details. APRIL saves a digest automatically when older messages exceed its context budget."), summaryActions, summaryMeta, summaryText, recovery);
  async function loadSummary(refresh) {
    if (!summaryChat) return;
    const scope = accountScope(), chat = summaryChat;
    const value = await action(() => api().get_conversation_summary(chat, refresh));
    if (scope !== accountScope() || chat !== summaryChat) return;
    summaryText.textContent = value?.text || "No digest saved yet. Create one to inspect the retained excerpts.";
    summaryMeta.textContent = value ? "Extractive task digest · " + (value.source_ids || []).length + (value.coverage ? " / " + value.coverage.source_messages : "") + " source messages · through message " + value.through_message : "";
    if (!refresh) { recovery.replaceChildren(); recoveryPlan = null; }
  }

  const dependencies = makeDialog("dependencies-dialog", "Task prerequisites"), dependencyChoices = el("div"), dependencyNote = el("p", "note"); dependencyChoices.id = "dependency-choices";
  const dependencySave = button("Save prerequisites", async () => {
    const selected = Array.from(dependencyChoices.querySelectorAll("input:checked")).map(node => node.value);
    const result = await action(() => api().set_work_dependencies(dependencyTask, selected)); if (result) dependencies.node.close();
  }, "primary"); dependencySave.id = "dependency-save";
  dependencies.body.append(dependencyNote, el("p", "caption", "A task becomes ready after each prerequisite is reviewed and marked complete. Cycles and references to another account are rejected."), dependencyChoices, dependencySave);
  const nextWork = button("Run next ready task", async () => {
    const id = await action(() => api().resume_ready_work(model(), genOptions()));
    if (id) { resetTurnTools(); $("work-dialog").close(); select(id); }
  }, "primary"); nextWork.id = "work-next-ready";
  const workNote = el("div", "caption"), workToolbar = el("div", "section-row"); workToolbar.append(nextWork, workNote); $("work-list").before(workToolbar);
  function editDependencies(job) {
    dependencyTask = job.id; dependencyNote.textContent = job.title; dependencyChoices.replaceChildren();
    const chosen = new Set((job.dependencies || []).map(row => row.id));
    for (const candidate of state.work_items || []) {
      if (candidate.id === job.id) continue;
      const check = el("input"); check.type = "checkbox"; check.value = candidate.id; check.checked = chosen.has(candidate.id);
      const label = el("label", "check-label"); label.append(check, document.createTextNode(candidate.title + " · " + candidate.status)); dependencyChoices.append(label);
    }
    if (!(state.work_items || []).some(row => row.id !== job.id)) dependencyChoices.append(el("p", "caption", "Add another work item to use it as a prerequisite."));
    dependencies.node.showModal(); paint();
  }

  const monitor = makeDialog("monitor-dialog", "Schedule notifications"), monitorTitle = el("p", "note"), monitorMode = el("select"); monitorMode.id = "monitor-mode";
  options(monitorMode, [["always", "After every successful run"], ["change", "Only when source evidence changes"], ["match", "When source evidence starts containing text"]]);
  const match = input("monitor-match", "input", 300), matchField = field("Text to detect", match), monitorHistory = el("div"); monitorHistory.id = "monitor-history";
  const monitorSave = button("Save notification rule", async () => {
    const value = await action(() => api().configure_monitor(monitoredSchedule, monitorMode.value, match.value));
    if (value) await loadMonitorEvents();
  }, "primary"); monitorSave.id = "monitor-save";
  monitor.body.append(monitorTitle, field("Notify me", monitorMode), matchField, el("p", "caption", "Change detection compares bounded structured read-tool results. The first run establishes a baseline. Different wording in the model's answer does not trigger an alert. Web-only runs without structured read evidence cannot establish a baseline."), monitorSave, el("h3", "", "Recent observations"), monitorHistory);
  monitorMode.onchange = () => { matchField.hidden = monitorMode.value !== "match"; };
  async function openMonitor(job) {
    monitoredSchedule = job.id; monitorTitle.textContent = job.title; monitorMode.value = job.notify_mode || "always"; match.value = job.match_text || ""; monitorMode.onchange();
    monitor.node.showModal(); await loadMonitorEvents();
  }
  async function loadMonitorEvents() {
    const scope = accountScope(), schedule = monitoredSchedule;
    const events = await action(() => api().monitor_events(schedule)); if (!Array.isArray(events) || scope !== accountScope() || schedule !== monitoredSchedule) return;
    monitorHistory.replaceChildren();
    for (const event of events) {
      const card = el("section", "section-card"); card.append(el("strong", "", event.state), el("p", "caption", new Date(event.created * 1000).toLocaleString()), el("p", "note", event.description));
      if (event.chat_id) card.append(button("Open observation", () => { monitor.node.close(); $("schedules-dialog").close(); select(event.chat_id); }));
      monitorHistory.append(card);
    }
    if (!events.length) monitorHistory.append(el("p", "help-empty", "No observations yet. The rule applies to the next scheduled run."));
  }

  function paint() {
    const scope = accountScope();
    if (scope !== identity) {
      identity = scope;
      if (memory.node.open && $("modal").open) $("modal").close("cancel");
      for (const view of [memory, summary, dependencies, monitor]) if (view.node.open) view.node.close();
      memoryData = {records: [], auto: false}; resetEditor(); auto.checked = false; filter.value = "current";
      dependencyTask = monitoredSchedule = summaryChat = null; recoveryPlan = null;
      records.replaceChildren(); memoryCount.textContent = "";
      summaryText.textContent = summaryMeta.textContent = ""; recovery.replaceChildren();
      dependencyChoices.replaceChildren(); dependencyNote.textContent = "";
      match.value = ""; monitorTitle.textContent = ""; monitorHistory.replaceChildren();
    }
    const busy = isBusy(); memoryOpen.disabled = busy; summaryOpen.disabled = busy || !current;
    for (const node of root.querySelectorAll("button, input, textarea, select")) {
      if (node.dataset.close) continue;
      node.disabled = busy;
    }
    continueSaved.disabled = busy || !recoveryPlan?.can_continue || !state.models.length;
    for (const error of root.querySelectorAll("[data-memory-error]")) error.textContent = uiError || state.error || "";
    const ready = (state.work_items || []).filter(job => job.ready || !job.dependencies?.length && ["queued", "failed", "stopped", "blocked"].includes(job.status));
    nextWork.disabled = busy || !state.models.length || !ready.length; workNote.textContent = ready.length + " ready · prerequisites require reviewed completion";
    Array.from($("work-list").children).forEach((row, index) => {
      const job = (state.work_items || [])[index]; if (!job || !row.classList.contains("connection-row")) return;
      let edit = row.querySelector("[data-edit-dependencies]");
      if (!edit) { edit = button("Prerequisites", () => editDependencies((state.work_items || []).find(item => item.id === job.id) || job)); edit.dataset.editDependencies = job.id; row.append(edit); }
      edit.disabled = busy || job.status === "running";
      let note = row.querySelector("[data-dependency-note]"); if (!note) { note = el("div", "caption"); note.dataset.dependencyNote = "true"; row.firstElementChild.append(note); }
      note.textContent = (job.dependencies || []).length ? (job.dependencies || []).map(item => item.title + " · " + item.status).join("; ") : "No prerequisites";
      if ((job.blocked_by || []).length) { const run = row.children[1]; if (run?.tagName === "BUTTON") { run.disabled = true; run.title = "Finish and review prerequisite tasks first"; } }
    });
    Array.from($("schedule-list").children).forEach((row, index) => {
      const job = (capabilities().schedules || [])[index]; if (!job || !row.classList.contains("section-card")) return;
      let open = row.querySelector("[data-monitor-settings]");
      if (!open) { open = button("Notification rule", () => openMonitor((capabilities().schedules || []).find(item => item.id === job.id) || job)); open.dataset.monitorSettings = job.id; row.append(open); }
      open.disabled = busy || job.state === "running";
    });
  }
  document.addEventListener("april:state", paint);
  $("work-board").addEventListener("click", paint);
  $("schedules").addEventListener("click", paint);
  paint();
})();
