"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const webDir = "apps/desktop/web";
for (const entry of fs.readdirSync(webDir, { withFileTypes: true })) {
  if (entry.isFile() && entry.name.endsWith(".js")) {
    const source = fs.readFileSync(webDir + "/" + entry.name, "utf8");
    assert.doesNotMatch(source, /class:\s*"button(?:\s|")/, entry.name + " uses legacy button classes");
  }
}

class FakeNode {
  constructor(tag) {
    this.tagName = tag; this.nodeType = 1; this.children = []; this.attributes = {}; this.listeners = {}; this.style = {}; this.value = ""; this._text = ""; this.parentNode = null;
    this.classList = {
      contains: (name) => String(this.className || "").split(/\s+/).includes(name),
      add: (name) => { if (!this.classList.contains(name)) this.className = (this.className ? this.className + " " : "") + name; },
      remove: (name) => { this.className = String(this.className || "").split(/\s+/).filter((part) => part !== name).join(" "); },
      toggle: (name) => { if (this.classList.contains(name)) { this.classList.remove(name); return false; } this.classList.add(name); return true; },
    };
  }
  get textContent() { return this._text + this.children.map((child) => child.textContent || "").join(""); }
  set textContent(value) { this._text = String(value); }
  setAttribute(key, value) { this.attributes[key] = String(value); if (key === "value") this.value = value; }
  getAttribute(key) { return this.attributes[key] || null; }
  addEventListener(key, fn) { this.listeners[key] = fn; }
  append(...nodes) { nodes.forEach((node) => { if (node && typeof node === "object") node.parentNode = this; this.children.push(node); }); }
  replaceChildren(...nodes) { this.children.forEach((child) => { if (child) child.parentNode = null; }); this.children = []; this.append(...nodes); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((child) => child !== this); }
  querySelector(selector) { if (selector === ".workflow-full-editor") return this.all().find((node) => this.classListContains(node, "workflow-full-editor")) || null; return null; }
  classListContains(node, name) { return String(node.className || "").split(/\s+/).includes(name); }
  setPointerCapture() {}
  getBoundingClientRect() { return { left: 0, top: 0 }; }
  click(extra = {}) { return this.listeners.click && this.listeners.click(Object.assign({ target: this, ctrlKey: false, metaKey: false }, extra)); }
  key(key, extra = {}) { return this.listeners.keydown && this.listeners.keydown(Object.assign({ key, preventDefault() {}, stopPropagation() {} }, extra)); }
  all() { return [this].concat(...this.children.filter((child) => child && child.nodeType).map((child) => child.all())); }
}

global.document = {
  createElement: (tag) => new FakeNode(tag),
  createTextNode: (text) => Object.assign(new FakeNode("#text"), { textContent: text }),
  createElementNS: (_ns, tag) => new FakeNode(tag),
  getElementById: (id) => id === "app" ? app : null,
};
const app = new FakeNode("div");
app.className = "app";
global.AprilUI = { toast() {} };
const workflowUI = require("../../apps/desktop/web/workflow_ui.js");

