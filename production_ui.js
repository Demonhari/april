/* Trusted workspace, local privacy and maintenance controls. */
(() => {
  "use strict";
  const style = el("style");
  style.textContent = `#coding-dialog{width:min(1240px,96vw)}.coding-layout{display:grid;grid-template-columns:240px minmax(0,1fr);gap:16px}.coding-files{max-height:52vh;overflow:auto;display:flex;flex-direction:column}.coding-files button{font:12px ui-monospace,monospace;text-align:left;overflow-wrap:anywhere}.coding-editor{display:flex;flex-direction:column;gap:10px;min-width:0}.coding-editor textarea{font:12px/1.6 ui-monospace,SFMono-Regular,monospace;min-height:38vh;tab-size:4;resize:vertical;white-space:pre}.coding-path{font:12px ui-monospace,monospace;overflow-wrap:anywhere}.coding-terminal{min-height:80px!important}.document-preview-grid{display:grid;grid-template-columns:minmax(0,1fr);gap:16px}.document-preview-grid.show-preview{grid-template-columns:1fr 1fr}.document-rendered{padding:15px;border:1px solid var(--line);border-radius:9px;min-width:0;max-height:58vh;overflow:auto;line-height:1.6}.document-rendered pre{white-space:pre;overflow:auto}.document-rendered table{border-collapse:collapse}.document-rendered th,.document-rendered td{padding:8px;border:1px solid var(--line)}#auto-sync-projects{min-height:90px}#coding-task-result{white-space:pre-wrap}@media(max-width:850px){.coding-layout{grid-template-columns:1fr}.coding-files{max-height:150px}.document-preview-grid.show-preview{grid-template-columns:1fr}}`;
  document.head.append(style);
  const makeDialog = (id, title, html) => {
    const dialog = el("dialog", "workspace-dialog"); dialog.id = id;
    const head = el("div", "dialog-head"), close = el("button", "", "Close");
    close.onclick = () => dialog.close(); head.append(el("h2", "", title), close);
    const body = el("div", "dialog-body"); body.innerHTML = html;
    dialog.append(head, body); document.body.append(dialog); return dialog;
  };
  const codingDialog = makeDialog("coding-dialog", "Coding workspace", `
    <div class="section-row"><button id="coding-choose" class="primary">Choose project folder</button><button id="coding-disconnect">Close workspace</button><span id="coding-status" class="caption"></span></div>
    <p class="caption">Edit selected text files, inspect Git changes and review text checkpoints. Commands and analysis run through the separately enabled Local work sandbox.</p>
    <div class="coding-layout"><aside><input id="coding-filter" placeholder="Filter files" aria-label="Filter workspace files"><button id="coding-refresh">Refresh files</button><div id="coding-files" class="coding-files"></div></aside>
    <section class="coding-editor"><strong id="coding-path" class="coding-path">Select a text file</strong><textarea id="coding-body" spellcheck="false" aria-label="Code editor" disabled></textarea><div class="section-row"><button id="coding-save" class="primary">Save file</button><button id="coding-reload">Reload file</button><span id="coding-save-status" class="caption"></span></div></section></div>
    <details><summary>Git changes</summary><button id="coding-git-refresh">Refresh Git diff</button><p class="caption">Stage or unstage individual blocks of tracked text in the local Git index. Choose staged changes only in Publish to leave unstaged changes out.</p><div id="git-hunks"></div><pre id="coding-git" class="evidence-json"></pre></details>
    <details><summary>Text checkpoints and rollback</summary><p class="caption">Checkpoints cover captured UTF-8 files within the displayed size limits. New files, binary files, credentials and omitted files are kept during rollback.</p><button id="coding-checkpoint-refresh">Refresh checkpoints</button><div id="coding-checkpoints"></div></details>
    <section class="section-card"><h3>Run, test or analyze</h3><textarea id="coding-task" class="coding-terminal" maxlength="8000" placeholder="For example: run the test suite, investigate the failure, and show the command output." aria-label="Sandbox task"></textarea><div class="section-row"><button id="coding-run" class="primary">Run with Codex</button><button id="coding-open-activity">View command evidence</button></div><p id="coding-task-result" class="caption"></p></section>
  `);
  const codeOpen = el("button", "", "Coding workspace"); codeOpen.id = "coding-open";
  document.querySelector(".workspace-nav").append(codeOpen);
  let fileRows = [], codeFile = null, identity = null, activeFolder = null, viewGeneration = 0;
  const dirty = () => codeFile && $("coding-body").value !== codeFile.body;
  async function mayDiscard() { return !dirty() || !!await dialog("Discard unsaved file edits?", "The on-disk file and its saved checkpoints are kept.", null); }
  function paintFiles() {
    const root = $("coding-files"), search = $("coding-filter").value.toLowerCase(); root.replaceChildren();
    for (const file of fileRows.filter(row => row.path.toLowerCase().includes(search))) {
      const button = el("button", file.path === codeFile?.path ? "active" : "", file.path);
      button.disabled = localBusy || state.busy; button.onclick = () => openFile(file.path); root.append(button);
    }
    if (!fileRows.length) root.append(el("p", "caption", "Choose a project folder to browse its text files."));
  }
  async function refreshFiles() {
    const generation = viewGeneration;
    const result = await action(() => api().code_files()); if (!result || !Array.isArray(result.files)) return;
    if (generation !== viewGeneration || !state.connected) return;
    fileRows = result.files; paintFiles();
    $("coding-status").textContent = result.folder + (result.limited ? " · file listing is bounded" : "");
  }
  async function openFile(path) {
    if (!await mayDiscard()) return;
    const generation = viewGeneration;
    const result = await action(() => api().code_read(path)); if (!result?.sha256) return;
    if (generation !== viewGeneration || !state.connected) return;
    codeFile = result; $("coding-path").textContent = result.path;
    $("coding-body").value = result.body; $("coding-save-status").textContent = "Saved · " + result.bytes.toLocaleString() + " bytes"; paint(); paintFiles();
  }
  codeOpen.onclick = async () => { codingDialog.showModal(); if (capabilities().coding?.enabled) await refreshFiles(); };
  $("coding-choose").onclick = async () => { if (await mayDiscard() && await action(() => api().enable_code_workspace())) { codeFile = null; $("coding-body").value = ""; await refreshFiles(); } };
  $("coding-disconnect").onclick = async () => { if (await mayDiscard() && await action(() => api().disable_code_workspace())) { codeFile = null; fileRows = []; $("coding-body").value = ""; paintFiles(); } };
  $("coding-refresh").onclick = refreshFiles; $("coding-filter").oninput = paintFiles;
  $("coding-body").oninput = () => { $("coding-save-status").textContent = dirty() ? "Unsaved changes" : "Saved"; };
  $("coding-reload").onclick = () => codeFile && openFile(codeFile.path);
  $("coding-save").onclick = async () => {
    if (!codeFile) return;
    const generation = viewGeneration, savedFile = codeFile;
    const result = await action(() => api().code_save(codeFile.path, $("coding-body").value, codeFile.sha256));
    if (result?.sha256 && generation === viewGeneration && codeFile === savedFile && state.connected) { codeFile = result; $("coding-save-status").textContent = "Saved · rollback checkpoint created"; }
  };
  $("coding-git-refresh").onclick = async () => {
    const generation = viewGeneration;
    const result = await action(() => api().code_git()); if (!result) return;
    if (generation !== viewGeneration || !state.connected) return;
    const area=$("git-hunks");area.replaceChildren();
    const picker=el("div","section-row"),blocks=el("div");
    area.append(picker,blocks);
    let sequence=0;
    if(result.repository&&!result.limited)for(const line of (result.status||"").split("\n")){
      const path=line.slice(3);
      for(const undo of [false,true]){
        if(!path||line[undo?0:1]!=="M")continue;
        const choose=el("button","",(undo?"Unstage ":"Stage ")+path);
        choose.onclick=async()=>{
          const ticket=++sequence;blocks.replaceChildren();
          const info=await action(()=>api().code_hunks(path,undo));
          if(!info?.digest||generation!==viewGeneration||ticket!==sequence)return;
          const parts=info.diff.split(/^(?=@@ -\d)/m).slice(1);
          if(parts.length!==info.count){blocks.textContent="Refresh the diff before choosing blocks.";return;}
          const checks=parts.map((part,i)=>{
            const label=el("label","check-label"),box=el("input");box.type="checkbox";
            label.append(box,el("span","","Include block "+(i+1)));
            const annotate=el("button","","Comment on block "+(i+1));
            annotate.onclick=()=>{
              if(generation!==viewGeneration||ticket!==sequence)return;
              const note=el("textarea","");note.maxLength=1200;note.placeholder="What should change here?";
              const add=el("button","","Add to coding task");
              add.onclick=()=>{
                if(!note.value.trim()||generation!==viewGeneration||ticket!==sequence)return;
                $("coding-task").value+="\n"+path+" · "+(undo?"staged":"unstaged")+" "+part.split("\n")[0]+"\n"+note.value.trim()+"\n";
                note.remove();add.remove();annotate.disabled=false;
              };
              annotate.disabled=true;annotate.after(note,add);note.focus();
            };
            blocks.append(label,el("pre","evidence-json",part),annotate);return box;
          });
          const apply=el("button","primary",undo?"Review unstaging":"Review staging");
          apply.onclick=async()=>{
            const chosen=checks.flatMap((c,i)=>c.checked?[i]:[]);
            if(!chosen.length||generation!==viewGeneration||ticket!==sequence)return;
            const done=await action(()=>api().change_code_index(path,undo,info.digest,chosen));
            if(done&&generation===viewGeneration)$("coding-git-refresh").click();
          };
          blocks.append(apply);
        };
        picker.append(choose);
      }
    }
    $("coding-git").textContent = result.repository ? "HEAD " + result.head + "\n\n" + result.status + "\nUNSTAGED\n" + result.diff + "\nSTAGED\n" + result.staged_diff + (result.limited ? "\n[Output bounded]" : "") : result.note;
  };
  async function checkpoints() {
    const generation = viewGeneration;
    const rows = await action(() => api().code_checkpoints()); if (!Array.isArray(rows)) return;
    if (generation !== viewGeneration || !state.connected) return;
    const root = $("coding-checkpoints"); root.replaceChildren();
    for (const row of rows) {
      const line = el("div", "section-row"), label = el("span", "grow", row.label + " · " + new Date(row.created*1000).toLocaleString() + (row.limited ? " · partial" : ""));
      const restore = el("button", "", "Review rollback"); restore.disabled = !row.ready;
      const remove = el("button", "", "Remove checkpoint"); remove.onclick = async () => { if (await action(() => api().code_remove_checkpoint(row.id))) await checkpoints(); };
      restore.onclick = async () => { if (!await mayDiscard()) return; const result = await action(() => api().code_rollback(row.id)); if (result && !result.cancelled) { codeFile = null; $("coding-body").value = ""; await refreshFiles(); await checkpoints(); } };
      line.append(label, restore, remove); root.append(line);
    }
    if (!rows.length) root.append(el("p", "caption", "File saves and saved coding runs create checkpoints here."));
  }
  $("coding-checkpoint-refresh").onclick = checkpoints;
  $("coding-run").onclick = async () => {
    const task = $("coding-task").value.trim(); if (!task) return;
    if (dirty() && !await dialog("Run with unsaved editor changes?", "Codex will read the saved files on disk. Save your edits first if they should be included.", null)) return;
    if (!current) { const id = await action(() => api().new_chat(false, "")); if (!id) return; current = id; version++; snapshot = ""; }
    const result = await action(() => api().run_code_task(current, task, model()));
    if (result) { $("coding-task-result").textContent = "Task started. Actual command output and changes appear in Activity and the conversation."; codingDialog.close(); }
  };
  $("coding-open-activity").onclick = () => { codingDialog.close(); $("activity-open").click(); };

  const maintenance = makeDialog("maintenance-dialog", "Privacy and maintenance", `
    <section class="section-card"><h3>Local history encryption</h3><p id="history-vault-status" class="note"></p><button id="history-encrypt" class="primary">Enable encrypted history</button><p class="caption">Covers saved chats, documents, memory, imported library copies and work records. Keep encrypted project exports for recovery on another Mac.</p></section>
    <section class="section-card"><h3>Installation</h3><p id="maintenance-version" class="note"></p><div class="section-row"><button id="maintenance-check-updates">Check for updates</button><button id="maintenance-release" hidden>Open release</button></div><p id="maintenance-update" class="note"></p></section>
    <section class="section-card"><h3>Diagnostics</h3><p class="caption">Package versions and capability availability. Chat content, account addresses, tokens and file paths are excluded.</p><div class="section-row"><button id="maintenance-diagnostics">Show diagnostics</button><button id="maintenance-export">Save diagnostics</button></div><pre id="maintenance-output" class="evidence-json"></pre></section>
  `);
  const privacyOpen = el("button", "", "Privacy & updates"); privacyOpen.id = "maintenance-open";
  $("account-actions").append(privacyOpen); privacyOpen.onclick = () => { paint(); maintenance.showModal(); };
  $("history-encrypt").onclick = () => action(() => api().enable_history_encryption());
  $("maintenance-check-updates").onclick = async () => { await action(() => api().check_for_updates()); paint(); };
  $("maintenance-release").onclick = () => capabilities().update?.url && api().open_link(capabilities().update.url);
  $("maintenance-diagnostics").onclick = async () => { const generation = viewGeneration; const value = await action(() => api().diagnostics()); if (value && generation === viewGeneration && state.connected) $("maintenance-output").textContent = JSON.stringify(value, null, 2); };
  $("maintenance-export").onclick = () => action(() => api().export_diagnostics());

  const sync = el("section", "section-card");
  sync.innerHTML = `<h3>Automatic encrypted sync</h3><p class="caption">Sync selected projects while APRIL is open and idle. Select several projects with Command-click. Enable again after restarting or reconnecting.</p><label>Interval<select id="auto-sync-period"><option value="300">5 minutes</option><option value="60">1 minute</option><option value="900">15 minutes</option><option value="3600">1 hour</option></select></label><select id="auto-sync-projects" multiple aria-label="Projects for automatic sync"></select><div class="section-row"><button id="auto-sync-enable">Enable for this session</button><button id="auto-sync-disable">Stop automatic sync</button></div><p id="auto-sync-status" class="note"></p>`;
  $("project-sharing-dialog").querySelector(".dialog-body").append(sync);
  const accountSync=el("button","","Sync all projects and ordinary chats");
  accountSync.onclick=()=>action(()=>api().configure_auto_sync([],Number($("auto-sync-period").value),true));
  $("auto-sync-enable").after(accountSync);
  const backup=el("label","check-label"), workerSync=el("button","","Sync account with worker"),restore=el("button","","Review profiles from other Macs");
  backup.innerHTML='<input type="checkbox"> Include preferences and active global memories in encrypted worker backups';
  sync.append(backup,workerSync,restore);
  workerSync.onclick=()=>action(()=>api().sync_worker(Number($("auto-sync-period").value),backup.firstChild.checked));
  restore.onclick=async()=>{
    const result=await action(()=>api().sync_worker(300,true,true));
    if(result)$("auto-sync-status").textContent=result.restored+" profile updates restored.";
  };
  $("auto-sync-enable").onclick = () => action(() => api().configure_auto_sync(Array.from($("auto-sync-projects").selectedOptions).map(option => option.value), Number($("auto-sync-period").value)));
  $("auto-sync-disable").onclick = () => action(() => api().configure_auto_sync([], 300));

  const docField = $("document-body"), previewGrid = el("div", "document-preview-grid"), preview = el("div", "document-rendered");
  preview.id = "document-rendered-preview"; preview.hidden = true;
  const previewToggle = el("button", "", "Show rendered preview"); previewToggle.id = "document-preview-toggle";
  docField.before(previewToggle, previewGrid); previewGrid.append(docField, preview);
  let previewTimer = null, previewGeneration = 0;
  async function renderPreview() {
    const generation = ++previewGeneration, identityGeneration = viewGeneration;
    if (preview.hidden || localBusy || state.busy || !state.connected) return;
    try {
      const result = await api().preview_document($("document-title").value, docField.value);
      if (generation !== previewGeneration || identityGeneration !== viewGeneration || preview.hidden || !state.connected) return;
      if (result?.value?.html !== undefined) preview.innerHTML = result.value.html;
      else preview.textContent = result?.error || "Preview is unavailable. Your edits are kept.";
    } catch (_) { if (generation === previewGeneration && identityGeneration === viewGeneration && state.connected) preview.textContent = "Preview is unavailable. Your edits are kept."; }
  }
  previewToggle.onclick = () => { preview.hidden = !preview.hidden; previewGrid.classList.toggle("show-preview", !preview.hidden); previewToggle.textContent = preview.hidden ? "Show rendered preview" : "Hide rendered preview"; renderPreview(); };
  docField.addEventListener("input", () => { ++previewGeneration; clearTimeout(previewTimer); previewTimer = setTimeout(renderPreview, 350); });
  preview.addEventListener("click", event => { const link = event.target.closest("[data-external-url]"); if (link) api().open_link(link.dataset.externalUrl); });
  let previewSource = "";

  function paint() {
    const busy = localBusy || state.busy || !state.connected, cap = capabilities(), code = cap.coding || {};
    const who = state.connected ? (cap.account_scope || state.email) : null;
    if (who !== identity) { backup.firstChild.checked=false;clearTimeout(previewTimer); preview.innerHTML = ""; preview.hidden = true; previewGrid.classList.remove("show-preview"); previewToggle.textContent = "Show rendered preview"; $("maintenance-output").textContent = ""; $("coding-task-result").textContent = ""; $("coding-save-status").textContent = ""; }
    if (who !== identity || activeFolder !== code.folder) { ++viewGeneration; ++previewGeneration; identity = who; activeFolder = code.folder; codeFile = null; fileRows = []; $("coding-body").value = ""; $("coding-path").textContent = "Select a text file"; $("coding-git").textContent = ""; $("git-hunks").replaceChildren(); $("coding-checkpoints").replaceChildren(); paintFiles(); }
    for (const id of ["coding-open", "maintenance-open", "coding-choose", "history-encrypt", "maintenance-diagnostics", "maintenance-export", "maintenance-check-updates"]) $(id).disabled = busy;
    for (const id of ["coding-disconnect", "coding-refresh", "coding-git-refresh", "coding-checkpoint-refresh"]) $(id).disabled = busy || !code.enabled;
    for (const id of ["coding-save", "coding-reload", "coding-body"]) $(id).disabled = busy || !code.enabled || !codeFile;
    $("coding-run").disabled = busy || !code.enabled || !cap.execution?.enabled || !state.models?.length;
    $("coding-open-activity").disabled = !current || !state.connected;
    $("coding-status").textContent = code.enabled ? code.folder : code.error || "No workspace selected";
    $("history-vault-status").textContent = cap.vault?.note || "Local history uses SQLite.";
    $("history-encrypt").disabled = busy || !!cap.vault?.encrypted || cap.vault?.available === false;
    $("history-encrypt").textContent = cap.vault?.encrypted ? "Encryption enabled" : "Enable encrypted history";
    const build=cap.build_identity||{};
    $("maintenance-version").textContent = "APRIL " + (cap.version || "2.0.0") + (build.commit ? " · source "+build.commit.slice(0,7)+(build.dirty===true?" · local changes":build.dirty===null?" · cleanliness unknown":"") : " · source commit unknown");
    $("maintenance-update").textContent = cap.update?.note || "Updates are checked only when you ask.";
    $("maintenance-release").hidden = !cap.update?.url;
    const select = $("auto-sync-projects"), key = JSON.stringify(state.projects || []);
    if (select.dataset.key !== key) { const selected = new Set([...select.selectedOptions].map(o => o.value)); select.dataset.key = key; select.replaceChildren(); for (const p of state.projects || []) { const option = el("option", "", p.name); option.value = p.name; option.selected = selected.has(p.name); select.append(option); } }
    workerSync.disabled=busy;
    restore.disabled=busy||!cap.sync?.worker||!cap.sync?.profiles;
    $("auto-sync-enable").disabled = busy || !cap.sync || !!cap.sync.worker; $("auto-sync-disable").disabled = busy || !cap.auto_sync;
    $("auto-sync-status").textContent = cap.auto_sync ? cap.auto_sync.last_error || "Enabled for " + (cap.auto_sync.account?"all projects and saved chats":cap.auto_sync.projects.join(", ")) + (cap.auto_sync.last_run ? " · last synced " + new Date(cap.auto_sync.last_run*1000).toLocaleTimeString() : " · first sync is scheduled") : "Automatic sync is off.";
    const nextPreview = editor.id + ":" + editor.revision + ":" + docField.value;
    if (previewSource !== nextPreview) { ++previewGeneration; previewSource = nextPreview; clearTimeout(previewTimer); if (!preview.hidden) preview.textContent = "Updating preview…"; previewTimer = setTimeout(renderPreview, 350); }
    if (!state.connected) { preview.innerHTML = ""; $("maintenance-output").textContent = ""; }
  }
  document.addEventListener("april:state", paint); paint();
})();
