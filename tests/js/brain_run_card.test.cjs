"use strict";

const assert = require("node:assert/strict");
function h(tag, attrs, children) {
  const node = { tag, attrs: attrs || {}, children: [], textContent: attrs && attrs.text || "", hidden: attrs && attrs.hidden || false,
    disabled: false, checked: false, listeners: {}, addEventListener(name, callback) { this.listeners[name] = callback; },
    append(...items) { this.children.push(...items.filter(Boolean)); }, querySelector(selector) { if (selector === ".brain-run-diff") return walk(this).find((item) => String(item.attrs.class || "").includes("brain-run-diff")) || null; return null; }, scrollIntoView() {} };
  (Array.isArray(children) ? children : children ? [children] : []).forEach((child) => node.append(child));
  return node;
}
function walk(node, result = []) { if (!node || typeof node !== "object") return result; result.push(node); (node.children || []).forEach((child) => walk(child, result)); return result; }
const toasts = [];
global.AprilUI = {
  h,
  button(label, onclick) { return h("button", { text: label, onclick }); },
  disclosure(label, content) { return h("details", { text: label }, [h("summary", { text: label }), content]); },
  toast(message) { toasts.push(message); },
  describeApproval() { return { title: "Approval", lines: [], risk: "High" }; },
  timeOfDay() { return ""; }, shortId(value) { return value; },
};
global.confirm = () => true;
Object.defineProperty(global, "navigator", { configurable: true, value: { clipboard: { async writeText(value) { global.copied = value; } } } });
const cards = require("../../apps/desktop/web/cards.js");

