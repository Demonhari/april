"use strict";

const assert = require("node:assert/strict");
function element(tag, props, children) {
  return { tag, props: props || {}, children: children || [] };
}
global.AprilUI = {
  h: element,
  button(label, onClick, options) { return element("button", { text: label, onclick: onClick, options }); },
  toast() {},
  async confirmSheet() { return true; },
};
global.AprilCards = {};
const panels = require("../../apps/desktop/web/panels.js");

async function main() {
  const calls = [];
  const ctx = {
    core: {
      async post(path) { calls.push(path); return { ok: true, data: {} }; },
    },
  };
  const actions = panels._test.laneActions(
    ctx,
    { id: "openai_chatgpt_plan", state: "needs_attention", model: "legacy-model" },
    {},
    () => {},
  );
  const labels = actions.map((action) => action.props && action.props.text).filter(Boolean);
  assert.ok(labels.includes("Connect ChatGPT"));
  assert.ok(!labels.includes("Choose model"));
  assert.ok(!labels.includes("Verify"));
  assert.ok(actions.some((action) => action.props && action.props.text === "Choose a ChatGPT model under APRIL Brain."));
}

main().catch((error) => {
  process.stderr.write(String(error.stack || error) + "\n");
  process.exitCode = 1;
});
