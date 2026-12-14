/* Trusted controls for separately reviewed Python in a local container. */
(() => {
  "use strict";
  const style = el("style");
  style.textContent = `#analytics-dialog{width:min(1000px,94vw)}#analytics-code{width:100%;min-height:220px;font-family:ui-monospace,monospace;font-size:13px;tab-size:4;resize:vertical}.analytics-result{white-space:pre-wrap;overflow-wrap:anywhere;max-height:320px;overflow:auto;padding:12px;border:1px solid var(--line);border-radius:8px}.analytics-data{display:flex;flex-direction:column;gap:7px;max-height:150px;overflow:auto}.analytics-artifact{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:8px 0}.analytics-artifact span{flex:1;overflow-wrap:anywhere}.analytics-chart{max-width:100%;max-height:600px;object-fit:contain;background:white;border-radius:8px}.analytics-toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.analytics-toolbar label{display:flex;gap:6px;align-items:center}`;
  document.head.append(style);
  const panel = el("dialog", "workspace-dialog"); panel.id = "analytics-dialog";
  const heading = el("div", "dialog-head"), dismiss = el("button", "", "Close panel");
  dismiss.onclick = () => panel.close(); heading.append(el("h2", "", "Python analysis"), dismiss);
  const body = el("div", "dialog-body");
  body.innerHTML = `<p class="note">Run reviewed Python with pandas, NumPy, matplotlib and SciPy in a local container. Variables stay available across cells for this conversation. Select datasets below before starting. Every cell has a separate native review.</p>
    <p id="analytics-support" class="caption" role="status"></p>
    <div class="analytics-toolbar"><button id="quick-analysis">Summarize columns</button><button id="prepare-python">Build Python environment</button><button id="analytics-open-data">Open a dataset</button><button id="analytics-start" class="primary">Start Python session</button><button id="analytics-stop" disabled>Stop session</button></div>
    <div id="analytics-datasets" class="analytics-data"></div>
    <p id="analytics-session" class="caption"></p>
    <label class="stack-field">Python cell<textarea id="analytics-code" maxlength="16000" spellcheck="false" aria-label="Python cell"></textarea></label>
    <p class="caption">Selected snapshots are in <code>datasets[dataset_id]</code>; <code>df</code> is a copy of the first. Values initially remain strings. Use <code>pd.to_numeric</code> as needed, <code>print()</code> for text, and <code>OUTPUT_DIR</code> for exported files. Matplotlib figures are saved automatically.</p>
    <div class="analytics-toolbar"><button id="analytics-run" class="primary" disabled>Review and run cell</button><button id="analytics-receipts" disabled>Save code and receipts</button></div>
    <p id="analytics-result-status" class="caption" role="status"></p><pre id="analytics-result" class="analytics-result" hidden></pre>
    <div id="analytics-artifacts"></div><img id="analytics-chart" class="analytics-chart" alt="Python analysis chart" hidden>
    <p class="caption">1 GiB memory · two CPUs · 45 seconds per cell · 24 cells · 15 minutes per session. No network or host files. Export artifacts before stopping or expiry. A timeout or uncertain interruption ends the session.</p>`;
  panel.append(heading, body); document.body.append(panel);
  const open = el("button", "", "Python analysis"); open.id = "analytics-open";
  document.querySelector(".workspace-nav").append(open);
  const turnSection = el("section", "section-card");
  turnSection.innerHTML = '<label><input id="analytics-use-turn" type="checkbox"> Use this conversation’s Python session for the next message</label><p id="analytics-turn-note" class="caption">Start a session in Python analysis first. The model can propose cells; you review each exact source in a native dialog.</p>';
  $("turn-options-dialog").querySelector(".dialog-body").append(turnSection);
  let selection = new Set(), contextKey = "", artifactKey = "", receiptKey = "", previewRequest = 0;
  const currentSession = () => {
    const session = capabilities().analytics?.session;
    return session && session.chat_id === current ? session : null;
  };
  window.aprilAnalyticsSession = () => {
    const session = currentSession();
    return $("analytics-use-turn").checked && session?.active ? session.session_id : "";
  };
  window.aprilResetAnalytics = () => { $("analytics-use-turn").checked = false; };
  function resetPreview() { previewRequest++; $("analytics-chart").hidden = true; $("analytics-chart").removeAttribute("src"); }
  panel.addEventListener("close", resetPreview);
  $("analytics-use-turn").addEventListener("change", paintTurnOptions);
  function paint() {
    const account = state.connected ? capabilities().account_scope || state.email : "";
    const nextKey = JSON.stringify([account, current]);
    if (nextKey !== contextKey) {
      contextKey = nextKey; selection = new Set(); artifactKey = receiptKey = "";
      $("analytics-use-turn").checked = false; $("analytics-code").value = "print('Python is ready')\n";
      $("analytics-result").textContent = ""; $("analytics-result").hidden = true;
      $("analytics-result-status").textContent = ""; resetPreview();
    }
    const support = capabilities().analytics || {}, session = currentSession(), active = !!session?.active;
    const busy = localBusy || state.busy;
    open.disabled = !state.connected;
    $("analytics-support").textContent = support.reason || "Local Python runtime status is unavailable.";
    $("analytics-start").disabled = !state.connected || !current || !support.available || busy;
    $("analytics-start").textContent = session ? "Start fresh Python session" : "Start Python session";
    $("analytics-run").disabled = !active || busy || session.cells >= session.max_cells;
    $("analytics-stop").disabled = !session;
    $("analytics-receipts").disabled = !session?.cells || busy;
    $("analytics-open-data").disabled = !state.connected || busy;
    $("analytics-use-turn").disabled = !active || busy;
    if (!active) $("analytics-use-turn").checked = false;
    $("analytics-turn-note").textContent = active ? "The selected session and its imported snapshots can be used for the next message. Every proposed cell still needs your native approval." : "Start a Python session in this conversation first. The model can propose cells; you review each exact source in a native dialog.";
    const datasets = capabilities().datasets || [], validIDs = new Set(datasets.map(item => item.id));
    selection = new Set([...selection].filter(id => validIDs.has(id)));
    const choices = $("analytics-datasets"); choices.replaceChildren();
    for (const dataset of datasets) {
      const label = el("label"), input = el("input"); input.type = "checkbox"; input.checked = selection.has(dataset.id); input.disabled = busy;
      input.onchange = () => input.checked ? selection.add(dataset.id) : selection.delete(dataset.id);
      label.append(input, document.createTextNode(" " + dataset.name + " · " + dataset.row_count + " rows")); choices.append(label);
    }
    if (!datasets.length) choices.append(el("p", "caption", "No datasets are open. A Python session can also start without data."));
    $("analytics-session").textContent = session ? (active ? "Active" : "Ended") + " · " + session.cells + "/" + session.max_cells + " cells · " + session.remaining_seconds + " seconds remaining. Imported: " + (session.datasets.map(item => item.name + " [" + item.id + "]").join(", ") || "none") : !current ? "Open a conversation before starting Python analysis." : "No Python session belongs to this conversation.";
    const receipt = session?.last_receipt, nextReceipt = session ? session.session_id + ":" + session.cells : "";
    if (receiptKey !== nextReceipt) {
      receiptKey = nextReceipt;
      $("analytics-result-status").textContent = receipt ? "Cell " + receipt.cell + " · " + receipt.status + " · " + receipt.elapsed_seconds + "s · SHA-256 " + receipt.code_sha256.slice(0, 16) + (receipt.stdout_truncated || receipt.stderr_truncated ? " · output truncated" : "") + (receipt.artifacts_truncated ? " · some artifacts exceeded limits" : "") : "";
      $("analytics-result").textContent = receipt ? [receipt.stdout, receipt.stderr && "Standard error:\n" + receipt.stderr, receipt.error].filter(Boolean).join("\n") || "Cell completed without text output." : "";
      $("analytics-result").hidden = !receipt;
    }
    const nextArtifacts = JSON.stringify([session?.session_id, active, session?.artifacts || []]);
    if (artifactKey !== nextArtifacts) {
      artifactKey = nextArtifacts; resetPreview();
      const list = $("analytics-artifacts"); list.replaceChildren();
      for (const artifact of session?.artifacts || []) {
        const row = el("div", "analytics-artifact"), save = el("button", "", "Save file");
        row.append(el("span", "", artifact.name + " · " + artifact.bytes.toLocaleString() + " bytes · " + artifact.sha256.slice(0, 12)));
        save.disabled = !active;
        save.onclick = () => action(() => api().export_analytics_artifact(current, session.session_id, artifact.artifact_id));
        if (/\.(png|jpe?g|webp)$/i.test(artifact.name)) {
          const view = el("button", "", "View chart"); view.disabled = !active;
          view.onclick = async () => {
            const before = contextKey, request = ++previewRequest;
            const result = await action(() => api().analytics_artifact_preview(current, session.session_id, artifact.artifact_id));
            if (result && panel.open && before === contextKey && request === previewRequest && currentSession()?.session_id === session.session_id) {
              $("analytics-chart").src = result.data_url; $("analytics-chart").alt = result.name; $("analytics-chart").hidden = false;
            }
          };
          row.append(view);
        }
        row.append(save); list.append(row);
      }
    }
  }
  open.onclick = () => { paint(); panel.showModal(); };
  window.aprilAnalysisSelection=()=>[...selection];
  $("analytics-open-data").onclick = async () => {
    const before = contextKey, chat = current;
    const row = await action(() => api().choose_dataset(""));
    if (row?.id && before === contextKey && chat === current) { selection.add(row.id); paint(); }
  };
  $("analytics-start").onclick = async () => {
    const chat = current, before = contextKey;
    const result = await action(() => api().start_analytics(chat, [...selection]));
    if (result && before === contextKey && chat === current) paint();
  };
  $("analytics-run").onclick = async () => {
    const session = currentSession(); if (!session?.active) return;
    await action(() => api().run_analytics(current, session.session_id, $("analytics-code").value));
    paint();
  };
  $("analytics-stop").onclick = async () => {
    const session = currentSession(); if (!session) return;
    const before = contextKey;
    try {
      const result = await api().close_analytics(current, session.session_id);
      if (before === contextKey && result?.error) $("analytics-result-status").textContent = result.error;
    } finally { await refreshState(); paint(); }
  };
  $("analytics-receipts").onclick = () => {
    const session = currentSession();
    if (session) action(() => api().export_analytics_receipts(current, session.session_id));
  };
  const previousDecorate = window.aprilDecorateResponse;
  window.aprilDecorateResponse = (root, message) => {
    if (previousDecorate) previousDecorate(root, message);
    if (message.role !== "assistant" || message.status !== "complete") return;
    let index = 0;
    for (const code of root.querySelectorAll("pre code")) {
      if (![...code.classList].some(value => /^language-(python|python3|py)$/.test(value))) continue;
      const block = index++, head = code.closest(".code-shell")?.querySelector(".code-head");
      if (!head || head.querySelector(".analytics-code-button")) continue;
      const button = el("button", "analytics-code-button", "Review in Python");
      button.onclick = async () => {
        const chat = current, before = contextKey;
        const value = await action(() => api().analytics_code(chat, message.id, block));
        if (!value || chat !== current || before !== contextKey) return;
        $("analytics-code").value = value.code; paint(); panel.showModal();
      };
      head.append(button);
    }
  };
  document.addEventListener("april:state", paint);
})();
