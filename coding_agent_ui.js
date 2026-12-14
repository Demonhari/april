/* Trusted repository retrieval and exact-evidence coding repair controls. */
(() => {
  "use strict";
  const body = $("coding-dialog").querySelector(".dialog-body");
  const search = el("section", "section-card");
  search.innerHTML = `<h3>Find relevant source</h3><p class="caption">Search the selected local source using symbols, filenames or a question. Exact file hashes and line excerpts make each match reviewable.</p>
    <div class="section-row"><input id="coding-source-query" maxlength="1000" placeholder="Where is a work item resumed?" aria-label="Repository source query" class="grow"><button id="coding-source-search">Search source</button></div>
    <label class="check-label"><input id="coding-source-semantic" type="checkbox"> Use installed on-device sentence similarity when available</label>
    <p id="coding-source-note" class="caption" role="status"></p><div id="coding-source-matches"></div>`;
  body.append(search);
  const failures = el("section", "section-card");
  failures.innerHTML = `<h3>Investigate recorded failures</h3><p class="caption">Compare completed command receipts with the current saved source, then review a focused repair task. Later successes for the same command supersede earlier failures.</p>
    <button id="coding-failures-refresh">Read current failure evidence</button><p id="coding-failures-note" class="caption" role="status"></p><div id="coding-repair-history"></div><div id="coding-failures-list"></div>`;
  body.append(failures);
  const isolation = el("section", "section-card");
  isolation.innerHTML = `<h3>Isolated Git worktree</h3><p class="caption">Prepare a separate checkout of the reviewed commit. Create up to three independent worktrees for parallel tasks. Each runtime needs its own approval. Uncommitted changes stay in the original checkout.</p>
    <div class="section-row"><label class="stack-field grow">New folder name<input id="coding-worktree-name" maxlength="80" placeholder="april-fix"></label><button id="coding-worktree-export">Choose destination and export setup</button></div>
    <div class="section-row"><label>Copies<select id="tree-count"><option>1</option><option>2</option><option>3</option></select></label><button id="tree-create">Create and connect worktrees</button></div>
    <details><summary>Transfer a text edit or change set</summary><label>Connected repository<select id="tree-repo"></select></label>
    <label>Existing file in both folders<input id="tree-file" placeholder="src/app.js"></label>
    <label>Copy direction<select id="tree-direction"><option value="back">To primary workspace</option><option value="out">From primary workspace</option></select></label>
    <button id="tree-copy">Review replacement</button>
    <hr><button id="tree-scan">Compare all changes</button>
    <p class="caption">Select both paths for a rename. Conflicts default to keeping the destination. Select a conflict to take the source instead. Archived files are kept in hidden sibling backups.</p>
    <div id="tree-list"></div><button id="tree-apply" hidden>Review selected changes</button></details>
    <p id="coding-worktree-result" class="note" role="status"></p>`;
  body.append(isolation);
  const review = el("dialog", "workspace-dialog"); review.id = "coding-repair-dialog";
  review.innerHTML = `<div class="dialog-head"><h2 id="coding-repair-title">Review source-bound repair</h2><button id="coding-repair-close">Close</button></div><div class="dialog-body">
    <p id="coding-repair-note" class="note"></p><pre id="coding-repair-prompt" class="evidence-json" style="white-space:pre-wrap;max-height:50vh;overflow:auto;user-select:text"></pre>
    <p class="caption">Starting requires a saved conversation, native review and the separately enabled restricted Local work runtime for this folder. Each exact failure receipt can start once; up to three reviewed starts are available on unchanged source. A source or receipt change invalidates this repair review.</p>
    <button id="coding-repair-run" class="primary">Review and run repair</button></div>`;
  review.setAttribute("aria-labelledby", "coding-repair-title"); document.body.append(review);
  let identity = null, folder = null, generation = 0, pending = null;
  const valid = token => token === generation && state.connected;
  $("coding-repair-close").onclick = () => review.close();
  let comparison;
  function resetComparison(){
    comparison=null;$("tree-list").replaceChildren();$("tree-apply").hidden=true;
  }
  for(const id of ["tree-repo","tree-direction"])$(id).onchange=resetComparison;
  $("tree-scan").onclick=async()=>{
    resetComparison();
    const token=generation, id=$("tree-repo").value, dir=$("tree-direction").value;
    const data=await action(()=>api().worktree_changes(id,dir));
    if(!data||!valid(token)||id!==$("tree-repo").value||dir!==$("tree-direction").value)return;
    comparison={id,dir,source:data.source,destination:data.destination};
    for(const item of data.changes){
      const row=el("label","stack-field"), box=el("input");box.type="checkbox";box.value=item.path;
      box.checked=!item.conflict&&!item.blocked;box.disabled=item.blocked;
      row.append(box,document.createTextNode((item.blocked?"Use Git · ":item.conflict?"Conflict · ":"")+item.operation+" "+item.path));
      $("tree-list").append(row);
    }
    $("tree-apply").hidden=!data.changes.length;
    $("coding-worktree-result").textContent=data.changes.length+" differences from "+data.base.slice(0,10);
  };
  $("tree-apply").onclick=async()=>{
    const token=generation, c=comparison;
    if(!c||c.id!==$("tree-repo").value||c.dir!==$("tree-direction").value)return;
    const paths=[...$("tree-list").querySelectorAll("input:checked")].map(i=>i.value);
    const result=await action(()=>api().worktree_changes(c.id,c.dir,{source:c.source,destination:c.destination,paths}));
    if(valid(token)&&result){
      resetComparison();
      $("coding-worktree-result").textContent="Applied "+result.count+" changes. Checkpoint "+result.checkpoint+" "+result.backups.join(" ");
    }
  };
  function paint() {
    const cap = capabilities(), code = cap.coding || {}, who = state.connected ? cap.account_scope || state.email : null;
    if (who !== identity || code.folder !== folder) {
      resetComparison();$("tree-repo").replaceChildren();$("tree-file").value="";$("tree-direction").value="back";$("tree-count").value="1";
      generation++; identity = who; folder = code.folder; pending = null; review.close();
      for (const id of ["coding-source-note", "coding-failures-note", "coding-worktree-result", "coding-repair-note", "coding-repair-prompt"]) $(id).textContent = "";
      $("coding-source-matches").replaceChildren(); $("coding-failures-list").replaceChildren(); $("coding-repair-history").replaceChildren();
      $("coding-source-query").value = $("coding-worktree-name").value = ""; $("coding-source-semantic").checked = false;
    }
    const busy = localBusy || state.busy || !state.connected || !code.enabled;
    for (const id of ["coding-source-search", "coding-failures-refresh", "coding-worktree-export","tree-create","tree-copy","tree-scan","tree-apply"]) $(id).disabled = busy;
    for (const button of [...$("coding-source-matches").querySelectorAll("button"), ...$("coding-failures-list").querySelectorAll("button")]) button.disabled = busy || button.dataset.blocked === "true";
    $("coding-repair-run").disabled = busy || !pending || state.temporary || !cap.execution?.enabled || cap.execution.workspace !== folder || !state.models?.length;
    if(pending)$("coding-repair-note").textContent=pending.note+(state.temporary?" Choose a saved conversation to keep repair attempts reviewable.":"");
  }
  $("coding-source-search").onclick = async () => {
    const token = generation, value = await action(() => api().search_code_sources($("coding-source-query").value, $("coding-source-semantic").checked));
    if (!value || !valid(token)) return;
    $("coding-source-note").textContent = value.files_examined + " files examined · " + value.method + " retrieval" + (value.limited ? " · coverage limited" : "") + ". " + value.similarity_note + " " + value.note;
    const root = $("coding-source-matches"); root.replaceChildren();
    for (const row of value.matches || []) {
      const item = el("details"), summary = el("summary", "", row.path + ":" + row.line);
      item.append(summary, el("p", "caption", "Lines " + row.start_line + "–" + row.end_line + " · SHA-256 " + row.sha256), el("pre", "evidence-json", row.excerpt));
      const locate = el("button", "", "Open current file"); locate.onclick = () => {
        $("coding-filter").value = row.path; $("coding-filter").dispatchEvent(new Event("input"));
        const target = [...$("coding-files").querySelectorAll("button")].find(button => button.textContent === row.path);
        if (target) target.click(); else $("coding-source-note").textContent = "Refresh the file list to open this source file.";
      }; item.append(locate); root.append(item);
    }
    if (!root.childElementCount) root.append(el("p", "caption", "No matches within the bounded source search. Try an exact symbol, filename or a more specific question.")); paint();
  };
  $("coding-source-query").onkeydown = event => { if (event.key === "Enter" && !$("coding-source-search").disabled) { event.preventDefault(); $("coding-source-search").click(); } };
  $("coding-failures-refresh").onclick = async () => {
    const token = generation, value = await action(() => api().code_failure_analysis());
    if (!value || !valid(token)) return; pending = null;
    $("coding-failures-note").textContent = "Source " + value.source_digest + ". " + value.note + " " + (value.scope_note || "") + (value.coverage_limited ? " Command coverage is limited." : "");
    const history=$("coding-repair-history");history.replaceChildren();
    if(value.repair_history){const summary=value.repair_history;history.append(el("p","note",summary.used+" of "+summary.limit+" reviewed repair starts used on this source. "+summary.note));for(const attempt of summary.attempts||[]){const item=el("div","section-row");item.append(el("p","caption grow","Failure signature "+attempt.signature.slice(0,12)+" · "+({start_requested:"Start requested; outcome not recorded",start_accepted:"Start accepted; inspect conversation for outcome",start_unconfirmed:"Start unconfirmed; receipt remains consumed"}[attempt.status]||"Inspect recorded start")));if(attempt.chat_id){const open=el("button","","Open attempt conversation");open.onclick=()=>{$("coding-dialog").close();select(attempt.chat_id);};item.append(open);}history.append(item);}}
    const root = $("coding-failures-list"); root.replaceChildren();
    for (const row of value.failures || []) {
      const card = el("section", "section-card"); card.append(el("strong", "", "Exit " + row.exit_code + " · " + row.command), el("p", "caption", "Suggested category: " + row.category), el("pre", "evidence-json", row.observed_output), el("p", "note", row.suggested_investigation));
      if(row.matching_failure_receipts)card.append(el("p","caption",row.matching_failure_receipts+" matching failed command receipt"+(row.matching_failure_receipts===1?"":"s")+" on this source."));
      if(row.repair)card.append(el("p","note",row.repair.signature_attempts+" earlier reviewed start"+(row.repair.signature_attempts===1?"":"s")+" for this signature. "+row.repair.reason));
      const prepare = el("button", "", "Prepare repair task"); prepare.onclick = async () => {
        const before = generation, result = await action(() => api().prepare_code_repair(row.id, value.source_digest));
        if (!result || !valid(before)) return; pending = result;
        $("coding-repair-note").textContent = result.note; $("coding-repair-prompt").textContent = result.prompt; review.showModal(); paint();
      }; prepare.dataset.blocked=String(row.repair?.eligible===false);card.append(prepare); root.append(card);
    }
    if (!root.childElementCount) root.append(el("p", "caption", "No current failed command receipts are available. This does not certify that tests passed. Run the relevant check in the coding sandbox first.")); paint();
  };
  $("coding-repair-run").onclick = async () => {
    if (!pending) return; const token = generation, saved = pending;
    if (!current) {
      const id = await action(() => api().new_chat(false, "")); if (!id || !valid(token)) return;
      current = id; version++; snapshot = "";
    }
    pending = null; paint();
    const result = await action(() => api().run_code_repair(current, saved.failure_id, saved.source_digest, model()), true);
    if (!result || !valid(token)) return; review.close(); $("coding-dialog").close(); select(current);
  };
  function choices(){
    const list=$("tree-repo"), previous=list.value;
    list.replaceChildren();
    for(const row of capabilities().code_projects?.projects||[])if(row.enabled&&!row.running)list.add(new Option(row.label+" · "+row.folder,row.id));
    if([...list.options].some(o=>o.value===previous))list.value=previous;
  }
  $("tree-repo").parentElement.parentElement.ontoggle=choices;
  $("tree-create").onclick=async()=>{
    const token=generation,result=await action(()=>api().create_worktrees($("coding-worktree-name").value.trim(),Number($("tree-count").value)));
    if(result&&valid(token)){choices();$("coding-worktree-result").textContent=result.join(" · ")+" Select connected folders in turn options for parallel tasks.";}
  };
  $("tree-copy").onclick=async()=>{
    const token=generation,result=await action(()=>api().transfer_worktree_file($("tree-repo").value,$("tree-file").value.trim(),$("tree-direction").value));
    if(result&&valid(token))$("coding-worktree-result").textContent="Saved "+result.path+" with checkpoint "+result.checkpoint;
  };
  $("coding-worktree-export").onclick = async () => {
    const token = generation, result = await action(() => api().export_coding_worktree($("coding-worktree-name").value.trim()));
    if (!result || !valid(token)) return;
    $("coding-worktree-result").textContent = "Saved " + result.name + " for " + result.destination + " · commit " + result.head + ". " + result.next_step;
  };
  document.addEventListener("april:state", paint); paint();
})();
