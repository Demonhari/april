"use strict";

const assert = require("node:assert/strict");
function node(tag, props, children) {
  const item = {
    tag, props: props || {}, children: [], className: props && props.class || "",
    value: props && props.value || "", checked: props && props.checked || false,
    append(...values) { this.children.push(...values.flat(Infinity).filter(Boolean)); },
    replaceChildren(...values) { this.children = []; this.append(...values); },
    addEventListener(name, callback) { this.props["on" + name] = callback; },
  };
  item.append(...(Array.isArray(children) ? children : children ? [children] : []));
  return item;
}
function walk(item) { return [item, ...(item.children || []).flatMap(walk)]; }
global.AprilUI = { h: node, button(label, onclick) { return node("button", { text: label, onclick }); }, toast() {} };
global.AprilCards = {};
const panels = require("../../apps/desktop/web/panels.js");

async function main() {
  const calls = [];
  const gets = [];
  const status = { gh_found: true, logged_in: true, login: "hari", enabled: true, repo_count: 2, synced_at: "today" };
  const repos = [
    { full_name: "hari/april", name: "april", private: true, language: "Python", pushed_at: "2026-11-17T00:00:00Z", checkout: "local", excluded: false, suggested_test_commands: [["make", "test"]] },
  ];
  const ctx = { core: {
    async get(path) { gets.push(path); return path === "/github/status" ? { ok: true, data: status } : { ok: true, data: { repos } }; },
    async post(path, data) { calls.push(["post", path, data]); return { ok: true, data: { project: { id: "gh-hari-april" } } }; },
    async put(path, data) { calls.push(["put", path, data]); return { ok: true, data: {} }; },
  } };
  const cardHost = node("div");
  await panels._test.renderGitHubConnection(ctx, cardHost, () => {}, { ok: true, data: status });
  let elements = walk(cardHost);
  assert.ok(elements.some((item) => item.props && item.props["data-github-card"] === "true"));
  assert.ok(elements.some((item) => item.props && String(item.props.text || "").includes("Signed in as hari")));
  assert.ok(elements.includes("Automatically access all my GitHub repositories"));
  assert.ok(elements.some((item) => item.props && item.props.text === "Sync now"));

  const projectHost = node("div");
  const workflow = { id: "fix-code", nodes: [{ type: "dev.worktree_create", config: { project_id: "auto" } }] };
  await panels._test.renderGitHubProjects(ctx, projectHost, [], { config: { workflows: [workflow] } }, () => {}, { ok: true, data: status });
  elements = walk(projectHost);
  assert.ok(elements.some((item) => item.props && item.props["data-github-repos"] === "true"));
  assert.ok(elements.some((item) => item.props && item.props.text === "Private"));
  assert.ok(elements.some((item) => item.props && String(item.props.text || "").includes("Local")));
  assert.ok(elements.some((item) => item.props && String(item.props.text || "").includes("Suggested tests (not saved)")));
  const exclude = elements.find((item) => item.props && item.props.text === "Exclude");
  await exclude.props.onclick();
  assert.deepEqual(calls.find((call) => call[0] === "put")[2], { full_names: ["hari/april"] });
  await elements.find((item) => item.props && item.props.text === "Use for Fix code").props.onclick();
  assert.ok(calls.some((call) => call[0] === "post" && call[1] === "/github/materialize"));
  assert.equal(workflow.nodes[0].config.project_id, "gh-hari-april");

  status.enabled = false;
  const disabledHost = node("div");
  await panels._test.renderGitHubProjects(ctx, disabledHost, [], { config: { workflows: [] } }, () => {}, { ok: true, data: status });
  elements = walk(disabledHost);
  assert.ok(elements.some((item) => item.props && item.props["data-github-repos"] === "true"));
  assert.ok(elements.some((item) => item.props && String(item.props.text || "").includes("enable GitHub access in Connections")));
  assert.equal(gets.filter((path) => path === "/github/status").length, 0, "render helpers reuse the status supplied by their parent render");

  let statusCalls = 0;
  const sectionCtx = {
    store: { dispatch() {} },
    core: {
      async get(path) {
        if (path === "/github/status") { statusCalls += 1; return { ok: true, data: status }; }
        if (path === "/brain/projects") return { ok: true, data: { projects: [] } };
        if (path === "/github/repos?q=") return { ok: true, data: { repos: [] } };
        return { ok: false, data: null };
      },
      async connections() { return { lanes: [], paid_api_allowed: false }; },
    },
  };
  await panels._test.sectionConnections(sectionCtx, node("div"), () => {});
  assert.equal(statusCalls, 1, "Connections render fetches GitHub status once");
  statusCalls = 0;
  await panels._test.sectionBrainProjects(
    sectionCtx,
    node("div"),
    { config: { workflows: [] } },
    () => {},
  );
  assert.equal(statusCalls, 1, "Projects render shares one GitHub status across list and Fix code picker");

  const unreachableHost = node("div");
  await panels._test.renderGitHubConnection(
    ctx,
    unreachableHost,
    () => {},
    { ok: true, data: { ...status, error: "gh_unreachable", logged_in: false } },
  );
  assert.ok(walk(unreachableHost).some((item) => item.props && String(item.props.text || "").includes("GitHub status unavailable")));
  assert.ok(walk(unreachableHost).some((item) => item.props && String(item.props.text || "").includes("could not reach GitHub")));
}

main().catch((error) => { process.stderr.write(String(error) + "\n"); process.exitCode = 1; });
