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
