/* Trusted lifecycle controls: every stage shows actual saved source evidence. */
(() => {
  "use strict";
  const body = $("coding-dialog").querySelector(".dialog-body");
  const panel = el("section", "section-card");
  panel.innerHTML = '<h3>Project goal</h3><p class="caption">Save the intended result and how to verify it. The same goal links the selected folder, sandbox work, command evidence and publication. It stays available after restart.</p><label class="stack-field">Goal<textarea id="coding-goal" maxlength="4000" placeholder="What should this project do when the change is complete?"></textarea></label><label class="stack-field">Required verification<textarea id="coding-goal-verification" maxlength="2000" placeholder="Tests, build commands and behavior that must be checked"></textarea></label><div class="section-row"><button id="coding-goal-save">Save goal</button><button id="coding-goal-load">Load goal and current evidence</button><button id="coding-goal-setup">Prepare environment</button><button id="coding-goal-run" class="primary">Run saved goal and verification</button></div><p id="coding-goal-message" class="note" role="status"></p><div id="coding-goal-evidence"></div>';
  body.prepend(panel);
  const checkout = el("details", "section-card");
  checkout.innerHTML = '<summary>Start from a GitHub repository</summary><p class="caption">Pin the selected branch to an exact commit, then save an inspectable checkout program. Run it in Terminal and choose the resulting folder here.</p><div class="field-grid"><label>Repository<input id="coding-clone-repo" maxlength="201" placeholder="owner/repository"></label><label>Branch<input id="coding-clone-branch" maxlength="120" value="main"></label></div><button id="coding-clone-export">Save exact checkout setup</button><p id="coding-clone-result" class="note" role="status"></p>';
  body.prepend(checkout);
  let scope = null, generation = 0, savedGoal = null;
  const currentScope = stamp => stamp === generation && state.connected;
  const matchesSaved = () => savedGoal && $("coding-goal").value.trim() === savedGoal.goal && $("coding-goal-verification").value.trim() === savedGoal.verification &&
    $("coding-publish-repo").value.trim().toLowerCase() === (savedGoal.repository || "").toLowerCase() && (!savedGoal.repository || $("coding-publish-base").value.trim() === savedGoal.branch);
  async function save() {
    const stamp = generation;
    if (!current) {
      const id = await action(() => api().new_chat(false, ""));
      if (!id || !currentScope(stamp)) return null;
      current = id; version++; snapshot = "";
    }
    const chat = current;
    const result = await action(() => api().save_code_goal(chat, $("coding-goal").value, $("coding-goal-verification").value,
      $("coding-publish-repo").value.trim(), $("coding-publish-base").value.trim()));
    if (!result || !currentScope(stamp)) return null;
    savedGoal = result;
    $("coding-goal-message").textContent = "Goal saved. Prepare the environment, then run it with the selected model.";
    paint(); return result;
  }
  $("coding-goal-save").onclick = save;
  $("coding-goal-setup").onclick = () => { $("coding-dialog").close(); $("setup-open").click(); };
  $("coding-goal-load").onclick = async () => {
    const stamp = generation;
    const result = await action(() => api().code_goal_status());
    if (!result || !currentScope(stamp)) return;
    savedGoal = result.goal || null;
    window.aprilCodingAcceptance?.load(result);
    if (savedGoal) {
      $("coding-goal").value = savedGoal.goal; $("coding-goal-verification").value = savedGoal.verification;
      if (savedGoal.repository) { $("coding-publish-repo").value = savedGoal.repository; $("coding-publish-base").value = savedGoal.branch; }
    }
    const root = $("coding-goal-evidence"); root.replaceChildren();
    const source = result.source || {}, proof = result.verification || {};
    root.append(el("p", source.error ? "note" : "caption", source.error || "HEAD " + source.head + " · " + result.changed_files + " changed files · source " + source.digest));
    const table = el("table"), tbody = el("tbody");
    const rows = [
      ["Goal", savedGoal ? "Saved in the linked conversation" : "Not saved"],
      ["Runtime", result.runtime?.running ? "Running in the selected folder" : result.runtime?.enabled ? "Enabled for the selected folder" : "Setup required"],
      ["Source verification", (proof.successful_commands || 0) + " successful and " + (proof.failed_commands || 0) + " failed matching command receipts"],
      ["Publication", result.publication ? result.publication.branch + " · " + result.publication.commit : "No publication matches the current source"],
      ["CI", result.ci ? result.ci.ci_state + " · checked " + new Date(result.ci.checked_at * 1000).toLocaleString() : "Not checked for a matching publication"]
    ];
    for (const [name, value] of rows) { const row = el("tr"); row.append(el("th", "", name), el("td", "", value)); tbody.append(row); }
    table.append(tbody); root.append(table);
    for (const command of proof.commands || []) {
      const detail = el("details"); detail.append(el("summary", "", "Exit " + (command.exit_code ?? "unknown") + " · " + String(command.command || "Recorded command")), el("pre", "evidence-json", String(command.output || "No output captured."))); root.append(detail);
    }
    root.append(el("p", "caption", result.note));
    $("coding-goal-message").textContent = result.next_step;
    paint();
  };
  $("coding-goal-run").onclick = async () => {
    if (!matchesSaved()) return;
    const stamp = generation, chat = savedGoal.chat_id;
    const result = await action(() => api().run_code_goal(model()));
    if (result && currentScope(stamp)) { select(chat); $("coding-dialog").close(); }
  };
  $("coding-clone-export").onclick = async () => {
    const stamp = generation;
    const result = await action(() => api().export_repository_bootstrap($("coding-clone-repo").value.trim(), $("coding-clone-branch").value.trim()));
    if (result && currentScope(stamp)) $("coding-clone-result").textContent = result.next_step + "\nCommit " + result.head + "\nDestination " + result.destination;
  };
  function paint() {
    const cap = capabilities(), coding = cap.coding || {};
    const identity = (state.connected ? cap.account_scope || state.email : "") + ":" + (coding.folder || "");
    if (identity !== scope) {
      scope = identity; generation++; savedGoal = null;
      for (const id of ["coding-goal", "coding-goal-verification", "coding-clone-repo"]) $(id).value = "";
      $("coding-clone-branch").value = "main";
      $("coding-goal-message").textContent = ""; $("coding-clone-result").textContent = ""; $("coding-goal-evidence").replaceChildren();
    }
    const busy = localBusy || state.busy || !state.connected;
    for (const id of ["coding-goal-save", "coding-goal-load", "coding-goal-setup"]) $(id).disabled = busy || !coding.enabled;
    $("coding-goal-run").disabled = busy || !coding.enabled || !matchesSaved() || !cap.execution?.enabled || !state.models?.length;
    $("coding-clone-export").disabled = busy || !state.connections?.github;
  }
  for (const id of ["coding-goal", "coding-goal-verification", "coding-publish-repo", "coding-publish-base"]) $(id).addEventListener("input", paint);
  document.addEventListener("april:state", paint); paint();
})();
