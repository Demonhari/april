"use strict";

// Offline, dependency-free workflow editor. Server validation remains authoritative.
(function (root) {
  const state = { tab: "roles", selected: null, workflows: [], palette: [], errors: [], draft: null, testPath: [], undo: [], redo: [], selectedNodes: [] };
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
    if (wr.ok && wr.data) state.workflows = (wr.data.workflows || []).map(function (item) { return Object.assign(graphOnly(item), { status: item.status }); });
    if (pr.ok && pr.data) state.palette = pr.data.nodes || [];
    if (!state.selected || !state.workflows.some(function (item) { return item.id === state.selected; })) state.selected = state.workflows[0] && state.workflows[0].id;
    state.draft = draft || graphOnly(state.workflows.find(function (item) { return item.id === state.selected; }) || workflow("new-workflow", "New workflow"));
  }
  function render(ctx, host, brainData, rerender) {
    if (state.tab === "test") return renderTest(ctx, host, brainData, rerender);
    return renderEditor(ctx, host, brainData, rerender);
  }
  async function renderEditor(ctx, host, brainData, rerender) {
    await load(ctx);
    const shell = el("div", { class: "workflow-editor" });
    const list = el("aside", { class: "workflow-list", "aria-label": "Workflows" });
    let draggingWorkflow = null;
    state.workflows.slice().sort(function (a, b) { return b.priority - a.priority; }).forEach(function (item) {
      const preview = item.nodes.some(function (node) { return node.type.startsWith("dev."); });
      const row = el("button", { type: "button", draggable: "true", class: "workflow-row", "aria-current": String(item.id === state.selected), ondragstart: function () { draggingWorkflow = item.id; }, ondragover: function (ev) { ev.preventDefault(); }, ondrop: async function (ev) {
        ev.preventDefault();
        if (!draggingWorkflow || draggingWorkflow === item.id) return;
        const ordered = state.workflows.slice().sort(function (a, b) { return b.priority - a.priority; });
        const from = ordered.findIndex(function (workflowItem) { return workflowItem.id === draggingWorkflow; });
        const to = ordered.findIndex(function (workflowItem) { return workflowItem.id === item.id; });
        const moved = ordered.splice(from, 1)[0]; ordered.splice(to, 0, moved);
        const writes = ordered.map(function (workflowItem, index) {
          workflowItem.priority = Math.max(0, 1000 - index);
          return ctx.core.put("/brain/workflows/" + encodeURIComponent(workflowItem.id), graphOnly(workflowItem));
        });
        const results = await Promise.all(writes);
        if (results.every(function (result) { return result.ok; })) root.AprilUI.toast("Workflow order saved.");
        draggingWorkflow = null; await load(ctx); rerender();
      }, onclick: function () { state.selected = item.id; state.draft = graphOnly(item); state.undo = []; state.redo = []; rerender(); } }, [
        el("strong", { text: item.name }), el("span", { class: "workflow-status", text: item.status === "invalid" ? "Invalid" : preview ? "Preview" : "Valid" }),
      ]);
      list.append(row);
    });
    list.append(el("button", { type: "button", class: "button button-small", text: "New workflow", onclick: async function () {
      const created = workflow(id("workflow"), "New workflow");
      const result = await ctx.core.post("/brain/workflows", created);
      if (!result.ok) { state.errors = result.data && result.data.errors || []; rerender(); return; }
      state.selected = created.id; await load(ctx); rerender();
    } }));
    list.append(el("button", { type: "button", class: "button button-small", text: "Duplicate", onclick: async function () {
      const source = state.draft; const copy = clone(source); copy.id = id("workflow"); copy.name += " copy"; copy.enabled = false;
      const result = await ctx.core.post("/brain/workflows", copy);
      if (!result.ok) { state.errors = result.data && result.data.errors || []; rerender(); return; }
      state.selected = copy.id; await load(ctx); rerender();
    } }));
    list.append(el("button", { type: "button", class: "button button-small", text: "Delete", onclick: async function () {
      if (!state.draft || state.draft.id === "voice-chat" || state.draft.id === "text-chat") return;
      const result = await ctx.core.del("/brain/workflows/" + encodeURIComponent(state.draft.id));
      if (!result.ok) return;
      state.selected = null; await load(ctx); rerender();
    } }));
    const middle = el("section", { class: "workflow-stage", "aria-label": "Workflow canvas" });
    const toolbar = el("div", { class: "workflow-toolbar" });
    const enabled = el("input", { type: "checkbox", checked: state.draft.enabled, "aria-label": "Enable workflow", onchange: function (ev) { state.draft.enabled = ev.target.checked; } });
    toolbar.append(el("label", {}, ["Enabled ", enabled]));
    const name = el("input", { class: "input", value: state.draft.name, "aria-label": "Workflow name", onchange: function (ev) { state.draft.name = ev.target.value.slice(0, 100); } });
    toolbar.append(name);
    const canvas = el("div", { class: "workflow-canvas", tabindex: "0", "aria-label": "Drag nodes to arrange; select a node to edit" });
    canvas.addEventListener("pointerdown", function (ev) {
      if (!ev.altKey || ev.target !== canvas) return;
      const startX = ev.clientX; const startY = ev.clientY; const left = canvas.scrollLeft; const top = canvas.scrollTop;
      canvas.setPointerCapture(ev.pointerId);
      canvas.onpointermove = function (move) { canvas.scrollLeft = left - (move.clientX - startX); canvas.scrollTop = top - (move.clientY - startY); };
      canvas.onpointerup = function () { canvas.onpointermove = null; };
    });
    const zoom = el("input", { type: "range", min: "50", max: "150", value: "100", "aria-label": "Canvas zoom", oninput: function (ev) { canvas.style.zoom = String(Number(ev.target.value) / 100); } });
    toolbar.append(el("label", {}, ["Zoom ", zoom]));
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.setAttribute("class", "workflow-edges");
    state.draft.edges.forEach(function (edge) {
      const from = state.draft.nodes.find(function (n) { return n.id === edge.from.node; }); const to = state.draft.nodes.find(function (n) { return n.id === edge.to.node; }); if (!from || !to) return;
      const a = point(from); const b = point(to); const line = document.createElementNS(svg.namespaceURI, "path");
      line.setAttribute("d", "M " + (a.x + 170) + " " + (a.y + 28) + " C " + (a.x + 220) + " " + (a.y + 28) + ", " + (b.x - 50) + " " + (b.y + 28) + ", " + b.x + " " + (b.y + 28)); svg.append(line);
    }); canvas.append(svg);
    let selectedNode = null;
    let pendingPort = null;
    state.draft.nodes.forEach(function (node) {
      const pos = point(node); const card = el("article", { class: "workflow-node" + (state.selectedNodes.includes(node.id) ? " is-selected" : "") + (state.errors.some(function (error) { return (error.node_ids || []).includes(node.id); }) ? " is-invalid" : ""), tabindex: "0", role: "button", "aria-label": node.type + " node", style: "left:" + pos.x + "px;top:" + pos.y + "px", onclick: function (ev) { selectedNode = node; if (ev.ctrlKey || ev.metaKey) state.selectedNodes.push(node.id); else state.selectedNodes = [node.id]; editor.replaceChildren(configEditor(node)); } }, [el("strong", { text: node.type }), node.type === "dev.approval" ? el("span", { text: " 🔒" }) : null]);
      const portInfo = state.palette.find(function (item) { return item.type === node.type; }) || {};
      (portInfo.outputs || []).forEach(function (port) {
        card.append(el("button", { type: "button", class: "workflow-port workflow-port-output", "aria-label": node.type + " output " + port, text: "→ " + port, onclick: function (ev) { ev.stopPropagation(); pendingPort = { node: node, port: port }; selectedNode = node; } }));
      });
      (portInfo.inputs || []).forEach(function (port) {
        card.append(el("button", { type: "button", class: "workflow-port workflow-port-input", "aria-label": node.type + " input " + port, text: "← " + port, onclick: function (ev) {
          ev.stopPropagation();
          if (!pendingPort) return;
          checkpoint();
          state.draft.edges.push({ id: id("edge"), from: { node: pendingPort.node.id, port: pendingPort.port }, to: { node: node.id, port: port } });
          pendingPort = null;
          rerender();
        } }));
      });
      card.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" || ev.key === " ") { selectedNode = node; state.selectedNodes = [node.id]; editor.replaceChildren(configEditor(node)); }
        if (ev.key.startsWith("Arrow")) { checkpoint(); const dx = ev.key === "ArrowRight" ? 20 : ev.key === "ArrowLeft" ? -20 : 0; const dy = ev.key === "ArrowDown" ? 20 : ev.key === "ArrowUp" ? -20 : 0; node.position = { x: Math.max(0, pos.x + dx), y: Math.max(0, pos.y + dy) }; rerender(); }
        if (ev.key === "Delete") { checkpoint(); const remove = state.selectedNodes.filter(function (key) { const selected = state.draft.nodes.find(function (candidate) { return candidate.id === key; }); return selected && selected.type !== "dev.approval"; }); state.draft.nodes = state.draft.nodes.filter(function (candidate) { return !remove.includes(candidate.id); }); state.draft.edges = state.draft.edges.filter(function (edge) { return !remove.includes(edge.from.node) && !remove.includes(edge.to.node); }); rerender(); }
      });
      card.addEventListener("pointerdown", function (ev) { if (ev.target !== card && ev.target.tagName === "BUTTON") return; checkpoint(); const rect = canvas.getBoundingClientRect(); const offsetX = ev.clientX - rect.left - pos.x; const offsetY = ev.clientY - rect.top - pos.y; card.setPointerCapture(ev.pointerId); card.onpointermove = function (move) { node.position = { x: Math.max(0, move.clientX - rect.left - offsetX), y: Math.max(0, move.clientY - rect.top - offsetY) }; card.style.left = node.position.x + "px"; card.style.top = node.position.y + "px"; }; card.onpointerup = function () { node.position.x = Math.round(node.position.x / 20) * 20; node.position.y = Math.round(node.position.y / 20) * 20; card.style.left = node.position.x + "px"; card.style.top = node.position.y + "px"; card.onpointermove = null; rerender(); }; });
      canvas.append(card);
    });
    const editor = el("aside", { class: "workflow-config", "aria-label": "Node configuration" }, [el("h4", { text: "Node settings" }), el("p", { class: "help", text: "Select a node to edit its typed configuration." })]);
    const palette = el("div", { class: "workflow-palette", "aria-label": "Node palette" });
    state.palette.forEach(function (item) {
      palette.append(el("button", { type: "button", class: "button button-small", text: "+ " + item.label, onclick: function () {
        const nodeId = id("node"); const added = { id: nodeId, type: item.type, config: configFor(item.type), position: { x: 40 + state.draft.nodes.length * 25, y: 180 + state.draft.nodes.length * 20 } };
        state.draft.nodes.push(added); rerender();
      } }));
    });
    const configEditor = function (node) {
      const form = el("div", { class: "workflow-fields" });
      Object.keys(node.config).forEach(function (key) {
        const value = node.config[key];
        const schema = ((state.palette.find(function (item) { return item.type === node.type; }) || {}).config_schema || {})[key];
        const choices = Array.isArray(schema) ? schema : typeof schema === "string" && schema.includes("|") ? schema.split("|") : null;
        const input = choices ? el("select", { class: "select", "aria-label": key, value: String(value), onchange: function (ev) { node.config[key] = ev.target.value; } }, choices.map(function (choice) { return el("option", { value: choice, selected: String(value) === choice, text: choice }); })) : el(typeof value === "number" ? "input" : "textarea", { class: "input", "aria-label": key, value: Array.isArray(value) ? value.join(", ") : String(value), rows: "2", onchange: function (ev) {
          let next = ev.target.value;
          if (Array.isArray(value)) next = next.split(",").map(function (part) { return part.trim(); }).filter(Boolean);
          else if (typeof value === "number") next = Number(next);
          node.config[key] = next;
        } });
        form.append(el("label", { class: "field" }, [key.replace(/_/g, " "), input]));
      });
      if (node.type === "dev.approval") form.append(el("p", { class: "help", text: "🔒 Required owner approval. This node cannot be removed or bypassed." }));
      return form;
    };
    const connect = el("button", { type: "button", class: "button button-small", text: "Connect selected to next node", onclick: function () {
      const ordered = state.draft.nodes; if (ordered.length < 2) return;
      const from = selectedNode || ordered[ordered.length - 2]; const to = ordered[ordered.indexOf(from) + 1]; if (!to) return;
      const outPort = (state.palette.find(function (item) { return item.type === from.type; }) || {}).outputs || ["out"];
      const inPort = (state.palette.find(function (item) { return item.type === to.type; }) || {}).inputs || ["in"];
      if (!outPort.length || !inPort.length) return;
      state.draft.edges.push({ id: id("edge"), from: { node: from.id, port: outPort[0] }, to: { node: to.id, port: inPort[0] } }); rerender();
    } });
    const errors = el("div", { class: "workflow-errors", "aria-live": "polite" });
    state.errors.forEach(function (error) { errors.append(el("p", { text: error.code + (error.node_ids && error.node_ids.length ? " · " + error.node_ids.join(", ") : "") })); });
    const actions = el("div", { class: "workflow-toolbar" }, [connect,
      el("button", { type: "button", class: "button button-small", text: "Undo", onclick: function () { if (!state.undo.length) return; state.redo.push(clone(state.draft)); state.draft = state.undo.pop(); rerender(); } }),
      el("button", { type: "button", class: "button button-small", text: "Redo", onclick: function () { if (!state.redo.length) return; state.undo.push(clone(state.draft)); state.draft = state.redo.pop(); rerender(); } }),
      el("button", { type: "button", class: "button button-small", text: "Priority ↑", onclick: function () { checkpoint(); state.draft.priority = Math.min(10000, state.draft.priority + 1); rerender(); } }),
      el("button", { type: "button", class: "button button-small", text: "Priority ↓", onclick: function () { checkpoint(); state.draft.priority = Math.max(0, state.draft.priority - 1); rerender(); } }),
      el("button", { type: "button", class: "button", text: "Save workflow", onclick: async function () {
        // PUT validates the unsaved graph and returns fixed codes plus node ids.
        const result = await ctx.core.put("/brain/workflows/" + encodeURIComponent(state.draft.id), state.draft);
        state.errors = result.ok ? [] : result.data && result.data.errors || [];
        if (result.ok) root.AprilUI.toast("Workflow saved.");
        rerender();
      } }),
    ]);
    middle.append(toolbar, palette, actions, canvas, errors);
    shell.append(list, middle, editor); host.append(shell);
  }
  async function renderTest(ctx, host, brainData) {
    const form = el("div", { class: "workflow-test" });
    const text = el("textarea", { class: "input", rows: "3", placeholder: "Enter a sample turn", "aria-label": "Dry-run input" });
    const origin = el("select", { class: "select", "aria-label": "Turn origin" }, [el("option", { value: "text", text: "Text" }), el("option", { value: "voice", text: "Voice" })]);
    const output = el("section", { class: "workflow-test-result", "aria-live": "polite" });
    form.append(text, origin, el("button", { type: "button", class: "button button-primary", text: "Dry run", onclick: async function () {
      const result = await ctx.core.post("/brain/dryrun", { text: text.value, origin: origin.value }); output.replaceChildren();
      if (!result.ok) { output.append(el("p", { text: "Dry-run unavailable." })); return; }
      const data = result.data; output.append(el("h4", { text: data.workflow_id }), el("p", { text: "No model was called." }));
      output.append(el("ol", {}, (data.path || []).map(function (idValue) { return el("li", { text: idValue }); })));
      output.append(el("pre", { text: JSON.stringify(data.resolved_roles || {}, null, 2) }));
      const graphResult = await ctx.core.get("/brain/workflows/" + encodeURIComponent(data.workflow_id));
      if (graphResult.ok && graphResult.data) {
        const graph = graphResult.data;
        const highlighted = new Set(data.path || []);
        const canvas = el("div", { class: "workflow-canvas workflow-test-canvas", "aria-label": "Read-only dry-run workflow path" });
        const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.setAttribute("class", "workflow-edges");
        (graph.edges || []).forEach(function (edge) {
          const from = (graph.nodes || []).find(function (node) { return node.id === edge.from.node; });
          const to = (graph.nodes || []).find(function (node) { return node.id === edge.to.node; });
          if (!from || !to) return;
          const a = point(from); const b = point(to); const line = document.createElementNS(svg.namespaceURI, "path");
          line.setAttribute("d", "M " + (a.x + 170) + " " + (a.y + 28) + " C " + (a.x + 220) + " " + (a.y + 28) + ", " + (b.x - 50) + " " + (b.y + 28) + ", " + b.x + " " + (b.y + 28));
          if (highlighted.has(from.id) && highlighted.has(to.id)) line.setAttribute("class", "is-test-path");
          svg.append(line);
        });
        canvas.append(svg);
        (graph.nodes || []).forEach(function (node) {
          const pos = point(node);
          canvas.append(el("article", { class: "workflow-node" + (highlighted.has(node.id) ? " is-test-path" : ""), "aria-label": node.type + (highlighted.has(node.id) ? " on dry-run path" : " not on dry-run path"), style: "left:" + pos.x + "px;top:" + pos.y + "px" }, [el("strong", { text: node.type })]));
        });
        output.append(canvas);
      }
    } }), output);
    if (brainData && brainData.locked_rules) form.append(el("p", { class: "help", text: "Dry run validates the graph and never calls a provider." }));
    host.append(form);
  }
  root.AprilWorkflowUI = {
    render: render,
    setTab: function (tab) { state.tab = tab; },
    getTab: function () { return state.tab; },
    _state: state,
  };
  if (typeof module !== "undefined" && module.exports) module.exports = root.AprilWorkflowUI;
})(typeof window !== "undefined" ? window : globalThis);