async function main() {
  const workflow = {
    id: "voice-chat", name: "Voice chat", enabled: true, priority: 100,
    nodes: [
      { id: "voice", type: "trigger.voice_turn", config: {}, position: { x: 0, y: 0 } },
      { id: "ask", type: "ai.ask_role", config: { role: "everyday", instruction: "{{input}}", output_format: "text" }, position: { x: 200, y: 0 } },
      { id: "speak", type: "out.speak", config: { template: "answer" }, position: { x: 400, y: 0 } },
    ],
    edges: [
      { id: "a", from: { node: "voice", port: "out" }, to: { node: "ask", port: "in" } },
      { id: "b", from: { node: "ask", port: "out" }, to: { node: "speak", port: "in" } },
    ],
  };
  const fixWorkflow = Object.assign({}, workflow, { id: "fix-code", name: "Fix code", enabled: false });
  const calls = [];
  const ctx = { core: {
    async get(path) {
      if (path === "/brain/workflows") return { ok: true, data: { workflows: [workflow, fixWorkflow] } };
      if (path === "/brain/workflows/voice-chat") return { ok: true, data: workflow };
      return { ok: true, data: { nodes: [
        { type: "trigger.voice_turn", label: "Voice turn", inputs: [], outputs: ["out"], config_schema: {} },
        { type: "ai.ask_role", label: "Ask role", inputs: ["in"], outputs: ["out"], config_schema: { role: "everyday|deep_thinker|coder|reviewer", output_format: "text|verdict_json" } },
        { type: "out.speak", label: "Speak", inputs: ["in"], outputs: [], config_schema: {} },
        { type: "logic.merge", label: "Merge node", inputs: ["in"], outputs: ["out"], config_schema: {}, locked: false },
      ] } };
    },
    async post(path, body) {
      calls.push(["post", path, body]);
      if (path === "/brain/dryrun") return { ok: true, data: { workflow_id: "voice-chat", path: ["voice", "ask", "speak"], resolved_roles: { everyday: { provider: "openai_chatgpt_plan", model: "fast" } }, would_call_models: false } };
      return { ok: true, data: { valid: true, errors: [] } };
    },
    async put(path, body) { calls.push(["put", path, body]); return { ok: false, data: { errors: [{ code: "port_mismatch", node_ids: ["voice"] }] } }; },
    async del() { return { ok: true, data: {} }; },
  } };
  const brainData = { config: { roles: { everyday: { provider: "openai_chatgpt_plan", model: "fast" } } } };
  let host = new FakeNode("section");
  await workflowUI.render(ctx, host, brainData, () => {}, { openEditor: () => workflowUI.mountFullEditor(ctx, () => {}, brainData) });
  let elements = host.all();
  assert.ok(elements.find((node) => node.textContent === "Voice chat"), "drawer lists workflows");
  assert.ok(elements.find((node) => node.textContent === "Valid"), "drawer shows status");
  assert.ok(elements.find((node) => node.textContent === "Open editor"), "drawer offers editor action");
  assert.equal(elements.some((node) => (node.className || "").includes("workflow-canvas")), false, "drawer has no canvas");
  const openButton = elements.find((node) => node.tagName === "button" && node.textContent === "Open editor");
  await openButton.click();

  let editor = app.querySelector(".workflow-full-editor");
  assert.ok(editor, "opening editor mounts a full-window view");
  elements = editor.all();
  const toolbar = elements.find((node) => node.attributes["aria-label"] === "Workflow actions");
  const groups = toolbar.children.filter((node) => node.className === "workflow-toolbar-group");
  assert.equal(groups.length, 5, "toolbar has five related control groups");
  assert.deepEqual(groups[1].children.map((node) => node.textContent), ["Undo", "Redo"]);
  assert.deepEqual(groups[2].children.map((node) => node.textContent), ["Nodes", "Settings"]);
  assert.deepEqual(groups[3].children.map((node) => node.textContent), ["−", "100%", "+", "Fit"]);
  assert.deepEqual(groups[4].children.map((node) => node.textContent), ["Validate", "Save", "Close"]);
  assert.ok(toolbar.children.some((node) => node.className === "workflow-toolbar-spacer"), "toolbar has a flexible spacer");
  assert.ok(Object.hasOwn(groups[1].children[0].attributes, "disabled"), "Undo starts disabled");
  assert.ok(Object.hasOwn(groups[1].children[1].attributes, "disabled"), "Redo starts disabled");
  assert.equal(groups[3].children[0].attributes["aria-label"], "Zoom out");
  assert.equal(groups[3].children[2].attributes["aria-label"], "Zoom in");
  assert.equal(groups[4].children[1].className, "btn btn-small btn-primary");
  ["Workflow actions", "Node palette", "Workflow canvas area", "Node settings"].forEach((label) => assert.ok(elements.find((node) => node.attributes["aria-label"] === label), label + " region exists"));
  const canvas = elements.find((node) => (node.className || "").includes("workflow-canvas") && !(node.className || "").includes("workflow-test-canvas"));
  assert.ok(canvas, "editor has a canvas");
  const voiceCard = elements.find((node) => node.attributes["aria-label"] === "Voice turn node");
  assert.ok(voiceCard, "canvas cards use the palette title instead of raw node IDs");
  assert.ok(String(voiceCard.className).includes("workflow-node-trigger"), "node accent identifies its category");
  assert.ok(elements.some((node) => node.attributes["aria-label"] === "Ask role node: everyday · ChatGPT plan · fast"), "AI card shows its selected role/provider/model subtitle");
  assert.equal(canvas.style.minWidth, undefined, "canvas uses a CSS min-width rule");
  const css = fs.readFileSync("apps/desktop/web/assistant.css", "utf8");
  assert.match(css, /\.workflow-editor-layout\s*\{[^}]*grid-template-columns:\s*240px\s+minmax\(480px,\s*1fr\)\s+320px/s, "editor grid reserves the 480px canvas minimum");
  assert.match(css, /\.workflow-editor-layout\s*\{[^}]*min-width:\s*1040px/s, "narrow windows retain a horizontal-scroll canvas");
  const palette = elements.find((node) => (node.className || "").includes("workflow-palette"));
  const paletteItem = palette.all().find((node) => (node.className || "").includes("workflow-palette-item"));
  assert.ok(paletteItem && paletteItem.textContent === "Voice turn", "palette label is one horizontal text element");
  assert.equal(paletteItem.children.filter((child) => child && child.nodeType).length, 0, "palette label has no per-word markup");
  const banner = elements.find((node) => (node.className || "").includes("workflow-locked-banner"));
  assert.equal(banner.tagName, "details");
  assert.equal(banner.attributes.open, undefined, "locked rules are collapsed by default");
  assert.match(css, /\.workflow-locked-banner\s*\{[^}]*\}/s);
  const bannerRule = css.match(/\.workflow-locked-banner\s*\{([^}]*)\}/s)[1];
  assert.doesNotMatch(bannerRule, /position\s*:\s*(?:absolute|fixed)/, "locked rules stay in normal flow");

  const add = elements.find((node) => node.textContent === "Merge node");
  add.click();
  assert.equal(workflowUI._state.draft.nodes.length, 4, "palette click adds a node");
  await workflowUI.mountFullEditor(ctx, () => {});
  editor = app.querySelector(".workflow-full-editor");
  elements = editor.all();
  assert.equal(Object.hasOwn(elements.find((node) => node.textContent === "Undo").attributes, "disabled"), false, "Undo is enabled after adding a node");
  const outputPort = elements.find((node) => node.attributes["aria-label"] === "trigger.voice_turn output out");
  const inputPort = elements.find((node) => node.attributes["aria-label"] === "ai.ask_role input in");
  outputPort.click({ stopPropagation() {} });
  inputPort.click({ stopPropagation() {} });
  assert.equal(workflowUI._state.draft.edges.length, 3, "matching output and input ports create an edge");
  const save = elements.find((node) => node.textContent === "Save");
  await save.click();
  assert.equal(calls.find((call) => call[0] === "put")[1], "/brain/workflows/voice-chat");
  assert.equal(calls.find((call) => call[0] === "put")[2].nodes.length, 4, "Save sends the graph payload");
  assert.ok(workflowUI._state.errors.some((error) => error.code === "port_mismatch"), "validation errors are retained for highlighting");
  await workflowUI.mountFullEditor(ctx, () => {});
  editor = app.querySelector(".workflow-full-editor");
  const addedCard = editor.all().find((node) => node.attributes["aria-label"] === "Merge node");
  addedCard.key("Delete");
  assert.equal(workflowUI._state.draft.nodes.length, 3, "Delete removes a selected node");

  let setupOpened = false;
  await workflowUI.render(ctx, host, {}, () => {}, { openEditor: () => workflowUI.mountFullEditor(ctx, () => {}), setupFixCode: () => { setupOpened = true; } });
  elements = host.all();
  const open = elements.find((node) => node.tagName === "button" && node.textContent === "Open editor");
  const setup = elements.find((node) => node.textContent === "Set up Fix code");
  assert.ok(setup, "Fix code row exposes the setup wizard");
  assert.ok(elements.some((node) => node.className === "workflow-row-actions"), "row actions are grouped for compact drawers");
  await setup.click();
  assert.equal(setupOpened, true, "setup button opens the single setup flow");
  let returned = false;
  await workflowUI.mountFullEditor(ctx, () => { returned = true; });
  editor = app.querySelector(".workflow-full-editor");
  editor.key("Escape");
  assert.equal(returned, true, "Escape returns to the workflow list callback");
  assert.equal(app.classList.contains("has-workflow-editor"), false, "Escape closes the editor view");
  void open;

  workflowUI.setTab("test");
  host = new FakeNode("section");
  await workflowUI.render(ctx, host, {}, () => {});
  elements = host.all();
  const dryRun = elements.find((node) => node.textContent === "Dry run");
  assert.equal(dryRun.className, "btn btn-primary");
  assert.match(css, /\.workflow-test-result:empty\s*\{[^}]*display:\s*none/s);
  assert.match(css, /\.workflow-node-ai\s*\{[^}]*border-left-color:\s*var\(--violet\)/s);
  await dryRun.click();
  assert.ok(host.all().some((node) => node.textContent === "voice"));
  const testCanvas = host.all().find((node) => (node.className || "").includes("workflow-test-canvas"));
  assert.ok(testCanvas, "Test renders the shared read-only canvas");
  assert.equal(testCanvas.className.includes("workflow-test-canvas"), true);
  assert.match(css, /\.workflow-test-canvas\s*\{[^}]*height:\s*420px/s, "Test uses the same canvas at a fixed 420px height");
  assert.ok(host.all().some((node) => node.textContent === "No model was called."));
  process.stdout.write("APRIL workflow editor UI: PASS\n");
}

main().catch((error) => { process.stderr.write(String(error.stack || error) + "\n"); process.exitCode = 1; });
