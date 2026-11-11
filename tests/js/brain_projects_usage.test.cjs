"use strict";

const assert = require("node:assert/strict");
function element(tag, props, children) {
  const node = { tag, props: props || {}, children: [], value: props && props.value || "", checked: props && props.checked || false,
    append(...items) { items.forEach((child) => this.children.push(child)); },
    addEventListener(name, fn) { this.props["on" + name] = fn; }, };
  (Array.isArray(children) ? children : children ? [children] : []).forEach(node.append.bind(node));
  return node;
}
function walk(node, result = []) { if (!node || typeof node !== "object") return result; result.push(node); (node.children || []).forEach((child) => walk(child, result)); return result; }
global.AprilUI = {
  h: element,
  button(label, onClick, options) { return element("button", { text: label, onclick: onClick, options }); },
  toast() {},
};
global.AprilCards = {};
const panels = require("../../apps/desktop/web/panels.js");

async function main() {
  const calls = [];
  const existing = { id: "sample", name: "Sample", repo_path: "/tmp/sample", base_branch: "main", test_commands: [["make", "typecheck"]], allow_push: false, max_parallel_runs: 1, is_self: false };
  const ctx = { core: {
    async get(path) {
      if (path === "/brain/projects") return { ok: true, data: { projects: [existing], april_repo_available: true, april_repo_added: false } };
      return { ok: true, data: { providers: { codex_cli: { calls: 3, failures: 1, rate_limited: 0, avg_ms: 100, fallbacks: 0 } }, reviewer_provider: "claude_code_cli", reviewer_calls: 2, reviewer_daily_limit: 5 } };
    },
    async post(path, data) { calls.push(["post", path, data]); return { ok: true, data: {} }; },
    async put(path, data) { calls.push(["put", path, data]); return { ok: true, data: {} }; },
    async del(path) { calls.push(["delete", path]); return { ok: true, data: {} }; },
  } };
  global.pywebview = { api: { async pick_project_folder() { return { ok: true, path: "/tmp/new-git-root" }; } } };
  const brainData = { config: { workflows: [{ id: "fix-code", nodes: [{ type: "dev.worktree_create", config: { project_id: "sample" } }] }] } };
  const body = element("div");
  await panels._test.sectionBrainProjects(ctx, body, brainData, () => {});
  let nodes = walk(body);
  assert.ok(nodes.some((node) => node.props && node.props.text === "Add APRIL repo"), "APRIL project is an explicit add action");
  const choose = nodes.find((node) => node.props && node.props.text === "Choose git folder");
  await choose.props.onclick();
  const path = nodes.find((node) => node.props && node.props["aria-label"] === "Selected git repository path");
  assert.equal(path.value, "/tmp/new-git-root", "folder picker returns a validated repository root");
  nodes.find((node) => node.props && node.props["aria-label"] === "Project name").value = "New project";
  nodes.find((node) => node.props && node.props["aria-label"] === "Test commands as JSON argv arrays").value = '[["make","typecheck"]]';
  await nodes.find((node) => node.props && node.props.text === "Save project").props.onclick();
  const save = calls.find((call) => call[0] === "post");
  assert.equal(save[1], "/brain/projects");
  assert.deepEqual(save[2].test_commands, [["make", "typecheck"]]);
  assert.equal(save[2].repo_path, "/tmp/new-git-root");
  assert.ok(nodes.some((node) => node.props && node.props.text === "Remove"), "owner can remove a non-self project");
  const projectSelect = nodes.find((node) => node.props && node.props["aria-label"] === "Fix code project");
  projectSelect.value = "sample";
  await projectSelect.props.onchange();
  assert.equal(calls.find((call) => call[0] === "put")[1], "/brain/workflows/fix-code");

  const usageBody = element("div");
  await panels._test.sectionBrainUsage(ctx, usageBody);
  nodes = walk(usageBody);
  assert.ok(nodes.some((node) => String(node.props.text || "").includes("ChatGPT and Claude plan limits")));
  assert.ok(nodes.some((node) => node.props && node.props.text === "Codex CLI"));
  assert.ok(nodes.some((node) => node.props && String(node.props.text || "").includes("Reviewer calls 2 / 5 daily")));
  console.log("APRIL projects and usage UI: PASS");
}
main().catch((error) => { console.error(error); process.exitCode = 1; });
