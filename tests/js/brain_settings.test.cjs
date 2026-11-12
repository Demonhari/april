"use strict";

const assert = require("node:assert/strict");

function element(tag, props, children) {
  const node = {
    tag,
    props: props || {},
    children: [],
    value: props && props.value !== undefined ? props.value : "",
    append(...items) {
      items.forEach((child) => {
        this.children.push(child);
        if (this.tag === "select" && !this.value && child && child.props) this.value = child.props.value || "";
      });
    },
    addEventListener(name, fn) { this.props["on" + name] = fn; },
  };
  (Array.isArray(children) ? children : children ? [children] : []).forEach(node.append.bind(node));
  return node;
}

const toasts = [];
global.AprilUI = {
  h: element,
  button(label, onClick, options) { return element("button", { text: label, onclick: onClick, options }); },
  toast(message, kind) { toasts.push({ message, kind }); },
  async confirmSheet() { return true; },
  timeOfDay() { return ""; },
  trapFocus() { return function () {}; },
};
global.AprilCards = {};
const panels = require("../../apps/desktop/web/panels.js");

function walk(node, result = []) {
  if (!node || typeof node !== "object") return result;
  result.push(node);
  (node.children || []).forEach((child) => walk(child, result));
  return result;
}

async function main() {
  const config = {
    schema: 1,
    roles: {
      everyday: { provider: "openai_chatgpt_plan", model: null, fallback: "ask" },
      deep_thinker: { provider: "openai_chatgpt_plan", model: null, fallback: "ask" },
      coder: { provider: "codex_cli", fallback: "ask" },
      reviewer: { provider: "claude_code_cli", daily_limit: 5, fallback: "ask" },
    },
  };
  const calls = [];
  const ctx = {
    core: {
      async get(path) {
        if (path === "/brain") return { ok: true, data: {
          config,
          allowed_providers: {
            everyday: ["openai_chatgpt_plan", "claude_api", "openai_api"],
            deep_thinker: ["openai_chatgpt_plan", "claude_code_cli", "codex_cli", "claude_api", "openai_api"],
            coder: ["codex_cli", "claude_code_cli"],
            reviewer: ["claude_code_cli", "codex_cli", "openai_chatgpt_plan"],
          },
          connection_status: {
            openai_chatgpt_plan: { state: "connected" },
            claude_api: { state: "not_connected" },
            openai_api: { state: "not_connected" },
            codex_cli: { state: "connected" },
            claude_code_cli: { state: "connected" },
          },
          chatgpt_models: [{ slug: "fast-model", display_name: "Fast model" }],
          locked_rules: ["Voice never uses CLI provider lanes."],
        } };
        return { ok: true, data: { history: [] } };
      },
      async put(path, data) { calls.push(["put", path, data]); return { ok: true, data: { version: 2 } }; },
      async post(path, data) { calls.push(["post", path, data]); return { ok: true, data: {} }; },
    },
  };
  const body = element("div");
  await panels._test.sectionBrain(ctx, body, () => {});
  const nodes = walk(body);
  assert.equal(nodes.filter((node) => node.props && node.props.class === "brain-role-card").length, 4);
  assert.ok(nodes.some((node) => node.props && node.props.class === "brain-locked-rules"));
  assert.ok(nodes.some((node) => node.props && node.props["aria-label"] === "everyday provider"));
  const everydaySelect = nodes.find((node) => node.tag === "select" && node.props && node.props["aria-label"] === "everyday provider");
  const claudeOption = everydaySelect.children.find((option) => option.props.value === "claude_api");
  assert.equal(claudeOption.props.disabled, true);
  const modelSelect = nodes.find((node) => node.tag === "select" && node.props && node.props["aria-label"] === "everyday ChatGPT model");
  const verify = nodes.find((node) => node.tag === "button" && node.props && node.props.text === "Verify ChatGPT");
  assert.ok(verify, "lane default can be verified without an explicit model");
  modelSelect.value = "fast-model";
  modelSelect.props.onchange();
  const save = nodes.find((node) => node.tag === "button" && node.props && node.props.text === "Save");
  await save.props.onclick();
  assert.equal(calls[0][0], "put");
  assert.equal(calls[0][1], "/brain");
  assert.equal(calls[0][2].roles.everyday.model, "fast-model");
  assert.deepEqual(calls[1], ["post", "/connections/openai_chatgpt_plan/verify", {}]);

  const source = require("node:fs").readFileSync("apps/desktop/web/panels.js", "utf8");
  assert.ok(source.includes("Voice uses your Everyday brain (APRIL Brain)."));
  assert.ok(!source.includes("Voice answer connection"));
  assert.ok(source.includes("const connectedBody = root.document.querySelector(\"#layers .sheet-body[data-screen='brain']\")"), "the Fix-code setup callback appends into the connected Settings body");
  const assistantSource = require("node:fs").readFileSync("apps/desktop/web/assistant.js", "utf8");
  assert.ok(assistantSource.includes("state.brain.config.roles.everyday"));
  assert.ok(!assistantSource.includes("state.connections.chat_primary"));

  const advancedCalls = [];
  const advancedCtx = {
    store: { getState() { return { features: { developer_preview: false } }; } },
    core: { async get(path) { advancedCalls.push(path); return { ok: false, error: { message: "not available" } }; } },
    openClassic() {},
  };
  await panels._test.sectionAdvanced(advancedCtx, element("div"), () => {});
  assert.ok(!advancedCalls.includes("/developer/status"), "Advanced does not request an endpoint the capability denies");

  const repairBody = element("div");
  const repairCtx = {
    core: {
      async get() { return { ok: true, data: {
        status: "needs_repair",
        errors: [{ code: "invalid_config", path: "workflows.4" }],
        last_good_version: 1,
      } }; },
      async post(path) { calls.push(["repair", path]); return { ok: true, data: {} }; },
    },
  };
  await panels._test.sectionBrain(repairCtx, repairBody, () => {});
  const repairNodes = walk(repairBody);
  assert.ok(repairNodes.some((node) => node.props && node.props.text === "invalid_config · workflows.4"));
  assert.ok(repairNodes.some((node) => node.props && node.props.text === "Restore last good version"));
  assert.ok(repairNodes.some((node) => node.props && node.props.text === "Reset to defaults"));
  assert.ok(!repairNodes.some((node) => node.props && node.props.text === "Connections"), "repair view must not fall through to another settings section");
}

main().catch((error) => {
  process.stderr.write(String(error.stack || error) + "\n");
  process.exitCode = 1;
});
