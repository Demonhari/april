"use strict";

const assert = require("node:assert/strict");
function element(tag, props, children) {
  const node = { tag, props: props || {}, children: [], value: props && props.value || "", checked: props && props.checked || false, dataset: {}, className: props && props.class || "",
    get childNodes() { return this.children; },
    append(...items) { items.forEach((child) => { this.children.push(child); if (child && typeof child === "object") child.isConnected = true; }); },
    replaceChildren(...items) { this.children = []; this.append(...items); },
    addEventListener(name, fn) { this.props["on" + name] = fn; },
    setAttribute(name, value) { this.props[name] = String(value); if (name.startsWith("data-")) this.dataset[name.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(value); },
    removeAttribute(name) { delete this.props[name]; },
    focus() {}, scrollIntoView() {}, remove() { this.removed = true; },
    querySelectorAll(selector) { return walk(this).filter((item) => matches(item, selector)); },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }, };
  (Array.isArray(children) ? children : children ? [children] : []).forEach(node.append.bind(node));
  return node;
}
function walk(node, result = []) { if (!node || typeof node !== "object") return result; result.push(node); (node.children || []).forEach((child) => walk(child, result)); return result; }
function matches(node, selector) {
  if (selector.startsWith(".")) return (node.className || "").split(/\s+/).includes(selector.slice(1));
  const attr = selector.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/);
  return !!attr && node.props && Object.prototype.hasOwnProperty.call(node.props, attr[1]) && (attr[2] === undefined || String(node.props[attr[1]]) === attr[2]);
}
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
  const edit = nodes.find((node) => node.props && node.props.text === "Edit");
  await edit.props.onclick();
  assert.equal(nodes.find((node) => node.props && node.props["aria-label"] === "Project name").value, "Sample", "Edit populates saved fields");
  nodes.find((node) => node.props && node.props["aria-label"] === "Project name").value = "Sample edited";
  await nodes.find((node) => node.props && node.props.text === "Save project").props.onclick();
  const update = calls.filter((call) => call[0] === "put").find((call) => call[1] === "/brain/projects/sample");
  assert.ok(update, "Edit saves through PUT by project id");
  assert.equal(update[2].name, "Sample edited");
  const projectSelect = nodes.find((node) => node.props && node.props["aria-label"] === "Fix code project");
  projectSelect.value = "sample";
  await projectSelect.props.onchange();
  assert.ok(calls.some((call) => call[0] === "put" && call[1] === "/brain/workflows/fix-code"));

  const setupCalls = [];
  const setupWorkflow = { id: "fix-code", enabled: false, nodes: [{ type: "dev.worktree_create", config: {} }] };
  const setupCtx = { core: {
    async get(path) {
      if (path === "/brain/projects") return { ok: true, data: { projects: [existing] } };
      if (path === "/brain/workflows") return { ok: true, data: { workflows: [setupWorkflow] } };
      return { ok: false };
    },
    async post(path, data) { setupCalls.push(["post", path, data]); return path === "/brain/dryrun" ? { ok: true, data: { workflow_id: "fix-code" } } : { ok: true, data: {} }; },
    async put(path, data) { setupCalls.push(["put", path, data]); return { ok: true, data: {} }; },
  } };
  const setupHost = element("div");
  await panels._test.sectionBrainSetup(setupCtx, setupHost, brainData, () => {});
  let setupNodes = walk(setupHost);
  assert.ok(setupNodes.some((node) => node.props && node.props.text === "Set up Fix code"));
  assert.ok(setupNodes.some((node) => node.props && node.props.text === "Verify Codex"));
  assert.ok(setupNodes.some((node) => node.props && node.props.text === "Verify Claude Code"));
  const suggestedCommands = setupNodes.find((node) => node.tag === "textarea" && node.props && node.props["aria-label"] === "Suggested test commands");
  assert.deepEqual(JSON.parse(suggestedCommands.value), existing.test_commands, "the wizard prepopulates the editable test command list");
  await setupNodes.find((node) => node.props && node.props.text === "Verify Codex").props.onclick();
  await setupNodes.find((node) => node.props && node.props.text === "Verify Claude Code").props.onclick();
  const setupProject = setupNodes.find((node) => node.props && node.props["aria-label"] === "Project for Fix code");
  setupProject.value = "sample";
  await setupNodes.find((node) => node.props && node.props.text === "Apply setup and dry-run").props.onclick();
  assert.ok(setupCalls.some((call) => call[0] === "put" && call[1] === "/brain/projects/sample"));
  assert.ok(setupCalls.some((call) => call[0] === "put" && call[1] === "/brain/workflows/fix-code" && call[2].enabled === true));
  assert.ok(setupCalls.some((call) => call[0] === "post" && call[1] === "/brain/dryrun" && call[2].text === "fix: test"));
  setupNodes = walk(setupHost);
  assert.ok(setupNodes.some((node) => node.props && String(node.props.text || "").includes("Fix code will handle messages starting")));

  const errorBody = element("div");
  const errorCtx = { core: {
    async get(path) { return path === "/brain/projects" ? { ok: true, data: { projects: [] } } : { ok: true, data: {} }; },
    async post() { return { ok: false, data: { errors: [
      { field: "name", code: "project_name_invalid" },
      { field: "repo_path", code: "project_not_git" },
      { field: "test_commands", code: "test_commands_invalid" },
    ] } }; },
    async put() { return { ok: true, data: {} }; },
    async del() { return { ok: true, data: {} }; },
  } };
  await panels._test.sectionBrainProjects(errorCtx, errorBody, brainData, () => {});
  let errorNodes = walk(errorBody);
  errorNodes.find((node) => node.props && node.props["aria-label"] === "Project name").value = "Bad";
  errorNodes.find((node) => node.props && node.props["aria-label"] === "Selected git repository path").value = "/tmp/not-git";
  errorNodes.find((node) => node.props && node.props["aria-label"] === "Test commands as JSON argv arrays").value = "[]";
  await errorNodes.find((node) => node.props && node.props.text === "Save project").props.onclick();
  errorNodes = walk(errorBody);
  assert.ok(errorNodes.some((node) => node.props && node.props.text === "Name is required."));
  assert.ok(errorNodes.some((node) => node.props && node.props.text === "Not a git repository."));
  assert.ok(errorNodes.some((node) => node.props && node.props.text === "Test commands must be a JSON list of argv lists."));

  const usageBody = element("div");
  await panels._test.sectionBrainUsage(ctx, usageBody);
  nodes = walk(usageBody);
  assert.ok(nodes.some((node) => String(node.props.text || "").includes("ChatGPT and Claude plan limits")));
  assert.ok(nodes.some((node) => node.props && node.props.text === "Codex CLI"));
  assert.ok(nodes.some((node) => node.props && String(node.props.text || "").includes("Reviewer calls 2 / 5 daily")));

  // Auto-land is offered only for the APRIL self project and saved as an explicit field.
  const selfProject = { id: "april", name: "APRIL", repo_path: "/tmp/april", base_branch: "main", test_commands: [["make", "desktop-js"]], allow_push: false, max_parallel_runs: 1, is_self: true };
  const landCalls = [];
  const landCtx = { core: {
    async get(path) { return path === "/brain/projects" ? { ok: true, data: { projects: [selfProject, existing] } } : { ok: true, data: {} }; },
    async post() { return { ok: true, data: {} }; },
    async put(path, data) { landCalls.push([path, data]); return { ok: true, data: {} }; },
    async del() { return { ok: true, data: {} }; },
  } };
  const landBody = element("div");
  await panels._test.sectionBrainProjects(landCtx, landBody, brainData, () => {});
  let landNodes = walk(landBody);
  const autoLandRow = landNodes.find((node) => node.props && node.props["data-project-auto-land"] === "true");
  assert.equal(autoLandRow.hidden, true, "hidden until the self project is edited");
  await landNodes.find((node) => node.props && node.props["data-project-edit"] === "sample").props.onclick();
  assert.equal(autoLandRow.hidden, true, "never offered for other projects");
  await landNodes.find((node) => node.props && node.props["data-project-edit"] === "april").props.onclick();
  assert.equal(autoLandRow.hidden, false);
  landNodes.find((node) => node.props && node.props["aria-label"] === "Land self-fixes on main automatically").checked = true;
  await landNodes.find((node) => node.props && node.props.text === "Save project").props.onclick();
  const landSave = landCalls.find((call) => call[0] === "/brain/projects/april");
  assert.equal(landSave[1].auto_land_main, true);
  assert.equal(landSave[1].is_self, true);

  // Drawer → Repos: GitHub repositories, not folder paths.
  const repoCalls = [];
  let chosenRepo = "unset";
  const repoCtx = {
    store: { getState() { return { repo: null }; }, dispatch() {} },
    setRepo: async (repo) => { chosenRepo = repo; },
    core: {
      async get(path) {
        repoCalls.push(path);
        if (path.startsWith("/brain/repos")) return { ok: true, data: { github_enabled: false, repos: [
          { kind: "self", label: "APRIL", project_id: "april-self", full_name: null, local: true },
          { kind: "github", label: "GoodOne", project_id: null, full_name: "Demonhari/GoodOne", local: false },
        ] } };
        if (path === "/projects") return { ok: true, data: { projects: [] } };
        return { ok: true, data: {} };
      },
      async put(path, data) { repoCalls.push([path, data]); return { ok: true, data: {} }; },
      async post(path) { repoCalls.push(path); return { ok: true, data: {} }; },
    },
  };
  global.AprilUI.disclosure = (label, content) => element("details", { text: label }, [element("summary", { text: label }), content]);
  global.AprilUI.empty = (text) => element("p", { text });
  global.document = { getElementById() { return element("div"); }, createElementNS(_namespace, tag) { return element(tag); } };
  const repoBody = element("div");
  await panels._test.renderRepos(repoCtx, repoBody);
  let repoNodes = walk(repoBody);
  assert.ok(repoCalls.includes("/brain/repos?q="));
  assert.ok(repoNodes.some((node) => node.props && node.props.text === "No repo · general chat"));
  assert.ok(repoNodes.some((node) => node.props && node.props.text === "APRIL itself"));
  assert.ok(!repoNodes.some((node) => node.props && node.props.placeholder === "/Users/you/code/project" && !walk(repoBody).some((d) => d.tag === "details")), "folder paths only under Advanced");
  assert.ok(repoNodes.some((node) => node.tag === "details" && node.props.text === "Local folders (advanced)"));
  await repoNodes.find((node) => node.props && node.props["data-repo"] === "Demonhari/GoodOne").props.onclick();
  assert.deepEqual(chosenRepo, { kind: "github", label: "GoodOne", project_id: null, full_name: "Demonhari/GoodOne" });
  await repoNodes.find((node) => node.props && node.props.text === "Turn on GitHub access").props.onclick();
  assert.ok(repoCalls.some((call) => Array.isArray(call) && call[0] === "/github/enabled" && call[1].enabled === true));

  const healingCalls = [];
  const healingBody = element("div");
  const healingCtx = { core: {
    async get(path) { return path === "/brain/healing" ? { ok: true, data: { settings: { enabled: true, max_attempts: 3, max_minutes: 90, diagnose: true } } } : { ok: false }; },
    async put(path, data) { healingCalls.push([path, data]); return data.max_attempts > 6 ? { ok: false, data: { detail: "healing_attempts_invalid" } } : { ok: true, data: { settings: data } }; },
  } };
  await panels._test.sectionBrainHealing(healingCtx, healingBody);
  let healingNodes = walk(healingBody);
  assert.ok(healingNodes.some((node) => node.props && node.props.text === "Self-healing for Fix code"));
  assert.ok(healingNodes.some((node) => node.props && String(node.props.text || "").includes("Commits still need your approval")));
  healingNodes.find((node) => node.props && node.props["aria-label"] === "Maximum healing attempts").value = "5";
  healingNodes.find((node) => node.props && node.props["aria-label"] === "Healing time budget in minutes").value = "120";
  healingNodes.find((node) => node.props && node.props["aria-label"] === "Diagnose before retrying").checked = false;
  await healingNodes.find((node) => node.props && node.props.text === "Save self-healing").props.onclick();
  assert.deepEqual(healingCalls[0], ["/brain/healing", { enabled: true, diagnose: false, max_attempts: 5, max_minutes: 120 }]);
  const unavailableBody = element("div");
  await panels._test.sectionBrainHealing({ core: { async get() { return { ok: false }; } } }, unavailableBody);
  assert.ok(walk(unavailableBody).some((node) => node.props && String(node.props.text || "").includes("could not be loaded")));

  const layers = element("div");
  global.document = {
    getElementById(id) { return id === "layers" ? layers : null; },
    createElementNS(_namespace, tag) { return element(tag); },
  };
  global.AprilUI.trapFocus = () => () => {};
  const mountCtx = {
    store: { dispatch() {} },
    core: {
      async get(path) { return path === "/brain" ? { ok: false } : { ok: true, data: { lanes: [] } }; },
      async connections() { return { lanes: [] }; },
    },
  };
  await panels.openSettings(mountCtx, "brain");
  let sheet = layers.children.find((node) => node.className === "sheet");
  assert.ok(sheet, "settings has a single mounted sheet root");
  const navButtons = sheet.children.find((node) => node.tag === "nav").children;
  const selectNav = (label) => navButtons.find((node) => node.children.includes(label)).props.onclick();
  selectNav("Connections");
  selectNav("APRIL Brain");
  selectNav("Connections");
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(layers.children.filter((node) => node.className === "sheet").length, 1, "switching tabs repeatedly never duplicates the panel root");
  console.log("APRIL projects and usage UI: PASS");
}
main().catch((error) => { console.error(error); process.exitCode = 1; });
