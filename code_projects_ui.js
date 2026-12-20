/* Trusted controls for separately selected repository runtimes. */
(() => {
  "use strict";
  const dialog = el("dialog", "workspace-dialog"); dialog.id = "code-projects-dialog";
  dialog.setAttribute("aria-labelledby", "code-projects-title");
  dialog.innerHTML = `<div class="dialog-head"><h2 id="code-projects-title">Repository tasks</h2><button id="code-projects-close">Close</button></div>
    <div class="dialog-body"><p class="note">Select up to three distinct project folders. Each gets its own restricted Local work runtime. Select the repositories again in Turn tools for each request.</p>
    <div class="section-row"><label class="stack-field grow">Repository label<input id="code-project-label" maxlength="80" placeholder="Frontend, API or shared package"></label><button id="code-project-add">Choose and enable repository</button></div>
    <p class="caption">Independent tasks can run together. Tasks that depend on another repository wait for its result and any unresolved command failures. Prepare dependencies exports a reviewed program for that folder. Review actual command evidence in Activity before accepting the work. Network access and publication stay disabled.</p>
    <p id="code-project-status" class="note" role="status"></p><div id="code-project-list"></div></div>`;
  document.body.append(dialog);
  const open = el("button", "", "Repository tasks"); open.id = "code-projects-open";
  document.querySelector(".workspace-nav").append(open);
  const turn = el("section", "section-card"); turn.id = "code-project-turn";
  turn.append(el("strong", "", "Repositories for this turn"), el("p", "caption", "Use separately enabled repositories for coordinated coding. Keep Local work off when selecting these."));
  const choices = el("div"); choices.id = "code-project-choices"; turn.append(choices);
  $("turn-options-dialog").querySelector(".dialog-body").append(turn);
  let identity = null, chat = null, generation = 0, selected = new Set(), last = "";
  window.aprilCodeProjects = () => [...selected];
  window.aprilResetCodeProjects = () => { selected.clear(); last = ""; paint(); };
  const valid = token => token === generation && state.connected;

  function paint() {
    const who = state.connected ? capabilities().account_scope || state.email : null;
    if (who !== identity || current !== chat) {
      generation++; identity = who; chat = current; selected.clear(); last = "";
      $("code-project-status").textContent = ""; $("code-project-label").value = ""; dialog.close();
    }
    const cap = capabilities().code_projects || {}, rows = cap.projects || [];
    const available = new Set(rows.filter(row => row.enabled).map(row => row.id));
    for (const id of selected) if (!available.has(id)) selected.delete(id);
    const busy = !state.connected || localBusy || state.busy;
    open.disabled = !state.connected || localBusy;
    $("code-project-add").disabled = busy || rows.length >= 3;
    const signature = JSON.stringify([rows, [...selected], busy]);
    if (signature === last) return; last = signature;
    const list = $("code-project-list"); list.replaceChildren(); choices.replaceChildren();
    for (const row of rows) {
      const card = el("section", "section-card");
      card.append(el("strong", "", row.label), el("p", "caption", row.folder || row.error || "Grant ended"));
      if (row.running) card.append(el("p", "note", "A repository task is running. Its commands and changes appear in Activity."));
      const controls = el("div", "section-row"), ready = el("button", "", "Check runtime"), remove = el("button", "", "Disconnect");
      ready.disabled = busy || !row.enabled; remove.disabled = busy || row.running;
      ready.onclick = async () => {
        const token = generation, value = await action(() => api().code_projects_readiness(row.id));
        if (value && valid(token)) $("code-project-status").textContent = value.next_step || value.setup_error || "Runtime checked.";
      };
      remove.onclick = async () => { const token = generation; const value = await action(() => api().remove_code_project(row.id)); if (value && valid(token)) { selected.delete(row.id); last = ""; paint(); } };
      const setup=el("button","","Prepare dependencies");
      setup.disabled=busy||!row.enabled||row.running;
      setup.onclick=async()=>{
        const token=generation;
        const value=await action(()=>api().export_dependency_bootstrap(false,row.id));
        if(value?.saved&&valid(token))$("code-project-status").textContent=value.next_step;
      };
      const repair=el("label","check-label"), retry=el("input");
      retry.type="checkbox"; retry.checked=!!row.repair;
      retry.disabled=busy||!row.enabled||row.running;
      retry.onchange=async()=>{
        const token=generation;
        retry.disabled=true;
        const value=await action(()=>api().configure_repository_repair(row.id,retry.checked));
        if(valid(token)&&!value){retry.checked=!!row.repair;retry.disabled=false;}
      };
      repair.append(retry,document.createTextNode("Allow one repair and retest per failed task in this repository session. Uses an extra plan request."));
      controls.append(ready, setup, remove); card.append(controls,repair); list.append(card);
      if (row.enabled) {
        const label = el("label", "check-label"), check = el("input"); check.type = "checkbox";
        check.checked = selected.has(row.id); check.disabled = busy || row.running; check.dataset.project = row.id;
        check.onchange = () => {
          if (check.checked) { selected.add(row.id); $("tool-execute").checked = false; }
          else selected.delete(row.id);
          last = ""; paint(); paintTurnOptions();
        };
        label.append(check, document.createTextNode(row.label)); choices.append(label);
      }
    }
    if (!rows.length) list.append(el("p", "caption", "No repositories enabled for this session."));
    if (!available.size) choices.append(el("p", "caption", "Open Repository tasks to enable a project folder."));
  }
  $("tool-execute").addEventListener("change", () => { if ($("tool-execute").checked) { selected.clear(); last = ""; paint(); } });
  $("code-project-add").onclick = async () => {
    const token = generation, value = await action(() => api().add_code_project($("code-project-label").value));
    if (value && valid(token)) { $("code-project-label").value = ""; $("code-project-status").textContent = "Repository enabled. Select it in Turn tools and send your task."; }
  };
  $("code-projects-close").onclick = () => dialog.close();
  open.onclick = () => { paint(); dialog.showModal(); };
  document.addEventListener("april:state", paint); paint();
})();
