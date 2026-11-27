"use strict";

// Conversation cards: approval, work, result, needs-input and error.
//
// A card never decides whether something is allowed. Approval cards render
// exactly what Core put in the approval record and send only the approval ID
// back. "Approve" is always a button: spoken or typed agreement never
// approves (AGENTS.md: a casual "yes" is not an approval).
(function (root) {
  const U = root.AprilUI;
  const h = U.h;

  const FRIENDLY = {
    connection_required: "April needs an AI connection before it can answer.",
    paid_consent_required: "This needs paid API use, which is turned off.",
    spend_cap_reached: "Your spending limit for this period has been reached.",
    provider_timeout: "The AI provider did not respond in time. Nothing was sent elsewhere.",
    provider_unavailable: "The AI provider is unavailable right now. Nothing was sent elsewhere.",
    network: "April Core is not reachable.",
    auth: "April could not authenticate. Reopen the app.",
    speech_not_configured: "Voice needs a speech provider. Set one up in Settings.",
  };

  const RECOVERY_FOR_CODE = {
    connection_required: { label: "Open connections", target: "settings/connections" },
    paid_consent_required: { label: "Review paid use", target: "settings/connections" },
    spend_cap_reached: { label: "Open usage", target: "settings/usage" },
    speech_not_configured: { label: "Open voice settings", target: "settings/voice" },
  };

  function approvalStatusText(card, stillPending) {
    if (card.status === "approved") return "Approved. " + (card.evidence || "April is carrying it out.");
    if (card.status === "denied") return "Denied. Nothing was done.";
    if (!stillPending) return "No longer waiting. It was approved, denied or expired elsewhere.";
    return null;
  }

  function renderApproval(card, ctx) {
    const ap = card.approval || {};
    const desc = U.describeApproval(ap);
    const stillPending = ctx.state.approvals.some(function (a) { return a.id === ap.id; }) || !ctx.approvalsLoaded;
    const done = card.status === "approved" || card.status === "denied" || !stillPending;
    const node = h("article", {
      class: "card card-approval" + (done ? " card-muted" : ""),
      "aria-label": "Approval needed: " + desc.title,
    });
    node.append(h("h3", { class: "card-title", text: done ? desc.title : "Needs your approval: " + desc.title }));
    if (desc.lines.length) {
      const list = h("ul", { class: "card-lines" });
      desc.lines.forEach(function (line) { list.append(h("li", { text: line })); });
      node.append(list);
    }
    const expires = ap.expires_at ? "Expires " + U.timeOfDay(ap.expires_at) : "";
    node.append(h("p", { class: "card-status", text: desc.risk + ". One time, this exact action only." + (expires ? " " + expires + "." : "") }));
    const kv = h("dl", { class: "kv" });
    [["Tool", ap.tool], ["Approval ID", ap.id], ["Digest", ap.canonical_hash], ["Level", ap.permission_level], ["Risk", ap.risk_level]]
      .forEach(function (pair) {
        if (pair[1] === undefined || pair[1] === null || pair[1] === "") return;
        kv.append(h("dt", { text: pair[0] }), h("dd", { text: String(pair[1]) }));
      });
    node.append(U.disclosure("Details", kv));
    const status = approvalStatusText(card, stillPending);
    if (status) {
      node.append(h("p", { class: "card-status", role: "status", text: status }));
      return node;
    }
    node.append(h("div", { class: "card-actions" }, [
      U.button("Deny", async function () {
        const r = await ctx.core.post("/tools/deny", { approval_id: ap.id });
        if (!r.ok) { U.toast("Could not deny: " + r.error.message, "error"); return; }
        ctx.store.dispatch({ type: "CARD_UPSERT", card: { id: card.id, status: "denied" } });
        ctx.refresh("approvals");
      }, { kind: "quiet" }),
      U.button("Approve", async function () {
        const r = await ctx.core.post("/tools/approve", { approval_id: ap.id });
        if (!r.ok) { U.toast("Not approved: " + r.error.message, "error"); ctx.refresh("approvals"); return; }
        const result = r.data && (r.data.result || r.data);
        const evidence = result && result.final_message ? String(result.final_message).slice(0, 300)
          : r.data && r.data.playbook_run ? "Routine resumed (" + r.data.playbook_run.status + ")." : null;
        ctx.store.dispatch({ type: "CARD_UPSERT", card: { id: card.id, status: "approved", evidence: evidence } });
        ctx.refresh("approvals");
        ctx.refresh("work");
      }, { kind: "primary" }),
    ]));
    return node;
  }

  function recoveryButtons(list, code, ctx) {
    const buttons = [];
    (list || []).forEach(function (rec) {
      if (!rec || !rec.label) return;
      buttons.push(U.button(String(rec.label), function () { return ctx.recover(rec); }, { kind: "small" }));
    });
    const fallback = RECOVERY_FOR_CODE[code];
    if (!buttons.length && fallback) {
      buttons.push(U.button(fallback.label, function () { ctx.open(fallback.target); }, { kind: "small" }));
    }
    return buttons;
  }

  function renderError(card, ctx) {
    const node = h("article", { class: "card card-error", role: "alert" });
    node.append(h("h3", { class: "card-title", text: FRIENDLY[card.code] || "That didn't work" }));
    if (card.message && card.message !== FRIENDLY[card.code]) node.append(h("p", { class: "card-status", text: card.message }));
    const actions = recoveryButtons(card.recovery, card.code, ctx);
    if (actions.length) node.append(h("div", { class: "card-actions" }, actions));
    return node;
  }

  function renderNeedsInput(card) {
    const resolved = card.status === "resolved";
    return h("article", { class: "card" + (resolved ? " card-muted" : "") }, [
      h("h3", { class: "card-title", text: card.question || "April needs one more detail" }),
      h("p", { class: "card-status", text: resolved ? "Answered." : "Reply below, by typing or speaking." }),
    ]);
  }

  function renderWork(card, ctx) {
    const item = ctx.state.work.find(function (w) { return w.id === card.workId || w.source_id === card.workId; });
    const node = h("article", { class: "card" });
    node.append(h("h3", { class: "card-title", text: (item && item.title) || card.title || "Working" }));
    if (item && item.stages && item.stages.length) {
      const list = h("ol", { class: "stages" });
      item.stages.forEach(function (s) { list.append(h("li", { class: "stage", "data-state": s.state, text: s.name })); });
      node.append(list);
    } else {
      node.append(h("p", { class: "card-status", text: card.stage || (item ? workStateWord(item.state) : "Started") }));
    }
    node.append(h("div", { class: "card-actions" }, [
      U.button("Open inbox", function () { ctx.open("drawer/inbox"); }, { kind: "small" }),
    ]));
    return node;
  }

  function renderResult(card) {
    const ev = card.evidence || {};
    const summary = ev.summary || (ev.kind ? "Done: " + ev.kind + (ev.id ? " " + U.shortId(ev.id) : "") : "Done.");
    return h("article", { class: "card card-done" }, [h("p", { class: "card-status", text: summary })]);
  }

  // Plain-language text for the fixed reason codes a Fix code run can stop with.
  const RUN_REASON_TEXT = {
    project_run_active: "Another Fix code run on this project is still open.",
    cli_not_signed_in: "Codex or Claude Code is not signed in for APRIL. Check Connections.",
    cli_not_found: "APRIL could not find the Codex or Claude Code CLI.",
    cli_unsafe: "The coding CLI's file permissions are unsafe.",
    cli_cannot_sandbox: "The coding CLI could not enforce its sandbox.",
    cli_timeout: "The coding CLI timed out.",
    cli_failed: "The coding CLI exited with an error.",
    cli_output_invalid: "The coding CLI returned an unreadable answer.",
    cli_output_too_large: "The coding CLI produced too much output.",
    cli_interrupted: "The coding CLI stopped before finishing.",
    rate_limited: "The provider rate-limited the request.",
    timeout: "A step took too long.",
    provider_unavailable: "A provider was unavailable.",
    worktree_unavailable: "The run's worktree is missing.",
    worktree_create_failed: "Git could not create the worktree.",
    worktree_path_invalid: "The worktree folder is not usable.",
    branch_exists: "An APRIL branch with the same name already exists.",
    diff_failed: "APRIL could not read the worktree diff.",
    validation_failed: "The Fix code workflow is invalid.",
    project_required: "No project is selected for Fix code.",
    checks_not_approved: "Tests or review did not pass.",
    internal_error: "APRIL hit an internal error.",
    app_restart: "APRIL restarted during the run.",
  };
  const HEAL_STOP_TEXT = {
    no_progress: "Self-healing stopped: the last attempt failed the same way.",
    healing_budget_exhausted: "Self-healing used its budget.",
  };

  function runReasonText(code) {
    return RUN_REASON_TEXT[String(code || "")] || null;
  }

  function dedupeSteps(steps) {
    return steps.filter(function (step, index) { return index === 0 || !steps[index - 1] || steps[index - 1].state !== step.state; });
  }

  // One quiet line while APRIL reads a repository ("Reading Demonhari/april · 12s").
  function renderActivity(card) {
    const stage = String(card.stage || "reading");
    const repo = String(card.repo || "the repository");
    const seconds = Number(card.seconds || 0);
    const text = stage === "opening" ? "Opening " + repo + "…"
      : stage === "reading" ? "Reading " + repo + (seconds > 0 ? " · " + seconds + "s" : "…")
      : stage === "done" ? "Read " + repo
      : "Couldn't read " + repo;
    return h("div", { class: "activity-strip", "data-stage": stage, role: "status", "aria-live": "polite" }, [
      h("span", { class: "activity-dot", "aria-hidden": "true" }),
      h("span", { class: "activity-text", text: text }),
    ]);
  }

  // Compact progress for a Fix code run: Worktree · Coding · Tests · Review · Land/Approve.
  const RUN_STAGES = [["worktree", "Worktree"], ["coding", "Coding"], ["testing", "Tests"], ["reviewing", "Review"], ["finish", "Approval"]];
  const STAGE_INDEX = { created: 0, worktree: 0, coding: 1, fixing: 1, healing: 1, testing: 2, reviewing: 3, awaiting_review_choice: 3, awaiting_approval: 4, committing: 4, committed: 5, needs_decision: 3 };

  function runStrip(run, state) {
    const reached = STAGE_INDEX[state] !== undefined ? STAGE_INDEX[state] : -1;
    const stopped = ["failed", "cancelled", "rejected", "interrupted", "needs_decision"].includes(state);
    const finishLabel = run.auto_land_main === true || run.landed === true ? "Land on main" : "Approval";
    return h("ol", { class: "run-strip", "aria-label": "Run progress" }, RUN_STAGES.map(function (stage, index) {
      let status = index < reached ? "done" : index === reached ? (stopped ? "stopped" : state === "committed" ? "done" : "current") : "pending";
      if (state === "committed") status = "done";
      return h("li", { class: "run-stage", "data-status": status, text: stage[0] === "finish" ? finishLabel : stage[1] });
    }));
  }

  function renderBrainRun(card, ctx) {
    const run = card.run || {};
    const state = String(run.state || "created");
    const words = { created: "Queued", worktree: "Worktree ready", coding: "Coding", testing: "Running tests", reviewing: "Reviewing", fixing: "Fixing", needs_decision: "Needs your decision", awaiting_approval: "Waiting for your approval", committing: "Committing", committed: "Committed", rejected: "Rejected", failed: "Stopped safely", cancelled: "Cancelled", interrupted: "Interrupted", healing: "Self-healing" };
    const article = h("article", { class: "card card-brain-run", "data-run-id": run.run_id || "", "data-run-state": state });
    article.append(h("h3", { class: "card-title", text: "Fix code · " + (words[state] || "Running") }));
    article.append(runStrip(run, state));
    const details = h("div", { class: "brain-run-details" });
    if (run.branch) details.append(h("p", { class: "card-status", text: "Branch: " + run.branch }));
    if (Array.isArray(run.steps)) details.append(h("ol", { class: "brain-run-steps" }, dedupeSteps(run.steps).map(function (step) {
      const at = Number(step.at || 0) * 1000;
      const elapsed = at > 0 ? Math.max(0, Math.round((Date.now() - at) / 1000)) + "s ago" : "";
      return h("li", { "data-state": String(step.state || ""), text: String(step.state || "Step").replace(/_/g, " ") + (elapsed ? " · " + elapsed : "") });
    })));
    const healingAttempt = Number(run.healing_attempt || 0);
    const healingMax = Number(run.healing_max_attempts || 0);
    if (state === "healing") {
      const wait = Math.max(0, Math.round(Number(run.healing_next_at || 0) - Date.now() / 1000));
      const cause = runReasonText(run.healing_reason) || "The last attempt did not finish.";
      const next = run.healing_kind === "code" ? "Diagnosing, then trying a revised fix." : (wait > 0 ? "Retrying in " + wait + "s." : "Retrying now.");
      article.append(h("section", { class: "brain-run-healing", "data-run-healing": "true", "aria-live": "polite" }, [
        h("strong", { text: "Self-healing · attempt " + healingAttempt + (healingMax ? " of " + healingMax : "") }),
        h("p", { text: cause + " " + next }),
      ]));
    } else if (healingAttempt > 0) {
      const stopped = HEAL_STOP_TEXT[String(run.healing_stopped || "")];
      article.append(h("p", { class: "card-status", "data-run-healing": "true", text: (stopped ? stopped + " " : "") + "Self-healing attempts: " + healingAttempt + (healingMax ? " of " + healingMax : "") + "." }));
    }
    if (["failed", "interrupted"].includes(state) && run.reason) {
      article.append(h("p", { class: "card-status brain-run-reason", "data-run-reason": String(run.reason), text: runReasonText(run.reason) || "Stopped with code " + String(run.reason) + "." }));
    }
    if (state === "failed" && run.reason === "project_run_active" && run.blocking_run_id) {
      article.append(h("p", { class: "help", text: "It is waiting for your decision. Reject it to free the project, or open its card from that conversation." }));
    }
    if (Array.isArray(run.healing_attempts) && run.healing_attempts.length) article.append(U.disclosure("Self-healing history", h("ol", {}, run.healing_attempts.map(function (item) {
      return h("li", { text: "Attempt " + String(item.attempt) + " · " + (runReasonText(item.reason) || String(item.reason)) });
    }))));
    if (run.healing_plan) article.append(U.disclosure("Self-healing plan", h("pre", { class: "brain-run-plan", text: String(run.healing_plan).slice(0, 2000) })));
    if (run.diff_stats) details.append(h("pre", { class: "brain-run-stats", text: String(run.diff_stats).slice(0, 20000) }));
    article.append(U.disclosure("Details", details));
    const commands = run.test_summary && Array.isArray(run.test_summary.commands) ? run.test_summary.commands : [];
    const failedCommands = commands.filter(function (item) { return item && Number(item.exit_code) !== 0; });
    const reviewFailed = !!run.review_verdict && !["approve", "skipped"].includes(String(run.review_verdict));
    const checksFailed = failedCommands.length > 0 || run.test_summary && run.test_summary.passed === false || reviewFailed || state === "needs_decision";
    if (checksFailed) {
      const details = failedCommands.map(function (item) { return "Command " + String(item.argv_index) + " · exit " + String(item.exit_code); });
      if (reviewFailed) details.push("Review " + String(run.review_verdict) + " · " + (Array.isArray(run.review_findings) ? run.review_findings.length : 0) + " finding(s)");
      article.append(h("section", { class: "brain-run-failure-banner", role: "alert", "data-run-failure": "true" }, [
        h("strong", { text: state === "needs_decision" ? "Run stopped: needs your decision" : "Checks need attention" }),
        h("ul", {}, details.map(function (detail) { return h("li", { text: detail }); })),
      ]));
    }
    if (run.test_summary) article.append(h("p", { class: "card-status", text: (run.test_summary.passed ? "Tests passed" : "Tests failed") + " · " + commands.length + " command(s)" }));
    if (run.review_verdict) article.append(h("p", { class: "card-status", text: "Review: " + String(run.review_verdict) + " · " + (Array.isArray(run.review_findings) ? run.review_findings.length : 0) + " finding(s)" }));
    if (run.review_fallback_used) article.append(h("p", { class: "card-status", text: "Reviewer fallback used: " + String(run.review_provider || "configured CLI") }));
    if (state === "awaiting_review_choice") article.append(h("p", { class: "card-status", text: "The reviewer's daily limit is reached. Choose how to continue." }));
    if (Array.isArray(run.review_findings) && run.review_findings.length) article.append(U.disclosure("Review findings", h("ul", {}, run.review_findings.map(function (finding) {
      return h("li", {}, [U.button(String(finding.file) + ":" + String(finding.line), async function () {
        let diff = card.diff;
        if (!diff) {
          const result = await ctx.core.get("/brain/runs/" + encodeURIComponent(run.run_id));
          if (!result.ok) return;
          diff = String(result.data.diff || "");
        }
        const lines = diff.split("\n");
        const header = lines.findIndex(function (line) { return line === "+++ b/" + String(finding.file); });
        let start = Math.max(0, header);
        let newLine = null;
        for (let index = Math.max(0, header + 1); index < lines.length; index += 1) {
          const hunk = lines[index].match(/^@@ .* \+(\d+)/);
          if (hunk) { newLine = Number(hunk[1]); continue; }
          if (lines[index].startsWith("+++ b/")) break;
          if (newLine === Number(finding.line)) { start = Math.max(header, index - 10); break; }
          if (newLine !== null && !lines[index].startsWith("-")) newLine += 1;
        }
        ctx.store.dispatch({ type: "CARD_UPSERT", card: { id: card.id, run: run, diff: diff, diffStartLine: start, diffLinesShown: start + 400 } });
      }, { kind: "small" }), " · " + String(finding.severity) + " · " + String(finding.reason)]);
    }))));
    if (card.diff) {
      const lines = String(card.diff).split("\n"); const start = Number(card.diffStartLine || 0); const shown = Number(card.diffLinesShown || 400);
      article.append(U.disclosure("View diff", h("div", { class: "brain-run-diff-wrap" }, [h("pre", { class: "brain-run-diff", text: lines.slice(start, shown).join("\n") }), shown < lines.length ? U.button("Load next 400 lines", function () { ctx.store.dispatch({ type: "CARD_UPSERT", card: { id: card.id, diffLinesShown: shown + 400 } }); }, { kind: "small" }) : null])));
    } else article.append(U.button("View diff", async function () {
      const result = await ctx.core.get("/brain/runs/" + encodeURIComponent(run.run_id));
      if (!result.ok) { U.toast("Run details could not be loaded.", "error"); return; }
      ctx.store.dispatch({ type: "CARD_UPSERT", card: { id: card.id, run: result.data, diff: result.data.diff || "", diffLinesShown: 400 } });
    }, { kind: "small" }));
    const actions = [];
    const settled = run.active !== true;
    if (state === "needs_decision" && settled) {
      const retryNotes = h("textarea", { class: "input", rows: "2", maxlength: "2000", "aria-label": "Retry notes", placeholder: "Optional notes for one additional coding round" });
      actions.push(retryNotes);
      actions.push(U.button("Retry with notes", async function () {
        const result = await ctx.core.post("/brain/runs/" + encodeURIComponent(run.run_id) + "/retry", { notes: retryNotes.value.trim() });
        if (!result.ok) U.toast("This run could not be retried.", "error");
      }, { kind: "primary" }));
      const override = h("input", { type: "checkbox", "aria-label": "Approve despite failures", "data-approve-despite-failures": "true" });
      const approveLabel = h("label", { class: "field brain-run-override" }, [override, "Approve despite failures"]);
      actions.push(approveLabel);
      const approve = U.button("Approve despite failures", async function () {
        if (!override.checked || typeof root.confirm !== "function" || !root.confirm("Continue to the locked commit approval despite failed tests or review findings? This will commit on the APRIL branch.")) return;
        const result = await ctx.core.post("/brain/runs/" + encodeURIComponent(run.run_id) + "/approve-despite-failures", { confirm: true });
        if (!result.ok) U.toast("Run could not continue.", "error");
      }, { kind: "primary" });
      approve.disabled = true;
      override.addEventListener("change", function () { approve.disabled = !override.checked; });
      actions.push(approve);
      actions.push(U.button("Reject", async function () {
        if (typeof root.confirm !== "function" || !root.confirm("Reject this run and remove its worktree?")) return;
        await ctx.core.post("/brain/runs/" + encodeURIComponent(run.run_id) + "/reject", {});
      }, { kind: "quiet" }));
    }
    if ((state === "interrupted" || (state === "failed" && run.retryable === true)) && settled) {
      actions.push(U.button("Retry from last completed step", async function () {
        const result = await ctx.core.post("/brain/runs/" + encodeURIComponent(run.run_id) + "/retry", {});
        if (!result.ok) U.toast("This run cannot be retried with the current workflow or project.", "error");
      }, { kind: "primary" }));
      if (state === "interrupted") actions.push(U.button("Cancel", function () { return ctx.core.post("/brain/runs/" + encodeURIComponent(run.run_id) + "/cancel", {}); }, { kind: "small" }));
    }
    if (state === "failed" && run.reason === "project_run_active" && run.blocking_run_id) {
      actions.push(U.button("Reject blocking run", async function () {
        if (typeof root.confirm !== "function" || !root.confirm("Reject the open run on this project and remove its worktree? Its uncommitted changes are discarded.")) return;
        const result = await ctx.core.post("/brain/runs/" + encodeURIComponent(run.blocking_run_id) + "/reject", {});
        if (!result.ok) U.toast("The blocking run could not be rejected.", "error"); else U.toast("Blocking run rejected. Send your fix again.");
      }, { kind: "small" }));
    }
    if (state === "awaiting_review_choice") {
      const choose = function (choice) { return ctx.core.post("/brain/runs/" + encodeURIComponent(run.run_id) + "/review-choice", { choice: choice }); };
      actions.push(U.button("Skip review", function () { return choose("skip_review"); }, { kind: "small" }));
      actions.push(U.button("Wait until tomorrow", function () { return choose("wait"); }, { kind: "small" }));
      if (run.review_fallback_available) actions.push(U.button("Use configured fallback", function () { return choose("use_fallback"); }, { kind: "small" }));
    }
    if (state === "awaiting_approval") {
      actions.push(U.button("Approve", async function () { if (typeof root.confirm !== "function" || !root.confirm("Approve this reviewed change for a commit on its APRIL branch?")) return; const result = await ctx.core.post("/brain/runs/" + encodeURIComponent(run.run_id) + "/approve", { confirm: true }); if (!result.ok) U.toast("Run could not be approved.", "error"); }, { kind: "primary" }));
      actions.push(U.button("Reject", async function () { if (typeof root.confirm !== "function" || !root.confirm("Reject this run and remove its worktree?")) return; await ctx.core.post("/brain/runs/" + encodeURIComponent(run.run_id) + "/reject", {}); }, { kind: "quiet" }));
    }
    if (["created", "worktree", "coding", "testing", "reviewing", "fixing", "healing", "awaiting_approval", "awaiting_review_choice"].includes(state)) actions.push(U.button("Cancel", function () { return ctx.core.post("/brain/runs/" + encodeURIComponent(run.run_id) + "/cancel", {}); }, { kind: "small" }));
    if (run.worktree_path) actions.push(U.button("Open worktree in Finder", async function () { const api = root.pywebview && root.pywebview.api; if (!api || !api.open_brain_worktree || !(await api.open_brain_worktree(run.run_id))) U.toast("Worktree could not be opened.", "error"); }, { kind: "small" }));
    if (run.branch) actions.push(U.button("Copy branch name", async function () { try { await root.navigator.clipboard.writeText(String(run.branch)); U.toast("Branch name copied."); } catch (_error) { U.toast("Clipboard is unavailable.", "error"); } }, { kind: "small" }));
    if (run.cleanup_available) actions.push(U.button("Remove worktree", function () { return ctx.core.post("/brain/runs/" + encodeURIComponent(run.run_id) + "/cleanup", {}); }, { kind: "small" }));
    const LAND_FAILED_TEXT = { main_moved: "main moved while the run was working", land_push_failed: "git could not push to main", land_fetch_failed: "git could not fetch main", land_not_allowed: "landing is not allowed for this run" };
    if (run.landed === true) {
      const sha = typeof run.landed_commit === "string" && run.landed_commit ? " · " + run.landed_commit.slice(0, 7) : "";
      article.append(h("p", { class: "card-status brain-run-landed", "data-run-landed": "true", text: "Landed on " + String(run.landed_branch || "main") + sha + (run.auto_approved ? " · approved automatically (tests passed, Claude Code approved)" : "") }));
    } else if (run.land_failed) {
      article.append(h("p", { class: "card-status brain-run-reason", "data-run-land-failed": String(run.land_failed), text: "Not landed on main: " + (LAND_FAILED_TEXT[String(run.land_failed)] || String(run.land_failed)) + ". Merge the branch yourself." }));
    }
    if (run.is_self) article.append(h("p", { class: "card-status", text: run.landed === true ? "Run ./update.sh to install it." : "Merge, then run ./update.sh yourself." }));
    if (actions.length) article.append(h("div", { class: "card-actions" }, actions));
    return article;
  }

  function workStateWord(state) {
    return {
      queued: "Queued",
      running: "Running",
      waiting_for_you: "Waiting for you",
      waiting_for_provider: "Waiting for a connection",
      completed: "Done",
      failed: "Failed",
      cancelled: "Cancelled",
      interrupted: "Interrupted",
    }[state] || "Unknown";
  }

  function workTone(state) {
    if (state === "completed") return "ok";
    if (state === "failed" || state === "interrupted") return "bad";
    if (state === "waiting_for_you" || state === "waiting_for_provider") return "warn";
    if (state === "running" || state === "queued") return "live";
    return null;
  }

  function renderCard(card, ctx) {
    switch (card.kind) {
      case "approval": return renderApproval(card, ctx);
      case "error": return renderError(card, ctx);
      case "needs_input": return renderNeedsInput(card, ctx);
      case "work": return renderWork(card, ctx);
      case "brain_run": return renderBrainRun(card, ctx);
      case "activity": return renderActivity(card, ctx);
      case "result": return renderResult(card, ctx);
      default: return null;
    }
  }

  const api = {
    FRIENDLY: FRIENDLY,
    renderCard: renderCard,
    renderApproval: renderApproval,
    workStateWord: workStateWord,
    workTone: workTone,
  };
  root.AprilCards = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
