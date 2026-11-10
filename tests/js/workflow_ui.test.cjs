"use strict";

const assert = require("node:assert/strict");

class FakeNode {
  constructor(tag) { this.tagName = tag; this.nodeType = 1; this.children = []; this.attributes = {}; this.listeners = {}; this.style = {}; this.value = ""; this.textContent = ""; }
  setAttribute(key, value) { this.attributes[key] = value; if (key === "value") this.value = value; }
  addEventListener(key, fn) { this.listeners[key] = fn; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setPointerCapture() {}
  getBoundingClientRect() { return { left: 0, top: 0 }; }
  click(extra = {}) { return this.listeners.click && this.listeners.click(Object.assign({ target: this, ctrlKey: false, metaKey: false }, extra)); }
  key(key) { return this.listeners.keydown && this.listeners.keydown({ key, preventDefault() {} }); }
  all() { return [this].concat(...this.children.filter((child) => child && child.nodeType).map((child) => child.all())); }
}

global.document = {
  createElement: (tag) => new FakeNode(tag),
  createTextNode: (text) => Object.assign(new FakeNode("#text"), { textContent: text }),
  createElementNS: (_ns, tag) => new FakeNode(tag),
};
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
  const calls = [];
  const ctx = { core: {
    async get(path) {
      if (path === "/brain/workflows") return { ok: true, data: { workflows: [workflow] } };
      if (path === "/brain/workflows/voice-chat") return { ok: true, data: workflow };
      return { ok: true, data: { nodes: [
        { type: "logic.merge", label: "Merge", inputs: ["in"], outputs: ["out"], config_schema: {}, locked: false },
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
  let host = new FakeNode("main");
  await workflowUI.render(ctx, host, {}, () => {});
  let elements = host.all();
  const add = elements.find((node) => node.textContent === "+ Merge");
  assert.ok(add, "palette renders a typed node");
  add.click();
  assert.equal(workflowUI._state.draft.nodes.length, 4, "palette adds a node");
  host = new FakeNode("main");
  await workflowUI.render(ctx, host, {}, () => {});
  elements = host.all();
  const voiceCard = elements.find((node) => node.attributes["aria-label"] === "trigger.voice_turn node");
  voiceCard.click();
  const connect = elements.find((node) => node.textContent === "Connect selected to next node");
  connect.click();
  assert.equal(workflowUI._state.draft.edges.length, 3, "selected nodes can be connected");
  host = new FakeNode("main");
  await workflowUI.render(ctx, host, {}, () => {});
  elements = host.all();
  const added = workflowUI._state.draft.nodes[3];
  workflowUI._state.selectedNodes = [added.id];
  const addedCard = elements.find((node) => node.attributes["aria-label"] === "logic.merge node");
  addedCard.key("Delete");
  assert.equal(workflowUI._state.draft.nodes.length, 3, "Delete removes the selected node");

  host = new FakeNode("main");
  await workflowUI.render(ctx, host, {}, () => {});
  elements = host.all();
  const save = elements.find((node) => node.textContent === "Save workflow");
  await save.click();
  assert.equal(calls.find((call) => call[0] === "put")[1], "/brain/workflows/voice-chat");
  assert.equal(calls.find((call) => call[0] === "put")[2].nodes.length, 3, "save sends graph payload");
  host = new FakeNode("main");
  await workflowUI.render(ctx, host, {}, () => {});
  assert.ok(host.all().some((node) => (node.className || "").includes("is-invalid")), "invalid save highlights offending nodes");

  workflowUI.setTab("test");
  host = new FakeNode("main");
  await workflowUI.render(ctx, host, {}, () => {});
  elements = host.all();
  await elements.find((node) => node.textContent === "Dry run").click();
  assert.ok(host.all().some((node) => node.textContent === "voice"));
  assert.ok(host.all().some((node) => (node.className || "").includes("workflow-test-canvas")));
  assert.ok(host.all().some((node) => node.textContent === "No model was called."));
  process.stdout.write("APRIL workflow canvas: PASS\n");
}

main().catch((error) => { process.stderr.write(String(error.stack || error) + "\n"); process.exitCode = 1; });