async function main() {
  const calls = [];
  const dispatched = [];
  global.pywebview = { api: { async open_brain_worktree(runId) { global.opened = runId; return true; } } };
  const ctx = {
    state: { approvals: [], work: [] }, approvalsLoaded: true,
    core: {
      async get(path) { calls.push(["get", path]); return { ok: true, data: { diff: "diff --git a/a.py b/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n" } }; },
      async post(path, data) { calls.push(["post", path, data]); return { ok: true }; },
    },
    store: { dispatch(action) { dispatched.push(action); } },
    refresh() {}, open() {}, recover() {},
  };
  const run = {
    run_id: "run-12345678", state: "awaiting_approval", branch: "april/april-20261110-1200",
    worktree_path: "/private/april/worktree", is_self: true,
    steps: [{ state: "coding", at: Date.now() / 1000 }], diff_stats: "1 file changed",
    test_summary: { passed: true, commands: [{ exit_code: 0 }] },
    review_verdict: "approve", review_findings: [{ file: "a.py", line: 1, severity: "low", reason: "Review note" }],
  };
  const card = { id: "brain-run-run-12345678", kind: "brain_run", run };
  const rendered = cards.renderCard(card, ctx);
  let nodes = walk(rendered);
  const text = nodes.map((node) => node.textContent || node.attrs.text || "").join(" ");
  ["Fix code", "Branch:", "coding", "1 file changed", "Tests passed", "Review: approve", "Review findings", "Approve", "Reject", "Open worktree in Finder", "Copy branch name", "Merge, then run ./update.sh yourself."].forEach((label) => assert.ok(text.includes(label), label));
  for (const label of ["Approve", "Reject", "Cancel", "Open worktree in Finder", "Copy branch name", "View diff"]) assert.ok(nodes.some((node) => node.tag === "button" && node.attrs.text === label), label + " action exists");
  await nodes.find((node) => node.attrs.text === "Approve").attrs.onclick();
  assert.deepEqual(calls.find((call) => call[0] === "post"), ["post", "/brain/runs/run-12345678/approve", { confirm: true }]);
  await nodes.find((node) => node.attrs.text === "Open worktree in Finder").attrs.onclick();
  assert.equal(global.opened, run.run_id);
  await nodes.find((node) => node.attrs.text === "Copy branch name").attrs.onclick();
  assert.equal(global.copied, run.branch);
  await nodes.find((node) => node.attrs.text === "View diff").attrs.onclick();
  assert.ok(calls.some((call) => call[0] === "get" && call[1] === "/brain/runs/run-12345678"));
  assert.ok(dispatched.some((action) => action.card && action.card.diff));

  const decisionRun = {
    run_id: "run-needsdecision1", state: "needs_decision", branch: "april/april-20261113-1200",
    test_summary: { passed: false, commands: [{ argv_index: 1, exit_code: 2 }, { argv_index: 2, exit_code: 0 }] },
    review_verdict: "request_changes", review_findings: [{ file: "x.py" }],
  };
  const decision = cards.renderCard({ id: "brain-run-decision", kind: "brain_run", run: decisionRun }, ctx);
  const decisionNodes = walk(decision);
  assert.ok(decisionNodes.some((node) => node.attrs["data-run-failure"] === "true"));
  assert.ok(decisionNodes.some((node) => node.attrs.text === "Command 1 · exit 2"));
  assert.ok(decisionNodes.some((node) => node.attrs.text === "Review request_changes · 1 finding(s)"));
  const approveDespite = decisionNodes.find((node) => node.attrs.text === "Approve despite failures");
  const override = decisionNodes.find((node) => node.attrs["data-approve-despite-failures"] === "true");
  assert.ok(approveDespite && approveDespite.disabled);
  assert.ok(decisionNodes.some((node) => node.attrs.text === "Retry with notes"));
  override.checked = true;
  override.listeners.change();
  assert.equal(approveDespite.disabled, false);
  await approveDespite.attrs.onclick();
  assert.deepEqual(calls[calls.length - 1], ["post", "/brain/runs/run-needsdecision1/approve-despite-failures", { confirm: true }]);

  // Self-healing in progress: banner, attempt counter, Cancel; no decision actions.
  const healing = cards.renderCard({ id: "brain-run-heal", kind: "brain_run", run: {
    run_id: "run-healing0001", state: "healing", healing_attempt: 2, healing_max_attempts: 3,
    healing_reason: "cli_timeout", healing_kind: "transient", healing_next_at: Date.now() / 1000 + 30,
    healing_attempts: [{ attempt: 1, reason: "cli_timeout" }, { attempt: 2, reason: "cli_failed" }],
    steps: [{ state: "worktree", at: 1 }, { state: "worktree", at: 2 }, { state: "coding", at: 3 }],
    active: true,
  } }, ctx);
  const healingNodes = walk(healing);
  const healingText = healingNodes.map((node) => node.textContent || node.attrs.text || "").join(" ");
  assert.ok(healingText.includes("Self-healing · attempt 2 of 3"));
  assert.ok(healingText.includes("The coding CLI timed out."));
  assert.ok(healingText.includes("Self-healing history"));
  assert.ok(healingNodes.some((node) => node.tag === "button" && node.attrs.text === "Cancel"));
  assert.equal(healingNodes.filter((node) => String(node.attrs.text || "").startsWith("worktree")).length, 1, "repeated steps collapse");

  // A needs_decision run whose task is still active (healing deciding) shows no decision actions.
  const deciding = walk(cards.renderCard({ id: "brain-run-deciding", kind: "brain_run", run: Object.assign({}, decisionRun, { run_id: "run-deciding001", active: true }) }, ctx));
  assert.ok(!deciding.some((node) => node.attrs.text === "Retry with notes"));
  assert.ok(!deciding.some((node) => node.attrs.text === "Approve despite failures"));

  // Blocked by another open run: plain reason and a confirmed way to free the project.
  const blocked = walk(cards.renderCard({ id: "brain-run-blocked", kind: "brain_run", run: {
    run_id: "run-blocked0001", state: "failed", reason: "project_run_active", blocking_run_id: "run-oldopen0001", active: false, retryable: false,
  } }, ctx));
  assert.ok(blocked.some((node) => node.attrs["data-run-reason"] === "project_run_active" && node.attrs.text === "Another Fix code run on this project is still open."));
  await blocked.find((node) => node.attrs.text === "Reject blocking run").attrs.onclick();
  assert.deepEqual(calls[calls.length - 1], ["post", "/brain/runs/run-oldopen0001/reject", {}]);
  assert.ok(!blocked.some((node) => node.attrs.text === "Retry from last completed step"));

  // A transient failure after the healing budget: reason, stop text and a retry.
  const exhausted = walk(cards.renderCard({ id: "brain-run-exhausted", kind: "brain_run", run: {
    run_id: "run-exhausted01", state: "failed", reason: "cli_failed", healing_attempt: 3, healing_max_attempts: 3,
    healing_stopped: "healing_budget_exhausted", active: false, retryable: true,
  } }, ctx));
  const exhaustedText = exhausted.map((node) => node.textContent || node.attrs.text || "").join(" ");
  assert.ok(exhaustedText.includes("Self-healing used its budget."));
  assert.ok(exhaustedText.includes("The coding CLI exited with an error."));
  await exhausted.find((node) => node.attrs.text === "Retry from last completed step").attrs.onclick();
  assert.deepEqual(calls[calls.length - 1], ["post", "/brain/runs/run-exhausted01/retry", {}]);
  const landed = walk(cards.renderCard({ id: "brain-run-landed", kind: "brain_run", run: {
    run_id: "run-landed00001", state: "committed", is_self: true, landed: true, landed_branch: "main",
    landed_commit: "0123456789abcdef0123456789abcdef01234567", auto_approved: true, active: false,
  } }, ctx));
  const landedText = landed.map((node) => node.textContent || node.attrs.text || "").join(" ");
  assert.ok(landedText.includes("Landed on main · 0123456 · approved automatically"));
  assert.ok(landedText.includes("Run ./update.sh to install it."));
  assert.ok(!landedText.includes("Merge, then run ./update.sh yourself."));
  const notLanded = walk(cards.renderCard({ id: "brain-run-notlanded", kind: "brain_run", run: {
    run_id: "run-notlanded01", state: "committed", is_self: true, land_failed: "main_moved", active: false,
  } }, ctx));
  const notLandedText = notLanded.map((node) => node.textContent || node.attrs.text || "").join(" ");
  assert.ok(notLandedText.includes("Not landed on main: main moved while the run was working."));
  assert.ok(notLandedText.includes("Merge, then run ./update.sh yourself."));
  // Reading a repository: one quiet status line.
  const reading = cards.renderCard({ id: "activity-1", kind: "activity", stage: "reading", repo: "Demonhari/april", seconds: 12 }, ctx);
  assert.equal(reading.attrs.role, "status");
  assert.ok(walk(reading).some((node) => node.attrs.text === "Reading Demonhari/april · 12s"));
  const readDone = cards.renderCard({ id: "activity-2", kind: "activity", stage: "done", repo: "Demonhari/april" }, ctx);
  assert.ok(walk(readDone).some((node) => node.attrs.text === "Read Demonhari/april"));

  // Compact progress strip: done, current and pending stages; details tucked away.
  const coding = walk(cards.renderCard({ id: "brain-run-strip", kind: "brain_run", run: {
    run_id: "run-strip000001", state: "testing", auto_land_main: true, steps: [{ state: "coding", at: 1 }], active: true,
  } }, ctx));
  const stages = coding.filter((node) => node.attrs.class === "run-stage");
  assert.deepEqual(stages.map((node) => node.attrs.text), ["Worktree", "Coding", "Tests", "Review", "Land on main"]);
  assert.deepEqual(stages.map((node) => node.attrs["data-status"]), ["done", "done", "current", "pending", "pending"]);
  assert.ok(coding.some((node) => node.tag === "details" && node.attrs.text === "Details"));
  const finished = walk(cards.renderCard({ id: "brain-run-done", kind: "brain_run", run: { run_id: "run-strip000002", state: "committed" } }, ctx));
  assert.ok(finished.filter((node) => node.attrs.class === "run-stage").every((node) => node.attrs["data-status"] === "done"));
  console.log("APRIL Fix Code run card: PASS");
}
main().catch((error) => { console.error(error); process.exitCode = 1; });
