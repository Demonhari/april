/* Owner-authored acceptance requirements and exact-source observations. */
(() => {
  "use strict";
  const panel = el("section", "section-card"), rows = el("div"), results = el("div"), message = el("p", "note");
  panel.id = "coding-acceptance-panel";
  panel.append(el("h3", "", "Acceptance checks"), el("p", "caption", "Define the results that must be verified for this project. Command checks require an exact successful runtime command and working directory for the current source. Behavior checks require your recorded observation."), rows);
  const actions = el("div", "section-row"), add = el("button", "", "Add check"), save = el("button", "", "Save checks");
  add.id = "coding-acceptance-add"; save.id = "coding-acceptance-save";
  actions.append(add, save); panel.append(actions, message, results);
  $("coding-dialog").querySelector(".dialog-body").append(panel);
  const editors = [];
  let scope = null, generation = 0;
  function field(label, input) { const node = el("label", "stack-field", label); node.append(input); return node; }
  function addRow(data = {}) {
    if (editors.length >= 20) return;
    const node = el("section", "section-card"), label = el("input"), kind = el("select"), command = el("input"), directory = el("input");
    label.maxLength = 300; label.value = data.label || ""; label.placeholder = "What must be true?";
    for (const [value, title] of [["command", "Recorded command"], ["manual", "Owner observation"]]) { const option = el("option", "", title); option.value = value; kind.append(option); }
    kind.value = data.kind || "command"; command.maxLength = 1000; command.value = data.command || ""; command.placeholder = "python -m unittest discover";
    directory.maxLength = 400; directory.value = data.directory || ".";
    const commandField = field("Exact command text", command), directoryField = field("Working directory relative to project", directory);
    const remove = el("button", "", "Remove check");
    const editor = {id: data.id || "", node, label, kind, command, directory};
    remove.onclick = () => { editors.splice(editors.indexOf(editor), 1); node.remove(); paint(); };
    kind.onchange = () => { commandField.hidden = directoryField.hidden = kind.value === "manual"; };
    node.append(field("Requirement", label), field("Evidence type", kind), commandField, directoryField, remove);
    kind.onchange(); editors.push(editor); rows.append(node); paint();
  }
  function render(status) {
    results.replaceChildren();
    if (!status) return;
    results.append(el("p", "note", "Current source: " + status.status + " · " + (status.passed || 0) + " passed · " + (status.failed || 0) + " failed · " + (status.pending || 0) + " pending"));
    for (const check of status.checks || []) {
      const card = el("section", "section-card");
      card.append(el("strong", "", check.label + " · " + check.status), el("p", "caption", check.basis));
      if (check.evidence?.note) card.append(el("p", "", check.evidence.note));
      if (check.evidence?.output) { const details = el("details"); details.append(el("summary", "", "Recorded output"), el("pre", "evidence-json", String(check.evidence.output))); card.append(details); }
      if (check.kind === "manual") {
        const note = el("textarea"); note.maxLength = 2000; note.placeholder = "Describe what you actually checked.";
        const result = el("select");
        for (const [value, title] of [["passed", "Passed"], ["failed", "Failed"]]) { const option = el("option", "", title); option.value = value; result.append(option); }
        const record = el("button", "", "Review and record observation");
        record.onclick = async () => {
          const stamp = generation;
          const value = await action(() => api().observe_code_acceptance(check.id, result.value === "passed", note.value));
          if (value && stamp === generation) $("coding-goal-load").click();
        };
        card.append(field("Your observation", note), field("Observed result", result), record);
      }
      results.append(card);
    }
    results.append(el("p", "caption", status.note || "")); paint();
  }
  window.aprilCodingAcceptance = {
    load(result) {
      const checks = result.acceptance || result.verification?.acceptance;
      editors.splice(0); rows.replaceChildren();
      for (const check of checks?.checks || []) addRow(check);
      render(checks);
    }
  };
  add.onclick = () => addRow();
  save.onclick = async () => {
    const stamp = generation;
    const checks = editors.map(row => ({id: row.id, label: row.label.value, kind: row.kind.value,
      command: row.kind.value === "command" ? row.command.value : "", directory: row.kind.value === "command" ? row.directory.value : "."}));
    const value = await action(() => api().save_code_acceptance(checks));
    if (value && stamp === generation) { message.textContent = value.note; $("coding-goal-load").click(); }
  };
  function paint() {
    const identity = (state.connected ? capabilities().account_scope || state.email : "") + ":" + (capabilities().coding?.folder || "");
    if (identity !== scope) { scope = identity; generation++; editors.splice(0); rows.replaceChildren(); results.replaceChildren(); message.textContent = ""; }
    const disabled = localBusy || state.busy || !state.connected || !capabilities().coding?.enabled;
    for (const input of panel.querySelectorAll("button,input,select,textarea")) input.disabled = disabled;
    add.disabled = disabled || editors.length >= 20;
  }
  document.addEventListener("april:state", paint); paint();
})();
