"use strict";

// Offline, dependency-free workflow editor. Server validation remains authoritative.
(function (root) {
  const state = { tab: "roles", selected: null, workflows: [], palette: [], errors: [], draft: null, testPath: [], undo: [], redo: [], selectedNodes: [], editorOpen: false };
  const el = function (tag, attrs, children) {
    const node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (key) {
      const value = attrs[key];
      if (key === "text") node.textContent = String(value);
      else if (key === "class") node.className = value;
      else if (key === "checked" || key === "selected") node[key] = value === true;
      else if (key === "value") { node.value = value; if (tag === "textarea") node.textContent = String(value); }
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else if (value !== null && value !== undefined) node.setAttribute(key, String(value));
    });
    (children || []).forEach(function (child) { if (child) node.append(child.nodeType ? child : document.createTextNode(String(child))); });
    return node;
  };
  function clone(value) { return JSON.parse(JSON.stringify(value)); }
  function graphOnly(value) { return { id: value.id, name: value.name, enabled: value.enabled, priority: value.priority, nodes: clone(value.nodes), edges: clone(value.edges) }; }
  function checkpoint() { if (!state.draft) return; state.undo.push(clone(state.draft)); if (state.undo.length > 30) state.undo.shift(); state.redo = []; }
  function id(prefix) { return prefix + "-" + Math.random().toString(36).slice(2, 10); }
  function point(node) { return node.position || { x: 60, y: 60 }; }
  function configFor(type) {
    if (type === "dev.run_tests") return { command: "pytest" };
    if (type === "trigger.voice_turn" || type === "trigger.text_turn" || type === "trigger.manual" || type.startsWith("dev.")) return {};
    if (type === "trigger.phrase") return { phrases: ["phrase"], match: "contains", origin: "any" };
    if (type === "trigger.shortcut") return { key: "alt+space" };
    if (type === "ai.ask_role") return { role: "everyday", instruction: "Answer: {{input}}", output_format: "text" };
    if (type === "logic.if") return { condition: "text_contains", value: "" };
    if (type === "logic.loop") return { max_rounds: 1 };
    if (type === "out.show" || type === "out.speak" || type === "out.notify") return { template: "answer" };
    if (type === "mem.recall") return { scope: "conversation" };
    if (type === "ctx.github") return { mode: "auto" };
    return {};
  }
  function workflow(idValue, name) {
    return { id: idValue, name: name, enabled: false, priority: 50, nodes: [
      { id: "trigger", type: "trigger.manual", config: {}, position: { x: 40, y: 80 } },
      { id: "show", type: "out.show", config: { template: "answer" }, position: { x: 300, y: 80 } },
    ], edges: [{ id: "edge-1", from: { node: "trigger", port: "out" }, to: { node: "show", port: "in" } }] };
  }
  async function load(ctx) {
    const draft = state.draft && state.draft.id === state.selected ? state.draft : null;
    const [wr, pr] = await Promise.all([ctx.core.get("/brain/workflows"), ctx.core.get("/brain/nodes")]);
    if (wr.ok && wr.data) state.workflows = (wr.data.workflows || []).map(function (item) { return Object.assign(graphOnly(item), { status: item.status, preview_reason: item.preview_reason }); });
    if (pr.ok && pr.data) state.palette = pr.data.nodes || [];
    if (!state.selected || !state.workflows.some(function (item) { return item.id === state.selected; })) state.selected = state.workflows[0] && state.workflows[0].id;
    state.draft = draft || graphOnly(state.workflows.find(function (item) { return item.id === state.selected; }) || workflow("new-workflow", "New workflow"));
  }
  function statusOf(item) {
    if (item.status === "invalid") return "Invalid";
    if (item.preview_reason === "add_project") return "Preview: add a project";
    if (item.nodes.some(function (node) { return node.type.startsWith("dev."); })) return "Preview";
    return "Valid";
  }
  function render(ctx, host, brainData, rerender, options) {
    if (state.tab === "test") return renderTest(ctx, host, brainData, rerender);
    return renderList(ctx, host, Object.assign({}, options || {}, { brainData: brainData }));
  }
  async function renderList(ctx, host, options) {
    await load(ctx);
    const section = el("section", { class: "workflow-list-view", "aria-label": "Workflows" });
    const previousList = Array.from(host.children).find(function (child) { return child.classList && child.classList.contains("workflow-list-view"); });
    if (previousList) previousList.remove();
    const actions = el("div", { class: "workflow-list-actions" });
    const list = el("div", { class: "workflow-list", role: "list", "aria-label": "Available workflows" });
    let draggingWorkflow = null;
    state.workflows.slice().sort(function (a, b) { return b.priority - a.priority; }).forEach(function (item) {
      const row = el("article", { class: "workflow-row" + (item.id === state.selected ? " is-selected" : ""), role: "listitem", "data-workflow-id": item.id,
        draggable: "true", onclick: function () { state.selected = item.id; state.draft = graphOnly(item); state.activeNode = null; state.selectedNodes = []; }, ondragstart: function () { draggingWorkflow = item.id; }, ondragover: function (ev) { ev.preventDefault(); }, ondrop: async function (ev) {
          ev.preventDefault();
          if (!draggingWorkflow || draggingWorkflow === item.id) return;
          const ordered = state.workflows.slice().sort(function (a, b) { return b.priority - a.priority; });
          const from = ordered.findIndex(function (workflowItem) { return workflowItem.id === draggingWorkflow; });
          const to = ordered.findIndex(function (workflowItem) { return workflowItem.id === item.id; });
          const moved = ordered.splice(from, 1)[0]; ordered.splice(to, 0, moved);
          const writes = ordered.map(function (workflowItem, index) { workflowItem.priority = Math.max(0, 1000 - index); return ctx.core.put("/brain/workflows/" + encodeURIComponent(workflowItem.id), graphOnly(workflowItem)); });
          const results = await Promise.all(writes);
          if (results.every(function (result) { return result.ok; })) root.AprilUI.toast("Workflow order saved.");
          draggingWorkflow = null; await load(ctx); await renderList(ctx, host, options);
        } }, [
        el("span", { class: "workflow-drag-handle", text: "⠿", "aria-label": "Drag to change priority", title: "Drag to change priority" }),
        el("strong", { class: "workflow-row-name", text: item.name }),
        el("span", { class: "workflow-status", text: statusOf(item), "data-status": statusOf(item).toLowerCase() }),
        el("label", { class: "workflow-enabled" }, ["Enabled", el("input", { type: "checkbox", checked: item.enabled, "aria-label": "Enable " + item.name, onchange: async function (ev) {
          if (item.id === "fix-code" && ev.target.checked) {
            ev.target.checked = false;
            if (options.setupFixCode) options.setupFixCode();
            return;
          }
          item.enabled = ev.target.checked;
          const result = await ctx.core.put("/brain/workflows/" + encodeURIComponent(item.id), graphOnly(item));
          if (!result.ok) { item.enabled = !ev.target.checked; root.AprilUI.toast("Workflow could not be updated.", "error"); }
          await load(ctx); await renderList(ctx, host, options);
        } })]),
        el("div", { class: "workflow-row-actions" }, [
          el("button", { type: "button", class: "btn btn-small", text: "Open editor", onclick: function () { state.selected = item.id; state.draft = graphOnly(item); state.undo = []; state.redo = []; return options.openEditor && options.openEditor(); } }),
          item.id === "fix-code" ? el("button", { type: "button", class: "btn btn-small", text: "Set up Fix code", onclick: function () { return options.setupFixCode && options.setupFixCode(); } }) : null,
        ]),
      ]);
      list.append(row);
    });
    const selected = function () { return state.draft || workflow("new-workflow", "New workflow"); };
    actions.append(
      el("button", { type: "button", class: "btn btn-small", text: "New", onclick: async function () {
        const created = workflow(id("workflow"), "New workflow");
        const result = await ctx.core.post("/brain/workflows", created);
        if (!result.ok) { root.AprilUI.toast("Workflow could not be created.", "error"); return; }
        state.selected = created.id; state.draft = graphOnly(created); await load(ctx); await renderList(ctx, host, options);
      } }),
      el("button", { type: "button", class: "btn btn-small", text: "Duplicate", onclick: async function () {
        const copy = clone(selected()); copy.id = id("workflow"); copy.name += " copy"; copy.enabled = false;
        const result = await ctx.core.post("/brain/workflows", copy);
        if (!result.ok) { root.AprilUI.toast("Workflow could not be duplicated.", "error"); return; }
        state.selected = copy.id; state.draft = graphOnly(copy); await load(ctx); await renderList(ctx, host, options);
      } }),
      el("button", { type: "button", class: "btn btn-small btn-danger", text: "Delete", onclick: async function () {
        const target = selected(); if (target.id === "voice-chat" || target.id === "text-chat") return;
        const result = await ctx.core.del("/brain/workflows/" + encodeURIComponent(target.id));
        if (!result.ok) return;
        state.selected = null; state.draft = null; await load(ctx); await renderList(ctx, host, options);
      } }),
    );
    section.append(actions, list);
    host.append(section);
  }
  function mountFullEditor(ctx, onClose, brainData) {
    const app = document.getElementById("app");
    if (!app) return;
    const previous = app.querySelector(".workflow-full-editor");
    if (previous) previous.remove();
    state.editorOpen = true;
    app.classList.add("has-workflow-editor");
    const view = el("main", { class: "workflow-full-editor", "aria-label": "Workflow editor" });
    view.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") { ev.preventDefault(); closeFullEditor(app, view, onClose); }
    });
    app.append(view);
    const rerender = function () { return renderEditor(ctx, view, rerender, onClose, brainData); };
    return rerender();
  }
  function closeFullEditor(app, view, onClose) {
    view.remove(); app.classList.remove("has-workflow-editor"); state.editorOpen = false;
    if (onClose) onClose();
  }
  async function renderEditor(ctx, host, onRerender, onClose, brainData) {
    await load(ctx);
    const shell = el("div", { class: "workflow-editor-shell" });
    const toolbar = el("div", { class: "workflow-editor-toolbar", role: "toolbar", "aria-label": "Workflow actions" });
    const switcher = el("select", { class: "select workflow-switcher", "aria-label": "Select workflow", onchange: async function (ev) { state.selected = ev.target.value; state.draft = null; state.activeNode = null; state.selectedNodes = []; state.errors = []; state.undo = []; state.redo = []; await onRerender(); } });
    state.workflows.forEach(function (item) { switcher.append(el("option", { value: item.id, selected: item.id === state.selected, text: item.name })); });
    const name = el("input", { class: "input workflow-name", value: state.draft.name, "aria-label": "Workflow name", onchange: function (ev) { state.draft.name = ev.target.value.slice(0, 100); } });
    const enabled = el("input", { type: "checkbox", checked: state.draft.enabled, "aria-label": "Enable workflow", onchange: function (ev) { state.draft.enabled = ev.target.checked; } });
    const currentItem = state.workflows.find(function (item) { return item.id === state.selected; }) || state.draft;
    function toolbarGroup() {
      const group = el("div", { class: "workflow-toolbar-group" });
      toolbar.append(group);
      return group;
    }
    const workflowGroup = toolbarGroup();
    workflowGroup.append(switcher, name, el("label", { class: "workflow-enabled" }, ["Enabled", enabled]), el("span", { class: "workflow-status", text: statusOf(currentItem) }));
    function action(group, label, callback, className, attrs) {
      const button = el("button", Object.assign({ type: "button", class: className || "btn btn-small", text: label, onclick: callback }, attrs || {}));
      group.append(button);
      return button;
    }
    const historyGroup = toolbarGroup();
    action(historyGroup, "Undo", function () { if (!state.undo.length) return; state.redo.push(clone(state.draft)); state.draft = state.undo.pop(); onRerender(); }, null, { disabled: state.undo.length ? null : "" });
    action(historyGroup, "Redo", function () { if (!state.redo.length) return; state.undo.push(clone(state.draft)); state.draft = state.redo.pop(); onRerender(); }, null, { disabled: state.redo.length ? null : "" });
    const panelGroup = toolbarGroup();
    const paletteToggle = el("button", { type: "button", class: "btn btn-small workflow-panel-toggle", text: "Nodes", "aria-expanded": "false" });
    const settingsToggle = el("button", { type: "button", class: "btn btn-small workflow-panel-toggle", text: "Settings", "aria-expanded": "false" });
    panelGroup.append(paletteToggle, settingsToggle);
    const zoomGroup = toolbarGroup();
    action(zoomGroup, "−", function () { state.zoom = Math.max(0.5, (state.zoom || 1) - 0.1); onRerender(); }, null, { "aria-label": "Zoom out" });
    const zoomLabel = el("span", { class: "workflow-zoom-label", text: Math.round((state.zoom || 1) * 100) + "%" }); zoomGroup.append(zoomLabel);
    action(zoomGroup, "+", function () { state.zoom = Math.min(1.5, (state.zoom || 1) + 0.1); onRerender(); }, null, { "aria-label": "Zoom in" });
    action(zoomGroup, "Fit", function () {
      const width = canvasScroll.clientWidth || 640; const height = canvasScroll.clientHeight || 480;
      const maxX = Math.max.apply(null, state.draft.nodes.map(function (node) { return point(node).x + 190; }).concat([480]));
      const maxY = Math.max.apply(null, state.draft.nodes.map(function (node) { return point(node).y + 64; }).concat([360]));
      state.zoom = Math.max(0.5, Math.min(1.5, (width - 32) / maxX, (height - 32) / maxY));
      canvasScroll.scrollLeft = 0; canvasScroll.scrollTop = 0; onRerender();
    });
    toolbar.append(el("div", { class: "workflow-toolbar-spacer", "aria-hidden": "true" }));
    const saveGroup = toolbarGroup();
    action(saveGroup, "Validate", async function () {
      const result = await ctx.core.post("/brain/workflows/" + encodeURIComponent(state.draft.id) + "/validate", graphOnly(state.draft));
      state.errors = result.ok ? (result.data && result.data.errors || []) : (result.data && result.data.errors || [{ code: "validation_failed", node_ids: [] }]); onRerender();
    }, "btn btn-small btn-quiet");
    const saveButton = action(saveGroup, "Save", async function () {
      const result = await ctx.core.put("/brain/workflows/" + encodeURIComponent(state.draft.id), state.draft);
      state.errors = result.ok ? [] : result.data && result.data.errors || [];
      if (result.ok) root.AprilUI.toast("Workflow saved."); else root.AprilUI.toast("Workflow has validation errors.", "error");
      onRerender();
    }, "btn btn-small btn-primary");
    action(saveGroup, "Close", function () { const app = document.getElementById("app"); closeFullEditor(app, host, onClose); }, "btn btn-small btn-quiet");

    const rules = el("details", { class: "workflow-locked-banner" }, [el("summary", { text: "🔒 7 locked rules always apply · Show" }), el("p", { text: "Paid APIs need consent and spend caps; voice never uses CLI lanes; code changes stay in a branch worktree; owner approval is required before commits (unless APRIL's own repo is opted into auto-land); APRIL never reinstalls itself; the permission engine overrides workflows; providers never change silently." })]);
    const layout = el("div", { class: "workflow-editor-layout" });
    const palette = buildPalette(function (item) { addNode(item); onRerender(); });
    const stage = el("section", { class: "workflow-stage", "aria-label": "Workflow canvas area" });
    const canvasScroll = el("div", { class: "workflow-canvas-scroll" });
    const canvas = buildCanvas(state.draft, state.palette, state.errors, function (node) { state.selectedNodes = [node.id]; state.activeNode = node; onRerender(); }, function (node, dx, dy) { checkpoint(); node.position = { x: Math.max(0, point(node).x + dx), y: Math.max(0, point(node).y + dy) }; onRerender(); }, function (from, to, fromPort, toPort) {
      checkpoint(); state.draft.edges.push({ id: id("edge"), from: { node: from, port: fromPort }, to: { node: to, port: toPort } }); onRerender();
    }, false, null, onRerender, brainData);
    canvas.style.zoom = String(state.zoom || 1);
    canvasScroll.append(canvas); stage.append(canvasScroll);
    const config = buildConfigPanel(state.draft, state.palette, state.errors, function (node) { state.selectedNodes = [node.id]; state.activeNode = node; onRerender(); });
    layout.append(palette, stage, config);
    const errors = el("div", { class: "workflow-errors", "aria-live": "polite", "aria-label": "Validation errors" });
    state.errors.forEach(function (error) { errors.append(el("button", { type: "button", class: "workflow-error", text: error.code + (error.node_ids && error.node_ids.length ? " · " + error.node_ids.join(", ") : ""), onclick: function () { const node = state.draft.nodes.find(function (item) { return (error.node_ids || []).includes(item.id); }); if (node) { state.activeNode = node; state.selectedNodes = [node.id]; onRerender(); } } })); });
    shell.append(toolbar, rules, layout, errors); host.replaceChildren(shell);
    paletteToggle.addEventListener("click", function () {
      const mobile = document.documentElement && document.documentElement.clientWidth < 1000;
      const open = mobile ? layout.classList.toggle("show-palette") : layout.classList.toggle("is-palette-collapsed");
      paletteToggle.setAttribute("aria-expanded", String(mobile ? open : !open));
    });
    settingsToggle.addEventListener("click", function () {
      const mobile = document.documentElement && document.documentElement.clientWidth < 1000;
      const open = mobile ? layout.classList.toggle("show-settings") : layout.classList.toggle("is-settings-collapsed");
      settingsToggle.setAttribute("aria-expanded", String(mobile ? open : !open));
    });
    canvasScroll.addEventListener("wheel", function (ev) { if (!(ev.ctrlKey || ev.metaKey)) return; ev.preventDefault(); state.zoom = Math.max(0.5, Math.min(1.5, (state.zoom || 1) + (ev.deltaY < 0 ? 0.1 : -0.1))); onRerender(); }, { passive: false });
    let spacePan = false;
    shell.addEventListener("keydown", function (ev) {
      if (ev.code === "Space") { spacePan = true; ev.preventDefault(); }
      if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === "z") { ev.preventDefault(); if (ev.shiftKey) { if (state.redo.length) { state.undo.push(clone(state.draft)); state.draft = state.redo.pop(); onRerender(); } } else if (state.undo.length) { state.redo.push(clone(state.draft)); state.draft = state.undo.pop(); onRerender(); } }
      if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === "s") { ev.preventDefault(); saveButton.click(); }
      const editing = ev.target && ["INPUT", "TEXTAREA", "SELECT"].includes(ev.target.tagName);
      if (ev.key === "Delete" && !editing && state.selectedNodes.length) { checkpoint(); removeSelected(); onRerender(); }
    });
    shell.addEventListener("keyup", function (ev) { if (ev.code === "Space") spacePan = false; });
    canvasScroll.addEventListener("pointerdown", function (ev) {
      if (!(spacePan || ev.button === 1)) return;
      ev.preventDefault();
      const left = canvasScroll.scrollLeft; const top = canvasScroll.scrollTop; const x = ev.clientX; const y = ev.clientY;
      canvasScroll.setPointerCapture(ev.pointerId);
      canvasScroll.onpointermove = function (move) { canvasScroll.scrollLeft = left - move.clientX + x; canvasScroll.scrollTop = top - move.clientY + y; };
      canvasScroll.onpointerup = function () { canvasScroll.onpointermove = null; };
    });
  }
  function addNode(item) {
    checkpoint(); const index = state.draft.nodes.length;
    const node = { id: id("node"), type: item.type, config: configFor(item.type), position: { x: 40 + index * 25, y: 140 + index * 35 } };
    state.draft.nodes.push(node);
    return node;
  }
  function removeSelected() {
    const remove = state.selectedNodes.filter(function (key) { const item = state.draft.nodes.find(function (candidate) { return candidate.id === key; }); return item && item.type !== "dev.approval"; });
    state.draft.nodes = state.draft.nodes.filter(function (item) { return !remove.includes(item.id); });
    state.draft.edges = state.draft.edges.filter(function (edge) { return !remove.includes(edge.from.node) && !remove.includes(edge.to.node); }); state.selectedNodes = [];
  }
  function buildPalette(add) {
    const pane = el("aside", { class: "workflow-palette", "aria-label": "Node palette" });
    const search = el("input", { class: "input workflow-palette-search", type: "search", placeholder: "Search nodes", "aria-label": "Search node palette" });
    pane.append(search);
    const groups = [["Triggers", "trigger."], ["AI", "ai."], ["Logic", "logic."], ["Output", "out."], ["Dev", "dev."], ["Memory", "mem."], ["Context", "ctx."]];
    const entries = [];
    groups.forEach(function (group) {
      const section = el("section", { class: "workflow-palette-group" }); section.append(el("h3", { text: group[0] }));
      state.palette.filter(function (item) { return item.type.startsWith(group[1]); }).forEach(function (item) {
        const button = el("button", { type: "button", class: "workflow-palette-item", draggable: "true", "data-node-type": item.type, text: item.label || item.type, ondragstart: function (ev) { if (ev.dataTransfer) ev.dataTransfer.setData("text/plain", item.type); }, onclick: function () { add(item); } });
        entries.push({ node: button, item: item }); section.append(button);
      });
      if (section.children.length > 1) pane.append(section);
    });
    search.addEventListener("input", function () { const query = search.value.toLowerCase(); entries.forEach(function (entry) { entry.node.hidden = !((entry.item.label || entry.item.type).toLowerCase().includes(query) || entry.item.type.includes(query)); }); });
    return pane;
  }
  function nodeTitle(node, paletteData) {
    const item = paletteData.find(function (candidate) { return candidate.type === node.type; });
    return item && item.label ? String(item.label).replace(/\s+node$/i, "") : node.type;
  }
  function nodeSubtitle(node, brainData) {
    const config = node.config || {};
    if (node.type === "ai.ask_role") {
      const role = brainData && brainData.config && brainData.config.roles && brainData.config.roles[config.role];
      const providerLabels = { openai_chatgpt_plan: "ChatGPT plan", codex_cli: "Codex", claude_code_cli: "Claude Code", claude_api: "Claude API", openai_api: "OpenAI API" };
      return [config.role, role && providerLabels[role.provider] || role && role.provider, role && role.model].filter(Boolean).join(" · ");
    }
    if (node.type === "trigger.phrase") return (config.phrases || []).join(", ") || "Phrase trigger";
    if (node.type === "logic.loop") return "max " + String(config.max_rounds || 1) + " rounds";
    if (node.type === "dev.approval") return "🔒 required";
    if (node.type === "dev.worktree_create" && config.project_id) return "Project · " + config.project_id;
    if (node.type === "dev.run_tests" && config.command) return "Owner configured tests";
    if (node.type === "logic.if") return String(config.condition || "condition").replace(/_/g, " ");
    return "";
  }
  function category(nodeType) {
    const prefix = nodeType.split(".")[0];
    return { trigger: ["⚡", "trigger"], ai: ["✦", "ai"], logic: ["◇", "logic"], out: ["↗", "output"], dev: ["⌘", "dev"], mem: ["◌", "memory"] }[prefix] || ["•", "other"];
  }
  function buildCanvas(graph, paletteData, errors, select, nudge, connect, readOnly, highlighted, onChange, brainData) {
    const canvas = el("div", { class: "workflow-canvas" + (readOnly ? " workflow-test-canvas" : ""), tabindex: "0", "aria-label": "Workflow canvas" });
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.setAttribute("class", "workflow-edges");
    (graph.edges || []).forEach(function (edge) {
      const from = graph.nodes.find(function (n) { return n.id === edge.from.node; }); const to = graph.nodes.find(function (n) { return n.id === edge.to.node; }); if (!from || !to) return;
      const a = point(from); const b = point(to); const line = document.createElementNS(svg.namespaceURI, "path");
      line.setAttribute("d", "M " + (a.x + 180) + " " + (a.y + 32) + " C " + (a.x + 240) + " " + (a.y + 32) + ", " + (b.x - 60) + " " + (b.y + 32) + ", " + b.x + " " + (b.y + 32));
      if (highlighted && highlighted.has(from.id) && highlighted.has(to.id)) line.setAttribute("class", "is-test-path"); svg.append(line);
    });
    canvas.append(svg);
    (graph.nodes || []).forEach(function (node) {
      const pos = point(node); const group = category(node.type); const title = nodeTitle(node, paletteData); const subtitle = nodeSubtitle(node, brainData);
      const card = el("article", { class: "workflow-node workflow-node-" + group[1] + (state.selectedNodes.includes(node.id) ? " is-selected" : "") + (errors.some(function (error) { return (error.node_ids || []).includes(node.id); }) ? " is-invalid" : "") + (highlighted && highlighted.has(node.id) ? " is-test-path" : ""), tabindex: "0", role: "button", "aria-label": title + " node" + (subtitle ? ": " + subtitle : ""), style: "left:" + pos.x + "px;top:" + pos.y + "px", onclick: function () { if (!readOnly) select(node); } }, [el("span", { class: "workflow-node-heading" }, [el("span", { class: "workflow-node-icon", "aria-hidden": "true", text: group[0] }), el("strong", { text: title })]), subtitle ? el("span", { class: "workflow-node-subtitle", text: subtitle }) : null]);
      const ports = paletteData.find(function (item) { return item.type === node.type; }) || {};
      (ports.inputs || ["in"]).forEach(function (port) { card.append(el("button", { type: "button", class: "workflow-port-btn workflow-port-input-dot", "aria-label": node.type + " input " + port, title: "Input: " + port, text: "", onclick: function (ev) { ev.stopPropagation(); if (readOnly || !state.pendingPort) return; connect(state.pendingPort.node, node.id, state.pendingPort.port, port); state.pendingPort = null; } })); });
      (ports.outputs || ["out"]).forEach(function (port) { card.append(el("button", { type: "button", class: "workflow-port-btn workflow-port-output-dot", "aria-label": node.type + " output " + port, title: "Output: " + port, text: "", onclick: function (ev) { ev.stopPropagation(); if (!readOnly) state.pendingPort = { node: node.id, port: port }; } })); });
      card.addEventListener("keydown", function (ev) {
        if (readOnly) return;
        if (ev.key === "Enter" || ev.key === " ") select(node);
        if (ev.key.startsWith("Arrow")) { ev.preventDefault(); nudge(node, ev.key === "ArrowRight" ? 20 : ev.key === "ArrowLeft" ? -20 : 0, ev.key === "ArrowDown" ? 20 : ev.key === "ArrowUp" ? -20 : 0); }
        if (ev.key === "Delete") { select(node); state.selectedNodes = [node.id]; removeSelected(); if (onChange) onChange(); }
      });
      card.addEventListener("pointerdown", function (ev) {
        if (readOnly || ev.target.tagName === "BUTTON") return;
        const rect = canvas.getBoundingClientRect(); const dx = ev.clientX - rect.left - pos.x; const dy = ev.clientY - rect.top - pos.y;
        card.setPointerCapture(ev.pointerId); card.onpointermove = function (move) { node.position = { x: Math.max(0, move.clientX - rect.left - dx), y: Math.max(0, move.clientY - rect.top - dy) }; card.style.left = node.position.x + "px"; card.style.top = node.position.y + "px"; };
        card.onpointerup = function () { node.position.x = Math.round(node.position.x / 20) * 20; node.position.y = Math.round(node.position.y / 20) * 20; card.onpointermove = null; if (onChange) onChange(); };
      });
      canvas.append(card);
    });
    canvas.addEventListener("dragover", function (ev) { ev.preventDefault(); });
    canvas.addEventListener("drop", function (ev) { ev.preventDefault(); const type = ev.dataTransfer && ev.dataTransfer.getData("text/plain"); const item = paletteData.find(function (entry) { return entry.type === type; }); if (item && !readOnly) { const node = addNode(item); node.position = { x: Math.max(0, ev.offsetX), y: Math.max(0, ev.offsetY) }; if (onChange) onChange(); } });
    return canvas;
  }
  function buildConfigPanel(graph, paletteData, errors, focus) {
    const active = graph.nodes.find(function (node) { return node.id === (state.activeNode && state.activeNode.id || state.selectedNodes[0]); });
    const panel = el("aside", { class: "workflow-config", "aria-label": "Node settings" }, [el("h3", { text: "Node settings" })]);
    if (!active) panel.append(el("p", { class: "help", text: "Select a node on the canvas to edit its settings." }));
    else {
      panel.append(el("h4", { text: active.type }));
      Object.keys(active.config || {}).forEach(function (key) {
        const value = active.config[key];
        const schema = ((paletteData.find(function (item) { return item.type === active.type; }) || {}).config_schema || {})[key];
        const choices = Array.isArray(schema) ? schema : typeof schema === "string" && schema.includes("|") ? schema.split("|") : null;
        const input = choices ? el("select", { class: "select", "aria-label": key, value: String(value), onchange: function (ev) { active.config[key] = ev.target.value; } }, choices.map(function (choice) { return el("option", { value: choice, selected: String(value) === choice, text: choice }); })) : el(typeof value === "number" ? "input" : "textarea", { class: "input", "aria-label": key, value: Array.isArray(value) ? value.join(", ") : String(value), rows: "2", onchange: function (ev) { let next = ev.target.value; if (Array.isArray(value)) next = next.split(",").map(function (part) { return part.trim(); }).filter(Boolean); else if (typeof value === "number") next = Number(next); active.config[key] = next; } });
        panel.append(el("label", { class: "field" }, [key.replace(/_/g, " "), input]));
      });
      if (active.type === "dev.approval") panel.append(el("p", { class: "help", text: "🔒 Required owner approval. This node cannot be removed or bypassed." }));
      // The active node is already selected; rendering its settings must not trigger another render.
    }
    errors.forEach(function (error) { panel.append(el("button", { type: "button", class: "workflow-error", text: error.code, onclick: function () { const node = graph.nodes.find(function (item) { return (error.node_ids || []).includes(item.id); }); if (node) focus(node); } })); });
    return panel;
  }
  async function renderTest(ctx, host, brainData) {
    await load(ctx);
    const form = el("div", { class: "workflow-test" });
    const text = el("textarea", { class: "input", rows: "3", placeholder: "Enter a sample turn", "aria-label": "Dry-run input" });
    const origin = el("select", { class: "select", "aria-label": "Turn origin" }, [el("option", { value: "text", text: "Text" }), el("option", { value: "voice", text: "Voice" })]);
    const output = el("section", { class: "workflow-test-result", "aria-live": "polite" });
    form.append(text, origin, el("button", { type: "button", class: "btn btn-primary", text: "Dry run", onclick: async function () {
      const result = await ctx.core.post("/brain/dryrun", { text: text.value, origin: origin.value }); output.replaceChildren();
      if (!result.ok) { output.append(el("p", { text: "Dry-run unavailable." })); return; }
      const data = result.data; output.append(el("h4", { text: data.workflow_id }), el("p", { text: "No model was called." }));
      output.append(el("ol", {}, (data.path || []).map(function (idValue) { return el("li", { text: idValue }); })));
      output.append(el("pre", { text: JSON.stringify(data.resolved_roles || {}, null, 2) }));
      if (String(data.workflow_id || "").startsWith("github-repos")) {
        const preview = await ctx.core.post("/github/preview", { text: text.value });
        output.append(el("h4", { text: "GitHub context preview" }));
        output.append(el("pre", { class: "github-preview", text: preview.ok && preview.data ? preview.data.preview : "GitHub preview unavailable." }));
      }
      const graphResult = await ctx.core.get("/brain/workflows/" + encodeURIComponent(data.workflow_id));
      if (graphResult.ok && graphResult.data) {
        const graph = graphResult.data; const highlighted = new Set(data.path || []);
        output.append(buildCanvas(graph, state.palette, [], function () {}, function () {}, function () {}, true, highlighted, null, brainData));
      }
    } }), output);
    if (brainData && brainData.locked_rules) form.append(el("p", { class: "help", text: "Dry run validates the graph and never calls a provider." }));
    host.append(form);
  }
  root.AprilWorkflowUI = {
    render: render,
    mountFullEditor: mountFullEditor,
    setTab: function (tab) { state.tab = tab; },
    getTab: function () { return state.tab; },
    selectWorkflow: function (id) {
      if (typeof id === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(id)) state.selected = id;
    },
    _state: state,
  };
  if (typeof module !== "undefined" && module.exports) module.exports = root.AprilWorkflowUI;
})(typeof window !== "undefined" ? window : globalThis);
