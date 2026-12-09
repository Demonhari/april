/* Trusted capability catalog, completion inbox and local file previews. */
(() => {
  "use strict";
  const style = el("style");
  style.textContent = ".hub-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px}.hub-card{padding:14px;border:1px solid var(--line);border-radius:10px}.hub-card h3{margin:0 0 5px}.hub-card p{margin:7px 0}.hub-status{font-size:12px;font-weight:600}.hub-preview{white-space:pre-wrap;overflow-wrap:anywhere;max-height:50vh;overflow:auto;user-select:text}.inbox-row{border-bottom:1px solid var(--line);padding:13px 0}.inbox-row.read{opacity:.75}.hub-controls{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}.hub-controls input{flex:1;min-width:180px}.library-count{margin:8px 0}";
  document.head.append(style);
  function panel(id, title, html) {
    const node = el("dialog", "workspace-dialog"); node.id = id;
    const head = el("div", "dialog-head"), heading = el("h2", "", title), close = el("button", "", "Close");
    heading.id = id + "-title"; node.setAttribute("aria-labelledby", heading.id);
    close.dataset.close = id; close.onclick = () => node.close(); head.append(heading, close);
    const body = el("div", "dialog-body"); body.innerHTML = html; node.append(head, body); document.body.append(node);
    return node;
  }
  const catalog = panel("directory-dialog", "Capability directory", `
    <p id="directory-note" class="note"></p>
    <div class="hub-controls"><input id="directory-query" maxlength="160" placeholder="Search capabilities and connected apps" aria-label="Search capabilities">
      <select id="directory-status" aria-label="Filter capability readiness"><option value="all">All capabilities</option><option value="ready">Ready locally</option><option value="needs_setup">Needs setup</option><option value="needs_attention">Needs attention</option></select></div>
    <p id="directory-count" class="caption" role="status"></p><div id="directory-list" class="hub-grid"></div>
    <p id="directory-extensions" class="caption"></p>`);
  const directoryOpen = el("button", "", "Directory"); directoryOpen.id = "directory-open";
  document.querySelector(".workspace-nav").append(directoryOpen);
  const routeIds = {chat: "new", library: "library", assistants: "assistants-open", coding: "coding-open",
    capabilities: "capabilities", voice: "capabilities", memory: "memory-open", schedules: "schedules",
    providers: "setup-open", remote: "remote-work-open", extensions: "capabilities",
    space: "space-open", responsibilities: "responsibilities-open", packages: "plugin-packages-open", briefing: "briefing-open"};
  function route(row) {
    catalog.close();
    if (row.action === "research") { $("turn-options").click(); return; }
    const target = $(routeIds[row.action]) || $("capabilities");
    // Navigation selects a setup screen only. It never grants a tool or sends.
    target?.click();
    if (row.provider && $("setup-provider")) { $("setup-provider").value = row.provider; $("setup-provider").dispatchEvent(new Event("change")); }
  }
  function paintDirectory() {
    const value = capabilities().capability_directory || {items: [], note: "Local capability status will appear after the next refresh."};
    $("directory-note").textContent = value.note || ""; $("directory-extensions").textContent = value.extension_note || "";
    const query = $("directory-query").value.trim().toLocaleLowerCase(), filter = $("directory-status").value;
    const rows = (value.items || []).filter(row => (filter === "all" || row.state === filter) &&
      (!query || [row.label, row.group, row.detail, row.permission].join(" ").toLocaleLowerCase().includes(query)));
    $("directory-count").textContent = `${rows.length} of ${(value.items || []).length} capabilities`;
    const root = $("directory-list"), key = JSON.stringify([rows, localBusy, state.connected]);
    if (root.dataset.key === key) return; root.dataset.key = key; root.replaceChildren();
    for (const row of rows) {
      const card = el("section", "hub-card"), go = el("button", "", "Open " + (row.group === "Connected apps" ? "setup" : row.label));
      const status = {ready: "Ready locally", needs_setup: "Needs setup", needs_attention: "Needs attention"}[row.state] || "Unknown";
      card.append(el("div", "caption", row.group), el("h3", "", row.label), el("div", "hub-status", status),
        el("p", "", row.detail), el("p", "caption", row.permission));
      if (row.last_check) card.append(el("p", "caption", "Last explicit check: " + (row.last_check.checked_at ? new Date(row.last_check.checked_at * 1000).toLocaleString() + " · " : "") + (row.last_check.note || row.last_check.state)));
      go.disabled = !state.connected || localBusy; go.onclick = () => route(row); card.append(go); root.append(card);
    }
    if (!rows.length) root.append(el("p", "caption", "No capabilities match these filters."));
  }
  directoryOpen.onclick = () => { paintDirectory(); catalog.showModal(); };
  $("directory-query").oninput = $("directory-status").onchange = paintDirectory;

  const inbox = panel("inbox-dialog", "Completion inbox", `
    <p class="note">Saved work, research, coding, scheduled and imported results appear here. Open each result to review its evidence. Temporary chats are excluded.</p>
    <div class="hub-controls"><label class="check-label"><input id="inbox-read" type="checkbox"> Include read updates</label><button id="inbox-refresh">Refresh</button><button id="inbox-mark-all">Mark visible updates read</button><button id="inbox-clear">Clear read updates</button></div>
    <p id="inbox-count" class="caption" role="status"></p><div id="inbox-list"></div>
    <details><summary>Notification preferences</summary><label class="check-label"><input id="inbox-desktop" type="checkbox"> Show generic macOS notifications</label><label class="check-label"><input id="inbox-chat" type="checkbox"> Include successful ordinary chat replies</label><p class="caption">Desktop alerts contain no task title, message or account details. Delivery depends on macOS notification settings. The inbox keeps the latest 300 receipts and shows up to 100 at a time.</p><button id="inbox-save">Save preferences</button></details>`);
  const inboxOpen = el("button", "", "Inbox"); inboxOpen.id = "inbox-open"; document.querySelector(".workspace-nav").append(inboxOpen);
  let readData = null, dirty = false, request = 0, identity = null;
  const scope = () => state.connected ? capabilities().account_scope || state.email : null;
  const inboxValue = () => $("inbox-read").checked && readData ? readData : capabilities().inbox || {items: [], unread: 0, preferences: {}};
  async function refreshInbox() {
    const before = accountGeneration, serial = ++request, includeRead = $("inbox-read").checked;
    const value = await readAction(() => api().list_notifications(includeRead));
    if (!value || before !== accountGeneration || serial !== request || !state.connected) return;
    readData = value; paintInbox(value);
  }
  function paintInbox(supplied) {
    const value = supplied || inboxValue(), rows = value.items || [], preferences = (capabilities().inbox || value).preferences || {};
    if (!dirty) { $("inbox-desktop").checked = !!preferences.desktop; $("inbox-chat").checked = !!preferences.include_chat; }
    $("inbox-count").textContent = `${value.unread || 0} unread · ${rows.length} shown`;
    const root = $("inbox-list"), key = JSON.stringify([rows, localBusy]);
    $("inbox-mark-all").disabled = localBusy || !rows.some(row => !row.is_read);
    $("inbox-clear").disabled = localBusy; $("inbox-save").disabled = localBusy;
    if (root.dataset.key === key) return; root.dataset.key = key; root.replaceChildren();
    const labels = {complete: "Result ready", awaiting_review: "Review needed", awaiting_approval: "Approval needed", paused: "Paused for review", stopped: "Stopped", failed: "Needs attention", blocked: "Blocked"};
    for (const row of rows) {
      const card = el("section", "inbox-row" + (row.is_read ? " read" : "")), controls = el("div", "section-row");
      card.append(el("strong", "", labels[row.status] || row.status), el("div", "", row.title || "Saved task"),
        el("p", "caption", row.source + " · " + new Date(row.created * 1000).toLocaleString()));
      if (row.chat_id) {
        const open = el("button", "", "Open result"); open.disabled = localBusy;
        open.onclick = async () => { const before = accountGeneration; const ok = await action(() => api().mark_notifications([row.id], true), true);
          if (ok && before === accountGeneration) { inbox.close(); select(row.chat_id); } };
        controls.append(open);
      }
      const mark = el("button", "", row.is_read ? "Mark unread" : "Mark read"); mark.disabled = localBusy;
      mark.onclick = async () => { const before = accountGeneration; const ok = await action(() => api().mark_notifications([row.id], !row.is_read), true); if (ok && before === accountGeneration) await refreshInbox(); };
      controls.append(mark); card.append(controls); root.append(card);
    }
    if (!rows.length) root.append(el("p", "caption", "No updates in this view. New saved-task completions will appear here."));
  }
  inboxOpen.onclick = () => { readData = null; $("inbox-read").checked = false; paintInbox(); inbox.showModal(); };
  $("inbox-read").onchange = refreshInbox; $("inbox-refresh").onclick = refreshInbox;
  $("inbox-desktop").onchange = $("inbox-chat").onchange = () => { dirty = true; };
  $("inbox-save").onclick = async () => {
    const before = accountGeneration, settings = {desktop: $("inbox-desktop").checked, include_chat: $("inbox-chat").checked};
    const value = await action(() => api().configure_notifications(settings), true);
    if (value && before === accountGeneration) { dirty = false; paintInbox(); }
  };
  $("inbox-mark-all").onclick = async () => {
    const ids = (inboxValue().items || []).filter(row => !row.is_read).map(row => row.id), before = accountGeneration;
    if (ids.length && await action(() => api().mark_notifications(ids, true), true) && before === accountGeneration) await refreshInbox();
  };
  $("inbox-clear").onclick = async () => { const before = accountGeneration; if (await action(() => api().clear_read_notifications(), true) && before === accountGeneration) await refreshInbox(); };

  const libraryControls = el("div", "hub-controls");
  libraryControls.innerHTML = `<select id="library-kind" aria-label="Filter file types"><option value="all">All file types</option><option value="documents">Documents</option><option value="data">Data and spreadsheets</option><option value="images">Images</option><option value="other">Other files</option></select><select id="library-sort" aria-label="Sort saved files"><option value="newest">Newest first</option><option value="name">Filename A–Z</option><option value="size">Largest first</option></select>`;
  const libraryCount = el("p", "caption library-count"); libraryCount.id = "library-count";
  $("library-list").before(libraryControls, libraryCount);
  const fileKind = file => { const extension = (file.name || "").split(".").pop().toLowerCase();
    return ["pdf", "docx", "pptx", "md", "txt", "rtf"].includes(extension) ? "documents" :
      ["csv", "xlsx", "json", "tsv"].includes(extension) ? "data" : ["png", "jpg", "jpeg", "webp", "gif", "heic"].includes(extension) ? "images" : "other"; };
  window.aprilFilterLibrary = files => {
    const kind = $("library-kind").value, order = $("library-sort").value;
    const visible = files.filter(file => kind === "all" || fileKind(file) === kind).sort((a, b) =>
      order === "name" ? a.name.localeCompare(b.name) : order === "size" ? b.size - a.size : b.added - a.added);
    libraryCount.textContent = `${visible.length} of ${(state.library || []).length} saved files`;
    return visible;
  };
  $("library-kind").onchange = $("library-sort").onchange = () => { $("library-list").dataset.key = ""; paintLibrary(); };
  const preview = panel("library-preview-dialog", "Local file preview", `<h3 id="library-preview-name"></h3><p id="library-preview-status" class="caption"></p><pre id="library-preview-text" class="hub-preview"></pre><p id="library-preview-note" class="note"></p>`);
  let previewRequest = 0;
  window.aprilPreviewLibrary = async file => {
    const before = accountGeneration, serial = ++previewRequest;
    const value = await readAction(() => api().preview_library_file(file.id));
    if (!value || before !== accountGeneration || serial !== previewRequest || !state.connected) return;
    $("library-preview-name").textContent = value.name;
    $("library-preview-status").textContent = `${Math.ceil(value.size / 1024)} KiB · ${value.index_status} · ${value.shown_characters} of ${value.stored_characters} stored characters${value.truncated ? " · partial excerpt" : ""}`;
    $("library-preview-text").textContent = value.text || "No text excerpt is available. Open the original file in its application to review non-text content.";
    $("library-preview-note").textContent = value.note; preview.showModal();
  };
  function paint() {
    const who = scope();
    if (who !== identity) {
      identity = who; request++; previewRequest++; readData = null; dirty = false;
      for (const node of [catalog, inbox, preview]) node.close();
      $("directory-query").value = ""; $("directory-status").value = "all";
      $("inbox-read").checked = $("inbox-desktop").checked = $("inbox-chat").checked = false;
      $("inbox-list").replaceChildren(); $("directory-list").replaceChildren();
      $("inbox-list").dataset.key = $("directory-list").dataset.key = "";
      $("library-preview-name").textContent = $("library-preview-text").textContent = $("library-preview-note").textContent = $("library-preview-status").textContent = "";
      $("library-kind").value = "all"; $("library-sort").value = "newest";
    }
    directoryOpen.disabled = inboxOpen.disabled = !state.connected || localBusy;
    const count = capabilities().inbox?.unread || 0; inboxOpen.textContent = count ? `Inbox (${count})` : "Inbox";
    if (catalog.open) paintDirectory(); if (inbox.open) paintInbox();
  }
  document.addEventListener("april:state", paint); paint();
})();
