"use strict";

// Single state store for the APRIL assistant shell.
//
// Pure and DOM-free so it can be unit tested under Node. The store holds what
// Core told us; it never computes permission levels, intents or provider
// health on its own. The orb state is derived from this data, never stored.
(function (root) {
  const ORB_LABELS = {
    offline: "Offline",
    listening: "Listening",
    transcribing: "Transcribing",
    speaking: "Speaking",
    thinking: "Thinking",
    waiting: "Waiting for you",
    attention: "Needs attention",
    working: "Working",
    idle: "Ready",
  };

  const ACTIVE_WORK = new Set(["queued", "running"]);
  const ATTENTION_WORK = new Set(["failed", "interrupted", "waiting_for_provider"]);

  function initialState() {
    return {
      session: { ready: false, surface: "desktop", tokenSource: null },
      online: true,
      features: defaultFeatures(),
      conversation: { id: null, title: null, projectId: null, timeline: [], streaming: false },
      conversations: [],
      cards: {},
      approvals: [],
      work: [],
      projects: [],
      activeProjectId: null,
      repo: null,
      connections: null,
      brain: null,
      voice: { mic: "idle", speaking: false, readAloud: false, speechAvailable: null, autoSendMs: 2000 },
      conversationMode: { state: "off", chatVisible: true },
      lastError: null,
      seenAttention: [],
      ui: { drawer: null, sheet: null },
    };
  }

  function defaultFeatures() {
    return {
      chat_origin: false,
      conversations: false,
      active_project: false,
      work: false,
      events: false,
      connections: false,
      speech: { transcribe: false, speak: false },
      usage: false,
      hosted_readiness: false,
      developer_preview: false,
      actions: false,
    };
  }

  // Accept only known boolean flags from the server, defaulting to false.
  function normalizeFeatures(raw) {
    const base = defaultFeatures();
    if (!raw || typeof raw !== "object") return base;
    Object.keys(base).forEach(function (key) {
      if (key === "speech") {
        const speech = raw.speech && typeof raw.speech === "object" ? raw.speech : {};
        base.speech = { transcribe: speech.transcribe === true, speak: speech.speak === true };
      } else {
        base[key] = raw[key] === true;
      }
    });
    return base;
  }

  function replaceTimelineItem(timeline, id, update) {
    return timeline.map(function (item) {
      return item.id === id ? Object.assign({}, item, update(item)) : item;
    });
  }

  function reduce(state, action) {
    switch (action.type) {
      case "SESSION_READY":
        return Object.assign({}, state, {
          session: { ready: true, surface: action.surface || "desktop", tokenSource: action.tokenSource || null },
        });
      case "ONLINE":
        return state.online === action.online ? state : Object.assign({}, state, { online: action.online });
      case "FEATURES":
        return Object.assign({}, state, { features: normalizeFeatures(action.features) });
      case "REPO":
        return Object.assign({}, state, { repo: action.repo || null });
      case "CONVERSATION_NEW":
        return Object.assign({}, state, {
          repo: null,
          conversation: { id: action.id, title: null, projectId: state.activeProjectId, timeline: [], streaming: false },
          cards: {},
          lastError: null,
        });
      case "CONVERSATION_LOADED":
        return Object.assign({}, state, {
          repo: null,
          conversation: {
            id: action.id,
            title: action.title || null,
            projectId: action.projectId || null,
            timeline: (action.messages || []).map(function (m) {
              return {
                id: "m-" + m.id,
                kind: "message",
                role: m.role === "user" ? "user" : "assistant",
                text: String(m.content || ""),
                origin: m.origin || "text",
                status: "done",
              };
            }),
            streaming: false,
          },
          cards: {},
        });
      case "CONVERSATION_RESTORE":
        return Object.assign({}, state, {
          conversation: Object.assign({}, action.conversation, { streaming: false }),
          cards: action.cards || {},
          lastError: null,
        });
      case "CONVERSATIONS":
        return Object.assign({}, state, { conversations: action.list || [] });
      case "CONVERSATION_TOUCH": {
        const others = state.conversations.filter(function (c) { return c.id !== action.entry.id; });
        return Object.assign({}, state, { conversations: [action.entry].concat(others) });
      }
      case "TIMELINE_ADD":
        return Object.assign({}, state, {
          conversation: Object.assign({}, state.conversation, {
            timeline: state.conversation.timeline.concat([action.item]),
          }),
        });
      case "MESSAGE_APPEND":
        return Object.assign({}, state, {
          conversation: Object.assign({}, state.conversation, {
            timeline: replaceTimelineItem(state.conversation.timeline, action.id, function (item) {
              return { text: (item.text || "") + action.text };
            }),
          }),
        });
      case "MESSAGE_FINAL_TEXT":
        return Object.assign({}, state, {
          conversation: Object.assign({}, state.conversation, {
            timeline: replaceTimelineItem(state.conversation.timeline, action.id, function (item) {
              return item.text ? {} : { text: action.text };
            }),
          }),
        });
      case "MESSAGE_STATUS":
        return Object.assign({}, state, {
          conversation: Object.assign({}, state.conversation, {
            timeline: replaceTimelineItem(state.conversation.timeline, action.id, function () {
              return { status: action.status };
            }),
          }),
        });
      case "STREAMING":
        return Object.assign({}, state, {
          conversation: Object.assign({}, state.conversation, { streaming: action.streaming }),
        });
      case "CARD_UPSERT": {
        const cards = Object.assign({}, state.cards);
        const existing = cards[action.card.id];
        cards[action.card.id] = Object.assign({}, existing || {}, action.card);
        let timeline = state.conversation.timeline;
        if (!existing && action.inline !== false) {
          timeline = timeline.concat([{ id: "c-" + action.card.id, kind: "card", cardId: action.card.id }]);
        }
        return Object.assign({}, state, {
          cards: cards,
          conversation: Object.assign({}, state.conversation, { timeline: timeline }),
        });
      }
      case "CARD_RESOLVE": {
        if (!state.cards[action.id]) return state;
        const cards = Object.assign({}, state.cards);
        cards[action.id] = Object.assign({}, cards[action.id], { status: "resolved" });
        return Object.assign({}, state, { cards: cards });
      }
      case "APPROVALS":
        return Object.assign({}, state, { approvals: action.list || [] });
      case "WORK":
        return Object.assign({}, state, { work: action.items || [] });
      case "PROJECTS":
        return Object.assign({}, state, { projects: action.list || [] });
      case "ACTIVE_PROJECT":
        return Object.assign({}, state, {
          activeProjectId: action.id || null,
          conversation: Object.assign({}, state.conversation, { projectId: action.id || null }),
        });
      case "CONNECTIONS":
        return Object.assign({}, state, { connections: action.data || null });
      case "BRAIN":
        return Object.assign({}, state, { brain: action.data || null });
      case "VOICE":
        return Object.assign({}, state, { voice: Object.assign({}, state.voice, action.patch) });
      case "CONVERSATION_MODE":
        return Object.assign({}, state, { conversationMode: Object.assign({}, state.conversationMode, action.patch || {}) });
      case "ERROR":
        return Object.assign({}, state, { lastError: action.error || null });
      case "CLEAR_ERROR":
        return state.lastError ? Object.assign({}, state, { lastError: null }) : state;
      case "ATTENTION_SEEN":
        return Object.assign({}, state, { seenAttention: attentionIds(state) });
      case "UI":
        return Object.assign({}, state, { ui: Object.assign({}, state.ui, action.patch) });
      default:
        return state;
    }
  }

  function attentionIds(state) {
    return state.work
      .filter(function (w) { return ATTENTION_WORK.has(w.state); })
      .map(function (w) { return w.id; });
  }

  // Count shown on the attention badge: every pending approval plus failed or
  // interrupted work the user has not looked at yet.
  function attentionCount(state) {
    const seen = new Set(state.seenAttention);
    const unseenWork = attentionIds(state).filter(function (id) { return !seen.has(id); });
    return state.approvals.length + unseenWork.length;
  }

  function hasNeedsInput(state) {
    return Object.keys(state.cards).some(function (id) {
      const card = state.cards[id];
      return card.kind === "needs_input" && card.status !== "resolved";
    });
  }

  // The orb is decoration over this word. Order matters: the most immediate
  // thing the user is doing or waiting for wins.
  function deriveOrb(state) {
    let key = "idle";
    if (!state.online) key = "offline";
    else if (state.voice.mic === "listening") key = "listening";
    else if (state.voice.mic === "transcribing") key = "transcribing";
    else if (state.voice.speaking) key = "speaking";
    else if (state.conversation.streaming) key = "thinking";
    else if (state.approvals.length > 0 || hasNeedsInput(state)) key = "waiting";
    else if (state.lastError || attentionCount(state) > 0) key = "attention";
    else if (state.work.some(function (w) { return ACTIVE_WORK.has(w.state); })) key = "working";
    let label = ORB_LABELS[key];
    if (key === "working") {
      const n = state.work.filter(function (w) { return ACTIVE_WORK.has(w.state); }).length;
      label = n === 1 ? "Working on 1 task" : "Working on " + n + " tasks";
    }
    return { key: key, label: label };
  }

  function createStore(reducer, state) {
    let current = state || initialState();
    const listeners = [];
    return {
      getState: function () { return current; },
      dispatch: function (action) {
        const next = reducer(current, action);
        if (next === current) return current;
        const previous = current;
        current = next;
        listeners.slice().forEach(function (fn) { fn(current, previous, action); });
        return current;
      },
      subscribe: function (fn) {
        listeners.push(fn);
        return function () {
          const index = listeners.indexOf(fn);
          if (index >= 0) listeners.splice(index, 1);
        };
      },
    };
  }

  const api = {
    ORB_LABELS: ORB_LABELS,
    initialState: initialState,
    defaultFeatures: defaultFeatures,
    normalizeFeatures: normalizeFeatures,
    reduce: reduce,
    deriveOrb: deriveOrb,
    attentionCount: attentionCount,
    createStore: createStore,
  };
  root.AprilStore = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
