"use strict";

const assert = require("node:assert/strict");

function element(tag, props, children) {
  const node = {
    tag,
    props: props || {},
    children: [],
    value: props && props.value !== undefined ? props.value : "",
    append(child) {
      this.children.push(child);
      if (this.tag === "select" && !this.value && child && child.props) {
        this.value = child.props.value || "";
      }
    },
  };
  (Array.isArray(children) ? children : children ? [children] : []).forEach(node.append.bind(node));
  return node;
}

const toasts = [];
global.AprilUI = {
  h: element,
  button(label, onClick, options) {
    return element("button", { text: label, onclick: onClick, options });
  },
  toast(message, kind) { toasts.push({ message, kind }); },
  async confirmSheet() { return true; },
  timeOfDay() { return ""; },
  trapFocus() { return function () {}; },
};
global.AprilCards = {};
const panels = require("../../apps/desktop/web/panels.js");

function find(actions, label) {
  return actions.find((action) => action.props && action.props.text === label);
}

async function main() {
  const saved = [];
  const ctx = {
    core: {
      async get(path) {
        assert.equal(path, "/connections/chatgpt/models");
        return { ok: true, data: { models: [{ slug: "plan-model", label: "Plan model" }] } };
      },
      async put(path, data) {
        saved.push(["put", path, data]);
        return { ok: true, data: {} };
      },
      async post(path, data) {
        saved.push(["post", path, data]);
        return { ok: true, data: {} };
      },
    },
  };
  let rerenders = 0;
  const rerender = () => { rerenders += 1; };
  const attention = panels._test.laneActions(
    ctx,
    { id: "openai_chatgpt_plan", state: "needs_attention", model: null },
    {},
    rerender,
  );
  assert.ok(find(attention, "Choose model"), "needs_attention exposes model selection");
  assert.ok(attention.some((item) => item.props && item.props.text === "Choose a model first."));
  assert.equal(find(attention, "Verify"), undefined, "Verify is hidden without a model");

  await find(attention, "Choose model").props.onclick();
  assert.deepEqual(saved.map((row) => row[0]), ["put", "post"]);
  assert.equal(saved[1][1], "/connections/openai_chatgpt_plan/verify");
  assert.equal(rerenders, 1);

  const configured = panels._test.laneActions(
    ctx,
    { id: "openai_chatgpt_plan", state: "needs_attention", model: "plan-model" },
    {},
    rerender,
  );
  assert.ok(find(configured, "Verify"), "Verify appears once a model is selected");
  assert.equal(find(configured, "Choose a model first."), undefined);
  assert.ok(toasts.some((toast) => toast.message === "Verified."));

  const messages = {
    model_required: "Choose a ChatGPT model first.",
    model_not_permitted: "That model isn't available on your plan; choose another.",
    model_discovery_failed: "Couldn't load models from ChatGPT (see Diagnostics).",
    connection_required: "Reconnect ChatGPT.",
  };
  for (const [code, message] of Object.entries(messages)) {
    const failingCtx = {
      core: {
        async post() { return { ok: false, error: { code, message: "internal detail" } }; },
      },
    };
    const controls = panels._test.laneActions(
      failingCtx,
      { id: "openai_chatgpt_plan", state: "needs_attention", model: "plan-model" },
      {},
      () => {},
    );
    await find(controls, "Verify").props.onclick();
    assert.equal(toasts.at(-1).message, message);
  }
}

main().catch((error) => {
  process.stderr.write(String(error.stack || error) + "\n");
  process.exitCode = 1;
});
