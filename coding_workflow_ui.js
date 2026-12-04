/* Trusted controls for source-bound publication; model output never supplies this diff. */
(() => {
  "use strict";
  const body = $("coding-dialog").querySelector(".dialog-body");
  const setup = el("section", "section-card");
  setup.innerHTML = '<h3>Environment readiness</h3><p class="caption">Check the installed runtime, selected project and setup requirements. Nothing is installed and no inference runs during this check.</p><button id="coding-readiness">Check readiness</button><div id="coding-readiness-result"></div>';
  body.prepend(setup);
  const publishing = el("section", "section-card");
  publishing.innerHTML = '<h3>Publish the workspace changes</h3><p class="caption">Prepare an exact diff from saved files on disk. The selected remote branch must still match local HEAD. Review source-bound command receipts before publishing a new review branch.</p><div class="field-grid"><label>GitHub repository<input id="coding-publish-repo" placeholder="owner/repository" maxlength="201"></label><label>Base branch<input id="coding-publish-base" value="main" maxlength="120"></label></div><label class="stack-field">Commit message<input id="coding-publish-message" maxlength="180" placeholder="Describe the verified change"></label><div class="section-row"><button id="coding-publish-prepare" class="primary">Review workspace diff</button><button id="coding-publish-followup" hidden>Check CI and prepare PR</button></div><p id="coding-publish-result" class="note" role="status"></p>';
  body.append(publishing);
  const review = el("dialog", "workspace-dialog");
  review.id = "coding-publish-dialog";
  review.innerHTML = '<div class="dialog-head"><h2>Review actual workspace changes</h2><button id="coding-publish-close">Close</button></div><div class="dialog-body"><p id="coding-publish-meta" class="note"></p><div id="coding-publish-evidence"></div><details open><summary>Exact diff from disk</summary><pre id="coding-publish-diff" class="evidence-json" style="max-height:48vh;overflow:auto;white-space:pre;user-select:text"></pre></details><p class="caption">Approval rechecks local content and the remote base. A changed workspace invalidates this review. Publishing alone does not merge, deploy or certify tests.</p><button id="coding-publish-approve" class="primary">Approve and publish new branch</button></div>';
  document.body.append(review);
  let identity = null, folder = null, generation = 0, pending = null, published = null;
  const stillCurrent = saved => saved === generation && state.connected;
  $("coding-publish-close").onclick = () => review.close();
  $("coding-readiness").onclick = async () => {
    const saved = generation;
    const result = await action(() => api().code_readiness());
    if (!result || !stillCurrent(saved)) return;
    const root = $("coding-readiness-result"); root.replaceChildren();
    const runtime = result.runtime || {};
    root.append(el("p", "note", runtime.protocol_compatible === true ? "Required runtime protocol is available." : runtime.setup_error || runtime.next_step || "Enable Local work for this folder to check the runtime."));
    if (runtime.next_step) root.append(el("p", "caption", runtime.next_step));
    if (!result.same_workspace) root.append(el("p", "note", "Enable Local work for the same folder selected in Coding workspace."));
    if (!result.github_reviewed_writes) root.append(el("p", "note", "Enable GitHub reviewed actions in Connected apps before publishing."));
    if (result.source?.error) root.append(el("p", "note", result.source.error));
    else if (result.source) root.append(el("p", "caption", "Source snapshot: " + result.source.file_count + " files · " + result.source.changed_files + " changed · HEAD " + result.source.head));
    for (const entry of result.setup || []) {
      const detail = el("details"), title = entry.name + (entry.present === true ? " · environment directory present" : " · setup may be required");
      detail.append(el("summary", "", title), el("pre", "evidence-json", entry.command), el("p", "caption", entry.note)); root.append(detail);
    }
    root.append(el("p", "caption", result.note || "These checks do not certify a live sandbox or installed dependency versions."));
  };
  $("coding-publish-prepare").onclick = async () => {
    const repository = $("coding-publish-repo").value.trim(), branch = $("coding-publish-base").value.trim(), message = $("coding-publish-message").value.trim();
    if (!repository || !branch || !message) { $("coding-publish-result").textContent = "Enter the repository, base branch and commit message."; return; }
    const saved = generation;
    if (!current) {
      const id = await action(() => api().new_chat(false, ""));
      if (!id || !stillCurrent(saved)) return;
      current = id; version++; snapshot = "";
    }
    const result = await action(() => api().prepare_code_publish(repository, branch, message, current));
    if (!result?.id || !stillCurrent(saved)) return;
    pending = result;
    $("coding-publish-meta").textContent = result.repository + " · " + result.files.length + " files\nBase " + result.base_sha + "\nNew branch " + result.branch + "\nSource digest " + result.source_digest;
    $("coding-publish-diff").textContent = result.diff;
    const evidence = $("coding-publish-evidence"); evidence.replaceChildren();
    const proof = result.verification || {};
    evidence.append(el("p", "note", proof.note || "No matching verification receipts."), el("p", "caption", proof.scope_note || ""));
    if (proof.excluded?.length) evidence.append(el("p", "caption", proof.excluded.length + " protected or unsupported paths are outside verification coverage."));
    for (const command of proof.commands || []) {
      const entry = el("details"), label = "Exit " + (command.exit_code ?? "unknown") + " · " + String(command.command || "Recorded command");
      entry.append(el("summary", "", label), el("pre", "evidence-json", String(command.output || "No captured output."))); evidence.append(entry);
    }
    review.showModal(); paint();
  };
  $("coding-publish-approve").onclick = async () => {
    if (!pending) return;
    const saved = generation, id = pending.id;
    pending = null; review.close();
    const result = await action(() => api().approve_code_publish(id));
    if (!result?.id || !stillCurrent(saved)) return;
    published = result;
    $("coding-publish-result").textContent = "Published " + result.branch + " · " + result.commit + ". Review CI before merge or deployment.";
    paint();
  };
  $("coding-publish-followup").onclick = async () => {
    if (!published) return;
    const saved = generation;
    const result = await action(() => api().code_publish_followup(published.id, model(), current));
    if (result && stillCurrent(saved)) $("coding-dialog").close();
  };
  function paint() {
    const cap = capabilities(), code = cap.coding || {}, who = state.connected ? cap.account_scope || state.email : null;
    if (who !== identity || code.folder !== folder) {
      generation++; identity = who; folder = code.folder; pending = published = null;
      review.close(); $("coding-publish-diff").textContent = ""; $("coding-publish-evidence").replaceChildren(); $("coding-publish-meta").textContent = "";
      $("coding-readiness-result").replaceChildren(); $("coding-publish-result").textContent = "";
      $("coding-publish-repo").value = ""; $("coding-publish-message").value = ""; $("coding-publish-base").value = "main";
    }
    const busy = localBusy || state.busy || !state.connected;
    for (const id of ["coding-readiness", "coding-publish-prepare"]) $(id).disabled = busy || !code.enabled;
    $("coding-publish-approve").disabled = busy || !pending;
    $("coding-publish-followup").hidden = !published;
    $("coding-publish-followup").disabled = busy || !published || !state.models?.length;
  }
  document.addEventListener("april:state", paint); paint();
})();
