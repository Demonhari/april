"use strict";

// Server-sent event parsing and event -> store-action mapping.
//
// Pure and DOM-free. Core's frames look like
//   event: token\ndata: {"request_id": "...", "event": "token", "payload": {...}}\n\n
// Structural events (meta, routing, agent_iteration, tool_request, usage) are
// deliberately not shown in the conversation; they stay in Details only.
(function (root) {
  function parseFrame(frame) {
    let data = "";
    let name = null;
    frame.split("\n").forEach(function (line) {
      if (line.startsWith("data:")) data += line.slice(5).trim();
      else if (line.startsWith("event:")) name = line.slice(6).trim();
    });
    if (!data) return null;
    try {
      const parsed = JSON.parse(data);
      if (!parsed || typeof parsed !== "object") return null;
      if (!parsed.event && name) parsed.event = name;
      if (!parsed.payload || typeof parsed.payload !== "object") parsed.payload = {};
      return parsed;
    } catch (_err) {
      return null;
    }
  }

  // Incremental parser: feed decoded text chunks, get complete events back.
  function createSseParser() {
    let buffer = "";
    return {
      push: function (chunk) {
        buffer += chunk.replace(/\r\n/g, "\n");
        const events = [];
        let index;
        while ((index = buffer.indexOf("\n\n")) !== -1) {
          const frame = buffer.slice(0, index);
          buffer = buffer.slice(index + 2);
          const evt = parseFrame(frame);
          if (evt) events.push(evt);
        }
        return events;
      },
    };
  }

  function text(value, limit) {
    const s = value === null || value === undefined ? "" : String(value);
    return limit && s.length > limit ? s.slice(0, limit - 1) + "…" : s;
  }

  // ctx: { messageId } — the assistant message receiving this stream.
  // Returns { actions: [...store actions], effects: [...side effects for the shell] }.
  function eventToActions(evt, ctx) {
    const actions = [];
    const effects = [];
    if (!evt || typeof evt !== "object") return { actions: actions, effects: effects };
    const p = evt.payload || {};
    const mid = ctx && ctx.messageId;
    switch (evt.event) {
      case "token":
        if (mid && p.text) actions.push({ type: "MESSAGE_APPEND", id: mid, text: String(p.text) });
        break;
      case "final_answer":
        if (mid && p.message) actions.push({ type: "MESSAGE_FINAL_TEXT", id: mid, text: String(p.message) });
        break;
      case "approval_required": {
        // Core emits either an ApprovalRecord ({id}) or a pending-approval
        // envelope ({approval_id}); both name the same exact approval.
        const raw = p.approval || {};
        const id = raw.id || raw.approval_id;
        if (id) {
          const ap = Object.assign({}, raw, { id: String(id) });
          actions.push({
            type: "CARD_UPSERT",
            card: { id: "approval-" + ap.id, kind: "approval", approval: ap, status: "pending" },
          });
        }
        effects.push({ type: "refresh", what: "approvals" });
        break;
      }
      case "error":
        actions.push({ type: "ERROR", error: { code: text(p.code || "error"), message: text(p.message, 400) } });
        actions.push({
          type: "CARD_UPSERT",
          card: {
            id: "error-" + (mid || evt.request_id || "stream"),
            kind: "error",
            code: text(p.code || "error"),
            message: text(p.message || "April could not finish this request.", 400),
            recovery: [],
          },
        });
        if (mid) actions.push({ type: "MESSAGE_STATUS", id: mid, status: "error" });
        break;
      case "done":
        if (mid) actions.push({ type: "MESSAGE_STATUS", id: mid, status: "done" });
        break;
      case "action_needs_input":
        actions.push({
          type: "CARD_UPSERT",
          card: {
            id: "input-" + (mid || "x") + "-" + text(p.capability),
            kind: "needs_input",
            capability: text(p.capability),
            param: text(p.param),
            question: text(p.question, 300),
            status: "open",
          },
        });
        break;
      case "action_started":
      case "action_progress":
        if (p.work_id) {
          actions.push({
            type: "CARD_UPSERT",
            card: {
              id: "work-" + p.work_id,
              kind: "work",
              workId: text(p.work_id),
              title: text(p.title || p.capability || "Working", 120),
              stage: text(p.stage, 120),
              detail: text(p.detail, 200),
            },
          });
          effects.push({ type: "refresh", what: "work" });
        }
        break;
      case "action_completed":
        actions.push({
          type: "CARD_UPSERT",
          card: {
            id: "result-" + (mid || "x") + "-" + text(p.capability),
            kind: "result",
            capability: text(p.capability),
            evidence: p.evidence && typeof p.evidence === "object" ? p.evidence : null,
          },
        });
        actions.push({ type: "CARD_RESOLVE", id: "input-" + (mid || "x") + "-" + text(p.capability) });
        break;
      case "action_failed":
        actions.push({
          type: "CARD_UPSERT",
          card: {
            id: "failed-" + (mid || "x") + "-" + text(p.capability),
            kind: "error",
            code: text(p.reason || "failed"),
            message: text(p.message || "That action did not complete.", 400),
            recovery: Array.isArray(p.recovery) ? p.recovery.slice(0, 4) : [],
          },
        });
        break;
      case "ui_open":
        if (p.target) effects.push({ type: "ui_open", target: text(p.target, 80) });
        break;
      case "connection_changed":
        effects.push({ type: "refresh", what: "connections" });
        break;
      default:
        // meta, routing, agent_iteration, tool_request, usage: structural only.
        break;
    }
    return { actions: actions, effects: effects };
  }

  // Map a ui_open target to a shell route. Unknown targets are ignored.
  const SETTINGS_SECTIONS = [
    "connections", "voice", "memory", "reminders", "routines", "usage", "diagnostics", "advanced",
  ];
  function routeForTarget(target) {
    if (target === "settings") return { sheet: "settings/connections" };
    if (target.startsWith("settings/")) {
      const section = target.slice(9);
      return SETTINGS_SECTIONS.indexOf(section) >= 0 ? { sheet: target } : null;
    }
    if (["drawer/conversations", "drawer/projects", "drawer/inbox"].indexOf(target) >= 0) {
      return { drawer: target.slice(7) };
    }
    if (target.startsWith("review/")) return { review: target.slice(7) };
    return null;
  }

  const api = {
    parseFrame: parseFrame,
    createSseParser: createSseParser,
    eventToActions: eventToActions,
    routeForTarget: routeForTarget,
    SETTINGS_SECTIONS: SETTINGS_SECTIONS,
  };
  root.AprilEvents = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
