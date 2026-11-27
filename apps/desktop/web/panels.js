"use strict";

// Drawer (Conversations, Projects, Inbox), Settings sheet and Review view.
//
// Every control here calls an existing Core endpoint or a contract from
// docs/assistant-ui-contracts.md that Core advertises in GET /capabilities.
// When a contract is missing the section says so plainly; nothing is faked.
(function (root) {
  const U = root.AprilUI;
  const C = root.AprilCards;
  const h = U.h;

  let release = null;

  function host() { return document.getElementById("layers"); }

  function close() {
    if (release) { release(); release = null; }
    host().replaceChildren();
    const toggle = document.getElementById("drawer-toggle");
    if (toggle) toggle.setAttribute("aria-expanded", "false");
  }

  function mountLayer(panel, labelId, onClose) {
    close();
    const scrim = h("div", { class: "scrim", onclick: onClose || close });
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-modal", "true");
    panel.setAttribute("aria-labelledby", labelId);
    host().append(scrim, panel);
    release = U.trapFocus(panel, onClose || close);
    const first = panel.querySelector("[autofocus], .tab[aria-selected='true'], .list-row[aria-current='true'], button");
    if (first) first.focus();
  }

  function closeButton(label) {
    return h("button", { type: "button", class: "icon-btn", "aria-label": label || "Close", onclick: close }, [
      svg("M6 6l12 12M18 6L6 18"),
    ]);
  }

  function svg(d) {
    const ns = "http://www.w3.org/2000/svg";
    const s = document.createElementNS(ns, "svg");
    s.setAttribute("viewBox", "0 0 24 24");
    s.setAttribute("fill", "none");
    s.setAttribute("stroke", "currentColor");
    s.setAttribute("stroke-width", "1.8");
    s.setAttribute("stroke-linecap", "round");
    s.setAttribute("aria-hidden", "true");
    const p = document.createElementNS(ns, "path");
    p.setAttribute("d", d);
    s.append(p);
    return s;
  }

  function badge(text, tone) { return h("span", { class: "badge", "data-tone": tone || null, text: text }); }

  function notAvailable(text) {
    return h("p", { class: "help", text: text || "Not available in this version of April Core yet." });
  }

  // ===========================================================================
  //  DRAWER
  // ===========================================================================
  function openDrawer(ctx, tab) {
    const titleId = "drawer-title";
    const panel = h("aside", { class: "drawer", id: "drawer" });
    const body = h("div", { class: "panel-body" });
    const tabs = h("div", { class: "tabs", role: "tablist", "aria-label": "Drawer sections" });
    const names = [["conversations", "Conversations"], ["projects", "Repos"], ["inbox", "Inbox"]];
    let current = tab || "conversations";

    function renderTabs() {
      tabs.replaceChildren();
      names.forEach(function (pair) {
        const count = pair[0] === "inbox" ? root.AprilStore.attentionCount(ctx.store.getState()) : 0;
        const b = h("button", {
          type: "button", class: "tab", role: "tab", id: "tab-" + pair[0],
          "aria-selected": String(current === pair[0]), "aria-controls": "drawer-body",
          onclick: function () { current = pair[0]; renderTabs(); renderBody(); },
        }, [pair[1], count ? h("span", { class: "tab-count", text: String(count) }) : null]);
        tabs.append(b);
      });
    }
    tabs.addEventListener("keydown", function (event) {
      if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
      const idx = names.findIndex(function (p) { return p[0] === current; });
      const next = (idx + (event.key === "ArrowRight" ? 1 : names.length - 1)) % names.length;
      current = names[next][0];
      renderTabs(); renderBody();
      const btn = document.getElementById("tab-" + current);
      if (btn) btn.focus();
    });

    async function renderBody() {
      body.replaceChildren();
      body.id = "drawer-body";
      body.setAttribute("role", "tabpanel");
      body.setAttribute("aria-labelledby", "tab-" + current);
      if (current === "conversations") await renderConversations(ctx, body);
      else if (current === "projects") await renderRepos(ctx, body);
      else await renderInbox(ctx, body, function () { renderTabs(); renderBody(); });
    }

    panel.append(
      h("div", { class: "panel-head" }, [h("h2", { class: "panel-title", id: titleId, text: "April" }), closeButton("Close drawer")]),
      tabs, body,
      h("div", { class: "panel-head" }, [
        U.button("Settings", function () { openSettings(ctx, "brain"); }, { kind: "quiet" }),
      ]),
    );
    renderTabs();
    mountLayer(panel, titleId);
    const toggle = document.getElementById("drawer-toggle");
    if (toggle) toggle.setAttribute("aria-expanded", "true");
    renderBody();
    if (current === "inbox") ctx.store.dispatch({ type: "ATTENTION_SEEN" });
  }

  async function renderConversations(ctx, body) {
    body.append(U.button("New conversation", function () { ctx.newConversation(); close(); }, { kind: "primary" }));
    const state = ctx.store.getState();
    let list = state.conversations;
    if (ctx.core.has("conversations")) {
      const r = await ctx.core.get("/conversations?limit=50");
      if (r.ok && r.data) {
        list = r.data.conversations || [];
        ctx.store.dispatch({ type: "CONVERSATIONS", list: list });
      }
    } else {
      body.append(notAvailable("Saved history needs a newer April Core. Conversations from this window are listed below."));
    }
    if (!list.length) { body.append(U.empty("No conversations yet. Ask April anything to start one.")); return; }
    let lastGroup = null;
    list.forEach(function (c) {
      const group = U.relativeDay(c.updated_at);
      if (group !== lastGroup) { body.append(h("p", { class: "group-label", text: group })); lastGroup = group; }
      const isCurrent = c.id === state.conversation.id;
      const row = h("div", { class: "row" }, [
        h("button", {
          type: "button", class: "list-row grow", "aria-current": isCurrent ? "true" : null,
          onclick: function () { ctx.loadConversation(c.id); close(); },
        }, [h("span", { class: "grow", text: c.title || "Untitled conversation" })]),
        h("button", {
          type: "button", class: "icon-btn", "aria-label": "Delete conversation " + (c.title || ""),
          onclick: async function () {
            const ok = await U.confirmSheet({ title: "Delete this conversation?", body: "Its messages are removed from April's history. This cannot be undone.", confirm: "Delete", danger: true });
            if (!ok) return;
            const r = await ctx.core.del("/conversations/" + encodeURIComponent(c.id));
            if (!r.ok && r.status !== 404) { U.toast("Could not delete: " + r.error.message, "error"); return; }
            ctx.forgetConversation(c.id);
            U.toast("Conversation deleted.");
            body.replaceChildren();
            renderConversations(ctx, body);
          },
        }, [svg("M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13")]),
      ]);
      body.append(row);
    });
  }

  // Repositories, not folders: APRIL first, then registered projects, then the
  // owner's GitHub repositories. Picking one makes this conversation work in it.
  async function renderRepos(ctx, body) {
    const current = ctx.store.getState().repo;
    const query = h("input", { class: "input", type: "search", placeholder: "Search your repositories", "aria-label": "Search repositories" });
    const list = h("div", { class: "repo-list", role: "list" });
    body.append(h("p", { class: "help", text: "Or just say it: “look into my april repo”, “fix the checkout bug in goodone”." }), query, list);
    async function load() {
      const r = await ctx.core.get("/brain/repos?q=" + encodeURIComponent(query.value.trim()));
      list.replaceChildren();
      list.append(h("button", {
        type: "button", class: "list-row", role: "listitem", "aria-current": current ? null : "true",
        onclick: async function () { await ctx.setRepo(null); close(); },
      }, [h("span", { class: "grow", text: "No repo · general chat" })]));
      if (!r.ok || !r.data) { list.append(notAvailable("Repositories could not be loaded.")); return; }
      (r.data.repos || []).forEach(function (repo) {
        const selected = current && current.kind === repo.kind && current.project_id === repo.project_id && current.full_name === repo.full_name;
        list.append(h("button", {
          type: "button", class: "list-row repo-row", role: "listitem", "aria-current": selected ? "true" : null, title: repo.full_name || repo.label,
          "data-repo": repo.full_name || repo.project_id || repo.label,
          onclick: async function () {
            await ctx.setRepo({ kind: repo.kind, label: repo.label, project_id: repo.project_id || null, full_name: repo.full_name || null });
            close();
          },
        }, [
          h("span", { class: "repo-name", text: repo.label }),
          h("span", { class: "repo-meta", text: repo.kind === "self" ? "APRIL itself" : repo.full_name || "Local project" }),
        ]));
      });
      if (r.data.github_enabled !== true) {
        list.append(h("div", { class: "repo-github-off" }, [
          h("p", { class: "help", text: "Turn on GitHub access to see all your repositories here." }),
          U.button("Turn on GitHub access", async function () {
            const res = await ctx.core.put("/github/enabled", { enabled: true });
            if (!res.ok) { U.toast("GitHub access could not be turned on. Check that gh is signed in.", "error"); return; }
            await ctx.core.post("/github/sync", {});
            await load();
          }, { kind: "small" }),
        ]));
      }
    }
    let timer = null;
    query.addEventListener("input", function () {
      if (timer) root.clearTimeout(timer);
      timer = root.setTimeout(load, 200);
    });
    await load();
    const legacy = h("div", { class: "repo-legacy" });
    body.append(U.disclosure("Local folders (advanced)", legacy));
    await renderProjects(ctx, legacy);
  }

  async function renderProjects(ctx, body) {
    const r = await ctx.core.get("/projects");
    const projects = r.ok && r.data ? r.data.projects || [] : [];
    ctx.store.dispatch({ type: "PROJECTS", list: projects });
    const active = ctx.store.getState().activeProjectId;
    body.append(h("button", {
      type: "button", class: "list-row", "aria-current": active ? null : "true",
      onclick: function () { ctx.setActiveProject(null); close(); },
    }, [h("span", { class: "grow", text: "General (no project)" })]));
    projects.forEach(function (p) {
      body.append(h("div", { class: "row" }, [
        h("button", {
          type: "button", class: "list-row grow", "aria-current": p.id === active ? "true" : null, title: p.path,
          onclick: function () { ctx.setActiveProject(p.id); close(); },
        }, [h("span", { class: "grow", text: p.name || U.basename(p.path) })]),
        U.button("Index", async function () {
          const res = await ctx.core.post("/projects/" + encodeURIComponent(p.id) + "/index", {});
          U.toast(res.ok ? "Indexing " + (p.name || "project") + "." : "Could not index: " + res.error.message, res.ok ? null : "error");
          ctx.refresh("work");
        }, { kind: "small" }),
      ]));
    });
    if (!r.ok) body.append(notAvailable("Projects could not be loaded: " + r.error.message));

    body.append(h("p", { class: "group-label", text: "Add a project" }));
    const path = h("input", { class: "input", id: "proj-path", placeholder: "/Users/you/code/project", "aria-label": "Project folder path" });
    const name = h("input", { class: "input", id: "proj-name", placeholder: "Name (optional)", "aria-label": "Project name" });
    body.append(path, name, U.button("Add project", async function () {
      const value = path.value.trim();
      if (!value) { path.focus(); return; }
      const res = await ctx.core.post("/projects", { path: value, name: name.value.trim() || null });
      if (!res.ok) { U.toast("Could not add: " + res.error.message, "error"); return; }
      U.toast("Project added.");
      body.replaceChildren();
      renderProjects(ctx, body);
    }), h("p", { class: "help", text: "The folder must be inside a location April is allowed to read." }));
  }

  async function renderInbox(ctx, body, rerender) {
    await Promise.all([ctx.refresh("approvals"), ctx.refresh("work")]);
    const state = ctx.store.getState();
    body.append(h("p", { class: "group-label", text: "Waiting for your approval" }));
    if (!state.approvals.length) body.append(U.empty("Nothing needs approval."));
    state.approvals.forEach(function (ap) {
      body.append(C.renderApproval({ id: "approval-" + ap.id, approval: ap, status: "pending" }, cardCtx(ctx, rerender)));
    });

    // Fix code runs that are waiting for the owner, from any conversation.
    const runsResult = await ctx.core.get("/brain/runs");
    const runs = runsResult.ok && runsResult.data && Array.isArray(runsResult.data.runs) ? runsResult.data.runs : [];
    const waiting = runs.filter(function (run) {
      if (!run || run.active === true) return false;
      return ["awaiting_approval", "needs_decision", "awaiting_review_choice"].includes(run.state) || (run.state === "failed" && run.retryable === true);
    });
    if (waiting.length) {
      body.append(h("p", { class: "group-label", text: "Code changes waiting for you" }));
      waiting.slice(0, 10).forEach(function (run) {
        body.append(C.renderCard({ id: "inbox-run-" + run.run_id, kind: "brain_run", run: run }, cardCtx(ctx, rerender)));
      });
    }

    const shares = state.work.filter(function (w) { return w.share; });
    shares.forEach(function (w) { body.append(shareCard(ctx, w, rerender)); });

    body.append(h("p", { class: "group-label", text: "Work" }));
    const items = state.work.filter(function (w) { return !w.share; }).slice(0, 30);
    if (!items.length) body.append(U.empty("No running or recent work."));
    items.forEach(function (w) { body.append(workRow(ctx, w, rerender)); });

    body.append(h("p", { class: "group-label", text: "Start new work" }));
    body.append(U.button("New code proposal", function () { openNewWork(ctx); }, { kind: "small" }));
  }

  function cardCtx(ctx, after) {
    return {
      state: ctx.store.getState(), store: ctx.store, core: ctx.core, approvalsLoaded: true,
      refresh: function (what) { return ctx.refresh(what).then(after); },
      open: ctx.open, recover: ctx.recover,
    };
  }

  function workRow(ctx, w, rerender) {
    const node = h("article", { class: "card" });
    node.append(h("div", { class: "row" }, [
      h("h3", { class: "card-title grow", text: w.title }),
      badge(C.workStateWord(w.state), C.workTone(w.state)),
    ]));
    if (typeof w.progress === "number" && (w.state === "running" || w.state === "queued")) {
      const bar = h("div", { class: "progress", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(w.progress), "aria-label": w.title });
      const fill = h("span");
      fill.style.width = Math.max(0, Math.min(100, w.progress)) + "%";
      bar.append(fill);
      node.append(bar);
    }
    if (w.stages && w.stages.length) {
      const list = h("ol", { class: "stages" });
      w.stages.forEach(function (s) { list.append(h("li", { class: "stage", "data-state": s.state, text: s.name })); });
      node.append(list);
    }
    if (w.error) node.append(h("p", { class: "card-status", text: w.error.message || w.error.code }));
    const actions = [];
    if (w.review_id) actions.push(U.button("Open review", function () { openReview(ctx, w.review_id); }, { kind: "small" }));
    if (w.state === "running" || w.state === "queued") {
      actions.push(U.button("Cancel", async function () {
        const r = await ctx.core.cancelWork(w);
        U.toast(r.ok ? "Cancellation requested." : "Could not cancel: " + r.error.message, r.ok ? null : "error");
        await ctx.refresh("work"); rerender();
      }, { kind: "small" }));
    }
    (w.recovery || []).forEach(function (rec) {
      actions.push(U.button(rec.label, async function () { await ctx.recover(rec, w); rerender(); }, { kind: "small" }));
    });
    if (!(w.recovery || []).length && (w.state === "failed" || w.state === "interrupted" || w.state === "waiting_for_provider")) {
      actions.push(U.button("Resume", async function () {
        const r = await ctx.core.resumeWork(w);
        U.toast(r.ok ? "Resumed." : r.error.message, r.ok ? null : "error");
        await ctx.refresh("work"); rerender();
      }, { kind: "small" }));
      actions.push(U.button("Ask why it failed", function () {
        close();
        ctx.sendMessage("Explain why \"" + w.title + "\" failed and what I can do about it.");
      }, { kind: "small" }));
    }
    if (actions.length) node.append(h("div", { class: "card-actions" }, actions));
    return node;
  }

  // Developer snapshot sharing: the exact files leave the Mac only after the
  // user opens the snapshot, ticks the acknowledgement, and taps Share. The
  // digest is re-checked against the full task before approving.
  function shareCard(ctx, w, rerender) {
    const node = h("article", { class: "card card-approval" });
    const src = (w.share && w.share.source) || {};
    const fileCount = Array.isArray(src.manifest) ? src.manifest.length : null;
    node.append(h("h3", { class: "card-title", text: "Needs your approval: share a project snapshot with Claude and Codex" }));
    node.append(h("p", { class: "card-status", text: w.title }));
    node.append(h("p", { class: "card-status", text: (fileCount !== null ? fileCount + " files, " : "") + (src.bytes ? src.bytes + " bytes. " : "") + "Up to four subscription calls. Nothing is run, committed or pushed." }));
    const pre = h("pre", { class: "md-code" }, [h("code", { text: "Open to load the exact snapshot." })]);
    const details = U.disclosure("Inspect what will be shared", pre);
    let loaded = false;
    details.addEventListener("toggle", async function () {
      if (!details.open || loaded) return;
      const r = await ctx.core.get("/developer/tasks/" + encodeURIComponent(w.source_id));
      if (!r.ok) { pre.firstChild.textContent = "Could not load: " + r.error.message; return; }
      if (r.data.digest !== w.share.digest) { pre.firstChild.textContent = "The snapshot changed. Refusing approval."; return; }
      pre.firstChild.textContent = JSON.stringify(r.data.payload, null, 2);
      loaded = true;
    });
    const ack = h("input", { type: "checkbox", id: "ack-" + w.source_id });
    node.append(details, h("label", { class: "switch", for: "ack-" + w.source_id }, ["I reviewed the snapshot", ack]));
    node.append(h("div", { class: "card-actions" }, [
      U.button("Cancel", async function () {
        await ctx.core.post("/developer/cancel", { id: w.source_id });
        await ctx.refresh("work"); rerender();
      }, { kind: "quiet" }),
      U.button("Share snapshot", async function () {
        if (!loaded || !ack.checked) { U.toast("Open the snapshot and tick the box first.", "error"); return; }
        const r = await ctx.core.post("/developer/approve", { id: w.source_id, digest: w.share.digest });
        U.toast(r.ok ? "Shared. Claude and Codex are working on it." : "Not shared: " + r.error.message, r.ok ? null : "error");
        await ctx.refresh("work"); rerender();
      }, { kind: "primary" }),
    ]));
    return node;
  }

  function openNewWork(ctx) {
    const state = ctx.store.getState();
    const project = state.projects.find(function (p) { return p.id === state.activeProjectId; });
    const titleId = "new-work-title";
    const panel = h("section", { class: "sheet sheet-wide" });
    const body = h("div", { class: "sheet-body" });
    const repo = h("input", { class: "input", value: project ? project.path : "", "aria-label": "Repository folder" });
    const frontend = h("input", { class: "input", value: (project && project.frontend_dir) || "frontend", "aria-label": "Frontend folder" });
    const backend = h("input", { class: "input", value: (project && project.backend_dir) || "backend", "aria-label": "Backend folder" });
    const brief = h("textarea", { class: "textarea", "aria-label": "What should change", placeholder: "Describe the change and how you'll know it works." });
    body.append(
      h("p", { class: "help", text: "Claude plans and writes the frontend, Codex the backend. You review the exact files before anything is shared, and nothing is applied, committed or pushed." }),
      h("label", { class: "field" }, ["Repository folder", repo]),
      h("div", { class: "row" }, [h("label", { class: "field grow" }, ["Frontend folder", frontend]), h("label", { class: "field grow" }, ["Backend folder", backend])]),
      h("label", { class: "field" }, ["What should change", brief]),
      h("div", { class: "card-actions" }, [
        U.button("Cancel", close, { kind: "quiet" }),
        U.button("Prepare proposal", async function () {
          if (!repo.value.trim() || !brief.value.trim()) { U.toast("Repository and description are required.", "error"); return; }
          const r = await ctx.core.post("/developer/tasks", {
            repo: repo.value.trim(), frontend: frontend.value.trim(), backend: backend.value.trim(), brief: brief.value.trim(),
          });
          if (!r.ok) { U.toast(r.status === 404 || r.status === 403 ? "Developer mode is off in this April Core." : "Could not prepare: " + r.error.message, "error"); return; }
          U.toast("Snapshot ready. Approve sharing in the inbox.");
          await ctx.refresh("work");
          openDrawer(ctx, "inbox");
        }, { kind: "primary" }),
      ]),
    );
    panel.append(h("div", { class: "panel-head" }, [h("h2", { class: "panel-title", id: titleId, text: "New code proposal" }), closeButton()]), body);
    mountLayer(panel, titleId);
    brief.focus();
  }

  // ===========================================================================
  //  REVIEW (reuses the existing workbench unchanged)
  // ===========================================================================
  async function openReview(ctx, taskId) {
    const titleId = "review-title";
    const panel = h("section", { class: "sheet sheet-wide" });
    const body = h("div", { class: "sheet-body" }, [U.empty("Opening review…")]);
    panel.append(h("div", { class: "panel-head" }, [h("h2", { class: "panel-title", id: titleId, text: "Code proposal review" }), closeButton("Close review")]), body);
    mountLayer(panel, titleId);
    const r = await ctx.core.get("/developer/tasks/" + encodeURIComponent(taskId));
    if (!r.ok) { body.replaceChildren(notAvailable("Review unavailable: " + r.error.message)); return; }
    const mountHost = h("div");
    body.replaceChildren(mountHost);
    // The workbench expects an api(method, path, body) that throws on failure.
    const api = async function (method, path, payload) {
      const res = await ctx.core.request(method, path, payload);
      if (!res.ok) throw new Error(res.error.message || res.error.code);
      return res.data;
    };
    await root.AprilCodeReview.mount(mountHost, r.data, api);
  }

  // ===========================================================================
  //  SETTINGS
  // ===========================================================================
  const SECTIONS = [
    ["brain", "APRIL Brain"],
    ["connections", "Connections"],
    ["voice", "Voice"],
    ["memory", "Memory & privacy"],
    ["reminders", "Reminders & briefing"],
    ["routines", "Routines"],
    ["usage", "Usage & spending"],
    ["diagnostics", "Diagnostics"],
    ["advanced", "Advanced"],
  ];

  async function openSettings(ctx, section) {
    const titleId = "settings-title";
    const panel = h("section", { class: "sheet" });
    const nav = h("nav", { class: "sheet-nav", "aria-label": "Settings sections" });
    const body = h("div", { class: "sheet-body", tabindex: "-1" });
    let current = SECTIONS.some(function (s) { return s[0] === section; }) ? section : "brain";
    let renderGeneration = 0;

    function renderNav() {
      nav.replaceChildren();
      SECTIONS.forEach(function (s) {
        nav.append(h("button", {
          type: "button", class: "list-row", "aria-current": s[0] === current ? "true" : null,
          onclick: function () { current = s[0]; renderNav(); renderSection(); body.focus(); },
        }, [s[1]]));
      });
    }
    async function renderSection() {
      const generation = ++renderGeneration;
      const sectionName = current;
      const staging = h("div", { class: "settings-section-content", "data-screen": sectionName });
      staging.append(h("h3", { text: SECTIONS.find(function (s) { return s[0] === sectionName; })[1] }));
      const api = root.pywebview && root.pywebview.api;
      function trace(kind) {
        if (!api || typeof api.ui_event !== "function") return;
        try {
          // current is one of the fixed SECTIONS identifiers; no user text.
          Promise.resolve(api.ui_event(kind, current)).catch(function () {});
        } catch (_error) { /* Diagnostic failures must not block settings. */ }
      }
      trace("section");
      try {
        await RENDERERS[sectionName](ctx, staging, renderSection);
      } catch (err) {
        trace("error");
        staging.append(notAvailable("This section could not load: " + (err && err.message ? err.message : "unknown error")));
      }
      // Settings requests can overlap when the owner changes tabs while a slow
      // Core request is in flight. Commit only the newest detached render.
      if (generation !== renderGeneration || !panel.isConnected) return;
      body.dataset.screen = sectionName;
      body.replaceChildren.apply(body, Array.from(staging.childNodes));
    }
    panel.append(h("div", { class: "panel-head" }, [h("h2", { class: "panel-title", id: titleId, text: "Settings" }), closeButton("Close settings")]), nav, body);
    renderNav();
    mountLayer(panel, titleId);
    await renderSection();
  }

  const LANE_TONE = { connected: "ok", not_connected: null, needs_attention: "warn", disabled: null, unknown: null };
  const LANE_WORD = { connected: "Connected", not_connected: "Not connected", needs_attention: "Needs attention", disabled: "Off", unknown: "Unknown" };

  const BRAIN_ERROR_TEXT = {
    paid_consent_required: "Enable paid API consent and set spend caps in Connections.",
    model_required: "Choose a ChatGPT model first.",
    model_not_permitted: "That model isn't available on your plan; choose another.",
    model_discovery_failed: "Couldn't load models from ChatGPT (see Diagnostics).",
    connection_required: "Reconnect ChatGPT.",
    model_not_available: "That ChatGPT model isn't in the available list; choose another.",
    provider_unavailable: "Your Everyday brain (ChatGPT) isn't available right now.",
    rate_limited: "Your Everyday brain (ChatGPT) isn't available right now.",
    provider_not_allowed: "That provider isn't allowed for this APRIL Brain role.",
    fallback_invalid: "Choose a permitted fallback different from the main provider.",
    daily_limit_invalid: "Reviewer daily limit must be between 0 and 50.",
    project_invalid: "Check the project details.",
    project_id_invalid: "That project ID is invalid or already in use.",
    project_name_invalid: "Enter a project name.",
    project_path_invalid: "Choose an existing absolute repository folder.",
    project_path_denied: "APRIL's installed app and data folders cannot be projects.",
    project_not_git: "Choose the root of a git repository.",
    project_commands_invalid: "Test commands must be up to ten argv arrays with at most twenty arguments each.",
    project_command_unsafe: "Shell commands and shell control arguments are not allowed.",
  };
  const BRAIN_PROVIDER_LABEL = {
    openai_chatgpt_plan: "ChatGPT plan",
    claude_api: "Claude API",
    openai_api: "OpenAI API",
    codex_cli: "Codex CLI",
    claude_code_cli: "Claude Code CLI",
  };
  const BRAIN_ROLE_PURPOSE = {
    everyday: "Answers every voice and text conversation.",
    deep_thinker: "Takes on a larger, deeper reasoning pass.",
    coder: "Works on code in an isolated git worktree.",
    reviewer: "Reviews proposed code changes without editing them.",
  };

  function brainToastError(result, fallback) {
    const firstValidation = result && result.data && Array.isArray(result.data.errors)
      ? result.data.errors[0] : null;
    const code = firstValidation && firstValidation.code || result && result.error && result.error.code;
    U.toast(BRAIN_ERROR_TEXT[code] || fallback, "error");
  }

  async function sectionBrain(ctx, body, rerender) {
    const response = await ctx.core.get("/brain");
    if (!response.ok || !response.data) {
      body.append(notAvailable("APRIL Brain settings could not be loaded."));
      return;
    }
    const data = response.data;
    if (ctx.store) ctx.store.dispatch({ type: "BRAIN", data: data });
    if (data.status === "needs_repair") {
      body.append(h("section", { class: "card brain-repair", role: "alert" }, [
        h("h3", { class: "card-title", text: "APRIL Brain needs repair" }),
        h("p", { class: "help", text: "The saved Brain settings are invalid. APRIL is using the last valid configuration until you restore or reset it." }),
        h("ul", { class: "brain-repair-errors", "aria-label": "Brain configuration problems" },
          (Array.isArray(data.errors) ? data.errors : []).map(function (error) {
            return h("li", { text: String(error.code || "invalid_config") + " · " + String(error.path || "$") });
          })
        ),
        h("p", { class: "help", text: data.last_good_version ? "Last good version: " + data.last_good_version : "No valid history version is available." }),
        h("div", { class: "card-actions" }, [
          U.button("Restore last good version", async function () {
            if (!Number.isInteger(data.last_good_version) || data.last_good_version < 1) return;
            const result = await ctx.core.post("/brain/restore/" + data.last_good_version, {});
            if (!result.ok) { brainToastError(result, "Could not restore the last good APRIL Brain version."); return; }
            U.toast("Last good APRIL Brain version restored.");
            rerender();
          }, { kind: "primary", disabled: !Number.isInteger(data.last_good_version) }),
          U.button("Reset to defaults", async function () {
            const result = await ctx.core.post("/brain/reset", {});
            if (!result.ok) { brainToastError(result, "APRIL Brain could not be reset."); return; }
            U.toast("APRIL Brain reset to defaults.");
            rerender();
          }, { kind: "quiet" }),
        ]),
      ]));
      return;
    }
    if (data.notice) U.toast(String(data.notice));
    const workflowUi = root.AprilWorkflowUI;
    const activeBrainTab = workflowUi && workflowUi.getTab ? workflowUi.getTab() : "roles";
    const brainTabs = h("div", { class: "brain-tabs", role: "tablist", "aria-label": "APRIL Brain settings" });
    const brainTabNames = ["roles", "workflows", "test", "projects", "usage"];
    async function selectBrainTab(tab) {
      if (workflowUi && workflowUi.setTab) workflowUi.setTab(tab);
      await rerender();
      const selected = root.document && root.document.getElementById("brain-tab-" + tab);
      if (selected) selected.focus();
    }
    brainTabNames.forEach(function (tab) {
      const label = tab === "test" ? "Test" : tab.charAt(0).toUpperCase() + tab.slice(1);
      brainTabs.append(h("button", { type: "button", role: "tab", id: "brain-tab-" + tab, "aria-selected": String(activeBrainTab === tab), tabindex: activeBrainTab === tab ? "0" : "-1", class: "tab", text: label, onclick: function () {
        return selectBrainTab(tab);
      } }));
    });
    brainTabs.addEventListener("keydown", function (event) {
      const index = brainTabNames.indexOf(activeBrainTab);
      let next;
      if (event.key === "ArrowLeft") next = (index + brainTabNames.length - 1) % brainTabNames.length;
      else if (event.key === "ArrowRight") next = (index + 1) % brainTabNames.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = brainTabNames.length - 1;
      else return;
      event.preventDefault();
      return selectBrainTab(brainTabNames[next]);
    });
    body.append(brainTabs);
    if (workflowUi && ["workflows", "test"].includes(activeBrainTab)) {
      await workflowUi.render(ctx, body, data, rerender, {
        setupFixCode: function () {
          // sectionBrain renders into a detached staging node and commits it
          // after the async load. Event handlers must append follow-up UI to
          // the connected sheet body, not that now-detached staging node.
          const connectedBody = root.document.querySelector("#layers .sheet-body[data-screen='brain']");
          return sectionBrainSetup(ctx, connectedBody || body, data, rerender);
        },
        openEditor: function () {
          close();
          workflowUi.mountFullEditor(ctx, function () {
            workflowUi.setTab("workflows");
            openSettings(ctx, "brain");
          }, data);
        },
      });
      if (activeBrainTab === "workflows") await sectionBrainHealing(ctx, body);
      return;
    }
    if (activeBrainTab === "projects") {
      await sectionBrainProjects(ctx, body, data, rerender);
      return;
    }
    if (activeBrainTab === "usage") {
      await sectionBrainUsage(ctx, body);
      return;
    }
    const config = JSON.parse(JSON.stringify(data.config));
    const allowed = data.allowed_providers || {};
    const statuses = data.connection_status || {};
    let chatgptModels = Array.isArray(data.chatgpt_models) ? data.chatgpt_models : [];
    if (!chatgptModels.length) {
      const refreshed = await ctx.core.get("/connections/chatgpt/models");
      if (refreshed.ok && refreshed.data && Array.isArray(refreshed.data.models)) {
        chatgptModels = refreshed.data.models.map(function (model) {
          return { slug: model.slug, display_name: model.label || model.slug };
        });
      } else if (!refreshed.error || refreshed.error.code !== "connection_required") {
        brainToastError(refreshed, "Couldn't load models from ChatGPT (see Diagnostics).");
      }
    }
    const cards = h("div", { class: "brain-roles" });
    const providerNames = function (provider) {
      const status = statuses[provider];
      const label = BRAIN_PROVIDER_LABEL[provider] || provider;
      return label + (status && status.state !== "connected" ? " · Connect in Connections" : "");
    };
    Object.keys(BRAIN_ROLE_PURPOSE).forEach(function (role) {
      const roleConfig = config.roles[role];
      const providers = Array.isArray(allowed[role]) ? allowed[role] : [];
      const card = h("section", { class: "brain-role-card", "aria-labelledby": "brain-role-" + role });
      const status = statuses[roleConfig.provider];
      card.append(h("div", { class: "brain-role-intro" }, [
        h("div", { class: "panel-head" }, [
          h("h4", { id: "brain-role-" + role, text: role.replace(/_/g, " ").replace(/^./, function (s) { return s.toUpperCase(); }) }),
          badge(LANE_WORD[(status && status.state) || "unknown"] || "Unknown", LANE_TONE[(status && status.state) || "unknown"]),
        ]),
        h("p", { class: "help", text: BRAIN_ROLE_PURPOSE[role] }),
      ]));
      const fields = h("div", { class: "brain-role-fields" });
      let roleActions = null;
      const providerSelect = h("select", { class: "select", "aria-label": role + " provider" });
      providers.forEach(function (provider) {
        const providerStatus = statuses[provider];
        const connected = providerStatus && providerStatus.state === "connected";
        providerSelect.append(h("option", {
          value: provider,
          selected: provider === roleConfig.provider,
          disabled: !connected,
          text: providerNames(provider),
        }));
      });
      providerSelect.value = roleConfig.provider;
      providerSelect.addEventListener("change", function () {
        roleConfig.provider = providerSelect.value;
        if (role !== "everyday" || roleConfig.provider !== "openai_chatgpt_plan") roleConfig.model = null;
        rerender();
      });
      fields.append(h("label", { class: "field" }, ["Provider", providerSelect]));
      if ((role === "everyday" || role === "deep_thinker") && roleConfig.provider === "openai_chatgpt_plan") {
        const modelSelect = h("select", { class: "select", "aria-label": role + " ChatGPT model" });
        modelSelect.append(h("option", { value: "", selected: !roleConfig.model, text: "Lane default" }));
        chatgptModels.forEach(function (model) {
          modelSelect.append(h("option", {
            value: model.slug,
            selected: model.slug === roleConfig.model,
            text: model.display_name || model.slug,
          }));
        });
        modelSelect.value = roleConfig.model || "";
        modelSelect.addEventListener("change", function () {
          roleConfig.model = modelSelect.value || null;
        });
        fields.append(h("label", { class: "field" }, ["Model", modelSelect]));
        if (role === "everyday") {
          const verifyButton = U.button("Verify ChatGPT", async function () {
            const saved = await ctx.core.put("/brain", config);
            if (!saved.ok) { brainToastError(saved, "APRIL Brain settings could not be saved."); return; }
            const verified = await ctx.core.post("/connections/openai_chatgpt_plan/verify", {});
            if (!verified.ok) brainToastError(verified, "Reconnect ChatGPT.");
            else U.toast("ChatGPT verified.");
            rerender();
          }, { kind: "small" });
          roleActions = h("div", { class: "brain-role-actions" }, [verifyButton]);
        }
      }
      const fallbackSelect = h("select", { class: "select", "aria-label": role + " fallback" });
      ["ask", "none"].concat(providers.filter(function (provider) { return provider !== roleConfig.provider; }))
        .forEach(function (fallback) {
          const selected = fallback === roleConfig.fallback;
          const connection = statuses[fallback];
          const connected = connection && connection.state === "connected";
          fallbackSelect.append(h("option", {
            value: fallback,
            selected: selected,
            disabled: !["ask", "none"].includes(fallback) && !connected && !selected,
            text: ["ask", "none"].includes(fallback) ? (fallback === "ask" ? "Ask me" : "None") : providerNames(fallback),
          }));
        });
      fallbackSelect.value = roleConfig.fallback;
      fallbackSelect.addEventListener("change", function () { roleConfig.fallback = fallbackSelect.value; });
      fields.append(h("label", { class: "field" }, ["Fallback", fallbackSelect]));
      if (role === "reviewer") {
        const limit = h("input", { class: "input", type: "number", min: "0", max: "50", value: String(roleConfig.daily_limit) });
        limit.addEventListener("change", function () { roleConfig.daily_limit = Number(limit.value); });
        fields.append(h("label", { class: "field" }, ["Daily review limit", limit]));
      }
      card.append(fields);
      if (roleActions) card.append(roleActions);
      cards.append(card);
    });
    const locked = h("section", { class: "brain-locked-rules", "aria-labelledby": "brain-locked-title" });
    locked.append(h("h4", { id: "brain-locked-title", text: "🔒 Locked rules" }));
    const list = h("ul");
    (data.locked_rules || []).forEach(function (rule) { list.append(h("li", { text: rule })); });
    locked.append(list);
    const actions = h("div", { class: "row" });
    actions.append(U.button("Save", async function () {
      const result = await ctx.core.put("/brain", config);
      if (!result.ok) { brainToastError(result, "APRIL Brain settings could not be saved."); return; }
      U.toast("APRIL Brain saved.");
      const everyday = config.roles && config.roles.everyday;
      if (everyday && everyday.provider === "openai_chatgpt_plan") {
        const verified = await ctx.core.post("/connections/openai_chatgpt_plan/verify", {});
        if (!verified.ok) brainToastError(verified, "Reconnect ChatGPT.");
      }
      rerender();
    }, { kind: "primary" }));
    actions.append(U.button("Undo", async function () {
      const history = await ctx.core.get("/brain/history");
      const entries = history.ok && history.data && history.data.history || [];
      if (entries.length < 2) { U.toast("There is no previous Brain version to restore."); return; }
      const restored = await ctx.core.post("/brain/restore/" + entries[1].version, {});
      if (!restored.ok) { brainToastError(restored, "The previous Brain version could not be restored."); return; }
      U.toast("Previous APRIL Brain version restored.");
      rerender();
    }, { kind: "quiet" }));
    actions.append(U.button("Reset to defaults", async function () {
      const result = await ctx.core.post("/brain/reset", {});
      if (!result.ok) { brainToastError(result, "APRIL Brain could not be reset."); return; }
      U.toast("APRIL Brain reset to defaults.");
      rerender();
    }, { kind: "quiet" }));
    body.append(cards, locked, actions);
  }

  async function sectionBrainHealing(ctx, body) {
    const response = await ctx.core.get("/brain/healing");
    const section = h("section", { class: "brain-healing", "data-screen": "brain.healing", "aria-labelledby": "brain-healing-title" });
    section.append(h("h4", { id: "brain-healing-title", text: "Self-healing for Fix code" }));
    section.append(h("p", { class: "help", text: "When a Fix code run fails, APRIL retries timeouts and provider hiccups from the step that failed. When tests or review fail, it asks for a read-only diagnosis and tries a revised fix. It stops at the budget below, or as soon as an attempt fails the same way. Commits still need your approval." }));
    if (!response.ok || !response.data || !response.data.settings) {
      section.append(notAvailable("Self-healing settings could not be loaded."));
      body.append(section);
      return;
    }
    const current = response.data.settings;
    const enabled = h("input", { type: "checkbox", checked: current.enabled === true, "aria-label": "Self-healing enabled" });
    const diagnose = h("input", { type: "checkbox", checked: current.diagnose === true, "aria-label": "Diagnose before retrying" });
    const attempts = h("input", { class: "input", type: "number", min: "0", max: "6", step: "1", value: String(current.max_attempts), "aria-label": "Maximum healing attempts" });
    const minutes = h("input", { class: "input", type: "number", min: "10", max: "480", step: "5", value: String(current.max_minutes), "aria-label": "Healing time budget in minutes" });
    section.append(
      h("label", { class: "brain-project-allow-push" }, [enabled, "Heal failed runs automatically"]),
      h("div", { class: "brain-role-fields" }, [
        h("label", { class: "field" }, ["Maximum attempts (0–6)", attempts]),
        h("label", { class: "field" }, ["Time budget (minutes)", minutes]),
      ]),
      h("label", { class: "brain-project-allow-push" }, [diagnose, "Diagnose test or review failures before retrying"]),
      h("div", { class: "brain-role-actions" }, [U.button("Save self-healing", async function () {
        const payload = {
          enabled: enabled.checked === true,
          diagnose: diagnose.checked === true,
          max_attempts: Number.parseInt(attempts.value, 10),
          max_minutes: Number.parseInt(minutes.value, 10),
        };
        const saved = await ctx.core.put("/brain/healing", payload);
        if (!saved.ok) {
          const code = saved.data && (saved.data.detail || (saved.data.error && saved.data.error.code));
          U.toast(code === "healing_attempts_invalid" ? "Attempts must be between 0 and 6." : code === "healing_minutes_invalid" ? "The time budget must be 10 to 480 minutes." : "Self-healing settings could not be saved.", "error");
          return;
        }
        U.toast("Self-healing saved.");
      }, { kind: "primary" })]),
    );
    body.append(section);
  }

  async function sectionBrainSetup(ctx, host, brainData, rerender) {
    const response = await ctx.core.get("/brain/projects");
    const projects = response.ok && response.data && Array.isArray(response.data.projects) ? response.data.projects : [];
    const fixCode = (brainData.config.workflows || []).find(function (item) { return item.id === "fix-code"; });
    const worktree = fixCode && (fixCode.nodes || []).find(function (item) { return item.type === "dev.worktree_create"; });
    const selectedId = worktree && worktree.config && worktree.config.project_id;
    const project = projects.find(function (item) { return item.id === selectedId; })
      || projects.find(function (item) { return item.is_self === true; }) || projects[0];
    const editor = h("section", { class: "brain-fix-setup", "data-screen": "brain.setup" });
    const states = { project: false, codex: false, claude: false, workflow: false, dryrun: false };
    const rows = h("ol", { class: "brain-fix-setup-steps" });
    const stepNodes = {};
    function paintStep(key, ok, label) {
      states[key] = ok;
      const row = stepNodes[key];
      if (row) {
        row.textContent = (ok ? "✓ " : "✗ ") + label;
        row.setAttribute("data-state", ok ? "ok" : "pending");
      }
    }
    function step(key, label) {
      const row = h("li", { class: "brain-fix-setup-step", "data-state": "pending", text: "✗ " + label });
      stepNodes[key] = row;
      rows.append(row);
    }
    const projectSelect = h("select", { class: "select", "aria-label": "Project for Fix code" });
    projects.forEach(function (item) {
      projectSelect.append(h("option", { value: item.id, selected: project && item.id === project.id, text: item.name + (item.is_self ? " · APRIL self project" : "") }));
    });
    const commands = h("textarea", {
      class: "input", rows: "5", "aria-label": "Suggested test commands",
    });
    commands.value = JSON.stringify(project ? project.test_commands : [], null, 2);
    const repoPath = project && project.repo_path || "";
    const py = repoPath ? repoPath.replace(/\/$/, "") + "/.venv/bin/python" : ".venv/bin/python";
    const suggested = [
      [py, "-m", "mypy", "april_common", "apps", "services", "agents", "skills"],
      ["make", "desktop-js"],
      [py, "-m", "pytest", "-q", "tests/test_brain_graph.py", "tests/test_web_assets_manifest.py", "tests/test_brain_api.py"],
    ];
    if (!project || !Array.isArray(project.test_commands) || project.test_commands.length === 0) commands.value = JSON.stringify(suggested, null, 2);
    editor.append(
      h("h3", { text: "Set up Fix code" }),
      h("p", { class: "help", text: "Choose the project and confirm the exact test commands that will run in its APRIL worktree." }),
      h("label", { class: "field" }, ["Project", projectSelect]),
      h("label", { class: "field" }, ["Test commands (JSON argv arrays)", commands]),
      U.button("Verify Codex", async function () {
        const result = await ctx.core.post("/connections/codex_cli/verify", {});
        paintStep("codex", result.ok, "Codex connection verified");
        if (!result.ok) U.toast("Codex verification failed. Sign in under Connections and retry.", "error");
      }, { kind: "small" }),
      U.button("Verify Claude Code", async function () {
        const result = await ctx.core.post("/connections/claude_code_cli/verify", {});
        paintStep("claude", result.ok, "Claude Code connection verified");
        if (!result.ok) U.toast("Claude Code verification failed. Sign in under Connections and retry.", "error");
      }, { kind: "small" }),
      U.button("Open Connections", function () { openSettings(ctx, "connections"); }, { kind: "quiet" }),
      rows,
      U.button("Apply setup and dry-run", async function () {
        if (!states.codex || !states.claude) {
          paintStep("workflow", false, "Verify Codex and Claude Code before enabling Fix code");
          U.toast("Verify both Codex and Claude Code before continuing.", "error");
          return;
        }
        const chosen = projects.find(function (item) { return item.id === projectSelect.value; });
        if (!chosen) { paintStep("project", false, "Project selected and tests saved"); return; }
        let parsed;
        try { parsed = JSON.parse(commands.value); }
        catch (_error) { paintStep("project", false, "Project selected and tests saved (invalid JSON)"); return; }
        const projectBody = Object.assign({}, chosen, { test_commands: parsed });
        const saveProject = await ctx.core.put("/brain/projects/" + encodeURIComponent(chosen.id), projectBody);
        paintStep("project", saveProject.ok, "Project selected and tests saved");
        if (!saveProject.ok) return;
        const latest = await ctx.core.get("/brain/workflows");
        const workflow = latest.ok && latest.data && (latest.data.workflows || []).find(function (item) { return item.id === "fix-code"; });
        if (!workflow) { paintStep("workflow", false, "Fix code points to the project and is enabled"); return; }
        const node = (workflow.nodes || []).find(function (item) { return item.type === "dev.worktree_create"; });
        if (node) node.config.project_id = chosen.id;
        workflow.enabled = true;
        const graph = {
          id: workflow.id, name: workflow.name, enabled: workflow.enabled,
          priority: workflow.priority, nodes: workflow.nodes, edges: workflow.edges,
        };
        const saveWorkflow = await ctx.core.put("/brain/workflows/fix-code", graph);
        paintStep("workflow", saveWorkflow.ok, "Fix code points to the project and is enabled");
        if (!saveWorkflow.ok) return;
        const dryrun = await ctx.core.post("/brain/dryrun", { text: "fix: test", origin: "text" });
        const selected = dryrun.ok && dryrun.data && dryrun.data.workflow_id === "fix-code";
        paintStep("dryrun", selected, "Dry-run selects Fix code");
        if (selected) {
          editor.append(h("p", { class: "status-line", text: "Fix code will handle messages starting with 'fix' or 'build'." }));
          U.toast("Fix code setup is complete.");
        } else U.toast("Fix code setup could not route the sample request.", "error");
      }, { kind: "primary" }),
      U.button("Back to workflows", function () { rerender(); }, { kind: "quiet" }),
    );
    step("project", "Project selected and tests saved");
    step("codex", "Codex connection verified");
    step("claude", "Claude Code connection verified");
    step("workflow", "Fix code points to the project and is enabled");
    step("dryrun", "Dry-run selects Fix code");
    host.querySelectorAll(".workflow-list-view").forEach(function (item) { item.remove(); });
    host.append(editor);
  }

  async function sectionBrainProjects(ctx, body, brainData, rerender) {
    const response = await ctx.core.get("/brain/projects");
    if (!response.ok || !response.data) {
      body.append(notAvailable("APRIL Brain projects could not be loaded."));
      return;
    }
    const projects = Array.isArray(response.data.projects) ? response.data.projects : [];
    body.append(h("p", { class: "help", text: "Projects are explicit owner-selected git checkouts. Test commands are argv lists and run only in a temporary APRIL worktree." }));
    const githubStatusResult = await ctx.core.get("/github/status");
    await renderGitHubProjects(ctx, body, projects, brainData, rerender, githubStatusResult);
    if (response.data.april_repo_available && !response.data.april_repo_added) {
      body.append(U.button("Add APRIL repo", async function () {
        const result = await ctx.core.post("/brain/projects/april", {});
        if (!result.ok) { brainToastError(result, "APRIL repo could not be added."); return; }
        U.toast("APRIL repo added.");
        rerender();
      }, { kind: "small" }));
    }
    let editing = null;
    const name = h("input", { class: "input", maxlength: "100", "aria-label": "Project name" });
    const path = h("input", { class: "input", id: "brain-project-repo-path", readonly: "readonly", "aria-label": "Selected git repository path" });
    const branch = h("input", { class: "input", value: "main", "aria-label": "Base branch" });
    const commands = h("textarea", {
      class: "input",
      rows: "4",
      "aria-label": "Test commands as JSON argv arrays",
      placeholder: '[["make","typecheck"],[".venv/bin/python","-m","pytest","-q"]]',
    });
    const allowPush = h("input", { type: "checkbox", "aria-label": "Allow pushing run branches" });
    const autoLand = h("input", { type: "checkbox", "aria-label": "Land self-fixes on main automatically" });
    // Owner decision 2026-11-27: only APRIL's own repo can land fixes on its base branch.
    const autoLandRow = h("div", { class: "brain-project-auto-land", "data-project-auto-land": "true" }, [
      h("label", { class: "brain-project-allow-push" }, [autoLand, "Land APRIL's own fixes on main automatically"]),
      h("p", { class: "help", text: "When tests pass and Claude Code approves, APRIL commits and fast-forwards main without waiting for your tap. It never force-pushes; if main moved, the fix stays on its branch. You still run ./update.sh to install." }),
    ]);
    autoLandRow.hidden = true;
    const form = h("section", { class: "brain-project-form", "data-screen": "brain.projects-form" }, [
      h("h4", { text: "Add project", "data-project-title": "true" }),
      h("label", { class: "field", "data-project-field": "name" }, ["Name", name]),
      h("div", { class: "field", "data-project-field": "repo_path" }, [
        h("label", { for: "brain-project-repo-path", text: "Git repository" }),
        h("div", { class: "brain-project-path" }, [
          path,
          U.button("Choose git folder", async function () {
            const native = root.pywebview && root.pywebview.api;
            if (!native || typeof native.pick_project_folder !== "function") { U.toast("Native folder picker is unavailable.", "error"); return; }
            try {
              const selected = await native.pick_project_folder();
              if (!selected || !selected.ok) { if (selected && selected.error !== "cancelled") U.toast("Choose a valid git repository.", "error"); return; }
              path.value = selected.path;
            } catch (_error) { U.toast("Folder picker could not open.", "error"); }
          }, { kind: "small" }),
        ]),
      ]),
      h("label", { class: "field", "data-project-field": "base_branch" }, ["Base branch", branch]),
      h("label", { class: "field", "data-project-field": "test_commands" }, ["Test commands (JSON argv arrays)", commands]),
      h("label", { class: "brain-project-allow-push" }, [allowPush, "Allow pushing branches"]),
      autoLandRow,
      U.button("Save project", async function () {
        form.querySelectorAll(".field-error").forEach(function (item) { item.remove(); });
        form.querySelectorAll("[aria-invalid]").forEach(function (item) { item.removeAttribute("aria-invalid"); });
        let testCommands;
        try { testCommands = JSON.parse(commands.value || "[]"); }
        catch (_error) {
          const field = form.querySelector('[data-project-field="test_commands"]');
          if (field) field.append(h("small", { class: "field-error", role: "alert", text: "Test commands must be a JSON list of argv lists." }));
          return;
        }
        const projectName = name.value.trim();
        const projectId = editing || projectName.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 64);
        const existing = projects.find(function (item) { return item.id === editing; });
        const row = {
          id: projectId, name: projectName, repo_path: path.value, base_branch: branch.value.trim(),
          test_commands: testCommands, allow_push: allowPush.checked, max_parallel_runs: 1,
          is_self: existing ? existing.is_self === true : false,
        };
        if (existing && existing.is_scratch === true) row.is_scratch = true;
        if (existing && existing.is_self === true && autoLand.checked) row.auto_land_main = true;
        const result = editing
          ? await ctx.core.put("/brain/projects/" + encodeURIComponent(editing), row)
          : await ctx.core.post("/brain/projects", row);
        if (!result.ok) {
          if (result.data && result.data.code === "already_a_project") {
            const existingId = result.data.existing_id;
            U.toast("This repository is already registered. Edit the existing project.", "error");
            const existingEdit = projects.find(function (item) { return item.id === existingId; });
            if (existingEdit) form.append(U.button("Edit existing", function () {
              const edit = body.querySelector('[data-project-edit="' + existingId + '"]');
              if (edit) edit.click();
            }, { kind: "small" }));
            return;
          }
          const errors = result.data && Array.isArray(result.data.errors) ? result.data.errors : [];
          if (errors.length) {
            errors.forEach(function (problem) {
              const fieldName = String(problem.field || "").split(".")[0];
              const field = form.querySelector('[data-project-field="' + fieldName + '"]');
              if (!field) return;
              const messages = {
                project_name_invalid: "Name is required.",
                project_not_git: "Not a git repository.",
                project_path_invalid: "Choose an existing absolute repository folder.",
                test_commands_invalid: "Test commands must be a JSON list of argv lists.",
                project_commands_invalid: "Use at most 10 test commands.",
                test_command_invalid: "Each test command must contain 1–20 string arguments.",
                test_command_unsafe: "Shell commands are not allowed.",
              };
              field.setAttribute("aria-invalid", "true");
              field.append(h("small", { class: "field-error", role: "alert", text: messages[problem.code] || "Check this project field." }));
            });
            return;
          }
          brainToastError(result, "Project could not be saved.");
          return;
        }
        U.toast(editing ? "Project updated." : "Project added.");
        rerender();
      }, { kind: "primary" }),
    ]);
    const projectSaveButton = form.children[form.children.length - 1];
    if (projectSaveButton && projectSaveButton.setAttribute) projectSaveButton.setAttribute("data-project-save", "true");
    const list = h("div", { class: "brain-project-list" });
    projects.forEach(function (project) {
      const editButton = U.button("Edit", function () {
        editing = project.id; name.value = project.name; path.value = project.repo_path;
        branch.value = project.base_branch; commands.value = JSON.stringify(project.test_commands || [], null, 2);
        allowPush.checked = project.allow_push === true;
        autoLandRow.hidden = project.is_self !== true;
        autoLand.checked = project.is_self === true && project.auto_land_main === true;
        form.querySelector("[data-project-title]").textContent = "Edit project · " + project.name;
        if (projectSaveButton) projectSaveButton.textContent = "Update project";
        name.focus();
        form.scrollIntoView({ behavior: "smooth", block: "start" });
      }, { kind: "small" });
      if (editButton.setAttribute) editButton.setAttribute("data-project-edit", project.id);
      else if (editButton.dataset) editButton.dataset.projectEdit = project.id;
      const row = h("article", { class: "brain-role-card" }, [
        h("h4", { text: project.name + (project.is_self ? " · APRIL self project" : "") }),
        h("p", { class: "help", text: project.base_branch + " · " + (Array.isArray(project.test_commands) ? project.test_commands.length : 0) + " test commands" + (project.auto_land_main === true ? " · lands fixes on " + project.base_branch + " automatically" : "") }),
        h("div", { class: "row" }, [
          editButton,
          U.button("Remove", async function () {
            const result = await ctx.core.del("/brain/projects/" + encodeURIComponent(project.id));
            if (!result.ok) {
              if (result.data && result.data.code === "project_in_use") {
                U.toast("This project is used by an enabled workflow. Reassign it before removing.", "error");
              } else brainToastError(result, "Project could not be removed.");
              return;
            }
            rerender();
          }, { kind: "quiet" }),
        ]),
      ]);
      list.append(row);
    });
    const fixCode = (brainData.config.workflows || []).find(function (item) { return item.id === "fix-code"; });
    if (fixCode && (projects.length || githubStatusResult.data?.enabled)) {
      const select = h("select", { class: "select", "aria-label": "Fix code project" });
      if (githubStatusResult.ok && githubStatusResult.data && githubStatusResult.data.enabled) {
        const node = (fixCode.nodes || []).find(function (item) { return item.type === "dev.worktree_create"; });
        select.append(h("option", { value: "auto", selected: node && node.config && node.config.project_id === "auto", text: "Auto (from my request)" }));
      }
      projects.forEach(function (project) {
        const node = (fixCode.nodes || []).find(function (item) { return item.type === "dev.worktree_create"; });
        const selected = node && node.config && node.config.project_id === project.id;
        select.append(h("option", { value: project.id, selected: selected, text: project.name }));
      });
      select.addEventListener("change", async function () {
        const node = (fixCode.nodes || []).find(function (item) { return item.type === "dev.worktree_create"; });
        if (!node) return;
        node.config.project_id = select.value;
        const result = await ctx.core.put("/brain/workflows/fix-code", fixCode);
        if (!result.ok) brainToastError(result, "Fix code project could not be selected.");
        else U.toast("Fix code project selected.");
      });
      body.append(h("label", { class: "field" }, ["Project used by Fix code", select]));
    }
    body.append(form, list);
    const folderResponse = await ctx.core.get("/brain/worktree-folder");
    if (folderResponse.ok && folderResponse.data) {
      const folderPath = h("input", {
        class: "input", readonly: "readonly", value: folderResponse.data.path || "",
        "aria-label": "Worktree folder path",
      });
      const folderSection = h("section", { class: "brain-role-card", "data-screen": "brain.worktree-folder" }, [
        h("h4", { text: "Worktree folder" }),
        h("p", { class: "help", text: "New Fix code worktrees are created here. Existing runs keep their recorded location." }),
        h("label", { class: "field" }, ["Folder", folderPath]),
        U.button("Choose folder", async function () {
          const native = root.pywebview && root.pywebview.api;
          if (!native || typeof native.pick_worktree_folder !== "function") { U.toast("Native folder picker is unavailable.", "error"); return; }
          const selected = await native.pick_worktree_folder();
          if (selected && selected.ok) folderPath.value = selected.path;
          else if (selected && selected.error !== "cancelled") U.toast("Choose an existing folder outside APRIL data and project repositories.", "error");
        }, { kind: "small" }),
        U.button("Save worktree folder", async function () {
          const saved = await ctx.core.put("/brain/worktree-folder", { path: folderPath.value });
          if (!saved.ok) { brainToastError(saved, "Worktree folder could not be saved."); return; }
          U.toast("Worktree folder saved.");
        }, { kind: "primary" }),
      ]);
      body.append(folderSection);
    }
  }

  async function sectionBrainUsage(ctx, body) {
    const response = await ctx.core.get("/brain/usage");
    if (!response.ok || !response.data) {
      body.append(notAvailable("APRIL Brain usage could not be loaded."));
      return;
    }
    const data = response.data;
    body.append(h("p", { class: "help", text: "ChatGPT and Claude plan limits are set by OpenAI/Anthropic; APRIL only counts its own calls." }));
    const rows = h("div", { class: "brain-usage-list" });
    const names = { openai_chatgpt_plan: "ChatGPT plan", codex_cli: "Codex CLI", claude_code_cli: "Claude Code CLI", claude_api: "Claude API", openai_api: "OpenAI API" };
    const providers = data.providers || {};
    Object.keys(names).forEach(function (provider) {
      const item = providers[provider] || {};
      rows.append(h("article", { class: "brain-usage-row" }, [
        h("h4", { text: names[provider] }),
        h("div", { class: "brain-usage-values" }, [
          h("p", { class: "help", text: "Calls " + (item.calls || 0) + " · failures " + (item.failures || 0) + " · rate limited " + (item.rate_limited || 0) + " · average " + (item.avg_ms || 0) + " ms" }),
          provider === data.reviewer_provider ? h("p", { class: "help", text: "Reviewer calls " + (data.reviewer_calls || 0) + " / " + (data.reviewer_daily_limit || 0) + " daily" }) : null,
          h("p", { class: "help", text: "Fallbacks " + (item.fallbacks || 0) + " · last call used fallback: " + (item.last_fallback ? "yes" : "no") }),
        ]),
      ]));
    });
    body.append(rows);
  }

  async function sectionConnections(ctx, body, rerender) {
    const data = await ctx.core.connections();
    const githubStatus = await ctx.core.get("/github/status");
    ctx.store.dispatch({ type: "CONNECTIONS", data: data });
    if (!data) { body.append(notAvailable("Connections could not be loaded.")); return; }
    await renderGitHubConnection(ctx, body, rerender, githubStatus);
    if (data.fallback) {
      body.append(h("p", { class: "help", text: "This April Core cannot report or connect AI accounts yet. Developer sign-in for Claude Code and Codex can be checked now." }));
    }
    const list = h("div");
    (data.lanes || []).forEach(function (lane) {
      const verified = lane.verified_at ? "Verified " + U.timeOfDay(lane.verified_at) : null;
      const kind = lane.paid === true ? "Paid API"
        : lane.id === "claude_code_cli"
          ? "Subscription, optional personal Mac chat"
          : lane.scope === "developer" ? "Subscription, developer work only"
          : lane.scope === "chat" && lane.paid === false ? "Included in your plan" : null;
      const row = h("div", { class: "lane" }, [
        h("span", { class: "lane-name", text: lane.label }),
        badge(LANE_WORD[lane.state] || "Unknown", LANE_TONE[lane.state]),
        h("span", { class: "lane-detail", text: [kind, lane.detail, lane.model ? "Model: " + lane.model : null, verified].filter(Boolean).join(". ") }),
      ]);
      const actions = laneActions(ctx, lane, data, rerender);
      if (actions.length) row.append(h("div", { class: "row", style: "grid-column: 1 / -1" }, actions));
      list.append(row);
    });
    body.append(list);
    if (data.fallback) {
      body.append(U.button("Check Claude Code and Codex sign-in", async function () {
        const checked = await ctx.core.checkDeveloperProviders();
        ctx.store.dispatch({ type: "CONNECTIONS", data: checked });
        U.toast("Checked.");
        rerender();
      }));
      return;
    }
    const consent = h("input", { type: "checkbox", id: "paid-consent", checked: data.paid_api_allowed === true });
    consent.addEventListener("change", async function () {
      if (consent.checked) {
        const ok = await U.confirmSheet({ title: "Allow paid API use?", body: "Claude and OpenAI APIs bill per request. April never switches to a paid lane without this, and your spending limits still apply.", confirm: "Allow paid use" });
        if (!ok) { consent.checked = false; return; }
      }
      const r = await ctx.core.put("/connections/paid-consent", { allowed: consent.checked });
      if (!r.ok) { consent.checked = !consent.checked; U.toast(r.error.message, "error"); }
    });
    body.append(h("h4", { text: "Paid API use" }), h("label", { class: "switch", for: "paid-consent" }, ["Allow paid API calls", consent]),
      h("p", { class: "help", text: "The Claude API is charged per request. You can instead select a verified Claude Code subscription for personal Mac chat above. Paid API consent and caps remain separate." }));
  }

  async function renderGitHubConnection(ctx, body, rerender, response) {
    response = response || await ctx.core.get("/github/status");
    if (!response.ok || !response.data) return;
    const status = response.data;
    const card = h("section", { class: "brain-role-card github-connection-card", "data-github-card": "true" }, [
      h("h4", { text: "GitHub" }),
    ]);
    const account = status.gh_found
      ? (status.logged_in
        ? "Signed in as " + String(status.login || "GitHub user")
        : status.error === "gh_unreachable"
          ? "GitHub status unavailable"
          : "GitHub CLI is not signed in")
      : "GitHub CLI not found";
    card.append(h("p", { class: "help", text: "gh " + (status.gh_found ? "found" : "missing") + " · " + account + " · repositories " + String(status.repo_count || 0) + " · last sync " + (status.synced_at || "never") }));
    if (!status.gh_found) card.append(h("p", { class: "help", text: "Install GitHub CLI and run `gh auth login` in Terminal" }));
    else if (!status.logged_in) card.append(h("p", { class: "help", text: status.error === "gh_unreachable"
      ? "GitHub CLI could not reach GitHub. Check your connection and retry."
      : "Sign in with your existing GitHub CLI login using `gh auth login` in Terminal." }));
    const enabled = h("input", { type: "checkbox", checked: status.enabled === true, disabled: !status.gh_found || !status.logged_in });
    enabled.addEventListener("change", async function () {
      if (enabled.checked) {
        const approved = await U.confirmSheet({
          title: "Enable GitHub access?",
          body: "APRIL will read any of your repositories when you ask about them, and may send that content to your selected AI provider. Code changes still need your approval.",
          confirm: "Enable GitHub access",
        });
        if (!approved) { enabled.checked = false; return; }
      }
      const result = await ctx.core.put("/github/enabled", { enabled: enabled.checked });
      if (!result.ok) { U.toast("GitHub access could not be updated.", "error"); enabled.checked = !enabled.checked; return; }
      U.toast(enabled.checked ? "GitHub access enabled." : "GitHub access disabled.");
      rerender();
    });
    card.append(h("label", { class: "switch" }, ["Automatically access all my GitHub repositories", enabled]));
    if (status.enabled) card.append(U.button("Sync now", async function () {
      const result = await ctx.core.post("/github/sync", {});
      U.toast(result.ok ? "GitHub repository catalog refreshed." : "GitHub sync failed: " + (result.error?.code || "unavailable"), result.ok ? null : "error");
      rerender();
    }, { kind: "small" }));
    body.append(card);
  }

  async function renderGitHubProjects(ctx, body, projects, brainData, rerender, statusResult) {
    statusResult = statusResult || await ctx.core.get("/github/status");
    const section = h("section", { class: "github-repositories", "data-github-repos": "true" });
    section.append(h("h4", { text: "GitHub repositories" }), h("p", { class: "help", text: "Repositories are read through your existing GitHub CLI login. Repository content is untrusted and may be sent to your selected Brain provider when you ask about it." }));
    body.append(section);
    if (!statusResult.ok || !statusResult.data) {
      section.append(h("p", { class: "help", text: "GitHub repository status is unavailable." }));
      return;
    }
    if (!statusResult.data.enabled) {
      section.append(h("p", { class: "help", text: "Sign in with `gh auth login` and enable GitHub access in Connections to browse repositories." }));
      return;
    }
    const query = h("input", { class: "input", type: "search", placeholder: "Search GitHub repositories", "aria-label": "Search GitHub repositories" });
    const rows = h("div", { class: "github-repository-list" });
    async function load() {
      const response = await ctx.core.get("/github/repos?q=" + encodeURIComponent(query.value.trim()));
      rows.replaceChildren();
      const repos = response.ok && response.data && Array.isArray(response.data.repos) ? response.data.repos : [];
      if (!repos.length) rows.append(U.empty(response.ok ? "No matching repositories in the catalog." : "GitHub repositories could not be loaded."));
      repos.forEach(function (repo) {
        const fullName = String(repo.full_name || "");
        const checkout = repo.checkout === "local" ? "Local" : repo.checkout === "managed" ? "Managed clone" : "Not cloned";
        const row = h("article", { class: "brain-role-card github-repository-row" }, [
          h("div", { class: "row" }, [h("h4", { class: "grow", text: String(repo.name || fullName) }), badge(repo.private ? "Private" : "Public")]),
          h("p", { class: "help", text: [repo.language || "Unknown language", repo.pushed_at ? "pushed " + String(repo.pushed_at).slice(0, 10) : "push date unknown", checkout].join(" · ") }),
          repo.description ? h("p", { class: "help", text: String(repo.description).slice(0, 300) }) : null,
        ]);
        const actions = h("div", { class: "row" });
        actions.append(U.button(repo.excluded ? "Include" : "Exclude", async function () {
          const excluded = repos.filter(function (item) { return item.excluded && item.full_name !== fullName; }).map(function (item) { return item.full_name; });
          if (!repo.excluded) excluded.push(fullName);
          const result = await ctx.core.put("/github/excluded", { full_names: excluded });
          U.toast(result.ok ? (repo.excluded ? "Repository included." : "Repository excluded.") : "Could not update repository access.", result.ok ? null : "error");
          load();
        }, { kind: "small" }));
        actions.append(U.button(repo.materialized_project_id ? "Use for Fix code" : "Use for Fix code", async function () {
          const result = await ctx.core.post("/github/materialize", { full_name: fullName });
          if (!result.ok) { U.toast("Could not prepare repository: " + (result.error?.code || "unavailable"), "error"); return; }
          const fixCode = (brainData.config.workflows || []).find(function (item) { return item.id === "fix-code"; });
          const node = fixCode && (fixCode.nodes || []).find(function (item) { return item.type === "dev.worktree_create"; });
          if (node) {
            node.config.project_id = result.data.project.id;
            const saved = await ctx.core.put("/brain/workflows/fix-code", fixCode);
            if (!saved.ok) { U.toast("Repository added, but Fix code project was not selected.", "error"); rerender(); return; }
          }
          U.toast("Repository ready for Fix code. Review suggested tests before saving them.");
          rerender();
        }, { kind: "small" }));
        row.append(actions);
        if (Array.isArray(repo.suggested_test_commands) && repo.suggested_test_commands.length) {
          row.append(h("p", { class: "help", text: "Suggested tests (not saved): " + JSON.stringify(repo.suggested_test_commands) }));
        }
        rows.append(row);
      });
    }
    query.addEventListener("input", load);
    section.append(query, rows);
    await load();
    void projects;
  }

  function laneActions(ctx, lane, data, rerender) {
    if (data.fallback) return [];
    const actions = [];
    if (lane.id === "openai_chatgpt_plan") {
      actions.push(U.button(lane.state === "connected" ? "Reconnect" : "Connect ChatGPT", async function () {
        const r = await ctx.core.post("/connections/chatgpt/start", { returning: lane.state === "connected" });
        if (!r.ok) { U.toast(r.error.message, "error"); return; }
        const url = r.data.authorization_url;
        const api = root.pywebview && root.pywebview.api;
        const opened = api && typeof api.open_external === "function"
          ? await api.open_external(url) : root.open(url, "_blank", "noopener");
        if (!opened) U.toast("Could not open the system browser for ChatGPT sign-in.");
        U.toast("Finish signing in to ChatGPT in your browser, then come back.");
      }, { kind: "small" }));
      actions.push(h("p", { class: "help", text: "Choose a ChatGPT model under APRIL Brain." }));
    } else if (lane.id === "claude_api" || lane.id === "openai_api" || lane.id === "free_helper") {
      actions.push(U.button(lane.state === "connected" ? "Replace key" : "Add key", async function () {
        const secret = h("input", { class: "input", type: "password", autocomplete: "off", "aria-label": lane.label + " key" });
        const model = h("input", { class: "input", placeholder: "Model ID", value: lane.model || "", "aria-label": "Model" });
        const wrap = h("div", { class: "field" }, [secret, model, h("p", { class: "help", text: "Stored in your Mac's Keychain. April never shows it again." })]);
        const ok = await U.confirmSheet({ title: lane.label, detail: wrap, confirm: "Save" });
        const value = secret.value;
        secret.value = "";
        if (!ok || !value) return;
        const r = await ctx.core.put("/connections/" + encodeURIComponent(lane.id) + "/credential", { secret: value, model: model.value.trim() || null });
        U.toast(r.ok ? "Saved. Verifying…" : r.error.message, r.ok ? null : "error");
        if (r.ok) await ctx.core.post("/connections/" + encodeURIComponent(lane.id) + "/verify", {});
        rerender();
      }, { kind: "small" }));
      if (lane.state === "connected") {
        actions.push(U.button("Remove", async function () {
          const ok = await U.confirmSheet({ title: "Remove " + lane.label + "?", body: "The stored key is deleted.", confirm: "Remove", danger: true });
          if (!ok) return;
          await ctx.core.del("/connections/" + encodeURIComponent(lane.id) + "/credential");
          rerender();
        }, { kind: "small" }));
      }
    }
    if ((lane.id !== "openai_chatgpt_plan" && (lane.state === "connected" || lane.state === "needs_attention")) ||
        lane.id === "claude_code_cli" || lane.id === "codex_cli") {
      actions.push(U.button("Verify", async function () {
        const r = await ctx.core.post("/connections/" + encodeURIComponent(lane.id) + "/verify", {});
        U.toast(r.ok ? "Verified." : "Not verified: " + r.error.message, r.ok ? null : "error");
        rerender();
      }, { kind: "small" }));
    }
    return actions;
  }

  async function sectionVoice(ctx, body, rerender) {
    const speech = (ctx.core.features() || {}).speech || {};
    body.append(h("p", { class: "help", text:
      "Voice uses Apple on-device dictation and macOS speech. Nothing is uploaded for transcription." }));
    const prefs = ctx.prefs();
    const auto = h("select", { class: "select", id: "auto-send", "aria-label": "After transcribing" }, [
      h("option", { value: "0", text: "Wait for me to send", selected: prefs.autoSendMs === 0 }),
      h("option", { value: "2000", text: "Send after 2 seconds", selected: prefs.autoSendMs === 2000 }),
      h("option", { value: "4000", text: "Send after 4 seconds", selected: prefs.autoSendMs === 4000 }),
    ]);
    auto.addEventListener("change", function () { ctx.setPref("autoSendMs", Number(auto.value)); });
    body.append(h("label", { class: "field" }, ["After transcribing", auto]));

    const macSpeech = Boolean(root.pywebview && root.pywebview.api &&
      typeof root.pywebview.api.mac_speak_reply === "function");
    const read = h("input", { type: "checkbox", id: "read-aloud", checked: prefs.readAloud === true, disabled: !speech.speak && !macSpeech });
    read.addEventListener("change", function () { ctx.setPref("readAloud", read.checked); });
    body.append(h("label", { class: "switch", for: "read-aloud" }, ["Read replies aloud", read]));
    if (!speech.speak && macSpeech) body.append(h("p", { class: "help", text:
      "Read-aloud uses your installed macOS system voice, pinned to the selected audio output. " +
      "This is local playback, not a neural voice or a hosted TTS service." }));
    else if (!speech.speak) body.append(h("p", { class: "help", text:
      "Spoken replies are unavailable in this browser. Open APRIL.app to use local Mac speech." }));

    if (speech.speak) {
      const r = await ctx.core.get("/voice/voices");
      if (r.ok && r.data && (r.data.voices || []).length) {
        const select = h("select", { class: "select", "aria-label": "April's voice" });
        r.data.voices.forEach(function (v) { select.append(h("option", { value: v.id, text: v.label, selected: v.id === r.data.selected })); });
        select.addEventListener("change", async function () {
          const s = await ctx.core.put("/voice/settings", { voice: select.value });
          U.toast(s.ok ? "Voice changed." : s.error.message, s.ok ? null : "error");
        });
        body.append(h("label", { class: "field" }, ["April's voice", select]));
      }
    }

    const native = root.pywebview && root.pywebview.api;
    if (native && typeof native.conversation_configure === "function") {
      let settings = {};
      try { settings = await native.conversation_settings(); } catch (_error) { settings = {}; }
      body.append(h("h4", { text: "Conversation Mode" }));
      body.append(h("p", { class: "help", text: "After a wake phrase, April can listen for back-to-back voice turns. Microphone capture requires your explicit consent here and may also show Apple's microphone permission prompt." }));
      const enabled = h("input", { type: "checkbox", checked: settings.enabled === true });
      const consent = h("input", { type: "checkbox", checked: settings.microphone_consent === true });
      const timeout = h("select", { class: "select" }, [
        h("option", { value: "30", text: "30 seconds", selected: settings.silence_timeout === 30 }),
        h("option", { value: "60", text: "60 seconds", selected: !settings.silence_timeout || settings.silence_timeout === 60 }),
        h("option", { value: "120", text: "120 seconds", selected: settings.silence_timeout === 120 }),
        h("option", { value: "300", text: "5 minutes", selected: settings.silence_timeout === 300 }),
        h("option", { value: "600", text: "10 minutes", selected: settings.silence_timeout === 600 }),
      ]);
      body.append(h("label", { class: "field" }, ["Enable Conversation Mode", enabled]));
      body.append(h("label", { class: "field" }, ["I consent to microphone capture during Conversation Mode", consent]));
      body.append(h("label", { class: "field" }, ["End after silence", timeout]));
      body.append(h("p", { class: "help", text: "Voice uses your Everyday brain (APRIL Brain)." }));
      body.append(U.button("Save Conversation Mode", async function () {
        const result = await native.conversation_configure(
          enabled.checked, consent.checked, Number(timeout.value), settings.voice_brain || "openai_chatgpt_plan", false,
        );
        if (result && result.ok) {
          ctx.setConversationSettings(result.settings);
          U.toast("Conversation Mode settings saved.");
        } else U.toast("Conversation Mode settings could not be saved.", "error");
      }, { kind: "primary" }));
    }
    if (native && typeof native.voice_wake_status === "function" &&
        typeof native.voice_wake_phrases_configure === "function") {
      const wake = await native.voice_wake_status();
      const phrases = Array.isArray(wake.wake_phrases) ? wake.wake_phrases.slice() : ["hey april"];
      const list = h("div", { class: "wake-phrase-editor" });
      function renderPhrases() {
        list.replaceChildren();
        phrases.forEach(function (phrase, index) {
          const input = h("input", { type: "text", class: "input", value: phrase,
            "aria-label": "Wake phrase " + (index + 1), maxlength: "40" });
          input.addEventListener("input", function () { phrases[index] = input.value; });
          const remove = U.button("Remove", function () {
            phrases.splice(index, 1); renderPhrases();
          }, { kind: "small" });
          list.append(h("div", { class: "row" }, [input, remove]));
        });
      }
      renderPhrases();
      body.append(h("h4", { text: "Wake phrases" }),
        h("p", { class: "help", text: "Every phrase must include 'April'. Example: 'April, you up?', 'Wake up April'." }),
        list,
        U.button("Add phrase", function () {
          if (phrases.length < 8) { phrases.push(""); renderPhrases(); }
        }, { kind: "small" }),
        U.button("Save wake phrases", async function () {
          const result = await native.voice_wake_phrases_configure(phrases);
          if (result && result.ok) { U.toast("Wake phrases saved."); rerender(); }
          else U.toast("Wake phrases not saved: " + String(result && result.error || "invalid_option"), "error");
        }, { kind: "primary" }));
    }
    if (native && typeof native.voice_style_status === "function") {
      const style = await native.voice_style_status();
      body.append(
        h("h4", { text: "April's assistant voice" }),
        h("p", { class: "help", text:
          "Choose an original female macOS voice style inspired by FRIDAY's calm, precise delivery. " +
          "This is not a recording or clone of the film performance, and no voice model is downloaded." })
      );
      if (!style.ok) {
        body.append(notAvailable("Mac speech voice preferences are unavailable."));
      } else {
        const options = (style.options || []).map(function (entry) {
          return h("option", {
            value: entry.id, text: entry.label, selected: entry.id === style.selected,
          });
        });
        const profile = h("select", {
          class: "select", id: "april-voice-style",
          "aria-label": "April's voice profile",
        }, options);
        profile.addEventListener("change", async function () {
          try {
            const result = await native.voice_style_configure(profile.value);
            U.toast(result.ok
              ? "Voice profile saved. Use Greet and start voice now to hear it."
              : "Could not save your voice preference.",
              result.ok ? null : "error");
            rerender();
          } catch (_error) {
            U.toast("The voice preference could not be updated.", "error");
          }
        });
        body.append(h("label", { class: "field" }, ["Assistant voice style", profile]));
        if (Array.isArray(style.installed_voices) && style.installed_voices.length) {
          const voices = h("select", {
            class: "select", id: "april-specific-voice",
            "aria-label": "April's installed Mac voice",
          }, style.installed_voices.map(function (name) {
            return h("option", {
              value: name, text: name,
              selected: name === style.voice,
            });
          }));
          voices.addEventListener("change", async function () {
            const result = await native.voice_style_delivery(voices.value, null);
            U.toast(result.ok
              ? "System voice updated. Try Preview voice below."
              : "Voice could not be selected. Please use an installed voice.",
              result.ok ? null : "error");
            rerender();
          });
          const rate = h("input", {
            type: "range", id: "april-speaking-rate",
            min: "120", max: "210", step: "5",
            value: String(style.rate || 154),
            "aria-label": "Speaking rate, words per minute",
          });
          const paceLabel = h("span", {
            class: "help", text: (style.rate || 154) + " words/minute",
          });
          rate.addEventListener("input", function () {
            paceLabel.textContent = rate.value + " words/minute";
          });
          rate.addEventListener("change", async function () {
            const result = await native.voice_style_delivery(null, Number(rate.value));
            U.toast(result.ok ? "Speaking pace saved." : "Could not save pace.",
              result.ok ? null : "error");
          });
          const emotion = h("select", {
            class: "select", id: "april-emotion-mode",
            "aria-label": "April's emotional delivery",
          }, (style.emotion_options || []).map(function (entry) {
            return h("option", {
              value: entry.id, text: entry.label,
              selected: entry.id === (style.emotion || "auto"),
            });
          }));
          const intensity = h("select", {
            class: "select", id: "april-emotion-intensity",
            "aria-label": "April's vocal expression level",
          }, (style.intensity_options || []).map(function (entry) {
            return h("option", {
              value: entry.id, text: entry.label,
              selected: entry.id === (style.intensity || "subtle"),
            });
          }));
          async function saveEmotion() {
            try {
              const updated = await native.voice_emotion_configure(
                emotion.value, intensity.value
              );
              U.toast(updated.ok
                ? "Emotional delivery saved. Use Preview voice to hear it."
                : "Could not change emotional delivery.",
                updated.ok ? null : "error");
            } catch (_error) {
              U.toast("Emotional delivery is unavailable.", "error");
            }
          }
          emotion.addEventListener("change", saveEmotion);
          intensity.addEventListener("change", saveEmotion);
          body.append(
            h("label", { class: "field" }, ["Installed female Mac voice", voices]),
            h("label", { class: "field" }, ["Voice delivery pace", rate, paceLabel]),
            h("label", { class: "field" }, ["Emotional delivery", emotion]),
            h("label", { class: "field" }, ["Expression strength", intensity]),
            h("p", { class: "help", text:
              "Automatic mode adjusts April's delivery using simple cues in its own response. " +
              "Choose warm, cheerful, reassuring or focused for a fixed tone. " +
              "This stays on your Mac; no emotion model or paid API is used. " +
              "April adjusts speaking pace only; macOS cannot reliably apply emotion tags. " +
              "No bracketed speech codes will be sent or spoken." }),
            U.button("Preview voice — no alert", async function () {
              const result = await native.voice_style_preview();
              U.toast(result.ok
                ? "Playing a short voice sample on the selected output."
                : "Cannot preview: " + String(result.error || "unavailable"),
                result.ok ? null : "error");
            }, { kind: "small" }),
            h("p", { class: "help", text:
              "This preview speaks directly through the approved AirPods output or Mac speakers. " +
              "No confirmation chime or film audio is played. Installed Apple voices cannot reproduce " +
              "the exact FRIDAY performance; try different installed voices and a slower pace." }),
          );
        }
        if (!style.voice_installed) {
          body.append(h("p", { class: "help", text:
            "No compatible female macOS voice is installed. Add Moira (Irish) or Serena (British) " +
            "under macOS System Settings → Accessibility → Read & Speak → System Voice." }));
        } else {
          body.append(h("p", { class: "help", text:
            "Current macOS voice: " + style.voice +
            " · " + style.rate + " words/min." +
            (style.fallback
              ? " Preferred voice " + style.preferred_voice + " is not installed. " +
                "Add it under macOS System Voice settings to use this preset's intended accent."
              : " This voice is used for AirPods greetings, spoken replies and wake greetings.") }));
        }
      }
    }
    if (native && typeof native.airpods_devices === "function") {
      const response = await native.airpods_devices();
      const state = response.status || {};
      body.append(h("h4", { text: "My AirPods — automatic voice" }),
        h("p", { class: "help", text:
          "Select your exact Bluetooth headphones once. When they become your Mac's audio output, April says 'Welcome back sir' using a female Mac voice, then offers hands-free conversation. Not an in-ear sensor. Voice capture uses the on-device Apple Speech helper; enable Conversation Mode microphone consent." }));
      if (!response.supported) {
        body.append(notAvailable("CoreAudio headphone discovery is unavailable on this Mac."));
      } else {
        const devices = Array.isArray(response.devices) ? response.devices : [];
        const activeDevice = devices.find(function (device) { return device.active_output === true; });
        const needsReenrollment = Boolean(
          state.enabled && activeDevice &&
          (state.reenroll_needed === true || activeDevice.enrolled === false)
        );
        const currentDeviceEnrolled = Boolean(
          state.enabled && activeDevice && activeDevice.enrolled === true
        );
        const selection = h("select", { class: "select", "aria-label": "Your Bluetooth headphones" });
        if (!activeDevice) {
          selection.append(h("option", {
            value: "", selected: true,
            text: "No active Bluetooth output — select AirPods in macOS Sound",
          }));
        }
        devices.forEach(function (device) {
          selection.append(h("option", {
            value: device.uid,
            text: device.name + (device.active_output
              ? (device.enrolled ? " — ACTIVE + enrolled" : " — ACTIVE Mac audio output")
              : (device.enrolled ? " — saved earlier (INACTIVE)" : " — inactive (cannot enrol)")),
            selected: device.active_output === true,
            disabled: device.active_output !== true,
          }));
        });
        body.append(
          h("label", { class: "field" }, ["Select the active AirPods", selection]),
          h("p", { class: "help", text: activeDevice
            ? "Only the ACTIVE Mac audio output can be enrolled. Other Bluetooth endpoints may have the same name, including microphone profiles."
            : "Choose your AirPods under macOS Control Centre → Sound → Output, then click Re-scan audio devices." }),
          U.button("Re-scan audio devices", function () { rerender(); }, { kind: "small" }),
        );
        body.append(h("p", { class: "help", text: !state.enabled
          ? "Off. No automatic greeting, microphone or cloud transcription."
          : needsReenrollment
            ? "The saved AirPods endpoint is NOT the active output. April cannot greet until you replace its saved pairing."
            : "Enrolled for " + (state.name || "your selected AirPods") + "."
        }));
        if (needsReenrollment) {
          body.append(h("p", { class: "help", text:
            "Action required: click Update selected AirPods below to enrol the ACTIVE output. " +
            "The greeting test is disabled until you do. April will not switch its approved device automatically." }));
        }
        if (state.enabled && state.active && !state.mic_ready) {
          body.append(h("p", { class: "help", text:
            "Greeting is available, but hands-free conversation is paused. Set your AirPods as the Mac's microphone input and select them here again." }));
        }
        if (state.error) body.append(h("p", { class: "help", text: String(state.error) }));
        const buttons = h("div", { class: "row" }, [
          U.button(state.enabled ? "Update selected AirPods" : "Enable for selected AirPods", async function () {
            if (!selection.value) {
              U.toast("Select your AirPods as the Mac audio output, then re-scan.", "error");
              return;
            }
            // Audio routing may change while this sheet is open; revalidate
            // the *exact* CoreAudio UID just before submitting enrollment.
            const latest = await native.airpods_devices();
            const current = (latest.devices || []).find(function (d) {
              return d.uid === selection.value && d.active_output === true;
            });
            if (!current) {
              U.toast("That AirPods endpoint is not the active Mac audio output. Select the active one and re-scan.", "error");
              rerender();
              return;
            }
            if (!state.enabled || needsReenrollment) {
              const approved = await U.confirmSheet({
                title: needsReenrollment ? "Replace the enrolled AirPods output?" : "Enable automatic AirPods voice?",
                body: needsReenrollment
                  ? "April previously saved a different Bluetooth audio endpoint. Replace it with the exact ACTIVE Mac audio output? This re-authorizes the selected AirPods for greetings and optional microphone capture and hosted speech transcription. Your approval is required before changing devices."
                  : "Only this exact Bluetooth audio device can trigger April. When it connects and becomes your Mac audio output, April will speak a greeting and hands-free mode may record spoken utterances and send them to your configured hosted speech service. Nothing is recorded while disconnected. Use Disable to revoke access.",
                confirm: needsReenrollment ? "Replace AirPods pairing" : "Enable for my AirPods",
              });
              if (!approved) return;
            }
            const result = await native.airpods_configure(selection.value, true);
            U.toast(result.ok
              ? "Active AirPods output enrolled. Test the greeting below, or reconnect to trigger automatically."
              : result.error === "selected_airpods_not_active"
                ? "The selected Bluetooth endpoint is not your current Mac audio output. Re-scan and choose the ACTIVE output."
                : "Could not register these headphones: " + result.error,
              result.ok ? null : "error");
            if (result.ok) {
              ctx.refreshHeadphones();
              rerender();
            }
          }, { kind: "small" }),
        ]);
        if (state.enabled) {
          const greetButton = U.button("Greet and start voice now", async function () {
            const result = await native.airpods_test_greeting();
            U.toast(result.ok
              ? "Greeting sent to the selected AirPods."
              : result.error === "selected_airpods_not_active"
                ? "Saved AirPods output is inactive. Re-scan and click Update selected AirPods first."
                : "Could not greet: " + result.error,
              result.ok ? null : "error");
            ctx.refreshHeadphones();
            rerender();
          }, { kind: "small" });
          greetButton.disabled = !currentDeviceEnrolled;
          if (greetButton.disabled) {
            greetButton.title = "Enrol the ACTIVE output before testing the greeting";
          }
          buttons.append(
            greetButton,
            U.button("Disable automatic voice", async function () {
              const result = await native.airpods_configure("", false);
              U.toast(result.ok ? "Automatic AirPods voice disabled." : "Could not disable.");
              ctx.refreshHeadphones();
              rerender();
            }, { kind: "small" }),
          );
        }
        body.append(buttons);
        body.append(h("p", { class: "help", text:
          "AirPods greetings can work without transcription, but hands-free conversation requires a configured speech-to-text provider. " +
          "If April greets you but cannot listen, the speech provider is unavailable; it is not a wake-phrase recognition failure. " +
          "If speech-to-text is unavailable, an explicitly enabled Hey April listener can take over on your enrolled AirPods. Quiet mode requires Apple's Speech bindings; Legacy mode must be chosen explicitly and may show an OS overlay." }));
      }
    }

    const hideOrb = h("input", { type: "checkbox", id: "hide-orb", checked: prefs.orbHidden === true });
    hideOrb.addEventListener("change", function () { ctx.setPref("orbHidden", hideOrb.checked); });
    body.append(h("h4", { text: "Display" }), h("label", { class: "switch", for: "hide-orb" }, ["Hide the orb", hideOrb]),
      h("p", { class: "help", text: "Status is always shown in words. Motion follows your system's Reduce Motion setting." }));

    if (native && typeof native.voice_wake_status === "function") {
      const wake = await native.voice_wake_status();
      body.append(
        h("h4", { text: "April, wake up — Mac speakers or enrolled AirPods fallback" }),
        h("p", { class: "help", text:
          "The optional Mac wake recognizer listens for your saved wake phrases: " +
          (Array.isArray(wake.wake_phrases) && wake.wake_phrases.length ? wake.wake_phrases.join(", ") : "hey april") +
          ". Examples include 'wake up April' and 'April are you there'. It uses Mac speakers normally. When hands-free transcription fails, it may listen on the already enrolled AirPods microphone instead, after your separate wake opt-in. Voice phrases never authenticate you or approve actions." })
      );
      if (!wake.supported) {
        body.append(notAvailable("The macOS speech command recognizer is unavailable."));
      } else {
        const atLogin = h("input", {
          type: "checkbox", id: "wake-login",
          checked: wake.at_login === true,
        });
        body.append(h("label", { class: "switch", for: "wake-login" },
          ["Keep April running hidden at Mac login", atLogin]));
        const wakeMode = h("select", {
          class: "select", id: "april-wake-mode",
          "aria-label": "April wake recognition mode",
        }, [
          h("option", {
            value: "quiet", selected: wake.mode !== "legacy",
            text: "Quiet wake — no floating command window or chime",
          }),
          h("option", {
            value: "legacy", selected: wake.mode === "legacy",
            text: "Legacy macOS commands — may show microphone overlay and sound",
          }),
        ]);
        body.append(
          h("label", { class: "field" }, ["Wake-word engine", wakeMode]),
          h("p", { class: "help", text:
            "Quiet wake uses Apple's on-device Speech framework with no April-managed sound or " +
            "floating command UI. It requires microphone and speech permission, and may be unavailable " +
            "on some Macs. The system privacy recording indicator cannot be hidden." }),
          h("p", { class: "help", text:
            "If a floating mic icon or alert sound still comes from macOS Voice Control, open " +
            "System Settings → Accessibility → Voice Control. Turn off 'Play sound when command " +
            "is recognised' and 'Show hints', set Overlay to None, or turn Voice Control off. " +
            "April's own quiet wake setting is separate from macOS Voice Control." }),
        );
        if (typeof native.open_macos_voice_control_settings === "function") {
          body.append(U.button("Open macOS Voice Control settings", async function () {
            const opened = await native.open_macos_voice_control_settings();
            if (!opened) U.toast("Could not open macOS System Settings.", "error");
          }, { kind: "small" }));
        }
        if (!wake.quiet_supported) {
          body.append(h("p", { class: "help", text:
            "Quiet wake's Apple Speech/AVFoundation bindings are unavailable in this installed app. " +
            "Run ./install.sh --voice-doctor from APRIL's Git checkout, then rebuild using ./install.sh --install. " +
            "For a temporary alternative, disconnect AirPods, select Mac speakers, and explicitly choose " +
            "Legacy macOS commands. Legacy recognition may produce a floating overlay or system sound." }));
        }
        body.append(h("p", { class: "help", text:
          wake.enabled
            ? (wake.listening ? "Listening for: April wake up" :
              "Wake enabled but not listening. Check speech permissions and the status below.")
            : "Off. April does not listen for wake words. Turn it on explicitly to grant microphone access."
        }));
        if (wake.error) body.append(h("p", { class: "help", text: String(wake.error) }));
        if (wake.enabled && wake.voice_ready === false) {
          body.append(h("p", { class: "help", text:
            "The configured macOS voice is still being checked. Wait for it to finish before testing a wake phrase." }));
        }
        if (
          wake.enabled && wake.mode !== "legacy" && wake.quiet_supported &&
          typeof native.voice_wake_diagnostics_configure === "function"
        ) {
          body.append(
            h("h4", { text: "Temporary wake recognition diagnostics" }),
            h("p", { class: "help", text:
              "Owner-only and off by default. For five minutes April can log whether Apple's " +
              "on-device recognizer returned partial or final results, phrase-match categories, " +
              "word counts, alternative counts, callback timing, and bounded task errors. " +
              "No audio or recognized words are saved. Enabling this restarts the quiet listener." }),
            U.button(
              wake.recognition_diagnostics ? "Stop temporary wake diagnostics" : "Start 5-minute wake diagnostics",
              async function () {
                const enabled = wake.recognition_diagnostics !== true;
                if (enabled) {
                  const approved = await U.confirmSheet({
                    title: "Enable temporary wake diagnostics?",
                    body: "For five minutes, APRIL will write transcript-free speech-recognition " +
                      "categories and bounded timing/count fields to its private live.log. " +
                      "It will not store microphone audio or recognized words. The helper restarts " +
                      "when diagnostics start, and the session turns itself off after five minutes.",
                    confirm: "Enable 5-minute diagnostics",
                  });
                  if (!approved) return;
                }
                const result = await native.voice_wake_diagnostics_configure(enabled);
                U.toast(result.ok
                  ? (enabled ? "Temporary wake diagnostics enabled for five minutes."
                    : "Temporary wake diagnostics stopped.")
                  : "Could not update wake diagnostics: " + result.error,
                result.ok ? null : "error");
                rerender();
              }, { kind: "small" }),
          );
        }
        const buttons = h("div", { class: "row" });
        buttons.append(U.button(wake.enabled ? "Update wake settings" : "Enable wake phrase",
          async function () {
            if (!wake.enabled) {
              const approved = await U.confirmSheet({
                title: "Enable hands-free wake on this Mac?",
                body: "April will listen for your saved wake phrases: " +
                  (Array.isArray(wake.wake_phrases) && wake.wake_phrases.length ? wake.wake_phrases.join(", ") : "hey april") +
                  " while its app is running. macOS may use its speech services, subject to system permissions. Anyone near the microphone can trigger a greeting, but no one can approve actions using a wake phrase. Starting hidden at login is a separate opt-in.",
                confirm: "Enable wake phrase",
              });
              if (!approved) return;
            }
            const result = await native.voice_wake_configure(
              true, atLogin.checked, wakeMode.value
            );
            U.toast(result.ok ? "Wake phrase enabled." : "Could not enable: " + result.error,
              result.ok ? null : "error");
            rerender();
          }, { kind: "small" }));
        if (wake.enabled) buttons.append(U.button("Disable wake phrase", async function () {
          const result = await native.voice_wake_configure(false, false);
          U.toast(result.ok ? "Mac wake phrase disabled." : "Could not disable: " + result.error,
            result.ok ? null : "error");
          rerender();
        }, { kind: "small" }));
        body.append(buttons,
          h("p", { class: "help", text:
            "Start-at-login uses a user-owned LaunchAgent and takes effect at your next Mac login. The wake listener needs April running; quitting April stops it for this session. The microphone is never used before you enable this." }));
      }
    }
  }

  async function sectionMemory(ctx, body, rerender) {
    const query = h("input", { class: "input grow", type: "search", placeholder: "Search memory", "aria-label": "Search memory" });
    const results = h("div");
    async function search() {
      const q = query.value.trim() || "*";
      const r = await ctx.core.get("/memory/search?q=" + encodeURIComponent(q));
      results.replaceChildren();
      const items = r.ok && r.data ? r.data.results || [] : [];
      if (!r.ok) { results.append(notAvailable("Memory could not be searched: " + r.error.message)); return; }
      if (!items.length) { results.append(U.empty("Nothing stored matches.")); return; }
      items.forEach(function (m) {
        results.append(h("article", { class: "card" }, [
          h("p", { text: m.content }),
          h("div", { class: "row" }, [
            badge(m.kind || m.memory_type || "memory"),
            h("span", { class: "help grow", text: m.reason ? "Why: " + m.reason : "" }),
            U.button("Forget", async function () {
              const ok = await U.confirmSheet({ title: "Forget this?", body: String(m.content).slice(0, 200), confirm: "Forget", danger: true });
              if (!ok) return;
              const d = await ctx.core.del("/memory/" + encodeURIComponent(m.id));
              U.toast(d.ok ? "Forgotten." : d.error.message, d.ok ? null : "error");
              search();
            }, { kind: "small" }),
          ]),
        ]));
      });
    }
    query.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); search(); } });
    body.append(h("div", { class: "row" }, [query, U.button("Search", search)]), results);

    const content = h("textarea", { class: "textarea", "aria-label": "Something April should remember" });
    const type = h("select", { class: "select", "aria-label": "Kind" }, [h("option", { value: "preference", text: "Preference" }), h("option", { value: "fact", text: "Fact" })]);
    body.append(h("h4", { text: "Teach April something" }), content, h("div", { class: "row" }, [type, U.button("Remember", async function () {
      const text = content.value.trim();
      if (!text) return;
      const state = ctx.store.getState();
      const r = await ctx.core.post("/memory", { content: text, memory_type: type.value, reason: "Added by you in Settings.", project_id: state.activeProjectId });
      U.toast(r.ok ? "Remembered." : r.error.message, r.ok ? null : "error");
      if (r.ok) { content.value = ""; search(); }
    })]));

    body.append(h("h4", { text: "Export" }), h("p", { class: "help", text: "Downloads everything April remembers as a JSON file. Keep it somewhere private." }),
      U.button("Export memory", async function () {
        const r = await ctx.core.get("/memory/export");
        if (!r.ok) { U.toast(r.error.message, "error"); return; }
        const blob = new Blob([JSON.stringify(r.data, null, 2)], { type: "application/json" });
        const url = URL.createObjectURL(blob);
        const a = h("a", { href: url, download: "april-memory-export.json" });
        document.body.append(a); a.click(); a.remove();
        setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
      }, { kind: "small" }));

    body.append(h("h4", { text: "Activity log" }), h("p", { class: "help", text: "What April did, without message content, file contents or secrets." }));
    const feed = h("div", { class: "feed" });
    body.append(feed);
    const act = await ctx.core.get("/diagnostics/activity?limit=60");
    const D = root.AprilDashboard;
    const events = act.ok && act.data ? act.data.events || [] : [];
    if (!events.length) feed.append(U.empty(act.ok ? "No activity yet." : "Activity log unavailable."));
    events.forEach(function (e) {
      const r = D.activityRow(e);
      const bits = [r.kind, r.agent ? "agent " + r.agent : null, r.tool ? "tool " + r.tool : null, r.permission !== null ? "level " + r.permission : null, r.outcome].filter(Boolean);
      feed.append(h("div", { text: r.time + "  " + bits.join(", ") }));
    });
    await search();
    void rerender;
  }

  function isoFromLocal(value) {
    if (!value) return null;
    const d = new Date(value);
    if (isNaN(d.getTime())) return null;
    const pad = function (n) { return String(Math.abs(n)).padStart(2, "0"); };
    const off = -d.getTimezoneOffset();
    return value.length === 16 ? value + ":00" + (off >= 0 ? "+" : "-") + pad(Math.floor(Math.abs(off) / 60)) + ":" + pad(Math.abs(off) % 60) : d.toISOString();
  }

  async function sectionReminders(ctx, body, rerender) {
    const brief = await ctx.core.get("/scheduler/briefing/preview");
    body.append(h("h4", { text: "Today's briefing" }));
    if (brief.ok && brief.data) {
      body.append(h("article", { class: "card" }, [
        h("p", { class: "card-title", text: brief.data.title || "Today" }),
        h("div", { class: "msg-body" }, [U.renderMarkdown(brief.data.body || "")]),
      ]));
    } else body.append(notAvailable("Briefing unavailable."));

    body.append(h("h4", { text: "Reminders" }));
    const r = await ctx.core.get("/reminders");
    const items = r.ok && r.data ? r.data.reminders || [] : [];
    if (!items.length) body.append(U.empty("No reminders."));
    items.forEach(function (rem) {
      body.append(h("div", { class: "row card" }, [
        h("span", { class: "grow", text: rem.content }),
        h("span", { class: "help", text: rem.fired_at ? "Done" : rem.due_at ? U.timeOfDay(rem.due_at) : "No time set" }),
        U.button("Delete", async function () {
          const d = await ctx.core.del("/reminders/" + encodeURIComponent(rem.id));
          U.toast(d.ok ? "Reminder deleted." : d.error.message, d.ok ? null : "error");
          rerender();
        }, { kind: "small" }),
      ]));
    });
    const content = h("input", { class: "input grow", placeholder: "Call Arun", "aria-label": "Reminder" });
    const due = h("input", { class: "input", type: "datetime-local", "aria-label": "When" });
    body.append(h("h4", { text: "New reminder" }), h("div", { class: "row" }, [content, due, U.button("Add reminder", async function () {
      if (!content.value.trim()) { content.focus(); return; }
      const a = await ctx.core.post("/reminders", { content: content.value.trim(), due_at: isoFromLocal(due.value) });
      U.toast(a.ok ? "Reminder added." : a.error.message, a.ok ? null : "error");
      if (a.ok) rerender();
    })]), h("p", { class: "help", text: "You can also say “remind me tomorrow at 9 to call Arun”. Notifications appear only when the scheduler is turned on in April's configuration." }));
  }

  async function sectionRoutines(ctx, body) {
    const r = await ctx.core.get("/playbooks");
    const list = r.ok && r.data ? r.data.playbooks || [] : [];
    body.append(h("p", { class: "help", text: "Routines are saved step lists. Steps that change things still ask for approval." }));
    if (!r.ok) { body.append(notAvailable("Routines could not be loaded: " + r.error.message)); return; }
    if (!list.length) body.append(U.empty("No routines saved yet."));
    list.forEach(function (pb) {
      body.append(h("article", { class: "card" }, [
        h("div", { class: "row" }, [h("h3", { class: "card-title grow", text: pb.name }), badge(pb.status || "adopted")]),
        h("p", { class: "card-status", text: (pb.steps ? pb.steps.length : 0) + " steps. Try saying: " + ((pb.trigger_examples || [])[0] || pb.name) }),
        h("div", { class: "card-actions" }, [U.button("Run", async function () {
          const state = ctx.store.getState();
          const res = await ctx.core.post("/playbooks/" + encodeURIComponent(pb.id) + "/run", { project_id: state.activeProjectId, conversation_id: null });
          const run = res.ok && res.data ? res.data.run : null;
          if (!res.ok) U.toast(res.error.message, "error");
          else if (run && run.status === "pending_approval") { U.toast("A step needs your approval."); ctx.refresh("approvals"); }
          else U.toast("Routine " + (run ? run.status : "started") + ".");
        }, { kind: "small" })]),
      ]));
    });
  }

  async function sectionUsage(ctx, body, rerender) {
    if (!ctx.core.has("usage")) {
      body.append(notAvailable("Usage by connection is not reported by this April Core yet. Subscription limits are enforced by Claude and ChatGPT themselves; paid API use stays off unless you allow it."));
      return;
    }
    const period = h("select", { class: "select", "aria-label": "Period" }, [
      h("option", { value: "day", text: "Today" }), h("option", { value: "week", text: "This week", selected: true }), h("option", { value: "month", text: "This month" }),
    ]);
    const table = h("div");
    async function load() {
      const r = await ctx.core.get("/usage?period=" + period.value);
      table.replaceChildren();
      if (!r.ok) { table.append(notAvailable(r.error.message)); return; }
      const t = h("table", { class: "table" }, [h("thead", null, [h("tr", null, ["Connection", "Kind", "Requests", "Tokens in", "Tokens out", "Cost (USD)"].map(function (x) { return h("th", { text: x }); }))])]);
      const tb = h("tbody");
      (r.data.lanes || []).forEach(function (l) {
        tb.append(h("tr", null, [l.label, l.paid ? "Paid API" : "Plan / subscription", String(l.requests), String(l.input_tokens), String(l.output_tokens),
          l.cost_usd === null || l.cost_usd === undefined ? "Not reported" : Number(l.cost_usd).toFixed(2)].map(function (x) { return h("td", { text: x }); })));
      });
      t.append(tb);
      table.append(t);
      const limits = r.data.limits || {};
      const daily = h("input", { class: "input", type: "number", min: "0", step: "0.5", value: limits.daily_usd === null || limits.daily_usd === undefined ? "" : String(limits.daily_usd), "aria-label": "Daily limit in US dollars" });
      const monthly = h("input", { class: "input", type: "number", min: "0", step: "1", value: limits.monthly_usd === null || limits.monthly_usd === undefined ? "" : String(limits.monthly_usd), "aria-label": "Monthly limit in US dollars" });
      table.append(h("h4", { text: "Spending limits for paid APIs" }), h("div", { class: "row" }, [
        h("label", { class: "field grow" }, ["Daily (USD)", daily]), h("label", { class: "field grow" }, ["Monthly (USD)", monthly]),
        U.button("Save limits", async function () {
          const num = function (v) { return v === "" ? null : Number(v); };
          const s = await ctx.core.put("/usage/limits", { daily_usd: num(daily.value), monthly_usd: num(monthly.value) });
          U.toast(s.ok ? "Limits saved." : s.error.message, s.ok ? null : "error");
        }),
      ]), h("p", { class: "help", text: "April stops before sending a paid request that would pass a limit." }));
    }
    period.addEventListener("change", load);
    body.append(h("label", { class: "field" }, ["Period", period]), table);
    await load();
    void rerender;
  }

  async function sectionDiagnostics(ctx, body, rerender) {
    const native = root.pywebview && root.pywebview.api;
    if (native && typeof native.ui_event === "function") {
      body.append(
        h("h4", { text: "Live desktop logs" }),
        h("p", { class: "help", text:
          "April writes redacted events to ~/Library/Logs/APRIL/live.log. " +
          "A second Terminal can follow this file while you use the desktop." }),
        U.button("Write test log entry", async function () {
          try {
            const ok = await native.ui_event("click", "diagnostics");
            U.toast(ok ? "Diagnostic event written. Check your live log."
              : "The native diagnostic logger did not accept the event.",
              ok ? null : "error");
          } catch (_error) {
            U.toast("Desktop diagnostic logging is unavailable.", "error");
          }
        }, { kind: "small" })
      );
    }
    if (native && typeof native.reply_logging_status === "function") {
      const details = await native.reply_logging_status();
      if (details && details.ok) {
        body.append(
          h("h4", { text: "Log April's completed replies" }),
          h("p", { class: "help", text:
            "Optional and OFF by default. When enabled, April saves its final reply text " +
            "(up to 8,000 characters per reply) in your private live.log. Streaming " +
            "fragments, your questions, unsuccessful replies, and microphone audio " +
            "are not written. Replies can still contain personal details or secrets. " +
            "Do not share this file without reviewing it first." })
        );
        const replyToggle = h("input", {
          type: "checkbox", id: "april-reply-logging",
          checked: details.enabled === true,
        });
        replyToggle.addEventListener("change", async function () {
          const next = replyToggle.checked;
          if (next) {
            const approved = await U.confirmSheet({
              title: "Save April's reply text to local logs?",
              body: "Your completed April responses may contain personal or confidential information. " +
                "Enable local logging of final replies (maximum 8,000 characters each) to " +
                "~/Library/Logs/APRIL/live.log? The log remains on this Mac, but its contents " +
                "will be visible in the live Terminal window and any copies you share.",
              confirm: "Enable reply logging",
            });
            if (!approved) {
              replyToggle.checked = false;
              return;
            }
          }
          try {
            const result = await native.reply_logging_configure(next);
            if (!result.ok) {
              replyToggle.checked = !next;
              U.toast("Could not update reply logging.", "error");
            } else {
              U.toast(next
                ? "April's completed replies will appear in live.log."
                : "Reply logging disabled. Existing saved replies remain until cleared.");
            }
          } catch (_error) {
            replyToggle.checked = !next;
            U.toast("Reply logging settings could not be saved.", "error");
          }
        });
        body.append(
          h("label", { class: "switch", for: "april-reply-logging" },
            ["Include completed April replies in live logs", replyToggle]),
          U.button("Clear saved reply text from logs", async function () {
            const approved = await U.confirmSheet({
              title: "Clear previously logged April replies?",
              body: "Delete saved assistant reply text from the active and previous live logs, " +
                "while retaining ordinary diagnostic events. This does not delete your " +
                "conversation history or change whether future replies are logged.",
              confirm: "Clear logged replies",
              danger: true,
            });
            if (!approved) return;
            const result = await native.reply_logging_clear();
            U.toast(result.ok
              ? "Saved reply text cleared from April logs."
              : "Could not clear all saved replies.",
              result.ok ? null : "error");
          }, { kind: "small" })
        );
      }
    }
    if (ctx.core.has("hosted_readiness")) {
      const r = await ctx.core.get("/readiness?profile=hosted");
      const checks = r.ok && r.data ? r.data.checks || [] : [];
      checks.forEach(function (c) {
        const tone = c.status === "ok" ? "ok" : c.status === "fail" ? "bad" : c.status === "warning" ? "warn" : null;
        body.append(h("div", { class: "lane" }, [h("span", { class: "lane-name", text: c.label }), badge(c.status.replace("_", " "), tone), h("span", { class: "lane-detail", text: c.detail || "" })]));
      });
      if (!r.ok) body.append(notAvailable(r.error.message));
    } else {
      const r = await ctx.core.get("/diagnostics");
      if (!r.ok) { body.append(notAvailable("Diagnostics unavailable: " + r.error.message)); return; }
      const D = root.AprilDashboard;
      const s = D.subsystems(r.data);
      [["Core API", s.core_api], ["Database", s.database], ["Scheduler", s.scheduler], ["Memory index", s.vector_index]].forEach(function (pair) {
        const kind = D.statusKind(pair[1]);
        body.append(h("div", { class: "lane" }, [h("span", { class: "lane-name", text: pair[0] }), badge(String(pair[1]), kind === "ok" ? "ok" : kind === "bad" ? "bad" : kind === "warn" ? "warn" : null)]));
      });
      const backend = D.backendInfo(r.data);
      if (backend.simulated === true) {
        body.append(h("article", { class: "card card-error" }, [
          h("h3", { class: "card-title", text: "Answers are simulated" }),
          h("p", { class: "card-status", text: "This April Core is running its test backend, so replies are not from Claude or ChatGPT. Connect a hosted provider once your Core supports it." }),
        ]));
      }
    }
    body.append(h("h4", { text: "Classic view" }), h("p", { class: "help", text: "The previous dashboard, including local-model controls, stays available while the new design is finished." }),
      U.button("Open classic view", function () { ctx.openClassic(); }, { kind: "small" }));
    void rerender;
  }

  async function sectionAdvanced(ctx, body, rerender) {
    body.append(h("h4", { text: "Learning" }));
    const st = await ctx.core.get("/evolution/status");
    if (st.ok && st.data) {
      const s = st.data.status || {};
      body.append(h("p", { class: "help", text: "Self-learning is " + (s.enabled ? "enabled" : "disabled") + " in configuration" + (s.kill_switch_active ? ", and paused." : ".") + (s.last_run ? " Last run: " + s.last_run.date + " (" + s.last_run.status + ")." : "") }));
      body.append(U.button(s.kill_switch_active ? "Resume self-learning" : "Pause self-learning", async function () {
        const r = await ctx.core.post(s.kill_switch_active ? "/evolution/on" : "/evolution/off");
        U.toast(r.ok ? "Updated." : r.error.message, r.ok ? null : "error");
        rerender();
      }, { kind: "small" }));
      const pending = await ctx.core.get("/evolution/overlays/pending");
      (pending.ok && pending.data ? pending.data.pending || [] : []).forEach(function (p) {
        body.append(h("article", { class: "card card-approval" }, [
          h("h3", { class: "card-title", text: "Learned guidance for " + p.agent }),
          h("pre", { class: "md-code" }, [h("code", { text: p.preview })]),
          p.blocked_reason ? h("p", { class: "card-status", text: "Blocked: " + p.blocked_reason }) : h("div", { class: "card-actions" }, [
            U.button("Approve these exact words", async function () {
              const r = await ctx.core.post("/evolution/overlays/approve", { agent: p.agent, content_hash: p.content_hash });
              U.toast(r.ok ? "Approved." : r.error.message, r.ok ? null : "error");
              rerender();
            }, { kind: "primary" }),
          ]),
        ]));
      });
      const versions = await ctx.core.get("/evolution/versions");
      const vlist = versions.ok && versions.data ? versions.data.versions || [] : [];
      if (vlist.length) {
        body.append(h("p", { class: "group-label", text: "Guidance versions" }));
        vlist.forEach(function (v) {
          body.append(h("div", { class: "row" }, [
            h("span", { class: "grow", text: v.agent + " v" + v.version + (v.active ? " (active)" : "") }),
            v.active ? null : U.button("Use this version", async function () {
              const r = await ctx.core.post("/evolution/rollback", { agent: v.agent, version: v.version });
              U.toast(r.ok ? "Switched." : r.error.message, r.ok ? null : "error");
              rerender();
            }, { kind: "small" }),
          ]));
        });
      }
    } else body.append(notAvailable("Learning status unavailable."));

    body.append(h("h4", { text: "Developer work" }));
    const features = ctx.store.getState().features || {};
    if (features.developer_preview) {
      const dev = await ctx.core.get("/developer/status");
      body.append(h("p", { class: "help", text: dev.ok ? "Developer mode is on. Claude Code and Codex use your own signed-in subscriptions, up to four calls per proposal." : "Developer mode is off in this April Core." }));
      if (dev.ok) body.append(U.button("New code proposal", function () { openNewWork(ctx); }, { kind: "small" }));
    } else {
      body.append(h("p", { class: "help", text: "Developer preview is unavailable in this APRIL Core." }));
    }

    body.append(h("h4", { text: "Classic view" }), U.button("Open classic view", function () { ctx.openClassic(); }, { kind: "small" }));
  }

  const RENDERERS = {
    brain: sectionBrain,
    connections: sectionConnections,
    voice: sectionVoice,
    memory: sectionMemory,
    reminders: sectionReminders,
    routines: sectionRoutines,
    usage: sectionUsage,
    diagnostics: sectionDiagnostics,
    advanced: sectionAdvanced,
  };

  const api = {
    openDrawer: openDrawer,
    openSettings: openSettings,
    openReview: openReview,
    openNewWork: openNewWork,
    close: close,
    isoFromLocal: isoFromLocal,
    SECTIONS: SECTIONS,
  };
  root.AprilPanels = api;
  if (typeof module !== "undefined" && module.exports) {
    api._test = {
      laneActions: laneActions, sectionBrain: sectionBrain, sectionAdvanced: sectionAdvanced,
      sectionBrainProjects: sectionBrainProjects, sectionBrainUsage: sectionBrainUsage,
      sectionConnections: sectionConnections,
      sectionBrainSetup: sectionBrainSetup,
      sectionBrainHealing: sectionBrainHealing,
      renderRepos: renderRepos,
      renderGitHubConnection: renderGitHubConnection,
      renderGitHubProjects: renderGitHubProjects,
    };
    module.exports = api;
  }
})(typeof window !== "undefined" ? window : globalThis);
