"use strict";

// April assistant shell: one conversation, one orb, every capability on demand.
//
// Security rules carried over from the classic desktop:
//   * The Core token is held in memory only (TOKEN below and the Core client's
//     closure). It is never written to storage, cookies, the DOM or a log.
//   * No authenticated request is made until acquireToken() has succeeded.
//   * Approvals are buttons on cards. Typed or spoken agreement never approves.
// The only browser storage used is "april.prefs" for display preferences
// (auto-send delay, read-aloud, hide orb); it never holds the token or content.
(function (root) {
  const S = root.AprilStore;
  const E = root.AprilEvents;
  const U = root.AprilUI;
  const C = root.AprilCards;
  const P = root.AprilPanels;
  const V = root.AprilVoice;
  const VoiceCommands = root.AprilVoiceCommands;
  const ConversationController = root.AprilConversationController;
  const h = U.h;

  let TOKEN = "";
  let tokenSource = null;
  let core = null;
  const store = S.createStore(S.reduce);
  const sessionConversations = new Map();
  const nodes = new Map();
  let renderedConversationId = null;
  let approvalsLoaded = false;
  const cardedApprovals = new Set();
  let streamAbort = null;
  let conversation = null;
  let conversationStarting = false;
  let conversationSettings = { enabled: false, microphone_consent: false, silence_timeout: 60, voice_brain: "openai_chatgpt_plan", show_what_i_said: false };
  let recorder = null;
  let recordStartedAt = 0;
  let toggleRecording = false;
  let handsFreeRecorder = null;
  let handsFreeStarting = false;
  let handsFreeEnabled = false;
  let handsFreeProcessing = false;
  let handsFreeFailed = false;
  let handsFreeLastSeq = 0;
  let handsFreeStatus = null;
  let handsFreeWaitingSpeech = false;
  let nativeSpeechGeneration = 0;
  let handsFreeExpectedSpeechSeq = 0;
  let handsFreeSpeechStarted = 0;
  let pendingOrigin = "text";
  let countdownTimer = null;
  let simulated = false;
  const player = V.createPlayer();
  const timers = [];

  const PREF_KEY = "april.prefs";
  const DEFAULT_PREFS = { autoSendMs: 2000, readAloud: false, orbHidden: false };
  let prefs = loadPrefs();

  const $ = function (id) { return document.getElementById(id); };
  const els = {
    app: $("app"), timeline: $("timeline"), input: $("input"), send: $("send"), mic: $("mic"), orb: $("orb"),
    composer: $("composer"), hint: $("composer-hint"), stateLabel: $("state-label"), heroState: $("hero-state"),
    greeting: $("greeting"), suggestions: $("suggestions"), projectName: $("project-name"), projectChip: $("project-chip"),
    attention: $("attention"), connection: $("connection"), connectionText: $("connection-text"),
    drawerToggle: $("drawer-toggle"), settingsOpen: $("settings-open"),
    conversationCaption: $("conversation-caption"),
  };

  // --- preferences (non-secret, per window) ---------------------------------
  function loadPrefs() {
    try {
      const raw = root.localStorage ? root.localStorage.getItem(PREF_KEY) : null;
      const parsed = raw ? JSON.parse(raw) : {};
      return Object.assign({}, DEFAULT_PREFS, {
        autoSendMs: [0, 2000, 4000].indexOf(parsed.autoSendMs) >= 0 ? parsed.autoSendMs : DEFAULT_PREFS.autoSendMs,
        readAloud: parsed.readAloud === true,
        orbHidden: parsed.orbHidden === true,
      });
    } catch (_err) {
      return Object.assign({}, DEFAULT_PREFS);
    }
  }
  function setPref(key, value) {
    prefs = Object.assign({}, prefs, { [key]: value });
    try { root.localStorage.setItem(PREF_KEY, JSON.stringify(prefs)); } catch (_err) { /* private mode */ }
    applyPrefs();
  }
  function applyPrefs() { els.app.classList.toggle("orb-hidden", prefs.orbHidden); }

  function newId() {
    if (root.crypto && root.crypto.randomUUID) return root.crypto.randomUUID();
    return String(Date.now()) + "-" + Math.random().toString(16).slice(2);
  }

  // --- context shared with cards and panels ---------------------------------
  const ctx = {
    store: store,
    get core() { return core; },
    refresh: refresh,
    open: open,
    recover: recover,
    sendMessage: function (text) { return send(text, "text"); },
    newConversation: newConversation,
    loadConversation: loadConversation,
    setRepo: setRepo,
    forgetConversation: forgetConversation,
    setActiveProject: setActiveProject,
    prefs: function () { return prefs; },
    setPref: setPref,
    refreshHeadphones: refreshHeadphones,
    setConversationSettings: function (settings) {
      conversationSettings = Object.assign({}, conversationSettings, settings || {});
      if (conversation && conversation.state !== "off") {
        if (!conversationSettings.enabled || !conversationSettings.microphone_consent) {
          void conversation.end("user_disabled");
        } else {
          conversation.timeoutMs = ({ 30: 30000, 60: 60000, 120: 120000, 300: 300000, 600: 600000 })[conversationSettings.silence_timeout] || 60000;
        }
      }
    },
    openClassic: openClassic,
  };

  function cardCtx(state) {
    return { state: state, store: store, core: core, approvalsLoaded: approvalsLoaded, refresh: refresh, open: open, recover: recover };
  }

  async function reportVerificationScreen(nativeApi, screen) {
    if (!screen || !nativeApi || typeof nativeApi.verification_screen_ready !== "function") return;
    const selectors = {
      "brain.roles": ["#layers .sheet-body[data-screen='brain'] .brain-role-card", 4],
      "brain.workflows": ["#layers .sheet-body[data-screen='brain'] .workflow-row", 1],
      "brain.test": ["#layers .sheet-body[data-screen='brain'] .workflow-test", 1],
      "brain.projects": ["#layers .sheet-body[data-screen='brain'] .brain-project-form", 1],
      "brain.projects-edit": ["#layers .sheet-body[data-screen='brain'] .brain-project-list [data-project-edit]", 1],
      "brain.setup": ["#layers .sheet-body[data-screen='brain'] .brain-fix-setup-steps li", 5],
      "brain.run-needs-decision": ["#timeline .card-brain-run[data-run-state='needs_decision']", 1],
      "brain.usage": ["#layers .sheet-body[data-screen='brain'] .brain-usage-list", 1],
      connections: ["#layers .sheet-body[data-screen='connections'] .lane", 1],
      voice: ["#layers .sheet-body[data-screen='voice'] > .help", 1],
      chat: ["#composer #input", 1],
    };
    const editor = screen.startsWith("brain.editor:");
    const spec = editor ? [".workflow-full-editor .workflow-node", 1] : selectors[screen];
    if (!spec) return;
    let exercisePassed = true;
    if (screen === "brain.projects-edit") {
      const edit = root.document.querySelector("#layers .sheet-body[data-screen='brain'] [data-project-edit='verify-ui']");
      if (!edit) exercisePassed = false;
      else {
        edit.click();
        const field = root.document.querySelector("#layers .sheet-body[data-screen='brain'] [aria-label='Test commands as JSON argv arrays']");
        const save = root.document.querySelector("#layers .sheet-body[data-screen='brain'] [data-project-save]");
        if (!field || !save) exercisePassed = false;
        else {
          field.value = JSON.stringify([["make", "desktop-js"]]);
          save.click();
          for (let attempt = 0; attempt < 40; attempt += 1) {
            const result = await core.get("/brain/projects");
            const projects = result.ok && result.data && result.data.projects || [];
            const project = projects.find(function (item) { return item.id === "verify-ui"; });
            if (project && JSON.stringify(project.test_commands) === JSON.stringify([["make", "desktop-js"]])) break;
            if (attempt === 39) exercisePassed = false;
            await new Promise(function (resolve) { root.setTimeout(resolve, 250); });
          }
        }
      }
    } else if (screen === "brain.setup") {
      const setupButton = Array.from(root.document.querySelectorAll("#layers .workflow-row button")).find(function (button) { return button.textContent === "Set up Fix code"; });
      if (!setupButton) exercisePassed = false;
      else {
        setupButton.click();
        for (let attempt = 0; attempt < 40 && !root.document.querySelector(".brain-fix-setup"); attempt += 1) {
          await new Promise(function (resolve) { root.setTimeout(resolve, 100); });
        }
        const setupRoot = root.document.querySelector(".brain-fix-setup");
        if (!setupRoot) exercisePassed = false;
        else {
          const buttons = Array.from(setupRoot.querySelectorAll("button"));
          const codex = buttons.find(function (button) { return button.textContent === "Verify Codex"; });
          const claude = buttons.find(function (button) { return button.textContent === "Verify Claude Code"; });
          const apply = buttons.find(function (button) { return button.textContent === "Apply setup and dry-run"; });
          if (!codex || !claude || !apply) exercisePassed = false;
          else {
            codex.click(); claude.click();
            for (let attempt = 0; attempt < 240; attempt += 1) {
              const rows = Array.from(setupRoot.querySelectorAll("li"));
              if (rows[1] && rows[1].textContent.startsWith("✓") && rows[2] && rows[2].textContent.startsWith("✓")) break;
              if (attempt === 239) exercisePassed = false;
              await new Promise(function (resolve) { root.setTimeout(resolve, 250); });
            }
            if (exercisePassed) {
              apply.click();
              for (let attempt = 0; attempt < 80; attempt += 1) {
                const rows = Array.from(setupRoot.querySelectorAll("li"));
                if (rows.length === 5 && rows.every(function (row) { return row.textContent.startsWith("✓"); })) break;
                if (attempt === 79) exercisePassed = false;
                await new Promise(function (resolve) { root.setTimeout(resolve, 250); });
              }
            }
          }
        }
      }
    }
    for (let attempt = 0; attempt < 80; attempt += 1) {
      const count = root.document.querySelectorAll(spec[0]).length;
      if (exercisePassed && count >= spec[1]) {
        try { await nativeApi.verification_screen_ready(screen, count); } catch (_error) { /* verify only */ }
        return;
      }
      await new Promise(function (resolve) { root.setTimeout(resolve, 250); });
    }
    try { await nativeApi.verification_screen_ready(screen, 0); } catch (_error) { /* verify only */ }
  }

  // --- rendering --------------------------------------------------------------
  function greetingText() {
    const hour = new Date().getHours();
    const part = hour < 12 ? "Good morning." : hour < 18 ? "Good afternoon." : "Good evening.";
    return part + " What would you like to work on?";
  }

  function render(state, prev) {
    const mode = state.conversation.timeline.length ? "chat" : "idle";
    els.app.dataset.mode = mode;
    const orb = S.deriveOrb(state);
    els.app.dataset.orb = orb.key;
    const conversationOn = state.conversationMode.state !== "off";
    els.app.classList.toggle("conversation-orb-only", conversationOn && !state.conversationMode.chatVisible);
    els.conversationCaption.hidden = !conversationOn || state.conversationMode.chatVisible;
    const caption = { listening: "Listening", transcribing: "Listening", thinking: "Thinking", speaking: "Speaking", greeting: "Speaking", ending: "" }[state.conversationMode.state] || "";
    els.conversationCaption.textContent = caption;
    if (els.stateLabel.textContent !== orb.label) els.stateLabel.textContent = orb.label;
    if (els.heroState.textContent !== orb.label) els.heroState.textContent = orb.label;
    els.orb.setAttribute("aria-label", state.voice.mic === "listening" ? "Release to send" : state.voice.speaking ? "Stop speaking" : "Hold to talk to April");

    const count = S.attentionCount(state);
    els.attention.hidden = count === 0;
    els.attention.textContent = String(count);
    els.attention.setAttribute("aria-label", "Inbox: " + count + (count === 1 ? " item needs" : " items need") + " your attention");

    const project = state.projects.find(function (p) { return p.id === state.activeProjectId; });
    // The chip shows the repository this conversation works in.
    els.projectName.textContent = state.repo ? state.repo.label : project ? project.name || U.basename(project.path) : "No repo";
    els.projectChip.setAttribute("aria-label", state.repo ? "Repository: " + state.repo.label + ". Change repository" : "Choose a repository");

    renderConnection(state);
    renderComposer(state);
    if (mode === "idle") renderSuggestions(state);
    renderTimeline(state, prev);
  }

  function renderConnection(state) {
    let tone = "neutral";
    let word = "Checking";
    if (!state.online) { tone = "bad"; word = "Offline"; }
    else if (simulated) { tone = "warn"; word = "Simulated replies"; }
    else if (state.brain && state.brain.config && state.brain.connection_status) {
      const everyday = state.brain && state.brain.config && state.brain.config.roles && state.brain.config.roles.everyday;
      const selected = everyday && everyday.provider || "openai_chatgpt_plan";
      const lane = (state.connections && state.connections.lanes || []).find(function (l) { return l.id === selected; });
      const status = state.brain.connection_status[selected] || lane || {};
      const connected = status.state === "connected";
      tone = connected ? "ok" : "warn";
      const label = status.label || lane && lane.label || ({ openai_chatgpt_plan: "ChatGPT plan", claude_api: "Claude", openai_api: "OpenAI" }[selected] || selected);
      const model = everyday && everyday.model;
      word = connected ? (label + (model ? " · " + model : "")) : label + " · Not connected";
    } else if (state.connections) { word = "Connections"; }
    els.connection.dataset.state = tone;
    els.connectionText.textContent = word;
    els.connection.setAttribute("aria-label", "Connections: " + word);
  }

  function renderComposer(state) {
    const streaming = state.conversation.streaming;
    els.send.disabled = !streaming && !els.input.value.trim();
    els.send.setAttribute("aria-label", streaming ? "Stop" : "Send");
    els.send.classList.toggle("is-stop", streaming);
    els.mic.setAttribute("aria-pressed", String(state.voice.mic === "listening"));
  }

  function renderSuggestions(state) {
    const list = [];
    if (simulated) list.push({ text: "Replies are simulated. See why", attention: true, run: function () { open("settings/diagnostics"); } });
    if (state.approvals.length) list.push({ text: state.approvals.length + (state.approvals.length === 1 ? " approval waiting" : " approvals waiting"), attention: true, run: function () { open("drawer/inbox"); } });
    const running = state.work.filter(function (w) { return w.state === "running" || w.state === "queued"; }).length;
    if (running) list.push({ text: running + (running === 1 ? " task running" : " tasks running"), run: function () { open("drawer/inbox"); } });
    const last = state.conversations.find(function (c) { return c.id !== state.conversation.id; });
    if (last) list.push({ text: "Continue: " + (last.title || "last conversation"), run: function () { loadConversation(last.id); } });
    list.push({ text: "What's on today?", run: function () { send("What's on today?", "text"); } });
    list.push({ text: "Pick a repo", run: function () { open("drawer/projects"); } });
    const key = list.map(function (s) { return s.text; }).join("|");
    if (els.suggestions.dataset.key === key) return;
    els.suggestions.dataset.key = key;
    els.suggestions.replaceChildren();
    list.slice(0, 5).forEach(function (s) {
      els.suggestions.append(h("button", { type: "button", class: "suggestion" + (s.attention ? " is-attention" : ""), onclick: s.run, text: s.text }));
    });
  }

  function micIcon() {
    const ns = "http://www.w3.org/2000/svg";
    const s = document.createElementNS(ns, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor");
    s.setAttribute("stroke-width", "2"); s.setAttribute("aria-hidden", "true");
    const r = document.createElementNS(ns, "rect");
    r.setAttribute("x", "9"); r.setAttribute("y", "3"); r.setAttribute("width", "6"); r.setAttribute("height", "11"); r.setAttribute("rx", "3");
    const stem = document.createElementNS(ns, "path");
    stem.setAttribute("d", "M5 11a7 7 0 0 0 14 0M12 18v3");
    stem.setAttribute("stroke-linecap", "round");
    s.append(r, stem);
    return s;
  }

  function messageNode(item) {
    const li = h("li", { class: "msg msg-" + item.role, "data-id": item.id });
    const body = h("div", { class: "msg-body" });
    li.append(body);
    if (item.role === "user") {
      body.textContent = item.text;
      if (item.origin === "voice") li.append(h("div", { class: "msg-meta" }, [micIcon(), "Spoken"]));
    }
    return li;
  }

  function updateAssistant(li, item, state) {
    const body = li.querySelector(".msg-body");
    if (!item.text && item.status === "streaming") {
      if (!body.querySelector(".msg-thinking")) body.replaceChildren(h("span", { class: "msg-thinking", text: "Thinking…" }));
    } else if (li.dataset.rendered !== String(item.text.length) + item.status) {
      body.replaceChildren(item.text ? U.renderMarkdown(item.text) : h("span", { class: "msg-noreply", text: item.status === "error" ? "No reply." : "" }));
      li.dataset.rendered = String(item.text.length) + item.status;
    }
    if (item.status === "done" && item.text && !li.querySelector(".msg-feedback")) {
      li.append(feedbackRow(state.conversation.id));
    }
  }

  function feedbackRow(conversationId) {
    const row = h("div", { class: "msg-meta msg-feedback" });
    const sendRating = async function (rating) {
      const r = await core.post("/feedback", { rating: rating, conversation_id: conversationId });
      row.replaceChildren(h("span", { text: r.ok ? "Thanks for the feedback." : "Feedback not saved." }));
    };
    const thumb = function (rating, label, d) {
      const ns = "http://www.w3.org/2000/svg";
      const s = document.createElementNS(ns, "svg");
      s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor");
      s.setAttribute("stroke-width", "1.8"); s.setAttribute("stroke-linejoin", "round"); s.setAttribute("aria-hidden", "true");
      const p = document.createElementNS(ns, "path"); p.setAttribute("d", d); s.append(p);
      return h("button", { type: "button", class: "icon-btn", "aria-label": label, onclick: function () { sendRating(rating); } }, [s]);
    };
    row.append(
      thumb("good", "Good answer", "M7 10v10H4V10h3zm0 0l4-7a2 2 0 0 1 3 2l-1 4h5a2 2 0 0 1 2 2l-2 7a2 2 0 0 1-2 1H7"),
      thumb("bad", "Bad answer", "M17 14V4h3v10h-3zm0 0l-4 7a2 2 0 0 1-3-2l1-4H6a2 2 0 0 1-2-2l2-7a2 2 0 0 1 2-1h9"),
    );
    return row;
  }

  function renderTimeline(state, prev) {
    const conv = state.conversation;
    if (renderedConversationId !== conv.id) {
      els.timeline.replaceChildren();
      nodes.clear();
      renderedConversationId = conv.id;
    }
    const approvalsChanged = !prev || prev.approvals !== state.approvals || prev.work !== state.work;
    const live = new Set();
    conv.timeline.forEach(function (item) {
      live.add(item.id);
      let node = nodes.get(item.id);
      if (item.kind === "message") {
        if (!node) {
          node = messageNode(item);
          nodes.set(item.id, node);
          els.timeline.append(node);
          if (item.role === "assistant") node.scrollIntoView({ block: "end" });
        }
        if (item.role === "assistant") updateAssistant(node, item, state);
      } else if (item.kind === "divider") {
        if (!node) {
          node = h("li", { class: "divider", text: item.text });
          nodes.set(item.id, node);
          els.timeline.append(node);
        }
      } else if (item.kind === "card") {
        const card = state.cards[item.cardId];
        const changed = !prev || !prev.cards || prev.cards[item.cardId] !== card || approvalsChanged;
        if (card && (!node || changed)) {
          const fresh = h("li", { "data-id": item.id }, [C.renderCard(card, cardCtx(state))]);
          if (node) node.replaceWith(fresh);
          else { els.timeline.append(fresh); fresh.scrollIntoView({ block: "nearest" }); }
          nodes.set(item.id, fresh);
        }
      }
    });
    nodes.forEach(function (node, id) {
      if (!live.has(id)) { node.remove(); nodes.delete(id); }
    });
  }

  // --- conversation -----------------------------------------------------------
  function snapshotCurrent() {
    const state = store.getState();
    if (!state.conversation.id || !state.conversation.timeline.length) return;
    sessionConversations.set(state.conversation.id, { conversation: state.conversation, cards: state.cards });
  }

  function newConversation() {
    if (store.getState().conversation.streaming) stopStreaming();
    snapshotCurrent();
    store.dispatch({ type: "CONVERSATION_NEW", id: newId() });
    els.greeting.textContent = greetingText();
    els.input.focus();
  }

  async function loadConversation(id) {
    if (store.getState().conversation.streaming) stopStreaming();
    snapshotCurrent();
    const local = sessionConversations.get(id);
    if (core.has("conversations")) {
      const r = await core.get("/conversations/" + encodeURIComponent(id) + "/messages?limit=200");
      if (r.ok && r.data) {
        store.dispatch({
          type: "CONVERSATION_LOADED", id: id,
          title: r.data.conversation && r.data.conversation.title,
          projectId: r.data.conversation && r.data.conversation.project_id,
          messages: r.data.messages || [],
        });
        void loadConversationRepo(id);
        return;
      }
      if (!local) { U.toast("Could not open that conversation: " + r.error.message, "error"); return; }
    }
    if (local) store.dispatch({ type: "CONVERSATION_RESTORE", conversation: local.conversation, cards: local.cards });
  }

  async function loadConversationRepo(id) {
    const r = await core.get("/brain/conversations/" + encodeURIComponent(id) + "/repo");
    if (r.ok && r.data && store.getState().conversation.id === id) store.dispatch({ type: "REPO", repo: r.data.repo || null });
  }

  async function setRepo(repo) {
    store.dispatch({ type: "REPO", repo: repo || null });
    const id = store.getState().conversation.id;
    if (!id) return;
    const r = await core.put("/brain/conversations/" + encodeURIComponent(id) + "/repo", { repo: repo || null });
    if (!r.ok) U.toast("The repository applies to this window only.", "error");
  }

  function forgetConversation(id) {
    sessionConversations.delete(id);
    const state = store.getState();
    store.dispatch({ type: "CONVERSATIONS", list: state.conversations.filter(function (c) { return c.id !== id; }) });
    if (state.conversation.id === id) store.dispatch({ type: "CONVERSATION_NEW", id: newId() });
  }

  function touchConversation(text) {
    const state = store.getState();
    const existing = state.conversations.find(function (c) { return c.id === state.conversation.id; });
    store.dispatch({
      type: "CONVERSATION_TOUCH",
      entry: {
        id: state.conversation.id,
        title: existing && existing.title ? existing.title : text.replace(/\s+/g, " ").slice(0, 60),
        project_id: state.activeProjectId,
        updated_at: new Date().toISOString(),
      },
    });
  }

  function stopStreaming() {
    if (streamAbort) { streamAbort.abort(); streamAbort = null; }
  }

  async function send(text, origin, voiceToken) {
    const message = String(text || "").trim();
    if (!message || !core) return { ok: false };
    const state = store.getState();
    if (state.conversation.streaming) return { ok: false };
    const approvalsBefore = state.approvals.length;
    cancelCountdown();
    player.stop();
    store.dispatch({ type: "VOICE", patch: { speaking: false } });
    if (!state.conversation.id) store.dispatch({ type: "CONVERSATION_NEW", id: newId() });
    const turn = newId();
    const assistantId = "a-" + turn;
    let replyFinished = false;
    let replyFailed = false;
    store.dispatch({ type: "CLEAR_ERROR" });
    store.dispatch({ type: "TIMELINE_ADD", item: { id: "u-" + turn, kind: "message", role: "user", text: message, origin: origin, status: "done" } });
    store.dispatch({ type: "TIMELINE_ADD", item: { id: assistantId, kind: "message", role: "assistant", text: "", status: "streaming" } });
    store.dispatch({ type: "STREAMING", streaming: true });
    touchConversation(message);
    const conv = store.getState().conversation;
    const body = { message: message, conversation_id: conv.id, project_id: store.getState().activeProjectId };
    if (store.getState().repo) body.repo = store.getState().repo;
    try {
      if (origin === "voice" && !core.has("chat_origin")) {
        // Older Core: /voice/input keeps origin=voice but does not stream.
        const r = await core.post("/voice/input", body);
        if (r.ok && r.data && r.data.result) {
          store.dispatch({ type: "MESSAGE_APPEND", id: assistantId, text: String(r.data.result.final_message || "") });
          replyFinished = true;
        } else {
          applyStreamFailure(assistantId, r.error);
        }
      } else {
        if (core.has("chat_origin")) body.origin = origin;
        streamAbort = new AbortController();
        const res = await core.stream("/chat/stream", body, function (evt) {
          if (evt && evt.event === "error") {
            replyFailed = true;
            replyFinished = false;
          }
          if (evt && !replyFailed &&
              (evt.event === "done" || evt.event === "final_answer")) {
            replyFinished = true;
          }
          if (origin === "voice" && typeof voiceToken === "function" && evt &&
              evt.event === "token" && evt.payload && typeof evt.payload.text === "string") {
            voiceToken(evt.payload.text);
          }
          handleEvent(evt, assistantId);
        }, streamAbort.signal);
        if (!res.ok || res.aborted) {
          replyFailed = true;
          replyFinished = false;
          if (!res.ok) applyStreamFailure(assistantId, res.error);
        }
      }
    } finally {
      streamAbort = null;
      const item = store.getState().conversation.timeline.find(function (i) { return i.id === assistantId; });
      if (item && item.status === "streaming") store.dispatch({ type: "MESSAGE_STATUS", id: assistantId, status: item.text ? "done" : "error" });
      store.dispatch({ type: "STREAMING", streaming: false });
      // Write the final assistant answer exactly once, never individual
      // streaming tokens, user text, an aborted turn, or failed replies.
      if (replyFinished && !replyFailed) recordFinishedReply(assistantId);
      await refresh("approvals");
      if (!conversation || conversation.state === "off") await maybeSpeak(assistantId);
    }
    const finalItem = store.getState().conversation.timeline.find(function (i) { return i.id === assistantId; });
    const approvalsAfter = store.getState().approvals.length;
    return {
      ok: replyFinished && !replyFailed && Boolean(finalItem && finalItem.text),
      reply: finalItem && finalItem.text || "",
      needsApproval: approvalsAfter > approvalsBefore,
    };
  }

  function setConversationState(state) {
    store.dispatch({ type: "CONVERSATION_MODE", patch: { state: state } });
    store.dispatch({ type: "VOICE", patch: { mic: state === "listening" ? "listening" : "idle", speaking: state === "speaking" } });
    const api = root.pywebview && root.pywebview.api;
    if (api && typeof api.conversation_diagnostic === "function") api.conversation_diagnostic(state);
  }

  function setConversationChatVisible(visible) {
    store.dispatch({ type: "CONVERSATION_MODE", patch: { chatVisible: Boolean(visible) } });
    const api = root.pywebview && root.pywebview.api;
    if (api && typeof api.conversation_visibility_diagnostic === "function") {
      api.conversation_visibility_diagnostic(Boolean(visible));
    }
  }

  function makeConversationController() {
    if (conversation || !root.pywebview || !root.pywebview.api) return conversation;
    const api = root.pywebview.api;
    conversation = new ConversationController({
      native: api,
      onState: setConversationState,
      onChatVisible: setConversationChatVisible,
      matchCommand: VoiceCommands.matchVoiceCommand,
      command: async function (command) {
        if (typeof api.conversation_command_diagnostic === "function") api.conversation_command_diagnostic(command);
        if (command === "show_chat") conversation.setChatVisible(true);
        else if (command === "hide_chat") conversation.setChatVisible(false);
        else if (command === "stop_speaking") await conversation.interrupt();
      },
      listen: async function () { return api.conversation_listen(); },
      cancelListen: async function () { return api.conversation_cancel_listen(); },
      send: async function (text, origin) {
        const result = await send(text, origin);
        return result;
      },
      answerStarted: function () {
        if (typeof api.conversation_answer_diagnostic === "function") {
          api.conversation_answer_diagnostic("started");
        }
      },
      answerComplete: function () {
        if (typeof api.conversation_answer_diagnostic === "function") {
          api.conversation_answer_diagnostic("finished");
        }
      },
      providerStarted: function () {
        if (typeof api.conversation_provider_diagnostic === "function") api.conversation_provider_diagnostic();
      },
      speak: async function (text) { return speakConversationText(text); },
      beginReply: typeof api.mac_speech_begin_reply === "function"
        ? async function (text) { return api.mac_speech_begin_reply(String(text)); }
        : null,
      speakChunk: async function (text, deliveryId) {
        return speakConversationText(text, deliveryId);
      },
      endReply: async function (deliveryId) {
        if (typeof api.mac_speech_end_reply === "function") {
          return api.mac_speech_end_reply(String(deliveryId));
        }
      },
      speakFixed: async function (text) { return speakConversationText(text); },
      stopSpeech: async function () { stopSpeaking(); },
      interruptTurn: function () { stopStreaming(); },
      speechSequence: async function () {
        try { const status = await api.mac_speech_status(); return Number(status.speech_done_seq || 0); }
        catch (_error) { return 0; }
      },
      waitSpeechDone: async function (seq) {
        for (let i = 0; i < 360; i += 1) {
          const current = await api.mac_speech_status();
          if (!current.speaking && Number(current.speech_done_seq || 0) >= seq) return true;
          await new Promise(function (resolve) { root.setTimeout(resolve, 100); });
        }
        return false;
      },
      checkRoute: async function () {
        try { const route = await api.conversation_status(); return Boolean(route.input_ready && route.output_ready); }
        catch (_error) { return false; }
      },
      delay: function (ms) { return new Promise(function (resolve) { root.setTimeout(resolve, ms); }); },
      now: function () { return root.performance && root.performance.now ? root.performance.now() : Date.now(); },
      setTimer: root.setTimeout.bind(root), clearTimer: root.clearTimeout.bind(root),
    });
    return conversation;
  }

  async function speakConversationText(text, deliveryId) {
    const api = root.pywebview && root.pywebview.api;
    if (!api || typeof api.mac_speak_reply !== "function") return 0;
    const beforeStatus = await api.mac_speech_status();
    const before = Number(beforeStatus.speech_done_seq || 0);
    const result = await api.mac_speak_reply(
      String(text), deliveryId === undefined ? null : String(deliveryId),
    );
    if (!result || !result.ok) throw new Error("speech_unavailable");
    store.dispatch({ type: "VOICE", patch: { speaking: true } });
    for (let i = 0; i < 360; i += 1) {
      await new Promise(function (resolve) { root.setTimeout(resolve, 100); });
      const status = await api.mac_speech_status();
      if (!status.speaking && Number(status.speech_done_seq || 0) > before) {
        store.dispatch({ type: "VOICE", patch: { speaking: false } });
        return Number(status.speech_done_seq);
      }
    }
    throw new Error("speech_timeout");
  }

  async function startConversation(greetingAlreadyPlayed) {
    if (!conversationSettings.enabled || !conversationSettings.microphone_consent) return false;
    const controller = makeConversationController();
    if (!controller) return false;
    conversationStarting = true;
    if (handsFreeEnabled || handsFreeRecorder) await stopHandsFree();
    handsFreeEnabled = false;
    try {
      return await controller.start({ enabled: true, consent: true, timeout: conversationSettings.silence_timeout, greetingAlreadyPlayed: greetingAlreadyPlayed === true });
    } finally { conversationStarting = false; }
  }
  root.AprilConversationWake = function () { void startConversation(true); };

  function recordFinishedReply(messageId) {
    const api = tokenSource === "native" && root.pywebview && root.pywebview.api;
    if (!api || typeof api.reply_logging_record !== "function") return;
    const item = store.getState().conversation.timeline.find(function (x) {
      return x.id === messageId && x.role === "assistant";
    });
    if (!item || item.status !== "done" || !String(item.text || "").trim()) return;
    // Only bundled UI code invokes this bridge method. Python additionally
    // checks the owner's persisted opt-in before any private text is written.
    try {
      Promise.resolve(api.reply_logging_record(String(item.text).slice(0, 8001)))
        .catch(function () {});
    } catch (_error) { /* Logging is never allowed to block chat. */ }
  }

  function applyStreamFailure(messageId, error) {
    const err = error || { code: "error", message: "April could not answer." };
    store.dispatch({ type: "ERROR", error: err });
    store.dispatch({ type: "CARD_UPSERT", card: { id: "error-" + messageId, kind: "error", code: err.code, message: err.message, recovery: [] } });
  }

  function handleEvent(evt, messageId) {
    if (evt && evt.event === "repo_selected" && evt.payload && evt.payload.repo) {
      store.dispatch({ type: "REPO", repo: evt.payload.repo });
    }
    if (evt && evt.event === "repo_activity" && evt.payload) {
      store.dispatch({ type: "CARD_UPSERT", card: { id: "activity-" + messageId, kind: "activity", stage: evt.payload.stage, repo: evt.payload.repo, seconds: evt.payload.seconds } });
    }
    if (evt && evt.event === "workflow_run" && evt.payload && evt.payload.run) {
      const run = evt.payload.run;
      if (typeof run.run_id === "string") {
        store.dispatch({ type: "CARD_UPSERT", card: { id: "brain-run-" + run.run_id, kind: "brain_run", run: run } });
      }
    }
    const out = E.eventToActions(evt, { messageId: messageId });
    out.actions.forEach(function (a) {
      if (a.type === "CARD_UPSERT" && a.card.kind === "approval") cardedApprovals.add(a.card.approval.id);
      store.dispatch(a);
    });
    out.effects.forEach(function (fx) {
      if (fx.type === "refresh") refresh(fx.what);
      else if (fx.type === "ui_open") open(fx.target);
    });
  }

  async function watchNativeSpeech(api, generation) {
    // Poll only the local playback state. No reply text is included in polling.
    for (let attempt = 0; attempt < 360; attempt++) {
      await new Promise(function (resolve) { root.setTimeout(resolve, 500); });
      if (generation !== nativeSpeechGeneration) return;
      try {
        const status = await api.mac_speech_status();
        if (!status || !status.speaking) break;
      } catch (_error) { break; }
    }
    if (generation === nativeSpeechGeneration) {
      store.dispatch({ type: "VOICE", patch: { speaking: false } });
    }
  }

  async function maybeSpeak(messageId) {
    const item = store.getState().conversation.timeline.find(function (i) { return i.id === messageId; });
    if (!item || !item.text || item.status !== "done") return;
    const api = root.pywebview && root.pywebview.api;
    if (handsFreeEnabled && handsFreeStatus && handsFreeStatus.active &&
        api && typeof api.airpods_speak_reply === "function") {
      handsFreeWaitingSpeech = true;
      handsFreeExpectedSpeechSeq = Number(handsFreeStatus.speech_done_seq || 0);
      handsFreeSpeechStarted = Date.now();
      try {
        const result = await api.airpods_speak_reply(item.text.slice(0, 1200));
        if (!result.ok) handsFreeWaitingSpeech = false;
      } catch (_err) {
        handsFreeWaitingSpeech = false;
      }
      return;
    }
    if (!prefs.readAloud) return;
    // The installed Mac has a local, route-pinned system voice. It must not
    // require the hosted /voice/speak route, which is intentionally disabled.
    if (api && typeof api.mac_speak_reply === "function" &&
        typeof api.mac_speech_status === "function") {
      try {
        const result = await api.mac_speak_reply(item.text.slice(0, 1200));
        if (result && result.ok) {
          const generation = ++nativeSpeechGeneration;
          store.dispatch({ type: "VOICE", patch: { speaking: true } });
          void watchNativeSpeech(api, generation);
        } else {
          U.toast("Read-aloud was unavailable. Check your selected Mac output and voice.", "error");
        }
      } catch (_error) {
        U.toast("Mac speech playback could not start.", "error");
      }
      return;
    }
    if (!core.has("speech") || !(core.features().speech || {}).speak) return;
    const r = await core.speak(item.text.slice(0, 4000));
    if (!r.ok) { if (r.error.code === "speech_not_configured") U.toast(C.FRIENDLY.speech_not_configured); return; }
    store.dispatch({ type: "VOICE", patch: { speaking: true } });
    player.play(r.data, function () { store.dispatch({ type: "VOICE", patch: { speaking: false } }); });
  }

  function stopSpeaking() {
    nativeSpeechGeneration += 1;
    const api = root.pywebview && root.pywebview.api;
    if (api && typeof api.mac_stop_reply === "function") {
      try {
        void Promise.resolve(api.mac_stop_reply()).catch(function () {
          /* Stop is best effort. */
        });
      } catch (_error) { /* Playback is already unavailable. */ }
    }
    player.stop();
    store.dispatch({ type: "VOICE", patch: { speaking: false } });
  }

  // --- projects ---------------------------------------------------------------
  async function setActiveProject(id) {
    const state = store.getState();
    if (state.activeProjectId === id) return;
    store.dispatch({ type: "ACTIVE_PROJECT", id: id });
    if (core.has("active_project")) {
      const r = await core.put("/session/active-project", { project_id: id });
      if (!r.ok) U.toast("Project switched for this window only: " + r.error.message, "error");
    }
    const project = store.getState().projects.find(function (p) { return p.id === id; });
    const name = project ? project.name || U.basename(project.path) : "General";
    if (store.getState().conversation.timeline.length) {
      store.dispatch({ type: "TIMELINE_ADD", item: { id: "d-" + newId(), kind: "divider", text: id ? "Now working in " + name : "Back to general conversation" } });
    } else {
      U.toast(id ? "Now working in " + name + "." : "Back to general conversation.");
    }
  }

  // --- refresh and polling ----------------------------------------------------
  async function refresh(what) {
    if (!core) return;
    if (what === "approvals") {
      const r = await core.get("/approvals");
      if (!r.ok) return;
      approvalsLoaded = true;
      const list = (r.data && r.data.approvals) || [];
      store.dispatch({ type: "APPROVALS", list: list });
      // Approvals raised outside this stream (routines, voice turns, other
      // windows) still appear in the conversation once.
      const conv = store.getState().conversation;
      list.forEach(function (ap) {
        if (cardedApprovals.has(ap.id) || !conv.timeline.length) return;
        cardedApprovals.add(ap.id);
        store.dispatch({ type: "CARD_UPSERT", card: { id: "approval-" + ap.id, kind: "approval", approval: ap, status: "pending" } });
      });
    } else if (what === "work") {
      const items = await core.listWork();
      if (items) store.dispatch({ type: "WORK", items: items });
    } else if (what === "projects") {
      const r = await core.get("/projects");
      if (r.ok) store.dispatch({ type: "PROJECTS", list: (r.data && r.data.projects) || [] });
      if (core.has("active_project")) {
        const a = await core.get("/session/active-project");
        if (a.ok && a.data) store.dispatch({ type: "ACTIVE_PROJECT", id: a.data.project_id || null });
      }
    } else if (what === "connections") {
      const data = await core.connections();
      if (data) store.dispatch({ type: "CONNECTIONS", data: data });
    } else if (what === "brain") {
      const result = await core.get("/brain");
      if (result.ok && result.data) store.dispatch({ type: "BRAIN", data: result.data });
    } else if (what === "brain_runs") {
      const result = await core.get("/brain/runs");
      if (result.ok && result.data && Array.isArray(result.data.runs)) {
        result.data.runs.forEach(function (run) {
          if (run && typeof run.run_id === "string") store.dispatch({ type: "CARD_UPSERT", card: { id: "brain-run-" + run.run_id, kind: "brain_run", run: run } });
        });
      }
    } else if (what === "conversations") {
      if (!core.has("conversations")) return;
      const r = await core.get("/conversations?limit=30");
      if (r.ok && r.data) store.dispatch({ type: "CONVERSATIONS", list: r.data.conversations || [] });
    } else if (what === "diagnostics") {
      const r = await core.get("/diagnostics");
      if (r.ok && r.data && root.AprilDashboard) {
        simulated = root.AprilDashboard.backendInfo(r.data).simulated === true;
        render(store.getState(), store.getState());
      }
    }
  }

  function every(ms, fn) {
    timers.push(setInterval(function () { if (!document.hidden) fn(); }, ms));
  }

  function startPolling() {
    if (tokenSource === "native") {
      timers.push(setInterval(refreshHeadphones, 1500));
      refreshHeadphones();
    }
    const events = core.has("events");
    every(events ? 60000 : 10000, function () { refresh("approvals"); });
    every(events ? 60000 : 15000, function () { refresh("work"); });
    every(120000, function () { refresh("connections"); });
    every(10000, function () { refresh("brain_runs"); });
    if (events) listenForEvents(1000);
  }

  async function listenForEvents(delay) {
    const res = await core.stream("/events", null, function (evt) {
      const name = evt.event;
      if (name === "approval_changed") refresh("approvals");
      else if (name === "work_changed") refresh("work");
      else if (name === "connection_changed") refresh("connections");
      else if (name === "reminder_due") U.toast("A reminder is due.");
    });
    // Reconnect with capped backoff whether the stream ended or failed.
    const next = res && res.ok ? 1000 : Math.min(delay * 2, 30000);
    setTimeout(function () { listenForEvents(next); }, next);
  }

  // --- navigation and recovery -----------------------------------------------
  function open(target) {
    if (!core) return;
    const route = E.routeForTarget(String(target || ""));
    if (!route) return;
    if (route.sheet) P.openSettings(ctx, route.sheet.split("/")[1] || "connections");
    else if (route.drawer) P.openDrawer(ctx, route.drawer);
    else if (route.review) P.openReview(ctx, route.review);
  }

  async function recover(rec, workItem) {
    if (!rec || !rec.capability) return;
    if (core.has("actions")) {
      const state = store.getState();
      const r = await core.post("/actions/invoke", {
        capability: rec.capability, params: rec.params || {}, conversation_id: state.conversation.id,
        project_id: state.activeProjectId, origin: "ui",
      });
      if (!r.ok) { U.toast(r.error.message, "error"); return; }
      const d = r.data || {};
      if (d.status === "pending_approval" && d.approval) {
        cardedApprovals.add(d.approval.id);
        store.dispatch({ type: "CARD_UPSERT", card: { id: "approval-" + d.approval.id, kind: "approval", approval: d.approval, status: "pending" } });
      } else if (d.status === "failed") U.toast(d.message || d.reason || "That did not work.", "error");
      else if (d.status === "needs_input") { U.toast(d.question || "April needs more detail."); els.input.focus(); }
      else U.toast("Done.");
      refresh("work");
      return;
    }
    if (rec.capability.indexOf("connections") === 0) { open("settings/connections"); return; }
    if (rec.capability === "work.retry" || rec.capability === "work.resume") {
      const items = store.getState().work;
      const item = workItem || items.find(function (w) { return rec.params && (w.source_id === rec.params.id || w.id === rec.params.id); });
      if (!item) return;
      const r = await core.resumeWork(item);
      U.toast(r.ok ? "Started again." : r.error.message, r.ok ? null : "error");
      refresh("work");
      return;
    }
    U.toast("This needs a newer April Core.", "error");
  }

  function guardNativeNavigation() {
    // Never render an external website inside the privileged desktop WebView.
    // Packaged UI navigation uses buttons; links open only via system browser.
    root.document.addEventListener("click", function (event) {
      const target = event.target;
      const anchor = target && typeof target.closest === "function"
        ? target.closest("a[href]") : null;
      if (!anchor) return;
      event.preventDefault();
      event.stopPropagation();
      if (/^https:\/\//i.test(anchor.href)) {
        root.pywebview.api.open_external(anchor.href).catch(function () {});
      }
    }, true);
  }

  function openClassic() {
    if (tokenSource === "native") {
      U.toast("The classic server dashboard is only available in legacy developer mode.");
      return;
    }
    if (tokenSource === "fragment") root.location.assign("classic/#token=" + encodeURIComponent(TOKEN));
    else root.location.assign("classic/");
  }

  // --- voice ----------------------------------------------------------------
  function speechReady() {
    const f = core && core.features();
    return Boolean(f && f.speech && f.speech.transcribe);
  }

  function setHint(content) {
    els.hint.replaceChildren();
    if (typeof content === "string") els.hint.textContent = content;
    else if (content) els.hint.append(content);
  }

  function idleHint() {
    if (handsFreeEnabled) { setHint("AirPods hands-free mode active. Speak naturally; Esc pauses it."); return; }
    setHint(speechReady() ? "Hold Option-Space to talk" : "Enter to send, Shift-Enter for a new line");
  }

  // Exact-UID activation and greeting are native CoreAudio responsibilities.
  // This UI never chooses devices by name, and never transcribes silence.
  async function stopHandsFree() {
    const wasHandsFreeActive = handsFreeEnabled || handsFreeProcessing || handsFreeStarting;
    if (handsFreeEnabled) reportNativeAction("handsfree", "handsfree_off");
    handsFreeEnabled = false;
    handsFreeWaitingSpeech = false;
    handsFreeRecorder = null;
    const api = root.pywebview && root.pywebview.api;
    if (wasHandsFreeActive && api && typeof api.conversation_cancel_listen === "function") {
      await api.conversation_cancel_listen();
      if (typeof api.conversation_end === "function") await api.conversation_end("user_disabled");
    }
    if (!recorder) store.dispatch({ type: "VOICE", patch: { mic: "idle" } });
    els.orb.style.setProperty("--level", "0");
  }

  async function captureHandsFree() {
    if (!handsFreeEnabled || handsFreeFailed || handsFreeStarting ||
        handsFreeProcessing || recorder || store.getState().conversation.streaming ||
        handsFreeWaitingSpeech) return;
    const api = root.pywebview && root.pywebview.api;
    if (!api || typeof api.conversation_listen !== "function") return;
    handsFreeStarting = true;
    handsFreeProcessing = true;
    try {
      store.dispatch({ type: "VOICE", patch: { mic: "listening" } });
      const result = await api.conversation_listen();
      if (!handsFreeEnabled) return;
      if (result && result.ok && result.text) {
        const text = String(result.text).trim();
        if (text) {
          store.dispatch({ type: "VOICE", patch: { mic: "transcribing" } });
          const command = VoiceCommands.matchVoiceCommand(text);
          if (command === "end_conversation") { await stopHandsFree(); return; }
          if (command === "show_chat") { if (conversation) conversation.setChatVisible(true); return; }
          if (command === "hide_chat") { if (conversation) conversation.setChatVisible(false); return; }
          if (!command) await send(text, "voice");
        }
      } else if (result && ["no_speech", "cancelled", "timeout"].includes(result.reason)) {
        // Silence is normal; the poll loop will start the next 15-second window.
      } else {
        handsFreeFailed = true;
        reportNativeAction("handsfree", "handsfree_error");
        setHint("I can't use on-device dictation right now. Check Settings, Voice.");
      }
    } catch (_error) {
      handsFreeFailed = true;
      reportNativeAction("handsfree", "handsfree_error");
      setHint("I can't use on-device dictation right now. Check Settings, Voice.");
    } finally {
      handsFreeStarting = false;
      handsFreeProcessing = false;
      store.dispatch({ type: "VOICE", patch: { mic: "idle" } });
      if (handsFreeEnabled) refreshHeadphones();
    }
  }

  let headphonesPolling = false;
  async function refreshHeadphones() {
    const api = tokenSource === "native" && root.pywebview && root.pywebview.api;
    if (!api || typeof api.airpods_status !== "function" || headphonesPolling) return;
    headphonesPolling = true;
    try {
      if (conversationStarting || (conversation && conversation.state !== "off")) return;
      const status = await api.airpods_status();
      handsFreeStatus = status;
      if (!status.enabled || !status.active || !status.mic_ready) {
        if (handsFreeEnabled) { await stopHandsFree(); idleHint(); }
        else if (handsFreeFailed) reportNativeAction("handsfree", "handsfree_off");
        handsFreeFailed = false;
        return;
      }
      if (status.ready_seq > handsFreeLastSeq) {
        handsFreeLastSeq = status.ready_seq;
        // Enrolled AirPods plus explicit Conversation Mode microphone consent.
        if (!conversationSettings.enabled || !conversationSettings.microphone_consent) {
          setHint("Enable Conversation Mode microphone consent in Settings → Voice.");
          return;
        }
        const session = await api.conversation_start();
        if (!session || !session.ok) {
          handsFreeFailed = true;
          reportNativeAction("handsfree", "handsfree_error");
          return;
        }
        handsFreeEnabled = true;
        reportNativeAction("handsfree", "handsfree_on");
        handsFreeFailed = false;
        handsFreeWaitingSpeech = false;
        idleHint();
      }
      if (!handsFreeEnabled) return;
      if (handsFreeWaitingSpeech) {
        if (Number(status.speech_done_seq || 0) > handsFreeExpectedSpeechSeq) {
          handsFreeWaitingSpeech = false;
        } else if (Date.now() - handsFreeSpeechStarted > 18000) {
          handsFreeWaitingSpeech = false;
        }
      }
      if (!status.greeting) await captureHandsFree();
    } catch (_err) {
      if (handsFreeEnabled) await stopHandsFree();
    } finally {
      headphonesPolling = false;
    }
  }

  async function startListening(mode) {
    if (!core || recorder) return;
    if (handsFreeEnabled) await stopHandsFree();
    stopSpeaking();
    if (!speechReady()) {
      setHint(C.FRIENDLY.speech_not_configured);
      U.toast(C.FRIENDLY.speech_not_configured);
      return;
    }
    toggleRecording = mode === "toggle";
    try {
      recorder = await V.startRecording({
        onLevel: function (level) { els.orb.style.setProperty("--level", level.toFixed(2)); },
        onLimit: function () { finishListening(); },
      });
    } catch (err) {
      recorder = null;
      U.toast(err && err.name === "NotAllowedError" ? "Microphone access was denied. Allow it in System Settings, Privacy & Security." : "The microphone could not start.", "error");
      return;
    }
    recordStartedAt = Date.now();
    store.dispatch({ type: "VOICE", patch: { mic: "listening" } });
    setHint(toggleRecording ? "Listening. Press the mic again to send, Esc to cancel." : "Listening. Release to send, Esc to cancel. Stops at 30 seconds.");
  }

  async function finishListening() {
    if (!recorder) return;
    const current = recorder;
    recorder = null;
    toggleRecording = false;
    els.orb.style.setProperty("--level", "0");
    const wav = await current.stop();
    if (!wav) {
      store.dispatch({ type: "VOICE", patch: { mic: "idle" } });
      setHint("Hold a little longer to talk.");
      return;
    }
    store.dispatch({ type: "VOICE", patch: { mic: "transcribing" } });
    setHint("Transcribing…");
    const r = await core.transcribe(wav);
    store.dispatch({ type: "VOICE", patch: { mic: "idle" } });
    if (!r.ok) {
      setHint(C.FRIENDLY[r.error.code] || "Transcription failed: " + r.error.message);
      return;
    }
    const text = String((r.data && r.data.text) || "").trim();
    if (!text) { setHint("April didn't catch that. Try again."); return; }
    els.input.value = text;
    pendingOrigin = "voice";
    autosize();
    render(store.getState(), store.getState());
    els.input.focus();
    startCountdown();
  }

  async function cancelListening() {
    if (!recorder) return;
    const current = recorder;
    recorder = null;
    await current.cancel();
    els.orb.style.setProperty("--level", "0");
    store.dispatch({ type: "VOICE", patch: { mic: "idle" } });
    setHint("Cancelled.");
  }

  function startCountdown() {
    cancelCountdown();
    if (!prefs.autoSendMs) { setHint("Check the transcript, then press Enter."); return; }
    let left = Math.round(prefs.autoSendMs / 1000);
    const tick = function () {
      setHint(h("span", { class: "countdown" }, [
        "Sending in " + left + "s. Edit to cancel. ",
        h("button", { type: "button", onclick: function () { submit(); }, text: "Send now" }),
      ]));
    };
    tick();
    countdownTimer = setInterval(function () {
      left -= 1;
      if (left <= 0) { cancelCountdown(); submit(); } else tick();
    }, 1000);
  }

  function cancelCountdown(message) {
    if (countdownTimer) { clearInterval(countdownTimer); countdownTimer = null; if (message) setHint(message); }
  }

  // --- composer ---------------------------------------------------------------
  function autosize() {
    els.input.style.height = "auto";
    els.input.style.height = Math.min(200, els.input.scrollHeight) + "px";
  }

  function submit() {
    const state = store.getState();
    if (state.conversation.streaming) { stopStreaming(); return; }
    const text = els.input.value;
    if (!text.trim()) return;
    const origin = pendingOrigin;
    els.input.value = "";
    pendingOrigin = "text";
    autosize();
    idleHint();
    send(text, origin);
  }

  function bindStaticControls() {
    els.composer.addEventListener("submit", function (e) { e.preventDefault(); submit(); });
    els.input.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); }
    });
    els.input.addEventListener("input", function () {
      autosize();
      if (countdownTimer) cancelCountdown("Edited. Press Enter to send.");
      if (!els.input.value) pendingOrigin = "text";
      renderComposer(store.getState());
    });

    // Orb and mic: press and hold to talk; a quick tap toggles instead.
    [els.orb, els.mic].forEach(function (target) {
      target.addEventListener("pointerdown", function (e) {
        if (e.button !== 0) return;
        e.preventDefault();
        if (conversation && conversation.state !== "off") { void conversation.interrupt(); return; }
        if (conversationSettings.enabled && target === els.orb) {
          target._conversationHold = root.setTimeout(function () { void startConversation(false); }, 600);
          return;
        }
        if (store.getState().voice.speaking) { stopSpeaking(); return; }
        if (recorder && toggleRecording) { finishListening(); return; }
        startListening("hold");
      });
      target.addEventListener("pointerup", function () {
        if (target._conversationHold) { root.clearTimeout(target._conversationHold); target._conversationHold = null; return; }
        if (conversationSettings.enabled && target === els.orb) return;
        if (!recorder || toggleRecording) return;
        if (Date.now() - recordStartedAt < 350) {
          toggleRecording = true;
          setHint("Listening. Press the mic again to send, Esc to cancel.");
        } else finishListening();
      });
      target.addEventListener("keydown", function (e) {
        if (e.key !== " " && e.key !== "Enter") return;
        e.preventDefault();
        if (e.repeat) return;
        if (store.getState().voice.speaking) { stopSpeaking(); return; }
        if (recorder) finishListening(); else startListening("toggle");
      });
    });

    // Option-Space: hold to talk from anywhere in the window.
    document.addEventListener("keydown", function (e) {
      if (e.metaKey && e.shiftKey && e.key.toLowerCase() === "c") {
        e.preventDefault();
        if (conversation && conversation.state !== "off") conversation.setChatVisible(!conversation.chatVisible);
      }
      else if (e.code === "Space" && e.altKey && !e.repeat) {
        e.preventDefault();
        if (conversation && conversation.state !== "off") void conversation.interrupt();
        else if (conversationSettings.enabled) void startConversation(false);
        else startListening("hold");
      }
      else if (e.key === "Escape") {
        if (conversation && conversation.state !== "off") { void conversation.interrupt(); }
        else if (handsFreeEnabled) { stopHandsFree(); idleHint(); }
        else if (recorder) cancelListening();
        else if (store.getState().voice.speaking) stopSpeaking();
        else if (countdownTimer) cancelCountdown("Not sent. Edit, then press Enter.");
      }
    });
    document.addEventListener("keyup", function (e) {
      if (e.code === "Space" && recorder && !toggleRecording) finishListening();
    });
    root.addEventListener("blur", function () { if (recorder) cancelListening(); });
    document.addEventListener("visibilitychange", function () {
      els.app.classList.toggle("is-hidden", document.hidden);
      if (document.hidden && recorder) cancelListening();
      if (document.hidden && conversation && conversation.state !== "off") void conversation.end("app_hidden");
    });
    root.addEventListener("pagehide", function () {
      if (recorder) cancelListening();
      stopHandsFree();
      if (conversation && conversation.state !== "off") void conversation.end("app_hidden");
      player.stop();
    });

    els.drawerToggle.addEventListener("click", function () { if (core) P.openDrawer(ctx, "conversations"); });
    els.projectChip.addEventListener("click", function () { if (core) P.openDrawer(ctx, "projects"); });
    els.attention.addEventListener("click", function () { if (core) P.openDrawer(ctx, "inbox"); });
    els.settingsOpen.addEventListener("click", function () { if (core) P.openSettings(ctx, "connections"); });
    els.connection.addEventListener("click", function () { if (core) P.openSettings(ctx, simulated ? "diagnostics" : "connections"); });
  }

  // --- boot -----------------------------------------------------------------
  function showLocked(source) {
    els.app.classList.remove("is-booting");
    els.app.classList.add("is-locked");
    const reason = source === "bridge-error" || source === "bridge-empty"
      ? "April could not get its key from the desktop app."
      : "April opened without its key.";
    $("main").replaceChildren(h("section", { class: "locked" }, [
      h("h1", { text: "April is locked" }),
      h("p", { text: reason + " Quit April and open it again. In a terminal checkout, run: run april desktop" }),
      h("p", { class: "help", text: "Nothing is requested from April Core until it is unlocked." }),
    ]));
  }

  function reportNativeUi(stage) {
    const api = root.pywebview && root.pywebview.api;
    if (!api || typeof api.ui_status !== "function") return;
    try {
      Promise.resolve(api.ui_status(stage)).catch(function () {});
    } catch (_err) { /* Diagnostics must never block April. */ }
  }

  // Never send button text or a select value to the backend. These exact
  // identifiers are audited and cannot contain user data, secrets or audio.
  const LOGGED_UI_IDS = {
    "settings-open": "settings", "drawer-toggle": "conversations",
    "project-chip": "projects", "attention": "inbox",
    "connection": "connections", "mic": "mic", "orb": "mic",
    "send": "send", "wake-login": "wake_login",
    "april-voice-style": "voice_style",
    "april-specific-voice": "voice_style",
    "april-speaking-rate": "voice_style",
    "april-wake-mode": "wake_update",
    "april-emotion-mode": "voice_emotion",
    "april-emotion-intensity": "voice_emotion",
    "read-aloud": "read_aloud", "auto-send": "auto_send",
    "hide-orb": "hide_orb",
  };
  const LOGGED_UI_LABELS = {
    "Voice": "voice", "Connections": "connections",
    "Projects": "projects", "Repos": "projects", "Inbox": "inbox",
    "Conversations": "conversations", "Settings": "settings",
    "Diagnostics": "diagnostics", "Advanced": "advanced",
    "Memory & privacy": "memory",
    "Reminders & briefing": "reminders", "Routines": "routines",
    "Usage & spending": "usage", "Close settings": "close",
    "Close": "close", "Enable for selected AirPods": "airpods_enable",
    "Update selected AirPods": "airpods_update",
    "Greet and start voice now": "airpods_test",
    "Disable automatic voice": "airpods_disable",
    "Enable wake phrase": "wake_enable",
    "Update wake settings": "wake_update",
    "Disable wake phrase": "wake_disable",
    "Approve": "approve", "Deny": "deny",
  };

  function reportNativeAction(kind, action) {
    const api = root.pywebview && root.pywebview.api;
    if (!api || typeof api.ui_event !== "function") return;
    try {
      Promise.resolve(api.ui_event(kind, action)).catch(function () {});
    } catch (_err) { /* No diagnostic failure may affect the UI. */ }
  }

  function installNativeActionDiagnostics() {
    root.document.addEventListener("click", function (ev) {
      const target = ev.target;
      const button = target && typeof target.closest === "function"
        ? target.closest("button") : null;
      if (!button) return;
      const label = String(button.textContent || "").trim();
      const code = LOGGED_UI_IDS[button.id] || LOGGED_UI_LABELS[label] || "other";
      reportNativeAction("click", code);
    }, true);
    root.document.addEventListener("change", function (ev) {
      const target = ev.target;
      if (!target || !["SELECT", "INPUT"].includes(target.tagName)) return;
      if (target.tagName === "INPUT" &&
          !["checkbox", "radio"].includes(target.type)) return;
      const code = LOGGED_UI_IDS[target.id] ||
        (target.getAttribute("aria-label") === "Your Bluetooth headphones"
          ? "airpods_select" : "other");
      reportNativeAction("change", code);
    }, true);
    root.addEventListener("error", function () {
      reportNativeAction("error", "other");
    });
    root.addEventListener("unhandledrejection", function () {
      reportNativeAction("error", "other");
    });
  }

  (async function boot() {
    try {
    installNativeActionDiagnostics();
    applyPrefs();
    els.greeting.textContent = greetingText();
    bindStaticControls();
    store.subscribe(render);
    let result;
    try {
      result = await root.AprilDesktopAuth.acquireToken(root);
    } catch (_err) {
      result = { token: "", source: "bridge-error" };
    }
    TOKEN = result.token;
    tokenSource = result.source;
    if (tokenSource === "native") guardNativeNavigation();
    if (!TOKEN) {
      showLocked(result.source);
      reportNativeUi("ui_locked");
      return;
    }
    reportNativeUi("bridge_ready");
    // Authenticated work begins only after the token has been acquired.
    core = root.AprilCore.createCoreClient({
      token: TOKEN,
      onOnline: function (online) { store.dispatch({ type: "ONLINE", online: online }); },
    });
    const nativeApi = root.pywebview && root.pywebview.api;
    if (nativeApi && typeof nativeApi.conversation_settings === "function") {
      try { conversationSettings = Object.assign(conversationSettings, await nativeApi.conversation_settings()); }
      catch (_error) { /* Owner settings remain fail-closed. */ }
      makeConversationController();
    }
    store.dispatch({ type: "SESSION_READY", surface: "desktop", tokenSource: tokenSource });
    const discovered = await core.loadFeatures();
    store.dispatch({ type: "FEATURES", features: discovered.features });
    store.dispatch({ type: "CONVERSATION_NEW", id: newId() });
    els.app.classList.remove("is-booting");
    idleHint();
    await Promise.all([
      refresh("approvals"), refresh("work"), refresh("projects"), refresh("connections"),
      refresh("conversations"), refresh("diagnostics"), refresh("brain"), refresh("brain_runs"),
    ]);
    startPolling();
    els.input.focus();
    // The application shell is usable before verify-only screen automation
    // performs its separate Core/UI acceptance actions.
    reportNativeUi("ui_ready");
    if (nativeApi && typeof nativeApi.verification_run === "function") {
      try { Promise.resolve(nativeApi.verification_run()).catch(function () {}); }
      catch (_error) { /* Verification is opt-in and must not block the UI. */ }
    }
    if (nativeApi && typeof nativeApi.verification_open_screen === "function") {
      const screen = await nativeApi.verification_open_screen();
      let preparedUi = true;
      if (screen === "brain.run-needs-decision") {
        const currentRun = typeof nativeApi.verification_run_card === "function"
          ? await nativeApi.verification_run_card() : null;
        const run = currentRun && currentRun.ok === true && currentRun.run;
        if (run && typeof run.run_id === "string" && run.state === "needs_decision") {
          store.dispatch({
            type: "CARD_UPSERT",
            card: { id: "brain-run-" + run.run_id, kind: "brain_run", run: run },
          });
        } else {
          preparedUi = false;
        }
      } else if (screen && screen !== "chat") {
        if (screen === "brain.projects-edit" || screen === "brain.setup") {
          if (typeof nativeApi.verification_prepare_ui !== "function") preparedUi = false;
          else {
            const prepared = await nativeApi.verification_prepare_ui();
            preparedUi = !!prepared && prepared.ok === true && typeof prepared.repo_path === "string";
            if (preparedUi) {
              const project = {
                id: "verify-ui", name: "APRIL verify UI project", repo_path: prepared.repo_path,
                base_branch: "main", test_commands: [["make", "typecheck"]],
                allow_push: false, max_parallel_runs: 1, is_self: false, is_scratch: true,
              };
              const listed = await core.get("/brain/projects");
              const projects = listed.ok && listed.data && listed.data.projects || [];
              const existing = projects.find(function (item) { return item.id === project.id; });
              const saved = existing
                ? await core.put("/brain/projects/verify-ui", project)
                : await core.post("/brain/projects", project);
              preparedUi = saved.ok;
            }
          }
          if (!preparedUi) await nativeApi.verification_screen_ready(screen, 0);
        }
        if (preparedUi) {
        if (screen.startsWith("brain.editor:")) {
          const workflowUi = root.AprilWorkflowUI;
          const workflowId = screen.slice("brain.editor:".length);
          if (workflowUi && workflowUi.selectWorkflow) workflowUi.selectWorkflow(workflowId);
          if (workflowUi && workflowUi.mountFullEditor) {
            await workflowUi.mountFullEditor(ctx, function () {}, store.getState().brain);
          }
        } else if (screen.startsWith("brain.")) {
          const workflowUi = root.AprilWorkflowUI;
          const tab = screen === "brain.workflows" || screen === "brain.setup" || screen.startsWith("brain.editor:")
            ? "workflows" : screen === "brain.test" ? "test"
              : screen === "brain.projects" || screen === "brain.projects-edit" ? "projects"
                : screen === "brain.usage" ? "usage" : "roles";
          if (workflowUi && workflowUi.setTab) workflowUi.setTab(tab);
          await P.openSettings(ctx, "brain");
        } else {
          await P.openSettings(ctx, screen);
        }
        }
      }
      if (screen && preparedUi) await reportVerificationScreen(nativeApi, screen);
    }
    } catch (_error) {
      // A JavaScript bootstrap failure must show a visible error, not a blank
      // dark WebView. Only a fixed status code is reported to Python.
      reportNativeUi("ui_boot_failed");
      els.app.classList.remove("is-booting");
      els.app.classList.add("is-locked");
      els.greeting.textContent = "April could not load its desktop interface.";
      setHint("Restart April and check the Terminal for APRIL desktop UI status.");
    }
  })();
})(window);
