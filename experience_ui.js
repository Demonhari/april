/* Trusted desktop shortcuts, complete dataset queries and sampled-video review. */
(() => {
  "use strict";
  const style = el("style");
  style.textContent = `#command-dialog{width:min(650px,90vw)}#command-query{width:100%;padding:12px}.command-results{display:flex;flex-direction:column;gap:5px;max-height:50vh;overflow:auto}.command-results button{text-align:left;padding:11px}.command-results button:focus{outline:2px solid #518cff}.shortcut-hint{margin-left:auto;color:var(--muted);font-size:12px}.dataset-output{max-height:48vh;overflow:auto}.dataset-output table{border-collapse:collapse;width:100%;font-size:12px}.dataset-output th,.dataset-output td{border:1px solid var(--line);padding:7px;text-align:left;white-space:pre-wrap;overflow-wrap:anywhere;max-width:360px}.dataset-select{max-height:130px;overflow:auto}.dataset-name{overflow-wrap:anywhere}.video-frame-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.video-frame-grid img{width:100%;object-fit:contain;border-radius:8px}.video-frame-grid label{display:block;border:1px solid var(--line);border-radius:8px;padding:8px}#quick-text{width:100%;min-height:130px;resize:vertical}#dataset-dialog{width:min(1100px,94vw)}.command-row{display:flex;align-items:center;gap:12px}`;
  document.head.append(style);
  function makeDialog(id, title, html) {
    const node = el("dialog", "workspace-dialog"); node.id = id;
    const head = el("div", "dialog-head"), close = el("button", "", "Close");
    close.onclick = () => node.close(); head.append(el("h2", "", title), close);
    const body = el("div", "dialog-body"); body.innerHTML = html;
    node.append(head, body); document.body.append(node); return node;
  }
  const palette = makeDialog("command-dialog", "Find an action or conversation", '<input id="command-query" placeholder="Search actions and recent chats…" aria-label="Search actions"><div id="command-results" class="command-results"></div>');
  const quick = makeDialog("quick-dialog", "Quick chat", '<p class="caption">Start a new text conversation with the selected model.</p><textarea id="quick-text" maxlength="16000" placeholder="Ask APRIL…" aria-label="Quick message"></textarea><div class="dialog-actions"><button id="quick-send" class="primary">Send · Command-Enter</button></div><p id="quick-status" class="caption" role="status"></p>');
  let quickSession = 0;
  const commandOpen = el("button", "", "Search actions"); commandOpen.id = "command-open"; commandOpen.title = "Command-K";
  document.querySelector("header").append(commandOpen);
  const commands = [
    ["New conversation", "new", "Command-Shift-N"], ["Quick chat", null, "Option-Space when enabled"],
    ["Coding workspace", "coding-open"], ["Data analysis", "dataset-open"], ["Review video frames", "video-review-open"],
    ["Documents and drafts", "documents-open"], ["Local file library", "library-open"], ["Work items", "work-open"],
    ["Activity and evidence", "activity-open"], ["Tools for the next message", "turn-options"],
    ["Capabilities", "capabilities"], ["Connected apps", "connected-apps"], ["Settings", "preferences"],
    ["Memory and context", "memory-open"], ["Scheduled work", "schedules-open"],
    ["Project sharing", "project-sharing"], ["Privacy and updates", "maintenance-open"], ["Voice conversation", "voice-open"],
    ["Attach files", "attach"], ["Capture screen region", "capture-screen"], ["Stop current response", "stop"],
    ["Response evaluations", "response-eval-open"], ["Space", "space-open"], ["Responsibilities", "responsibilities-open"], ["Completion inbox", "inbox-open"], ["Capability directory", "directory-open"], ["Custom assistants", "assistants-open"]
  ];
  function openQuick() {
    if (!state.connected) return;
    quickSession++;
    for (const node of document.querySelectorAll("dialog[open]")) node.close();
    $("quick-status").textContent = ""; quick.showModal(); $("quick-text").focus();
  }
  const aliases = {"new":"chat start conversation", "coding-open":"code repo git debug", "dataset-open":"csv excel xlsx statistics analysis forecast", "documents-open":"draft write word pdf", "library-open":"files attachments", "work-open":"tasks agent work", "connected-apps":"plugins integrations connections", "memory-open":"personalization remember context", "schedules-open":"automation reminders monitoring", "voice-open":"speak microphone audio", "response-eval-open":"quality benchmarks comparison", "space-open":"pages spreadsheets presentations", "responsibilities-open":"objectives agent ongoing"};
  const normalized=value=>String(value||"").normalize("NFKC").toLocaleLowerCase().trim();
  function matchScore(label,extra,query) {
    if(!query)return 1;
    const name=normalized(label), hay=name+" "+normalized(extra);
    if(name===query)return 100;
    if(name.startsWith(query))return 80;
    if(name.includes(query))return 60;
    const words=query.split(/\s+/);
    if(words.every(word=>hay.includes(word)))return 20+words.filter(word=>name.includes(word)).length;
    return 0;
  }
  function paintCommands() {
    const text = normalized($("command-query").value), root = $("command-results"); root.replaceChildren();
    const ranked=commands.map(row=>({row,score:matchScore(row[0],aliases[row[1]]||"",text)})).filter(item=>item.score).sort((a,b)=>b.score-a.score);
    for (const {row:[label, id, key]} of ranked) {
      const target = id ? document.getElementById(id) : null;
      if (id && (!target || target.disabled || target.hidden)) continue;
      const button = el("button", "command-row"); button.append(el("span", "", label));
      if (key) button.append(el("span", "shortcut-hint", key));
      button.onclick = () => { palette.close(); if (id) target.click(); else openQuick(); };
      root.append(button);
    }
    for (const {chat} of (state.chats || []).map(chat=>({chat,score:matchScore(chat.title,chat.project,text)})).filter(item=>item.score).sort((a,b)=>b.score-a.score).slice(0,20)) {
      const button = el("button", "", "Chat · " + chat.title);
      button.onclick = () => { palette.close(); select(chat.id); $("input").focus(); }; root.append(button);
    }
    if (!root.children.length) root.append(el("p", "caption", "No matching action or recent conversation."));
  }
  commandOpen.onclick = () => { palette.showModal(); $("command-query").value = ""; paintCommands(); $("command-query").focus(); };
  $("command-query").oninput = paintCommands;
  palette.addEventListener("keydown", event => {
    const buttons = [...$("command-results").querySelectorAll("button")];
    if (["ArrowDown", "ArrowUp"].includes(event.key) && buttons.length) {
      event.preventDefault(); const i = buttons.indexOf(document.activeElement);
      const next=i<0?(event.key==="ArrowDown"?0:buttons.length-1):(i+(event.key==="ArrowDown"?1:-1)+buttons.length)%buttons.length;
      buttons[next].focus();
    } else if (event.key === "Enter" && document.activeElement === $("command-query") && buttons.length) { event.preventDefault(); buttons[0].click(); }
  });
  document.addEventListener("keydown", event => {
    if (!(event.metaKey || event.ctrlKey) || event.altKey) return;
    const key = event.key.toLowerCase();
    if (key === "k") { event.preventDefault(); if (palette.open) palette.close(); else commandOpen.click(); }
    if (key === "n" && event.shiftKey && !$("new").disabled && !document.querySelector("dialog[open]")) { event.preventDefault(); $("new").click(); }
    if (key === "l" && !document.querySelector("dialog[open]")) { event.preventDefault(); $("input").focus(); }
    if (key === "enter" && quick.open) { event.preventDefault(); $("quick-send").click(); }
  });
  window.addEventListener("april:quick-chat", openQuick);
  $("quick-send").onclick = async () => {
    const text = $("quick-text").value.trim(); if (!text || localBusy || !state.models?.length) return;
    const generation = accountGeneration, session = quickSession, selectedModel = model();
    const id = await action(() => api().quick_chat(text, selectedModel), true);
    if (generation !== accountGeneration || session !== quickSession || !quick.open) return;
    if (id) {
      if ($("quick-text").value.trim() === text) { $("quick-text").value = ""; quick.close(); }
      else $("quick-status").textContent = "Your response started in a new chat. Your edited quick message is still here.";
      select(id);
    } else $("quick-status").textContent = uiError || "Quick chat could not start. Check the selected model and try again.";
  };
  const access = el("section", "section-card");
  access.innerHTML = '<h3>Quick access</h3><p class="caption">Command-K finds actions and recent conversations. Enable Option-Space to open quick chat from another app for this session.</p><button id="quick-access-toggle">Enable Option-Space</button><p id="quick-access-status" class="note"></p>';
  $("capabilities-dialog").querySelector(".dialog-body").append(access);
  $("quick-access-toggle").onclick = () => action(() => api().configure_quick_access(!capabilities().quick_access?.enabled));

  const dataDialog = makeDialog("dataset-dialog", "Data analysis", `
    <p class="note">Open a CSV, TSV or XLSX snapshot up to 32 MiB, 100,000 data rows including blank rows, and one million cells. Calculations run locally over all matching rows. Select datasets for a message to share query results with your model.</p>
    <div class="section-row"><button id="dataset-choose" class="primary">Open dataset</button><label>Worksheet name (optional)<input id="dataset-sheet" maxlength="100" placeholder="First worksheet by default"></label></div>
    <div id="dataset-list" class="dataset-select"></div>
    <div class="field-grid"><label>Dataset<select id="dataset-current"></select></label><label>Operation<select id="dataset-operation"><option value="profile">Column statistics</option><option value="quality">Data quality and keys</option><option value="rows">Browse rows</option><option value="aggregate">Grouped statistics</option><option value="histogram">Histogram</option><option value="correlation">Correlations</option><option value="frequency">Categorical frequencies</option><option value="regression">Linear regression (x then y)</option><option value="outliers">IQR outliers (one numeric column)</option><option value="forecast">Linear trend projection (regular x then y)</option><option value="pipeline">Data transformation pipeline</option></select></label><label>Columns (Command-click to select)<select id="dataset-columns" multiple size="4"></select></label><label>Group column<select id="dataset-group"><option value="">All rows</option></select></label></div>
    <label id="dataset-recipe-label" class="stack-field" hidden>Transformation recipe (JSON)<textarea id="dataset-recipe" rows="7" maxlength="16000" placeholder="Paste a reviewed data pipeline recipe"></textarea><span class="caption">Up to six ordered steps: filter, select, drop_duplicates, trim, fill_missing, derive. Use derived column names in the final query. No Python or SQL code is run.</span></label><label id="dataset-horizon-label" hidden>Projection steps (1–30)<input id="dataset-horizon" type="number" min="1" max="30" step="1" value="5"><span class="caption">Select x then y in worksheet column order. Regular unique numeric x intervals only; projections are not future facts.</span></label>
    <details><summary>Filter rows</summary><div class="field-grid"><label>Column<select id="dataset-filter-column"><option value="">No filter</option></select></label><label>Condition<select id="dataset-filter-op"><option value="eq">Equals</option><option value="neq">Does not equal</option><option value="contains">Contains</option><option value="gt">Greater than</option><option value="gte">At least</option><option value="lt">Less than</option><option value="lte">At most</option><option value="missing">Missing</option><option value="present">Present</option></select></label><label>Value<input id="dataset-filter-value" maxlength="1000"></label></div></details>
    <details><summary>Sort browsed rows</summary><p class="caption">Sorting applies to Browse rows. Missing and nonnumeric values stay last; tied rows preserve source order.</p><div class="field-grid"><label>Sort column<select id="dataset-sort-column"><option value="">Source order</option></select></label><label>Direction<select id="dataset-sort-direction"><option value="asc">Ascending</option><option value="desc">Descending</option></select></label><label>Compare as<select id="dataset-sort-type"><option value="number">Numbers</option><option value="text">Exact text</option></select></label></div></details>
    <div class="section-row"><button id="dataset-query" class="primary">Run analysis</button><button id="dataset-next" hidden>Next page</button><button id="dataset-export" disabled>Save result as JSON</button></div>
    <p id="dataset-coverage" class="note"></p><div id="dataset-output" class="dataset-output"></div>`);
  const dataOpen = el("button", "", "Data analysis"); dataOpen.id = "dataset-open"; document.querySelector(".workspace-nav").append(dataOpen);
  const toolSection = el("section", "section-card"); toolSection.innerHTML = '<strong>Selected datasets</strong><div id="dataset-turn-list"></div><p class="caption">Only checked snapshots can be queried in the next message. Selection resets after sending.</p>';
  $("turn-options-dialog").querySelector(".dialog-body").append(toolSection);
  const selected = new Set(); let datasetKey = "", currentDataset = "", result = null, lastSpec = null, resultDataset = "", generation = 0, queryRequest = 0;
  window.aprilSelectedDatasets = () => [...selected];
  window.aprilResetDatasets = () => { selected.clear(); datasetKey = ""; paint(); };
  function clearResult() { queryRequest++; result = lastSpec = null; resultDataset = ""; $("dataset-output").replaceChildren(); $("dataset-coverage").textContent = ""; $("dataset-next").hidden = true; $("dataset-export").disabled = true; }
  function columnsChanged() {
    currentDataset = $("dataset-current").value; clearResult();
    const row = (capabilities().datasets || []).find(item => item.id === currentDataset);
    for (const id of ["dataset-columns", "dataset-group", "dataset-filter-column", "dataset-sort-column"]) {
      const input = $(id); input.replaceChildren();
      if (id !== "dataset-columns") { const option = el("option", "", id === "dataset-group" ? "All rows" : id === "dataset-sort-column" ? "Source order" : "No filter"); option.value = ""; input.append(option); }
      for (const name of row?.columns || []) { const option = el("option", "", name); option.value = name; input.append(option); }
    }
  }
  function querySpec(offset = 0) {
    if($("dataset-operation").value==="pipeline"){
      try{
        const recipe=JSON.parse($("dataset-recipe").value);
        if(!recipe||!Array.isArray(recipe.steps)||!recipe.query||typeof recipe.query!=="object"||Array.isArray(recipe.query))throw Error();
        return {operation:"pipeline",steps:recipe.steps,query:{...recipe.query,offset}};
      }catch(error){$("dataset-coverage").textContent="Enter a valid JSON recipe with steps and a final query.";return null;}
    }
    const filter = $("dataset-filter-column").value;
    return {operation: $("dataset-operation").value, columns: [...$("dataset-columns").selectedOptions].map(o => o.value),
      group_by: $("dataset-group").value ? [$("dataset-group").value] : [],
      order_by: $("dataset-operation").value === "rows" && $("dataset-sort-column").value ? [{column: $("dataset-sort-column").value, direction: $("dataset-sort-direction").value, type: $("dataset-sort-type").value}] : [],
      filters: filter ? [{column: filter, operator: $("dataset-filter-op").value, value: $("dataset-filter-value").value}] : [],
      ...($("dataset-operation").value === "forecast" ? {horizon:Number($("dataset-horizon").value)} : {}), offset, limit: 100};
  }
  function table(headers, rows) {
    const node = el("table"), head = el("tr"); for (const value of headers) head.append(el("th", "", value)); node.append(head);
    for (const row of rows) { const tr = el("tr"); for (const value of row) tr.append(el("td", "", value === null || value === undefined ? "—" : typeof value === "number" ? String(Number(value.toPrecision(12))) : String(value))); node.append(tr); }
    return node;
  }
  async function runQuery(spec) {
    const id = currentDataset, before = generation, request = ++queryRequest; if (!id || !spec) return;
    const value = await action(() => api().query_dataset(id, spec)); if (!value || before !== generation || request !== queryRequest || currentDataset !== id) return;
    result = value; lastSpec = structuredClone(spec); resultDataset = id;
    const root = $("dataset-output"); root.replaceChildren();
    const stats = ["name", "numeric_count", "missing_count", "nonnumeric_count", "sum", "mean", "median", "min", "max", "q1", "q3", "population_stddev"];
    if(value.operation==="pipeline"){
      root.append(table(["Step","Input rows","Output rows","Columns","Invalid arithmetic"],value.steps.map(step=>[step.op,step.input_rows,step.output_rows,step.output_columns,step.invalid_derived_values])));
      root.append(el("p","caption","Source SHA-256 "+value.source_sha256+" · Derived SHA-256 "+value.derived_sha256));
      root.append(el("pre","evidence-json",JSON.stringify(value.analysis,null,2)));
    } else if (value.operation === "rows") root.append(table(value.columns, value.rows));
    else if (value.operation === "profile") root.append(table(stats, value.columns.map(row => stats.map(key => row[key]))));
    else if (value.operation === "quality") {
      const keys = ["name", "missing_count", "distinct_present_count", "duplicate_present_count", "numeric_count", "nonnumeric_count", "mixed_numeric_text", "whitespace_count", "unique_complete_key"];
      root.append(el("p", "note", `${value.duplicate_rows} duplicate rows across the selected columns.`), table(keys, value.columns.map(row => keys.map(key => row[key]))));
    }
    else if (value.operation === "aggregate") for (const group of value.groups) { root.append(el("h4", "", Object.entries(group.key).map(([key, val]) => key + ": " + val).join(" · ") || "All rows"), table(stats, group.columns.map(row => stats.map(key => row[key])))); }
    else if (value.operation === "histogram") root.append(table(["From", "To", "Count", "Upper included"], value.bins.map(row => [row.lower, row.upper, row.count, String(row.upper_inclusive)])));
    else if (value.operation === "frequency") root.append(table(["Value", "Count", "Fraction of present"], value.values.map(row => [row.value, row.count, row.fraction_of_present])));
    else if (value.operation === "outliers") {
      root.append(table(["Column","Numeric values","Q1","Q3","Lower fence","Upper fence","Flagged","Status"], [[value.column,value.numeric_count,value.q1,value.q3,value.lower_fence,value.upper_fence,value.outlier_count,value.status]]),
        table(["Filtered row","Value","Direction"],value.outliers.map(row=>[row.row_number,row.value,row.direction])));
    } else if (value.operation === "forecast") {
      root.append(table(["X","Y","Paired rows","Excluded","Step","R-squared","Status"], [[value.x,value.y,value.paired_rows,value.excluded_rows,value.step,value.r_squared,value.fit_status]]),
        table(["Step","Future X","Projected Y"],value.forecast.map(row=>[row.step,row.x,row.projected_y])));
    }
    else if (value.operation === "regression") root.append(table(["X", "Y", "Paired rows", "Excluded", "Slope", "Intercept", "R-squared", "Status"], [[value.x, value.y, value.paired_rows, value.excluded_rows, value.slope, value.intercept, value.r_squared, value.fit_status]]));
    else root.append(table(["Left", "Right", "Paired rows", "Pearson correlation"], value.pairs.map(row => [row.left, row.right, row.paired_rows, row.correlation])));
    $("dataset-coverage").textContent = `${value.matched_rows.toLocaleString()} of ${value.total_rows.toLocaleString()} rows match. ${value.coverage} ${value.note || ""} Source ${value.dataset.sha256.slice(0, 12)}. ${value.dataset.note}`;
    $("dataset-next").hidden = value.next_offset === null || value.next_offset === undefined; $("dataset-export").disabled = false;
  }
  dataOpen.onclick = () => { dataDialog.showModal(); paint(); };
  $("dataset-choose").onclick = async () => { const row = await action(() => api().choose_dataset($("dataset-sheet").value.trim())); if (row?.id) { selected.add(row.id); currentDataset = row.id; datasetKey = ""; paint(); columnsChanged(); await runQuery(querySpec()); } };
  $("dataset-current").onchange = columnsChanged;
  for (const id of ["dataset-operation", "dataset-columns", "dataset-group", "dataset-filter-column", "dataset-filter-op", "dataset-sort-column", "dataset-sort-direction", "dataset-sort-type"]) $(id).addEventListener("change", clearResult);
  $("dataset-filter-value").addEventListener("input", clearResult);
  $("dataset-horizon").addEventListener("input",clearResult);
  $("dataset-recipe").addEventListener("input",clearResult);
  $("dataset-operation").addEventListener("change",()=>{$("dataset-horizon-label").hidden=$("dataset-operation").value!=="forecast";$("dataset-recipe-label").hidden=$("dataset-operation").value!=="pipeline";});
  $("dataset-query").onclick = () => runQuery(querySpec());
  $("dataset-next").onclick = () => {if(result?.next_offset==null||!lastSpec)return;runQuery(lastSpec.operation==="pipeline"?{...lastSpec,query:{...lastSpec.query,offset:result.next_offset}}:{...lastSpec,offset:result.next_offset});};
  $("dataset-export").onclick = () => resultDataset && lastSpec && action(() => api().export_dataset_result(resultDataset, lastSpec));

  const videoDialog = makeDialog("video-review-dialog", "Review selected video frames", `
    <p class="note">Select a local MP4, MOV or M4V up to 256 MiB and ten minutes. Review sampled still frames before attaching. Audio and events between frames are excluded.</p>
    <div class="field-grid"><label>Frames<select id="video-frame-count"><option>4</option><option>3</option><option>2</option><option>1</option></select></label><label>Start (seconds)<input id="video-start" type="number" min="0" value="0"></label><label>End (optional)<input id="video-end" type="number" min="0" placeholder="End of clip"></label></div>
    <button id="video-choose" class="primary">Choose video and sample frames</button><p id="video-review-info" class="note" role="status"></p><div id="video-review-frames" class="video-frame-grid"></div><button id="video-attach" disabled>Attach checked frames</button>`);
  const videoOpen = el("button", "", "Video frames"); videoOpen.id = "video-review-open"; document.querySelector(".workspace-nav").append(videoOpen);
  let video = null, videoRequest = 0;
  function clearVideo() {
    video = null; $("video-review-frames").replaceChildren(); $("video-review-info").textContent = ""; $("video-attach").disabled = true;
  }
  function discardVideo(id) {
    // Discard only this exact review. A delayed close must never erase a newer
    // selection that has already completed in the native bridge.
    if (id && state.connected) api().discard_video_review(id).catch(() => {});
  }
  videoOpen.onclick = () => videoDialog.showModal();
  $("video-choose").onclick = async () => {
    const before = generation, request = ++videoRequest, prior = video?.id;
    clearVideo(); discardVideo(prior);
    const value = await action(() => api().choose_video(Number($("video-frame-count").value), Number($("video-start").value), $("video-end").value ? Number($("video-end").value) : null));
    if (!value?.id) return;
    if (before !== generation || request !== videoRequest || !videoDialog.open) { discardVideo(value.id); return; }
    video = value; const root = $("video-review-frames"); root.replaceChildren();
    for (const [i, frame] of value.frames.entries()) { const label = el("label"), check = el("input"), img = el("img"); check.type = "checkbox"; check.checked = true; check.value = String(i); img.src = frame.image_url; img.alt = "Frame at " + frame.time.toFixed(3) + " seconds"; label.append(check, el("span", "", " " + frame.time.toFixed(3) + " seconds"), img); root.append(label); }
    $("video-review-info").textContent = `${value.name} · ${value.duration.toFixed(2)} seconds · SHA-256 ${value.sha256.slice(0, 12)}. ${value.note}`; $("video-attach").disabled = false;
  };
  $("video-attach").onclick = async () => {
    if (!video) return;
    const id = video.id, before = generation, request = videoRequest;
    const indices = [...$("video-review-frames").querySelectorAll("input:checked")].map(input => Number(input.value));
    const value = await action(() => api().attach_video_frames(id, indices));
    if (value && before === generation && request === videoRequest && video?.id === id) { clearVideo(); videoDialog.close(); $("input").focus(); }
  };
  videoDialog.addEventListener("close", () => { videoRequest++; const id = video?.id; clearVideo(); discardVideo(id); });
  let identity = null;
  function paint() {
    const who = state.connected ? (capabilities().account_scope || state.email) : null;
    if (who !== identity) {
      identity = who; generation++; selected.clear(); currentDataset = ""; datasetKey = ""; clearResult();
      videoRequest++; clearVideo();
      $("quick-text").value = ""; $("quick-status").textContent = ""; $("dataset-filter-value").value = ""; $("dataset-sheet").value = ""; $("dataset-recipe").value="";
      for (const node of [palette, quick, dataDialog, videoDialog]) if (node.open) node.close();
    }
    const rows = capabilities().datasets || [], key = JSON.stringify([rows, [...selected]]), busy = localBusy || state.busy || !state.connected;
    const ids = new Set(rows.map(row => row.id)); for (const id of selected) if (!ids.has(id)) selected.delete(id);
    if (datasetKey !== key) {
      datasetKey = key; $("dataset-list").replaceChildren(); $("dataset-turn-list").replaceChildren(); $("dataset-current").replaceChildren();
      for (const row of rows) {
        const option = el("option", "", row.name + (row.sheet ? " · " + row.sheet : "")); option.value = row.id; $("dataset-current").append(option);
        const line = el("div", "section-row"), close = el("button", "", "Close"); line.append(el("span", "grow dataset-name", `${row.name} · ${row.row_count.toLocaleString()} rows · ${row.columns.length} columns`), close);
        close.onclick = async () => { if (await action(() => api().close_dataset(row.id))) { selected.delete(row.id); datasetKey = ""; paint(); } }; $("dataset-list").append(line);
        const label = el("label", "check-label"), input = el("input"); input.type = "checkbox"; input.checked = selected.has(row.id); input.onchange = () => { if (input.checked) selected.add(row.id); else selected.delete(row.id); }; label.append(input, el("span", "dataset-name", row.name)); $("dataset-turn-list").append(label);
      }
      if (!rows.length) { $("dataset-list").append(el("p", "caption", "No dataset is open. Snapshots are cleared on sign-out or quit.")); $("dataset-turn-list").append(el("p", "caption", "Open a dataset in Data analysis.")); }
      $("dataset-current").value = ids.has(currentDataset) ? currentDataset : rows[0]?.id || "";
      if ($("dataset-current").value !== currentDataset) columnsChanged();
    }
    for (const id of ["dataset-open", "dataset-choose", "dataset-query", "dataset-next", "dataset-export", "video-review-open", "video-choose"]) $(id).disabled = busy || (["dataset-query", "dataset-next"].includes(id) && !currentDataset) || (id === "dataset-export" && !resultDataset);
    $("video-attach").disabled = busy || !video;
    $("quick-send").disabled = localBusy || !state.connected || !state.models?.length;
    const shortcut = capabilities().quick_access || {};
    $("quick-access-toggle").disabled = busy || !shortcut.available;
    $("quick-access-toggle").textContent = shortcut.enabled ? "Disable Option-Space" : "Enable Option-Space";
    $("quick-access-status").textContent = shortcut.enabled ? "Option-Space is active for this session." : "Command-K is available inside APRIL.";
  }
  document.addEventListener("april:state", paint); paint();
})();

