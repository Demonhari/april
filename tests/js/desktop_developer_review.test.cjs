"use strict";

const assert = require("node:assert/strict");
const Review = require("../../apps/desktop/web/developer_review.js");

assert.equal(Review.classifyDiffLine("+new"), "added");
assert.equal(Review.classifyDiffLine("-old"), "removed");
assert.equal(Review.classifyDiffLine("@@ -1 +1 @@"), "hunk");
assert.equal(Review.classifyDiffLine("+++ b/file.py"), "meta");
assert.equal(Review.classifyDiffLine(" unchanged"), "context");
assert.equal(Review.excerpt("very long input", 7), "very l…");
assert.equal(Review.statusTitle("review"), "Proposal ready for review");

class FakeElement {
  constructor(tag) {
    this.tagName = tag;
    this._text = "";
    this.childNodes = [];
    this.handlers = {};
    this.dataset = {};
    this.attributes = {};
    this.classList = {toggle() {}};
    this.disabled = false;
  }
  set textContent(value) {
    this._text = String(value);
    this.childNodes = [];
  }
  get textContent() {
    return this._text + this.childNodes.map(child => child.textContent).join("");
  }
  append(...nodes) {
    this.childNodes.push(...nodes);
  }
  replaceChildren(...nodes) {
    this._text = "";
    this.childNodes = nodes;
  }
  addEventListener(name, callback) {
    this.handlers[name] = callback;
  }
  setAttribute(name, value) {
    this.attributes[name] = value;
  }
  querySelectorAll(selector) {
    const all = [];
    function search(node) {
      for (const child of node.childNodes) {
        if (child.tagName === selector) all.push(child);
        search(child);
      }
    }
    search(this);
    return all;
  }
}

global.document = {createElement: tag => new FakeElement(tag)};
global.window = {alert: message => {throw Error("Unexpected alert: " + message);}};
const clipboard = [];
Object.defineProperty(global, "navigator", {
  configurable: true,
  value: {clipboard: {writeText: async text => {clipboard.push(text);}}}
});

const task = {
  id: "a".repeat(32),
  state: "review",
  events: [{at: 1761970000, event: "stage", detail: "Codex backend proposal"}]
};
const overview = {
  task_id: task.id,
  state: "review",
  brief: "Build a task-list website with safe <img src=x onerror=alert(1)> text",
  scope: {repository: "/temporary/smoke", frontend: "frontend", backend: "backend"},
  plan: {
    plan: "Build a frontend and backend",
    api_contract: "GET /api/tasks\nPOST /api/tasks",
    frontend_task: "Create page",
    backend_task: "Implement API"
  },
  review: {review: "Review source before applying", test_instructions: "Test locally"},
  agent_summaries: {Codex: "Implemented API proposal", Claude: "Implemented UI proposal"},
  files: [
    {path: "backend/api.py", owner: "Codex", change: "new",
      added: 2, removed: 0, available: true},
    {path: "frontend/index.html", owner: "Claude", change: "modified",
      added: 1, removed: 1, available: true}
  ],
  metrics: {proposed_files: 2, additions: 3, deletions: 1, provider_calls: 4},
  evidence: {tests: "not_run", missing_artifacts: 0},
  artifact_directory: "/private/local/artifacts",
  decision: {decision: "unreviewed", notes: "", updated: null},
  patch_sha256: "f".repeat(64)
};
const file = {
  path: "backend/api.py", owner: "Codex", change: "new",
  added: 2, removed: 0, original: "",
  proposed: "def list_tasks():\n    return []\n",
  diff: "--- /dev/null\n+++ b/backend/api.py\n@@ -0,0 +1,2 @@\n+def list_tasks():\n+    return []\n"
};

async function main() {
  const host = new FakeElement("article");
  const calls = [];
  await Review.mount(host, task, async (method, path, payload) => {
    calls.push({method, path, payload});
    if (method === "POST") return {
      decision: payload.decision, notes: payload.notes, updated: 1761970001
    };
    return path.includes("?file=") ? file : overview;
  });
  await new Promise(resolve => setImmediate(resolve));
  const text = host.textContent;
  assert.match(text, /Proposal ready for review/);
  assert.match(text, /Not run/);
  assert.match(text, /Original repository remains unchanged/i);
  assert.match(text, /backend\/api.py/);
  assert.match(text, /def list_tasks/);
  assert.match(text, /<img src=x onerror=alert\(1\)>/);
  assert.equal(host.querySelectorAll("img").length, 0,
    "Untrusted markup must remain text and never become a real element");
  assert.ok(host.querySelectorAll("button").some(button =>
    button.textContent === "API contract"));
  assert.equal(calls.length, 2);
  assert.equal(calls[0].method, "GET");
  assert.match(calls[1].path, /review\?file=backend%2Fapi.py/);
  const verifyTab = host.querySelectorAll("button").find(item =>
    item.textContent === "Verification");
  assert.ok(verifyTab);
  await verifyTab.handlers.click();
  const notes = host.querySelectorAll("textarea")[0];
  assert.ok(notes);
  notes.value = "Fix the API validation";
  const needsChanges = host.querySelectorAll("button").find(item =>
    item.textContent === "Needs changes");
  assert.ok(needsChanges);
  await needsChanges.handlers.click();
  const saved = calls[calls.length - 1];
  assert.equal(saved.method, "POST");
  assert.match(saved.path, /review-feedback$/);
  assert.deepEqual(saved.payload, {
    decision: "needs_changes", notes: "Fix the API validation"
  });
  assert.match(host.textContent, /needs_changes \(saved\)/);
  console.log("APRIL Developer review: safe render and saved notes passed.");
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
