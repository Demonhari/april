"use strict";

// The proposal reviewer never executes user or model-generated content.
// All rendered code, diff lines, and plans use textContent, never innerHTML.
(function (root) {
  const tabs = ["Overview", "Architecture", "API contract", "Changed files", "Verification"];
  const fileModes = ["Diff", "Proposed", "Original"];

  function el(tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined && text !== null) item.textContent = String(text);
    if (className) item.className = className;
    return item;
  }

  function action(label, callback, className) {
    const control = el("button", label, className || "dev-r-button");
    control.type = "button";
    control.addEventListener("click", async () => {
      control.disabled = true;
      try { await callback(); }
      catch (error) { window.alert(String(error.message || error)); }
      finally { control.disabled = false; }
    });
    return control;
  }

  function classifyDiffLine(line) {
    if (line.startsWith("@@")) return "hunk";
    if (line.startsWith("+++") || line.startsWith("---")) return "meta";
    if (line.startsWith("+")) return "added";
    if (line.startsWith("-")) return "removed";
    return "context";
  }

  function excerpt(value, limit) {
    const text = String(value || "").trim();
    return text.length > limit ? text.slice(0, limit - 1) + "…" : text;
  }

  function statusTitle(status) {
    return ({
      review: "Proposal ready for review",
      pending_approval: "Awaiting source approval",
      running: "Agents are preparing a proposal",
      failed: "Development task failed",
      cancelled: "Task cancelled"
    })[status] || "Development task";
  }

  function note(text, cls) {
    return el("p", text || "Not supplied.", cls || "dev-r-prose");
  }

  function tag(text, tone) {
    return el("span", text, "dev-r-badge dev-r-badge-" + tone);
  }

  function section(title, content, subtitle) {
    const card = el("section", undefined, "dev-r-section");
    card.append(el("h3", title, "dev-r-section-title"));
    if (subtitle) card.append(note(subtitle, "dev-r-muted"));
    card.append(typeof content === "string" ? note(content) : content);
    return card;
  }

  async function copyText(text) {
    if (!navigator.clipboard || !navigator.clipboard.writeText) {
      throw new Error("Clipboard access is unavailable in this window.");
    }
    await navigator.clipboard.writeText(String(text));
  }

  function codePane(code, mode) {
    const pane = el("div", undefined, "dev-r-code");
    const rows = String(code || "").split("\n");
    if (rows[rows.length - 1] === "") rows.pop();
    let oldNo = 0;
    let newNo = 0;
    const limit = 1400;
    for (let i = 0; i < Math.min(rows.length, limit); i++) {
      const line = rows[i];
      const kind = mode === "Diff" ? classifyDiffLine(line) : "context";
      const hunk = mode === "Diff" ? line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/) : null;
      if (hunk) {
        oldNo = Number(hunk[1]);
        newNo = Number(hunk[2]);
      }
      let before = "";
      let after = "";
      if (mode === "Diff") {
        if (kind === "context") {
          before = String(oldNo++);
          after = String(newNo++);
        } else if (kind === "added") after = String(newNo++);
        else if (kind === "removed") before = String(oldNo++);
      } else after = String(i + 1);
      const row = el("div", undefined, "dev-r-line dev-r-" + kind);
      row.append(el("span", before, "dev-r-ln"));
      row.append(el("span", after, "dev-r-ln"));
      row.append(el("span", line || " ", "dev-r-source"));
      pane.append(row);
    }
    if (!rows.length) pane.append(note("No content for this view.", "dev-r-muted"));
    if (rows.length > limit) {
      pane.append(note("First " + limit + " lines shown. Copy this view for all " +
        rows.length + " lines.", "dev-r-muted"));
    }
    return pane;
  }

  function timeline(events) {
    const list = el("ol", undefined, "dev-r-timeline");
    for (const event of (Array.isArray(events) ? events : [])) {
      const row = el("li");
      let at = "Unknown time";
      if (Number.isFinite(Number(event.at))) {
        const date = new Date(Number(event.at) * 1000);
        if (!Number.isNaN(date.getTime())) at = date.toLocaleString();
      }
      row.append(el("span", at, "dev-r-muted"));
      row.append(el("strong", "  " + String(event.event || "Event")));
      row.append(note(event.detail || "", "dev-r-event-detail"));
      list.append(row);
    }
    if (!list.childNodes.length) list.append(el("li", "No events recorded."));
    return list;
  }

  function overview(data, task) {
    const box = el("div", undefined, "dev-r-stack");
    const cols = el("div", undefined, "dev-r-duo");
    cols.append(section("Codex · Backend", data.agent_summaries.Codex, "Backend proposal"));
    cols.append(section("Claude · Frontend", data.agent_summaries.Claude, "Frontend proposal"));
    box.append(cols);
    box.append(section("Claude · Integration review", data.review.review));
    box.append(section("Agent timeline", timeline(task.events)));
    return box;
  }

  function architecture(data) {
    const box = el("div", undefined, "dev-r-stack");
    box.append(section("Architecture and approach", data.plan.plan));
    const duo = el("div", undefined, "dev-r-duo");
    duo.append(section("Claude frontend brief", data.plan.frontend_task));
    duo.append(section("Codex backend brief", data.plan.backend_task));
    box.append(duo);
    return box;
  }

  function contract(data) {
    const box = el("div", undefined, "dev-r-stack");
    box.append(section("Shared API contract", data.plan.api_contract,
      "Proposed specification; integration has not been executed."));
    box.append(note("Check endpoint names, payloads, validation and errors " +
      "against the generated code before integration.", "dev-r-warning"));
    return box;
  }

  function verification(data, task, api, onDecision) {
    const box = el("div", undefined, "dev-r-stack");
    const grid = el("div", undefined, "dev-r-evidence");
    for (const [name, value] of [
      ["Tests executed", "No"],
      ["Original Git repository modified", "No"],
      ["Git commit or push", "Not performed"],
      ["Deployment", "Not performed"],
      ["Unreadable artifacts", String(data.evidence.missing_artifacts)]
    ]) {
      const row = el("div", undefined, "dev-r-evidence-row");
      row.append(el("span", name), el("strong", value));
      grid.append(row);
    }
    box.append(section("Verification evidence", grid));
    box.append(section("Suggested manual tests", data.review.test_instructions));
    box.append(note("This is an untested proposal. APRIL has not applied, " +
      "executed or validated the generated code.", "dev-r-warning"));

    const editor = el("div", undefined, "dev-r-review-editor");
    const prior = data.decision || {decision: "unreviewed", notes: ""};
    const status = note("Current decision: " + prior.decision, "dev-r-muted");
    const label = el("label", "Review notes (stored privately on this Mac)");
    const textarea = el("textarea", undefined, "dev-r-review-notes");
    textarea.rows = 4;
    textarea.maxLength = 3000;
    textarea.value = prior.notes || "";
    label.append(textarea);
    editor.append(status, label);
    const controls = el("div", undefined, "dev-r-review-controls");
    for (const [value, text] of [
      ["reviewed", "Mark as inspected"],
      ["needs_changes", "Needs changes"],
      ["rejected", "Reject proposal"]
    ]) {
      controls.append(action(text, async () => {
        const response = await api(
          "POST", "/developer/tasks/" + encodeURIComponent(task.id) + "/review-feedback",
          {decision: value, notes: textarea.value}
        );
        data.decision = response;
        status.textContent = "Current decision: " + response.decision + " (saved)";
        onDecision(response.decision);
      }));
    }
    editor.append(controls);
    editor.append(note(
      "These buttons save review notes only. They cannot start another model call, " +
      "apply source changes, commit, push, or deploy.",
      "dev-r-muted"
    ));
    box.append(section("Your review decision", editor));

    const location = section("Private artifact folder", data.artifact_directory,
      "Source proposals and patch are stored locally, separately from your original repository.");
    location.append(action("Copy folder path", () => copyText(data.artifact_directory)));
    box.append(location);
    return box;
  }

  function changes(data, task, api) {
    const layout = el("div", undefined, "dev-r-files");
    const list = el("div", undefined, "dev-r-file-list");
    const viewer = el("div", undefined, "dev-r-file-viewer");
    const toolbar = el("div", undefined, "dev-r-file-toolbar");
    const content = el("div", undefined, "dev-r-file-content");
    viewer.append(toolbar, content);
    layout.append(list, viewer);
    const cache = new Map();
    let current = null;
    let mode = "Diff";
    let serial = 0;

    async function selectFile(meta) {
      current = meta.path;
      const generation = ++serial;
      list.querySelectorAll("button").forEach(button => {
        button.classList.toggle("active", button.dataset.path === current);
        button.setAttribute("aria-pressed", button.dataset.path === current ? "true" : "false");
      });
      toolbar.replaceChildren(el("strong", meta.path));
      content.replaceChildren(note("Loading source diff...", "dev-r-muted"));
      if (!meta.available) {
        content.replaceChildren(note("This artifact is unavailable; no code was loaded.", "dev-r-warning"));
        return;
      }
      let file = cache.get(current);
      if (!file) {
        try {
          file = await api("GET", "/developer/tasks/" + encodeURIComponent(task.id) +
            "/review?file=" + encodeURIComponent(current));
          cache.set(current, file);
        } catch (error) {
          if (generation === serial) content.replaceChildren(
            note("Unable to load the proposed file: " + String(error.message || error),
              "dev-r-warning"));
          return;
        }
      }
      if (generation !== serial) return;
      const toggles = el("div", undefined, "dev-r-file-modes");
      const frame = el("div");
      const actions = el("div", undefined, "dev-r-file-actions");
      actions.append(tag(meta.owner, "neutral"));
      actions.append(el("span", "+" + file.added + " / -" + file.removed, "dev-r-delta"));
      actions.append(action("Copy view", () => copyText(
        mode === "Diff" ? file.diff : mode === "Original" ? file.original : file.proposed
      )));
      function changeMode(value) {
        mode = value;
        toggles.querySelectorAll("button").forEach(button => {
          const selected = button.dataset.mode === mode;
          button.classList.toggle("active", selected);
          button.setAttribute("aria-selected", selected ? "true" : "false");
        });
        frame.replaceChildren(codePane(
          mode === "Diff" ? file.diff : mode === "Original" ? file.original : file.proposed,
          mode
        ));
      }
      for (const value of fileModes) {
        const toggle = action(value, () => changeMode(value), "dev-r-mode");
        toggle.dataset.mode = value;
        toggle.setAttribute("role", "tab");
        toggles.append(toggle);
      }
      toolbar.replaceChildren(el("strong", file.path), actions);
      content.replaceChildren(toggles, frame);
      changeMode(mode);
    }

    for (const meta of data.files) {
      const file = action(meta.path, () => selectFile(meta), "dev-r-file");
      file.dataset.path = meta.path;
      file.setAttribute("aria-pressed", "false");
      const detail = el("span", undefined, "dev-r-file-detail");
      detail.append(el("span", meta.owner));
      detail.append(el("span", meta.available ? "+" + meta.added + "  -" + meta.removed : "Unavailable"));
      file.append(detail);
      file.disabled = !meta.available;
      list.append(file);
    }
    const first = data.files.find(file => file.available);
    if (first) void selectFile(first);
    else content.append(note("No proposed source files could be loaded.", "dev-r-warning"));
    return layout;
  }

  async function mount(host, task, api) {
    host.replaceChildren(note("Opening developer review...", "dev-r-muted"));
    let data;
    try {
      data = await api("GET", "/developer/tasks/" + encodeURIComponent(task.id) + "/review");
    } catch (error) {
      host.replaceChildren(el("h3", "Review unavailable", "dev-r-section-title"),
        note(String(error.message || error), "dev-r-warning"));
      return;
    }
    const rootPanel = el("div", undefined, "dev-r-workbench");
    const head = el("header", undefined, "dev-r-header");
    const title = el("div");
    title.append(el("span", "APRIL · REVIEW " + task.id.slice(0, 8), "dev-r-eyebrow"));
    title.append(el("h2", statusTitle(task.state), "dev-r-title"));
    title.append(note(excerpt(data.brief, 550), "dev-r-description"));
    const badges = el("div", undefined, "dev-r-badges");
    const reviewerBadge = tag("Human review required", "attention");
    function showDecision(value) {
      const labels = {
        reviewed: "Inspected · not applied",
        needs_changes: "Changes requested",
        rejected: "Proposal rejected",
        unreviewed: "Human review required"
      };
      reviewerBadge.textContent = labels[value] || labels.unreviewed;
      reviewerBadge.className = "dev-r-badge dev-r-badge-" +
        (value === "unreviewed" ? "attention" : "neutral");
    }
    showDecision(data.decision ? data.decision.decision : "unreviewed");
    badges.append(reviewerBadge);
    badges.append(tag("Proposal only", "neutral"));
    head.append(title, badges);
    rootPanel.append(head);

    const metrics = el("div", undefined, "dev-r-metrics");
    for (const [label, value] of [
      ["Proposed files", data.metrics.proposed_files],
      ["Lines added", "+" + data.metrics.additions],
      ["Lines removed", "-" + data.metrics.deletions],
      ["Agent calls", data.metrics.provider_calls],
      ["Tests passed", "Not run"]
    ]) {
      const tile = el("div", undefined, "dev-r-metric");
      tile.append(el("small", label), el("strong", value));
      metrics.append(tile);
    }
    rootPanel.append(metrics);
    rootPanel.append(note(
      "Unverified code. The original repository remains unchanged. " +
      "APRIL has not run the proposed code, committed it or deployed it.",
      "dev-r-warning"
    ));

    const navigation = el("div", undefined, "dev-r-nav");
    navigation.setAttribute("role", "tablist");
    const body = el("div", undefined, "dev-r-body");
    rootPanel.append(navigation, body);
    function openTab(name) {
      navigation.querySelectorAll("button").forEach(btn => {
        const current = btn.dataset.tab === name;
        btn.classList.toggle("active", current);
        btn.setAttribute("aria-selected", current ? "true" : "false");
      });
      const child = name === "Overview" ? overview(data, task) :
        name === "Architecture" ? architecture(data) :
        name === "API contract" ? contract(data) :
        name === "Changed files" ? changes(data, task, api) :
          verification(data, task, api, showDecision);
      body.replaceChildren(child);
    }
    for (const name of tabs) {
      const button = action(name, () => openTab(name), "dev-r-tab");
      button.dataset.tab = name;
      button.setAttribute("role", "tab");
      navigation.append(button);
    }
    openTab("Changed files");
    rootPanel.append(note("Source: " + excerpt(data.scope.repository, 120) +
      "   ·   Patch SHA-256: " + excerpt(data.patch_sha256, 16), "dev-r-footnote"));
    host.replaceChildren(rootPanel);
  }

  const api = {mount, classifyDiffLine, excerpt, statusTitle};
  root.AprilCodeReview = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