/* Exact-key joins share only the bounded query result with a selected model. */
(() => {
  "use strict";
  const section = el("details", "section-card"); section.id = "dataset-join-panel";
  section.innerHTML = `<summary>Join two open datasets</summary>
    <p class="caption">Match exact text identifiers across two snapshots. Empty keys never match. Review duplicate keys with Data quality first. All joined rows feed the calculation; results are paginated.</p>
    <div class="field-grid"><label>Left dataset<select id="dataset-join-left"></select></label><label>Left key<select id="dataset-join-left-key"></select></label><label>Right dataset<select id="dataset-join-right"></select></label><label>Right key<select id="dataset-join-right-key"></select></label>
    <label>Rows to keep<select id="dataset-join-how"><option value="left">All left rows</option><option value="inner">Matching rows</option><option value="full">All rows on either side</option></select></label><label>Expected key relationship<select id="dataset-join-relationship"><option value="many_to_one">Many left to one right</option><option value="one_to_one">One left to one right</option><option value="one_to_many">One left to many right</option><option value="many_to_many">Many to many (may multiply rows)</option></select></label>
    <label>Analysis<select id="dataset-join-operation"><option value="rows">Browse joined rows</option><option value="profile">Column statistics</option><option value="quality">Data quality</option><option value="aggregate">Grouped statistics</option></select></label><label>Value column<select id="dataset-join-value"><option value="">All columns</option></select></label><label>Group column<select id="dataset-join-group"><option value="">All rows</option></select></label></div>
    <div class="section-row"><button id="dataset-join-run" class="primary">Join and analyze</button><button id="dataset-join-next" hidden>Next joined page</button><button id="dataset-join-export" disabled>Save joined result as JSON</button></div>
    <p id="dataset-join-status" class="note" role="status"></p><div id="dataset-join-output" class="dataset-output"></div>`;
  $("dataset-dialog").querySelector(".dialog-body").append(section);
  let scope = "", rowsKey = "", epoch = 0, receipt = null;
  function reset() {
    epoch++; receipt = null; $("dataset-join-output").replaceChildren(); $("dataset-join-status").textContent = "";
    $("dataset-join-next").hidden = true; $("dataset-join-export").disabled = true;
  }
  function fill(input, options, empty = null) {
    const prior = input.value; input.replaceChildren();
    if (empty !== null) { const option = el("option", "", empty); option.value = ""; input.append(option); }
    for (const [value, text] of options) { const option = el("option", "", text); option.value = value; input.append(option); }
    if ([...input.options].some(option => option.value === prior)) input.value = prior;
  }
  function keysChanged() {
    reset(); const rows = capabilities().datasets || [], combined = [];
    for (const side of ["left", "right"]) {
      const row = rows.find(value => value.id === $("dataset-join-" + side).value);
      fill($("dataset-join-" + side + "-key"), (row?.columns || []).map(name => [name, name]));
      combined.push(...(row?.columns || []).map(name => [side + "." + name, side + "." + name]));
    }
    fill($("dataset-join-value"), combined, "All columns"); fill($("dataset-join-group"), combined, "All rows");
  }
  function spec(offset = 0) {
    return {left_on: [$("dataset-join-left-key").value], right_on: [$("dataset-join-right-key").value], how: $("dataset-join-how").value,
      relationship: $("dataset-join-relationship").value, query: {operation: $("dataset-join-operation").value,
        columns: $("dataset-join-value").value ? [$("dataset-join-value").value] : [],
        group_by: $("dataset-join-group").value ? [$("dataset-join-group").value] : [], offset, limit: 100}};
  }
  function table(headers, rows) {
    const node = el("table"), head = el("tr"); for (const name of headers) head.append(el("th", "", name)); node.append(head);
    for (const row of rows) { const line = el("tr"); for (const value of row) line.append(el("td", "", value === undefined || value === null ? "—" : String(value))); node.append(line); }
    return node;
  }
  async function run(query) {
    const left = $("dataset-join-left").value, right = $("dataset-join-right").value, before = ++epoch;
    receipt = null; $("dataset-join-export").disabled = true; $("dataset-join-next").hidden = true;
    const value = await action(() => api().query_dataset_join(left, right, query));
    if (!value || before !== epoch || left !== $("dataset-join-left").value || right !== $("dataset-join-right").value) return;
    receipt = {left, right, spec: structuredClone(query), value};
    const root = $("dataset-join-output"); root.replaceChildren();
    if (value.operation === "rows") root.append(table(value.columns, value.rows));
    else if (["quality", "profile"].includes(value.operation)) {
      const fields = value.operation === "quality" ? ["name", "missing_count", "distinct_present_count", "duplicate_present_count", "mixed_numeric_text", "unique_complete_key"] : ["name", "numeric_count", "missing_count", "sum", "mean", "min", "max"];
      root.append(table(fields, value.columns.map(column => fields.map(key => column[key]))));
    } else root.append(el("pre", "", JSON.stringify(value.groups, null, 2)));
    const join = value.join;
    $("dataset-join-status").textContent = `${join.output_rows.toLocaleString()} joined rows · ${join.matched_pairs.toLocaleString()} matching pairs · ${join.unmatched_left_rows.toLocaleString()} unmatched left · ${join.unmatched_right_rows.toLocaleString()} unmatched right. ${value.coverage} ${join.note} Sources ${join.left.sha256.slice(0, 12)} and ${join.right.sha256.slice(0, 12)}.`;
    $("dataset-join-next").hidden = value.next_offset === null || value.next_offset === undefined;
    $("dataset-join-export").disabled = false;
  }
  for (const side of ["left", "right"]) $("dataset-join-" + side).onchange = keysChanged;
  for (const name of ["left-key", "right-key", "how", "relationship", "operation", "value", "group"]) $("dataset-join-" + name).onchange = reset;
  $("dataset-join-run").onclick = () => run(spec());
  $("dataset-join-next").onclick = () => { if (receipt?.value.next_offset !== undefined && receipt?.value.next_offset !== null) run({...receipt.spec, query: {...receipt.spec.query, offset: receipt.value.next_offset}}); };
  $("dataset-join-export").onclick = () => { if (receipt) { const saved = receipt; action(() => api().export_dataset_join_result(saved.left, saved.right, saved.spec)); } };
  function paint() {
    const who = state.connected ? (capabilities().account_scope || state.email) : "", rows = capabilities().datasets || [];
    if (who !== scope) { scope = who; rowsKey = ""; reset(); section.open = false; }
    const key = JSON.stringify(rows.map(row => [row.id, row.sha256, row.columns]));
    if (key !== rowsKey) {
      const previousRight = $("dataset-join-right").value; rowsKey = key;
      const options = rows.map(row => [row.id, row.name + (row.sheet ? " · " + row.sheet : "")]);
      fill($("dataset-join-left"), options); fill($("dataset-join-right"), options);
      if (!rows.some(row => row.id === previousRight) && rows.length > 1) $("dataset-join-right").value = rows[1].id;
      keysChanged();
    }
    const busy = localBusy || state.busy || !state.connected;
    $("dataset-join-run").disabled = busy || !rows.length;
    $("dataset-join-next").disabled = busy || !receipt;
    $("dataset-join-export").disabled = busy || !receipt;
  }
  document.addEventListener("april:state", paint); paint();
})();
